"""Endpoints /api/jobs/..."""
from __future__ import annotations

import csv
import io
import json
import os
import shutil
import tempfile
import zipfile
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from .config import settings
from .extratores import registro
from .jobs import manager

router = APIRouter(prefix="/api")


def _job_ou_404(job_id: str) -> dict:
    st = manager.ler(job_id)
    if st is None:
        raise HTTPException(404, "Job não encontrado.")
    return st


def _csvs(job_id: str) -> list[Path]:
    saida = manager.dir_job(job_id) / "saida"
    return sorted(saida.glob("*.csv")) if saida.exists() else []


def _concluido_ou_409(job_id: str) -> dict:
    st = _job_ou_404(job_id)
    if st["estado"] != "concluido":
        raise HTTPException(409, f"Job ainda não concluído (estado: {st['estado']}).")
    return st


@router.get("/tipos")
def listar_tipos():
    """Tipos de documento disponíveis (alimenta o seletor do front)."""
    return registro.listar()


@router.post("/jobs", status_code=202)
async def criar_job(file: UploadFile = File(...),
                    tipo: str = Form(registro.PADRAO),
                    opcoes: str = Form("{}"),
                    padrao_us: bool = Form(False)):
    if not registro.existe(tipo):
        raise HTTPException(400, f"Tipo de documento desconhecido: {tipo}")
    ext = registro.obter(tipo)
    try:
        bruto = json.loads(opcoes or "{}")
        if not isinstance(bruto, dict):
            raise ValueError
    except ValueError:
        raise HTTPException(400, "Campo 'opcoes' inválido (esperado um objeto JSON).")
    if padrao_us:                       # compatibilidade com o front antigo
        bruto.setdefault("padrao_us", True)
    opts = ext.normalizar_opcoes(bruto)

    if manager.cheia():
        raise HTTPException(503, "Fila cheia. Tente novamente em alguns minutos.")

    job_id, job_dir = manager.novo_job()
    pdf = job_dir / "entrada.pdf"
    limite = settings.max_upload_mb * 1024 * 1024
    tamanho = 0
    try:
        with open(pdf, "wb") as out:
            while chunk := await file.read(1024 * 1024):
                if tamanho == 0 and not chunk.startswith(b"%PDF"):
                    raise HTTPException(400, "O arquivo enviado não é um PDF.")
                tamanho += len(chunk)
                if tamanho > limite:
                    raise HTTPException(413, f"Arquivo maior que {settings.max_upload_mb} MB.")
                out.write(chunk)
        if tamanho == 0:
            raise HTTPException(400, "Arquivo vazio.")
        total = await run_in_threadpool(ext.total_etapas, pdf)
    except HTTPException:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise
    except Exception:                                   # noqa: BLE001
        shutil.rmtree(job_dir, ignore_errors=True)
        raise HTTPException(400, "Não foi possível ler o PDF (arquivo inválido ou corrompido).")

    manager.enfileirar(job_id, os.path.basename(file.filename or "relatorio.pdf"),
                       tipo, opts, total)
    return {"id": job_id, "estado": "na_fila", "tipo": tipo, "total_folhas": total}


@router.get("/jobs/{job_id}")
def status_job(job_id: str):
    st = _job_ou_404(job_id)
    st["posicao_na_fila"] = manager.posicao_na_fila(job_id)
    return st


@router.get("/jobs/{job_id}/arquivos")
def listar_arquivos(job_id: str):
    _concluido_ou_409(job_id)
    return [{"nome": f.name, "bytes": f.stat().st_size} for f in _csvs(job_id)]


@router.get("/jobs/{job_id}/arquivos/{nome}")
def baixar_arquivo(job_id: str, nome: str):
    _concluido_ou_409(job_id)
    for f in _csvs(job_id):                 # só serve o que está na listagem
        if f.name == nome:
            return FileResponse(f, media_type="text/csv", filename=f.name)
    raise HTTPException(404, "Arquivo não encontrado.")


@router.get("/jobs/{job_id}/download")
def baixar_zip(job_id: str):
    _concluido_ou_409(job_id)
    arquivos = _csvs(job_id)
    if not arquivos:
        raise HTTPException(404, "Nenhum arquivo gerado.")
    destino = manager.dir_job(job_id) / "resultado.zip"
    with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as z:
        for f in arquivos:
            z.write(f, f.name)
    return FileResponse(destino, media_type="application/zip",
                        filename="resultado_csv.zip")


@router.delete("/jobs/{job_id}")
def apagar_job(job_id: str):
    r = manager.apagar(job_id)
    if r == "inexistente":
        raise HTTPException(404, "Job não encontrado.")
    if r == "ocupado":
        raise HTTPException(409, "Não foi possível cancelar este job agora.")
    return {"ok": True, "cancelando": r == "cancelando"}


@router.get("/jobs/{job_id}/dados")
def dados_job(job_id: str):
    _concluido_ou_409(job_id)
    arq = manager.dir_job(job_id) / "dados.json"
    if not arq.exists():
        raise HTTPException(404, "Este job é anterior à visualização. Envie o PDF novamente.")
    return FileResponse(arq, media_type="application/json")


@router.get("/lote/download")
def baixar_lote(ids: str = Query(...)):
    """ZIP com um CSV por arquivo de saída juntando vários jobs (coluna extra 'Arquivo')."""
    lista = list(dict.fromkeys(i for i in ids.split(",") if i))
    if not lista or len(lista) > 50:
        raise HTTPException(400, "Informe de 1 a 50 jobs.")
    jobs = [(i, _concluido_ou_409(i)) for i in lista]
    if len({st["tipo"] for _, st in jobs}) > 1:
        raise HTTPException(409, "Só é possível juntar arquivos do mesmo tipo de documento.")
    if len({json.dumps(st["opcoes"], sort_keys=True) for _, st in jobs}) > 1:
        raise HTTPException(409, "Os arquivos foram gerados com opções diferentes "
                                 "(por exemplo, padrão BR e US).")
    sep = registro.obter(jobs[0][1]["tipo"]).separador_csv(jobs[0][1]["opcoes"])

    stems = [Path(st.get("nome_original") or i).stem for i, st in jobs]
    acumulado: dict[str, dict] = {}
    for (jid, _), stem in zip(jobs, stems):
        origem = stem if stems.count(stem) == 1 else f"{stem} ({jid[:6]})"
        for f in _csvs(jid):
            with open(f, newline="", encoding="utf-8-sig") as fh:
                linhas = list(csv.reader(fh, delimiter=sep))
            if not linhas:
                continue
            ent = acumulado.setdefault(f.name, {"cab": ["Arquivo"] + linhas[0], "linhas": []})
            ent["linhas"] += [[origem] + l for l in linhas[1:]]
    if not acumulado:
        raise HTTPException(404, "Nenhum arquivo gerado.")

    tmp = tempfile.NamedTemporaryFile(suffix=".zip", delete=False)
    tmp.close()
    with zipfile.ZipFile(tmp.name, "w", zipfile.ZIP_DEFLATED) as z:
        for nome, ent in sorted(acumulado.items()):
            buf = io.StringIO()
            w = csv.writer(buf, delimiter=sep)
            w.writerow(ent["cab"])
            w.writerows(ent["linhas"])
            z.writestr(nome, ("\ufeff" + buf.getvalue()).encode("utf-8"))
    return FileResponse(tmp.name, media_type="application/zip",
                        filename="resultado_agregado.zip",
                        background=BackgroundTask(os.unlink, tmp.name))