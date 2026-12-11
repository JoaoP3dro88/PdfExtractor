"""Teste rápido de um extrator, sem subir a API (substitui o teste_runner.py).
Uso:  py teste_extrator.py dmis_grupos relatorio.pdf [pasta_do_job]"""
import sys
import time
from pathlib import Path

from app.extratores import registro

tipo, pdf = sys.argv[1], Path(sys.argv[2]).resolve()
job = Path(sys.argv[3] if len(sys.argv) > 3 else "teste_job").resolve()
job.mkdir(parents=True, exist_ok=True)

ext = registro.obter(tipo)
print("Tipo:", ext.nome)
print("Etapas esperadas:", ext.total_etapas(pdf))
t = time.time()
print(ext.executar(pdf, job, ext.normalizar_opcoes({})))
print(f"Tempo: {time.time() - t:.0f}s")
