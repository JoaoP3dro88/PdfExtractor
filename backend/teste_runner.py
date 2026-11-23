import sys
import time
from pathlib import Path

from app import runner

pdf = Path(sys.argv[1]).resolve()
job = Path(sys.argv[2] if len(sys.argv) > 2 else "teste_job").resolve()
job.mkdir(parents=True, exist_ok=True)

print("Folhas esperadas:", runner.total_folhas(pdf))
t = time.time()
print(runner.executar(pdf, job))
print(f"Tempo: {time.time() - t:.0f}s")