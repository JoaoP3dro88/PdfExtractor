"""Ponte com o extrator.py (script original, intocado)."""
from __future__ import annotations

import os
import json
from pathlib import Path

from pdf2image import pdfinfo_from_path

from .config import settings

_ex = None   # módulo extrator, carregado sob demanda
_falhas: list[dict] = []   # folhas que não puderam ser lidas no job atual (1 worker)


def _carregar():
    """Importa o extrator só depois de ajustar o ambiente, e troca os caminhos
    fixos do script (POPPLER_PATH / tesseract_cmd) pelos da configuração."""
    global _ex
    if _ex is not None:
        return _ex

    for nome, p in (("Poppler", settings.poppler_path),
                    ("Tesseract", settings.tesseract_cmd),
                    ("tessdata", settings.tessdata_dir)):
        if not Path(p).exists():
            raise FileNotFoundError(f"{nome} não encontrado em: {p}")

    # Antes do import: o script só define TESSDATA_PREFIX se ele ainda não existir
    os.environ["TESSDATA_PREFIX"] = str(Path(settings.tessdata_dir).resolve())

    import extrator as ex

    ex.POPPLER_PATH = str(settings.poppler_path)
    ex.pytesseract.pytesseract.tesseract_cmd = str(settings.tesseract_cmd)
    _instalar_fallback_bordas(ex)
    _instalar_tolerancia_a_falhas(ex)
    _ex = ex
    return ex


def total_folhas(pdf: Path) -> int:
    """Cada página do PDF tem 2 folhas lado a lado."""
    info = pdfinfo_from_path(str(pdf), poppler_path=str(settings.poppler_path))
    return int(info["Pages"]) * 2


def folhas_prontas(cache_dir: Path) -> int:
    """Quantas folhas já têm JSON no cache (base do progresso e da retomada)."""
    cache_dir = Path(cache_dir)
    return len(list(cache_dir.glob("folha_*.json"))) if cache_dir.exists() else 0


def _descrever_falhas(ex, folhas, cache: Path) -> list[dict]:
    """Folhas com erro agora ou com cache vazio de uma tentativa anterior.
    Apaga o cache delas para que uma nova execução tente de novo."""
    motivos = {int(f["tag"].lstrip("f")): f["motivo"] for f in _falhas}
    for f in folhas:
        if not f["itens"]:
            motivos.setdefault(f["idx"], "folha sem linhas lidas")
    saida = []
    for idx, motivo in motivos.items():
        saida.append({
            "folha": idx + 1,
            "pagina": idx // 2 + 1,
            "lado": "esquerda" if idx % 2 == 0 else "direita",
            "peca": idx // ex.HALVES_PER_PART + 1,
            "motivo": motivo,
        })
        (cache / f"folha_{idx:03d}.json").unlink(missing_ok=True)
    return sorted(saida, key=lambda x: x["folha"])


def executar(pdf: Path, job_dir: Path, padrao_us: bool = False) -> dict:
    """Roda o pipeline completo e devolve um resumo."""
    ex = _carregar()
    job_dir = Path(job_dir)
    cache = job_dir / "cache"
    saida_dir = job_dir / "saida"

    _falhas.clear()
    folhas = ex.ocr_bruto(str(pdf), str(cache))
    if not folhas:
        raise ValueError("Nenhuma folha foi lida do PDF.")

    falhas = _descrever_falhas(ex, folhas, cache)   # antes do consolidar
    if len(falhas) == len(folhas):
        raise ValueError("Nenhuma folha pôde ser lida (grade da tabela não encontrada).")

    saida, linhas_por_peca, n = ex.consolidar(folhas)

    # Linhas sem grupo (referência incompleta): não derrubam o job, ficam sinalizadas
    for x in saida:
        if x["grupo"] is None:
            x["grupo"] = "SEM_GRUPO"
            x["obs"] = ";".join(filter(None, [x["obs"], "grupo_indefinido"]))

    sep, dec = (",", ".") if padrao_us else (";", ",")
    arquivos = ex.gravar(str(saida_dir), saida, sep, dec)
    (job_dir / "dados.json").write_text(
        json.dumps({"grupos": ex.NOMES_GRUPO, "linhas": saida}, ensure_ascii=False),
        encoding="utf-8")


    avisos = []
    for f in falhas:
        avisos.append(f"Folha {f['folha']} (página {f['pagina']}, lado {f['lado']}, "
                      f"peça {f['peca']}) não pôde ser lida: grade da tabela não "
                      f"encontrada. As linhas dessa folha ficaram em branco.")
    if falhas and n != max(linhas_por_peca):
        avisos.append("Por causa das folhas com erro, a referência de características "
                      f"({n}) pode estar incompleta. Confira os dados.")
    if len(folhas) % ex.HALVES_PER_PART != 0:
        avisos.append(f"O PDF tem {len(folhas)} folhas, que não é múltiplo de "
                      f"{ex.HALVES_PER_PART}; a última peça pode estar incompleta.")
    falhou = {f["peca"] for f in falhas}
    for i, k in enumerate(linhas_por_peca, 1):
        if k != n and i not in falhou:
            avisos.append(f"Peça {i}: {k} linhas lidas (esperado {n}).")

    return {
        "pecas": len(linhas_por_peca),
        "caracteristicas": n,
        "linhas_revisar": sum(1 for x in saida if x["obs"]),
        "folhas_com_erro": falhas,
        "avisos": avisos,
        "arquivos": arquivos + ["revisar.csv"],
    }

def _instalar_fallback_bordas(ex):
    """Se a borda direita da tabela estiver cortada no scan, estima as bordas
    pelas divisórias de coluna visíveis. Só age quando o original falha."""
    import cv2
    import numpy as np

    original = ex.achar_bordas

    def achar_bordas(bw):
        bordas, score = original(bw)
        if bordas is not None:
            return bordas, score

        v = cv2.morphologyEx(bw, cv2.MORPH_OPEN,
                             cv2.getStructuringElement(cv2.MORPH_RECT, (1, 120)))
        proj = v.sum(axis=0) / 255.0
        xs = [x for x in range(len(proj)) if proj[x] > 300]
        cands = [int(np.mean(c)) for c in ex._clusters(xs)]

        melhor, melhor_s, melhor_erro = None, -1, 0
        for L in cands:
            for W in range(1300, 1521, 2):
                dist = [min((abs(c - (L + f * W)) for c in cands), default=999)
                        for f in ex.COL_FRACS]
                ok = [d for d in dist if d < 14]
                erro = sum(ok)
                if len(ok) > melhor_s or (len(ok) == melhor_s and erro < melhor_erro):
                    melhor, melhor_s, melhor_erro = (L, L + W), len(ok), erro
        if melhor_s >= 5:
            return melhor, melhor_s
        return None, melhor_s

    ex.achar_bordas = achar_bordas


def _instalar_tolerancia_a_falhas(ex):
    """Se uma folha falhar (grade cortada, scan torto...), registra e devolve
    lista vazia em vez de derrubar o job inteiro."""
    original = ex.processar_folha

    def processar_folha(g, debug_dir=None, tag=""):
        try:
            return original(g, debug_dir, tag=tag)
        except Exception as e:                      # noqa: BLE001
            _falhas.append({"tag": tag, "motivo": f"{type(e).__name__}: {e}"})
            return []

    ex.processar_folha = processar_folha