"""FastAPI: rotas, /health e CORS como camada mais externa."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import settings
from .jobs import manager
from .routes import router


@asynccontextmanager
async def lifespan(app: FastAPI):
    manager.iniciar()
    yield
    manager.parar()


def create_app() -> FastAPI:
    app = FastAPI(title="Extrator de Relatórios", lifespan=lifespan)
    app.include_router(router)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    # Por último = camada mais externa (seção 13 do guia).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Content-Disposition"],
    )
    return app