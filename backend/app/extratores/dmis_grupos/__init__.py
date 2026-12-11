"""Tipo 1: relatório PC-DMIS / Bosch (tabelas por grupo A..I).

Embrulha o extrator.py ORIGINAL, que não é alterado. Os ajustes de ambiente
(Poppler/Tesseract) e os dois fallbacks (borda cortada, folha com erro) ficam
aqui, aplicados ao módulo em tempo de execução."""
from __future__ import annotations

import json
import os
from pathlib import Path

from pdf2image import pdfinfo_from_path

from ...config import settings
from ..base import Extrator


class ExtratorDmisGrupos(Extrator):
    id = "dmis_grupos"
    nome = "Relatório PC-DMIS (grupos A a I)"
    descricao = "Tabelas de características por peça, 4 folhas por peça."
    unidade = "folhas"
    opcoes = [{
        "chave": "padrao_us", "tipo": "bool", "padrao": False,
        "rotulo": "Padrão US nos CSVs (separador «,» e decimal «.»). "
                  "Desmarcado: «;» e «,» para Excel BR.",
    }]
    colunas = [
        {"chave": "peca", "rotulo": "Peça", "tipo": "int", "filtro": True},
        {"chave": "grupo", "rotulo": "Grupo", "tipo": "texto", "filtro": True},
        {"chave": "descricao", "rotulo": "Descrição", "tipo": "texto", "busca": True},
        {"chave": "medido", "rotulo": "Medido", "tipo": "num", "casas": 4},
        {"chave": "nominal", "rotulo": "Nominal", "tipo": "num", "casas": 4},
        {"chave": "desvio", "rotulo": "Desvio", "tipo": "num", "casas": 4},
        {"chave": "tol_mais", "rotulo": "Tol+", "tipo": "num", "casas": 4},
        {"chave": "tol_menos", "rotulo": "Tol-", "tipo": "num", "casas": 4},
    ]
    legenda_obs = {
        "linha_nao_lida": "Linha não lida pelo OCR: valores em branco.",
        "desvio_recalculado": "Desvio recalculado (medido − nominal): a leitura original não batia.",
        "medido_recalculado": "Medido recalculado (nominal + desvio): a leitura original não batia.",
        "sinal_corrigido": "Sinal do valor corrigido (provável “-” espúrio do OCR).",
        "valor_ausente": "Algum valor não foi lido.",
        "grupo_indefinido": "Grupo não identificado: a lista de referência ficou incompleta por folhas com erro.",
    }

    def __init__(self):
        super().__init__()
        self._ex = None                 # módulo extrator, carregado sob demanda
        self._falhas: list[dict] = []   # folhas ilegíveis do job atual (1 worker)

    # ------------------------------------------------------------------
    def _carregar(self):
        """Importa o extrator só depois de ajustar o ambiente e troca os
        caminhos fixos do script pelos da configuração."""
        if self._ex is not None:
            return self._ex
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
        self._instalar_fallback_bordas(ex)
        self._instalar_tolerancia_a_falhas(ex)
        self._ex = ex
        return ex

    def _instalar_fallback_bordas(self, ex):
        """Se a borda direita da tabela estiver cortada no scan, estima as
        bordas pelas divisórias de coluna visíveis. Só age quando o original falha."""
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

    def _instalar_tolerancia_a_falhas(self, ex):
        """Folha com erro (grade cortada, scan torto...) é registrada e devolve
        lista vazia em vez de derrubar o job. Também é o ponto de checagem do
        cancelamento (entre uma folha e outra)."""
        original = ex.processar_folha

        def processar_folha(g, debug_dir=None, tag=""):
            self.checar_cancelamento()
            try:
                return original(g, debug_dir, tag=tag)
            except Exception as e:                      # noqa: BLE001
                self._falhas.append({"tag": tag, "motivo": f"{type(e).__name__}: {e}"})
                return []

        ex.processar_folha = processar_folha

    # ------------------------------------------------------------------
    def total_etapas(self, pdf: Path) -> int:
        """Cada página do PDF tem 2 folhas lado a lado."""
        info = pdfinfo_from_path(str(pdf), poppler_path=str(settings.poppler_path))
        return int(info["Pages"]) * 2

    def etapas_prontas(self, cache_dir: Path) -> int:
        cache_dir = Path(cache_dir)
        return len(list(cache_dir.glob("folha_*.json"))) if cache_dir.exists() else 0

    def separador_csv(self, opcoes: dict) -> str:
        return "," if opcoes.get("padrao_us") else ";"

    def _descrever_falhas(self, ex, folhas, cache: Path) -> list[dict]:
        """Folhas com erro agora ou com cache vazio de uma tentativa anterior.
        Apaga o cache delas para que uma nova execução tente de novo."""
        motivos = {int(f["tag"].lstrip("f")): f["motivo"] for f in self._falhas}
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

    def executar(self, pdf: Path, job_dir: Path, opcoes: dict) -> dict:
        ex = self._carregar()
        job_dir = Path(job_dir)
        cache = job_dir / "cache"
        saida_dir = job_dir / "saida"
        padrao_us = bool(opcoes.get("padrao_us"))

        self._falhas.clear()
        folhas = ex.ocr_bruto(str(pdf), str(cache))
        if not folhas:
            raise ValueError("Nenhuma folha foi lida do PDF.")

        falhas = self._descrever_falhas(ex, folhas, cache)   # antes do consolidar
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
            json.dumps(self.dados_json(saida, grupos=ex.NOMES_GRUPO), ensure_ascii=False),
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
