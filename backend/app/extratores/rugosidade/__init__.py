"""Tipo 2: relatório de rugosidade Mahr MarWin (QE Rugosidade).

Uma página = uma medição = uma linha. Lê o cabeçalho (peça, controlador, data,
hora, comentário) e os parâmetros Rz, Rz1max, Pt e Wt. Os gráficos são ignorados.
As posições vêm de âncoras (rótulos achados pelo OCR), não de coordenadas fixas,
para tolerar variação de enquadramento do scan."""
from __future__ import annotations

import csv
import difflib
import json
import re
from pathlib import Path

from .. import _ocr
from ..base import Extrator

MESES = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
         "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
# parâmetro -> expressão que aceita as confusões de OCR do rótulo (1/i/l/|)
PARAMS = [("rz", r"^r[z2]$"), ("rz1max", r"^r[z2][1il|]{1,2}max$"),
          ("pt", r"^p[t]$"), ("wt", r"^w[t]$")]
RE_DATA = re.compile(r"^(\d{2})-([A-Za-z]{3})-(\d{2})$")
RE_HORA = re.compile(r"^\d{2}:\d{2}:\d{2}$")


def _sim(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio()


class ExtratorRugosidade(Extrator):
    id = "rugosidade"
    nome = "Rugosidade (Mahr MarWin)"
    descricao = "Uma medição por página: peça, controlador, Rz, Rz1max, Pt e Wt."
    unidade = "páginas"
    opcoes = [{
        "chave": "padrao_us", "tipo": "bool", "padrao": False,
        "rotulo": "Padrão US nos CSVs (separador «,» e decimal «.»). "
                  "Desmarcado: «;» e «,» para Excel BR.",
    }]
    colunas = [
        {"chave": "pagina", "rotulo": "Pág.", "tipo": "int"},
        {"chave": "peca", "rotulo": "Peça", "tipo": "texto", "filtro": True, "busca": True},
        {"chave": "data", "rotulo": "Data", "tipo": "texto"},
        {"chave": "hora", "rotulo": "Hora", "tipo": "texto"},
        {"chave": "controlador", "rotulo": "Controlador", "tipo": "texto", "filtro": True},
        {"chave": "comentario", "rotulo": "Comentário", "tipo": "texto", "busca": True},
        {"chave": "rz", "rotulo": "Rz (µm)", "tipo": "num", "casas": 4},
        {"chave": "rz1max", "rotulo": "Rz1max (µm)", "tipo": "num", "casas": 4},
        {"chave": "pt", "rotulo": "Pt (µm)", "tipo": "num", "casas": 4},
        {"chave": "wt", "rotulo": "Wt (µm)", "tipo": "num", "casas": 4},
    ]
    legenda_obs = {
        "pagina_nao_lida": "Página não reconhecida como relatório de rugosidade (nenhum parâmetro lido).",
        "parametro_ausente": "Algum parâmetro (Rz, Rz1max, Pt, Wt) não foi lido.",
        "ordem_atipica": "Valores fora da ordem usual Rz ≤ Rz1max ≤ Pt: confira a leitura.",
        "cabecalho_incompleto": "Peça, controlador ou data não foram lidos.",
        "leitura_divergente": "As duas leituras do número (página e recorte) não coincidem: confira.",
        "posicao_por_ordem": "Rótulo ilegível: o valor foi atribuído pela ordem das linhas da tabela.",
        "data_invalida": "Data fora do formato esperado (dd-Mmm-aa).",
    }

    # ------------------------------------------------------------------
    def total_etapas(self, pdf: Path) -> int:
        return _ocr.n_paginas(pdf)

    def etapas_prontas(self, cache_dir: Path) -> int:
        cache_dir = Path(cache_dir)
        return len(list(cache_dir.glob("pag_*.json"))) if cache_dir.exists() else 0

    def separador_csv(self, opcoes: dict) -> str:
        return "," if opcoes.get("padrao_us") else ";"

    # ------------------------------------------------------------------
    def ler_pagina(self, g) -> dict:
        """Extrai os campos de uma página (imagem em tons de cinza)."""
        g = _ocr.endireitar(g)
        H, W = g.shape
        pal = _ocr.palavras(g)
        topo = [p for p in pal if p["y"] < 0.26 * H]
        obs = []

        data = hora = None
        for p in topo:
            if data is None and RE_DATA.match(p["t"]):
                data = p["t"]
            if hora is None and RE_HORA.match(p["t"]):
                hora = p["t"]
        data_iso = None
        if data:
            d, m, a = RE_DATA.match(data).groups()
            if m.lower() in MESES:
                data_iso = f"{d}/{MESES[m.lower()]:02d}/20{a}"
            else:
                obs.append("data_invalida")

        # Controlador: palavras logo abaixo do rótulo "Controlador:"
        controlador = None
        rot = [p for p in topo if _sim(p["t"].rstrip(":"), "controlador") > 0.8
               and p["x"] > 0.5 * W]
        if rot:
            r = rot[0]
            nomes = [p for p in topo if r["y"] + 0.5 * r["h"] < p["cy"] < r["y"] + 85
                     and p["x"] > r["x"] - 40 and not p["t"].endswith(":")
                     and _sim(p["t"].rstrip(":"), "assinatura") < 0.7]
            nomes.sort(key=lambda p: p["x"])
            controlador = " ".join(p["t"] for p in nomes) or None

        # Peça: caixa abaixo do rótulo "Peça:" (OCR pode ler 'Pega', 'Peca'...)
        rp = [p for p in topo if p["x"] < 0.3 * W and re.match(r"^pe[cçg][aá]?:?$", p["t"], re.I)]
        peca = None
        if rp:
            r = rp[0]
            peca = _ocr.ocr_recorte(g, r["x"] - 15, r["y"] + 70, r["x"] + 480, r["y"] + 140,
                                    psm=7) or None
        # Comentários: linha abaixo do rótulo (fuzzy; fallback pela posição da Peça)
        comentario = None
        rc = [p for p in pal if p["x"] < 0.3 * W and 0.1 * H < p["y"] < 0.3 * H
              and _sim(p["t"].rstrip(":"), "comentários") > 0.45]
        ancora_y = rc[0]["y"] if rc else (rp[0]["y"] + 183 if rp else None)
        if ancora_y is not None:
            # a coluna esquerda é a mesma da caixa "Peça"; o rótulo lido pode perder letras
            x0 = (rp[0]["x"] if rp else rc[0]["x"] - 40) - 15
            ws = [p for p in pal if ancora_y + 10 < p["cy"] < ancora_y + 70
                  and x0 <= p["x"] < 0.9 * W and re.search(r"[A-Za-z0-9]", p["t"])
                  and p["conf"] >= 30]
            ws.sort(key=lambda p: p["x"])
            comentario = " ".join(p["t"] for p in ws) or None
        if not (peca and controlador and data):
            obs.append("cabecalho_incompleto")

        # Parâmetros: rótulo na coluna da esquerda, número na mesma linha à direita.
        # Fonte principal: palavras da página inteira; o recorte numérico confere.
        # Rugosidade nunca é negativa: um "-" lido é resíduo de linha da tabela.
        res = {k: None for k, _ in PARAMS}
        numeros = [(float(p["t"]), p) for p in pal
                   if p["x"] > 0.6 * W and re.fullmatch(r"\d+\.\d{4}", p["t"])]
        for chave, rx in PARAMS:
            cand = [p for p in pal if p["x"] < 0.25 * W and p["y"] > 0.55 * H
                    and re.match(rx, p["t"], re.I)]
            if not cand:
                continue
            r = cand[0]
            perto = [(abs(p["cy"] - r["cy"]), v) for v, p in numeros
                     if abs(p["cy"] - r["cy"]) < 35]
            v_pal = min(perto)[1] if perto else None
            v_rec = _ocr.ler_numero(g, 0.80 * W, r["cy"] - 28, 0.885 * W, r["cy"] + 28, casas=4)
            v_rec = abs(v_rec) if v_rec is not None else None
            res[chave] = v_pal if v_pal is not None else v_rec
            if v_pal is not None and v_rec is not None and abs(v_pal - v_rec) > 1e-9:
                obs.append("leitura_divergente")

        # Rótulo ilegível: se há exatamente 4 linhas numéricas, vale a ordem da tabela
        if any(v is None for v in res.values()):
            linhas_num = sorted({round(p["cy"] / 25): (p["cy"], v) for v, p in numeros
                                 if p["y"] > 0.6 * H}.values())
            if len(linhas_num) == len(PARAMS):
                for (chave, _), (_, v) in zip(PARAMS, linhas_num):
                    if res[chave] is None:
                        res[chave] = v
                        obs.append("posicao_por_ordem")

        lidos = [v for v in res.values() if v is not None]
        if not lidos:
            obs.append("pagina_nao_lida")
        elif len(lidos) < len(PARAMS):
            obs.append("parametro_ausente")
        rz, rzm, pt = res["rz"], res["rz1max"], res["pt"]
        if None not in (rz, rzm) and rz > rzm + 1e-9:
            obs.append("ordem_atipica")
        if None not in (rzm, pt) and rzm > pt + 1e-9:
            obs.append("ordem_atipica")

        return {"peca": peca, "data": data_iso or data, "hora": hora,
                "controlador": controlador, "comentario": comentario, **res,
                "obs": ";".join(sorted(set(obs)))}

    # ------------------------------------------------------------------
    def executar(self, pdf: Path, job_dir: Path, opcoes: dict) -> dict:
        _ocr.configurar()
        job_dir = Path(job_dir)
        cache = job_dir / "cache"
        cache.mkdir(parents=True, exist_ok=True)
        padrao_us = bool(opcoes.get("padrao_us"))

        n = _ocr.n_paginas(pdf)
        linhas = []
        for i in range(n):
            arq = cache / f"pag_{i:03d}.json"
            if arq.exists():
                lin = json.loads(arq.read_text(encoding="utf-8"))
            else:
                self.checar_cancelamento()
                try:
                    lin = self.ler_pagina(_ocr.renderizar_pagina(pdf, i + 1))
                except Exception as e:                      # noqa: BLE001
                    lin = {k: None for k in ("peca", "data", "hora", "controlador",
                                             "comentario", *[c for c, _ in PARAMS])}
                    lin["obs"] = "pagina_nao_lida"
                    lin["erro"] = f"{type(e).__name__}: {e}"
                arq.write_text(json.dumps(lin, ensure_ascii=False), encoding="utf-8")
            lin["pagina"] = i + 1
            if not lin.get("peca"):
                lin["peca"] = None
            linhas.append(lin)

        sep, dec = (",", ".") if padrao_us else (";", ",")
        arquivos = self._gravar(job_dir / "saida", linhas, sep, dec)
        (job_dir / "dados.json").write_text(
            json.dumps(self.dados_json(linhas), ensure_ascii=False), encoding="utf-8")

        avisos = []
        for l in linhas:
            if "pagina_nao_lida" in l["obs"]:
                avisos.append(f"Página {l['pagina']}: não foi possível ler os parâmetros de rugosidade.")
        return {"paginas": n, "linhas_revisar": sum(1 for l in linhas if l["obs"]),
                "avisos": avisos, "arquivos": arquivos}

    def _gravar(self, pasta: Path, linhas: list[dict], sep: str, dec: str) -> list[str]:
        pasta.mkdir(parents=True, exist_ok=True)

        def f(v):
            return "" if v is None else f"{v:.4f}".replace(".", dec)

        def t(v):
            return "" if v is None else str(v)

        with open(pasta / "rugosidade.csv", "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh, delimiter=sep)
            w.writerow(["Pág.", "Peça", "Data", "Hora", "Controlador", "Comentário",
                        "Rz", "Rz1max", "Pt", "Wt"])
            for l in linhas:
                w.writerow([l["pagina"], t(l["peca"]), t(l["data"]), t(l["hora"]),
                            t(l["controlador"]), t(l["comentario"]),
                            f(l["rz"]), f(l["rz1max"]), f(l["pt"]), f(l["wt"])])
        with open(pasta / "revisar.csv", "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh, delimiter=sep)
            w.writerow(["Pág.", "Peça", "Rz", "Rz1max", "Pt", "Wt", "Observação"])
            for l in linhas:
                if l["obs"]:
                    w.writerow([l["pagina"], t(l["peca"]), f(l["rz"]), f(l["rz1max"]),
                                f(l["pt"]), f(l["wt"]), l["obs"]])
        return ["rugosidade.csv", "revisar.csv"]
