"""Lista dos tipos disponíveis. Importes estáticos (e não varredura de pastas)
para o PyInstaller enxergar tudo."""
from __future__ import annotations

from .base import Extrator
from .dmis_grupos import ExtratorDmisGrupos
from .rugosidade import ExtratorRugosidade

PADRAO = "dmis_grupos"          # jobs antigos (sem 'tipo') são deste tipo

_TIPOS: dict[str, Extrator] = {}


def registrar(extrator: Extrator):
    _TIPOS[extrator.id] = extrator


registrar(ExtratorDmisGrupos())
registrar(ExtratorRugosidade())
# próximos tipos entram aqui
# registrar(ExtratorForma())


def obter(tipo_id: str | None) -> Extrator:
    try:
        return _TIPOS[tipo_id or PADRAO]
    except KeyError:
        raise KeyError(f"Tipo de documento desconhecido: {tipo_id}") from None


def existe(tipo_id: str | None) -> bool:
    return (tipo_id or PADRAO) in _TIPOS


def listar() -> list[dict]:
    return [e.metadados() for e in _TIPOS.values()]
