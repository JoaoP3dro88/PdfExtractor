"""Contrato que todo tipo de documento precisa cumprir.

A API, a fila e o front só conhecem esta interface: nada aqui (nem no resto do
app) sabe o que é DMIS, rugosidade etc. Para criar um tipo novo:
  1. crie app/extratores/<tipo>/__init__.py com uma subclasse de Extrator;
  2. registre-a em app/extratores/registro.py.
"""
from __future__ import annotations

import threading
from pathlib import Path


class Cancelado(BaseException):
    """BaseException de propósito: os 'except Exception' dos extratores não a
    capturam, e ela sobe até o worker."""


class Extrator:
    # ---- identificação (o front monta o seletor a partir disto) ----
    id: str = ""
    nome: str = ""
    descricao: str = ""
    unidade: str = "páginas"          # o que a barra de progresso conta
    # ---- opções exibidas no formulário ----
    #   [{"chave": "padrao_us", "rotulo": "...", "tipo": "bool", "padrao": False}]
    opcoes: list[dict] = []
    # ---- colunas da tabela de dados (o front desenha a partir disto) ----
    #   {"chave", "rotulo", "tipo": "texto"|"int"|"num", "casas": 4,
    #    "filtro": bool (vira seletor), "busca": bool (entra na busca livre)}
    colunas: list[dict] = []
    # código de observação (campo 'obs' da linha) -> texto para o tooltip do "!"
    legenda_obs: dict[str, str] = {}

    def __init__(self):
        self._cancelar = threading.Event()

    # ---- progresso ----
    def total_etapas(self, pdf: Path) -> int:
        """Total de unidades de trabalho do PDF (também valida que ele abre)."""
        raise NotImplementedError

    def etapas_prontas(self, cache_dir: Path) -> int:
        """Quantas unidades já estão concluídas no cache."""
        return 0

    # ---- execução ----
    def executar(self, pdf: Path, job_dir: Path, opcoes: dict) -> dict:
        """Grava CSVs em job_dir/'saida' e job_dir/'dados.json'; devolve o resumo
        {"avisos": [...], "linhas_revisar": int, ... campos próprios do tipo}."""
        raise NotImplementedError

    def separador_csv(self, opcoes: dict) -> str:
        """Separador dos CSVs gerados (usado ao juntar vários jobs)."""
        return ";"

    # ---- utilidades comuns ----
    def normalizar_opcoes(self, bruto: dict) -> dict:
        """Mantém só as opções declaradas, com o tipo certo e valor padrão."""
        out = {}
        for o in self.opcoes:
            v = (bruto or {}).get(o["chave"], o.get("padrao"))
            if o.get("tipo") == "bool":
                v = v in (True, "true", "True", "1", 1)
            out[o["chave"]] = v
        return out

    def dados_json(self, linhas: list[dict], **extra) -> dict:
        """Formato único de dados.json lido pelo front."""
        return {"tipo": self.id, "colunas": self.colunas,
                "legenda": self.legenda_obs, "linhas": linhas, **extra}

    def metadados(self) -> dict:
        return {"id": self.id, "nome": self.nome, "descricao": self.descricao,
                "unidade": self.unidade, "opcoes": self.opcoes}

    def pedir_cancelamento(self):
        self._cancelar.set()

    def limpar_cancelamento(self):
        self._cancelar.clear()

    def checar_cancelamento(self):
        if self._cancelar.is_set():
            raise Cancelado()
