"""Fila de jobs: 1 worker, status em disco, progresso e limpeza."""
from __future__ import annotations

import json
import logging
import os
import queue
import re
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import runner
from .config import settings

log = logging.getLogger("extrator.jobs")

ID_RE = re.compile(r"^[0-9a-f]{32}$")
FINAIS = {"concluido", "erro"}


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class JobManager:
    def __init__(self):
        self._fila: queue.Queue[str] = queue.Queue()
        self._lock = threading.Lock()
        self._parar = threading.Event()
        self._threads: list[threading.Thread] = []

    # ---------------- ciclo de vida ----------------
    def iniciar(self):
        settings.jobs_dir.mkdir(parents=True, exist_ok=True)
        self._recuperar()
        for alvo in (self._worker, self._limpeza):
            t = threading.Thread(target=alvo, daemon=True)
            t.start()
            self._threads.append(t)

    def parar(self):
        self._parar.set()

    def _recuperar(self):
        """Jobs que estavam na fila/processando quando o serviço caiu voltam
        para a fila; o cache do OCR faz o processamento continuar de onde parou."""
        pendentes = []
        for d in settings.jobs_dir.iterdir():
            st = self.ler(d.name) if d.is_dir() and ID_RE.match(d.name) else None
            if st and st["estado"] not in FINAIS:
                pendentes.append((st["criado_em"], d.name))
        for _, jid in sorted(pendentes):
            self._salvar(jid, estado="na_fila")
            self._fila.put(jid)
            log.info("Job %s recolocado na fila após reinício", jid)

    # ---------------- arquivos do job ----------------
    def dir_job(self, job_id: str) -> Path:
        return settings.jobs_dir / job_id

    def novo_job(self) -> tuple[str, Path]:
        job_id = uuid.uuid4().hex
        d = self.dir_job(job_id)
        d.mkdir(parents=True)
        return job_id, d

    def _arq_status(self, job_id: str) -> Path:
        return self.dir_job(job_id) / "status.json"

    def _salvar(self, job_id: str, **campos):
        with self._lock:
            arq = self._arq_status(job_id)
            atual = json.loads(arq.read_text(encoding="utf-8")) if arq.exists() else {}
            atual.update(campos)
            tmp = arq.with_suffix(".tmp")
            tmp.write_text(json.dumps(atual, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, arq)

    def ler(self, job_id: str) -> dict | None:
        if not ID_RE.match(job_id):
            return None
        arq = self._arq_status(job_id)
        if not arq.exists():
            return None
        try:
            st = json.loads(arq.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        total = st.get("total_folhas") or 0
        if st["estado"] == "concluido":
            st["folhas_prontas"], st["progresso"] = total, 100
        elif st["estado"] == "processando" and total:
            pronto = min(runner.folhas_prontas(self.dir_job(job_id) / "cache"), total)
            st["folhas_prontas"] = pronto
            st["progresso"] = int(pronto * 100 / total)
        else:
            st["folhas_prontas"] = 0
            st["progresso"] = 0
        return st

    # ---------------- fila ----------------
    def cheia(self) -> bool:
        return self._fila.qsize() >= settings.max_queue

    def enfileirar(self, job_id: str, nome: str, padrao_us: bool, total_folhas: int):
        self._salvar(job_id, id=job_id, estado="na_fila", nome_original=nome,
                     padrao_us=padrao_us, total_folhas=total_folhas,
                     criado_em=_agora(), inicio=None, fim=None,
                     erro=None, resumo=None)
        self._fila.put(job_id)

    def posicao_na_fila(self, job_id: str) -> int | None:
        with self._fila.mutex:
            fila = list(self._fila.queue)
        return fila.index(job_id) + 1 if job_id in fila else None

    def apagar(self, job_id: str) -> str:
        """'ok', 'ocupado' (na fila ou processando) ou 'inexistente'."""
        st = self.ler(job_id)
        if st is None:
            return "inexistente"
        if st["estado"] not in FINAIS:
            return "ocupado"
        shutil.rmtree(self.dir_job(job_id), ignore_errors=True)
        return "ok"

    # ---------------- worker (1 por vez) ----------------
    def _worker(self):
        while not self._parar.is_set():
            try:
                job_id = self._fila.get(timeout=1)
            except queue.Empty:
                continue
            st = self.ler(job_id)
            if st is None or st["estado"] != "na_fila":
                continue
            d = self.dir_job(job_id)
            self._salvar(job_id, estado="processando", inicio=_agora())
            log.info("Job %s: iniciando (%s)", job_id, st.get("nome_original"))
            try:
                resumo = runner.executar(d / "entrada.pdf", d, bool(st.get("padrao_us")))
                self._salvar(job_id, estado="concluido", resumo=resumo, fim=_agora())
                log.info("Job %s: concluído", job_id)
            except Exception as e:                      # noqa: BLE001
                log.exception("Job %s: erro", job_id)
                self._salvar(job_id, estado="erro", erro=f"{type(e).__name__}: {e}",
                             fim=_agora())

    # ---------------- limpeza de jobs antigos ----------------
    def _limpeza(self):
        while not self._parar.is_set():
            limite = time.time() - settings.retention_days * 86400
            try:
                for d in settings.jobs_dir.iterdir():
                    arq = d / "status.json"
                    if not (d.is_dir() and arq.exists()):
                        continue
                    st = self.ler(d.name)
                    if st and st["estado"] in FINAIS and arq.stat().st_mtime < limite:
                        shutil.rmtree(d, ignore_errors=True)
                        log.info("Job %s removido (mais de %s dias)", d.name,
                                 settings.retention_days)
            except Exception:                           # noqa: BLE001
                log.exception("Falha na rotina de limpeza")
            self._parar.wait(3600)


manager = JobManager()