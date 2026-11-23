"""Parâmetros de execução. Todos os caminhos relativos são resolvidos a partir
da pasta do .exe (ou da pasta backend\\ em desenvolvimento), nunca do diretório
atual."""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):          # rodando como .exe (PyInstaller)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent   # backend\


BASE_DIR = _base_dir()


def caminho(p) -> Path:
    """Caminho absoluto; se for relativo, parte da pasta do .exe."""
    p = Path(p)
    return p if p.is_absolute() else (BASE_DIR / p).resolve()


@dataclass
class Settings:
    host: str = "127.0.0.1"
    port: int = 8000
    ssl_certfile: str | None = None
    ssl_keyfile: str | None = None
    cors_origins: list[str] = field(default_factory=list)
    log_file: Path | None = None
    data_dir: Path = BASE_DIR / "data"
    poppler_path: Path = BASE_DIR / "tools" / "poppler" / "bin"
    tesseract_cmd: Path = BASE_DIR / "tools" / "tesseract" / "tesseract.exe"
    tessdata_dir: Path = BASE_DIR / "tools" / "tesseract" / "tessdata"
    max_upload_mb: int = 100
    retention_days: int = 7
    max_queue: int = 10          # jobs aguardando (além do que está rodando)

    @property
    def jobs_dir(self) -> Path:
        return self.data_dir / "jobs"


settings = Settings()