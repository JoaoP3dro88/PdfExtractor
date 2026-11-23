"""Ponto de entrada: lê os parâmetros e sobe o Uvicorn."""
import argparse
import logging
import multiprocessing

import uvicorn

from app.config import caminho, settings


def main():
    ap = argparse.ArgumentParser(description="API do Extrator de Relatórios")
    ap.add_argument("--host", default=settings.host)
    ap.add_argument("--port", type=int, default=settings.port)
    ap.add_argument("--ssl-certfile")
    ap.add_argument("--ssl-keyfile")
    ap.add_argument("--cors-origins", nargs="*", default=["http://localhost:5173"],
                    help="origens permitidas (esquema + host, sem caminho e sem '/' final)")
    ap.add_argument("--log-file")
    ap.add_argument("--data-dir")
    ap.add_argument("--poppler-path")
    ap.add_argument("--tesseract-cmd")
    ap.add_argument("--max-upload-mb", type=int, default=settings.max_upload_mb)
    ap.add_argument("--retention-days", type=int, default=settings.retention_days)
    ap.add_argument("--max-queue", type=int, default=settings.max_queue)
    a = ap.parse_args()

    settings.host, settings.port = a.host, a.port
    settings.ssl_certfile = str(caminho(a.ssl_certfile)) if a.ssl_certfile else None
    settings.ssl_keyfile = str(caminho(a.ssl_keyfile)) if a.ssl_keyfile else None
    settings.cors_origins = [o.rstrip("/") for x in a.cors_origins for o in x.split(",") if o]
    settings.max_upload_mb = a.max_upload_mb
    settings.retention_days = a.retention_days
    settings.max_queue = a.max_queue
    if a.data_dir:
        settings.data_dir = caminho(a.data_dir)
    if a.poppler_path:
        settings.poppler_path = caminho(a.poppler_path)
    if a.tesseract_cmd:
        settings.tesseract_cmd = caminho(a.tesseract_cmd)
        settings.tessdata_dir = settings.tesseract_cmd.parent / "tessdata"

    handlers = [logging.StreamHandler()]
    if a.log_file:
        log_path = caminho(a.log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handlers = [logging.FileHandler(log_path, encoding="utf-8")]
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    from app.main import create_app          # depois de ajustar as configurações
    uvicorn.run(create_app(), host=settings.host, port=settings.port,
                ssl_certfile=settings.ssl_certfile, ssl_keyfile=settings.ssl_keyfile,
                log_config=None)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()