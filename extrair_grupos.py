#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
extrair_grupos.py - extrai as tabelas de relatórios de medição (PC-DMIS / Bosch)
de um PDF escaneado e grava UM CSV POR GRUPO (A a I).

Colunas de cada CSV: Peça; Descrição; Medido; Nominal; Desvio; Tol+; Tol-
Também grava revisar.csv (linhas que o script teve de corrigir ou não leu).

Uso:
    python extrair_grupos.py relatorio.pdf [-o pasta_saida] [--cache pasta_cache]
                             [--padrao-us]

Requisitos:
    pip install opencv-python-headless pytesseract pdf2image numpy
    + Tesseract instalado e Poppler (pdftoppm) no PATH

Como funciona:
 1. Renderiza o PDF (cada página tem DUAS folhas lado a lado; 4 folhas = 1 peça).
 2. Detecta a grade, remove as linhas e faz OCR linha a linha (números só com
    dígitos). O OCR bruto fica em cache (leva ~15 min para 36 folhas); rodar de
    novo reaproveita o cache.
 3. Como as mesmas 158 características se repetem em todas as peças, corrige
    descrição, nominal e tolerâncias pelo valor mais frequente entre as peças,
    alinha cada peça a esse modelo, e valida medido - nominal = desvio.
 4. Separa pelos grupos A..I e grava os CSVs.

ATENÇÃO: os grupos e seus marcadores (MARCADORES) valem para este modelo de
relatório. Para outro layout, ajuste MARCADORES / NOMES_GRUPO.
"""
import argparse
import collections
import csv
import difflib
import json
import os
import re
import sys

import cv2
import numpy as np
import pytesseract
from pdf2image import convert_from_path


POPPLER_PATH = r"C:\Users\klj1ct\AppData\Local\Microsoft\WinGet\Packages\oschwartz10612.Poppler_Microsoft.Winget.Source_8wekyb3d8bbwe\poppler-26.09.0\Library\bin"
pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"

DPI = 300
HALVES_PER_PART = 4          # 2 páginas do PDF x 2 folhas por página = 1 peça
# divisórias de coluna (fração da largura da tabela):
#   simbolo | descricao | medido | nominal | desvio | tol+ | tol- | situacao
COL_FRACS = [0.1013, 0.3147, 0.4259, 0.5365, 0.6463, 0.7552, 0.8636]
WL_NUM = "-0123456789."
WL_DESC = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_"
TOL_ARIT = 0.00015           # tolerância de arredondamento: medido - nominal = desvio

# Primeira característica de cada grupo (na ordem do relatório)
MARCADORES = [("A", "41B_SUP"), ("B", "07B_ENT"), ("C", "100B_ENT"), ("D", "02B_ENT"),
              ("E", "14B_ENT"), ("F", "28B_ENT"), ("G", "71B_1"),
              ("H", "24B_SUP_AUX1"), ("I", "99B_ENT")]
NOMES_GRUPO = {"A": "FURO_DE_FIXACAO", "B": "DIAMETRO_4MM", "C": "FURO_DE_RETORNO",
               "D": "DIAM_500MM_SUPERIOR", "E": "DIAM_500MM_INFERIOR", "F": "16MM",
               "G": "DIAM_INTERNO_1_6", "H": "SW", "I": "DIAM_6_50MM"}

# Tesseract: usa uma pasta local "tessdata" se existir
_LOCAL_TESSDATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tessdata")
if os.path.isdir(_LOCAL_TESSDATA) and "TESSDATA_PREFIX" not in os.environ:
    os.environ["TESSDATA_PREFIX"] = _LOCAL_TESSDATA


# --------------------------------------------------------------------------
# Imagem e OCR de linhas
# --------------------------------------------------------------------------
RE_NUM = re.compile(r"-?\d+\.\d{4}")

def renderizar(pdf, dpi=DPI):
    """Gera (n_pagina, 'E'|'D', imagem_cinza) para cada folha do PDF."""
    paginas = convert_from_path(pdf, dpi=dpi, poppler_path=POPPLER_PATH)
    for n, pg in enumerate(paginas, 1):
        g = np.array(pg.convert("L"))
        h, w = g.shape
        yield n, "E", g[:, : w // 2]
        yield n, "D", g[:, w // 2:]

def binarizar(g):
    return cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                 cv2.THRESH_BINARY_INV, 35, 15)

def _clusters(idx, gap=6):
    cl = []
    for v in idx:
        if cl and v - cl[-1][-1] <= gap:
            cl[-1].append(v)
        else:
            cl.append([v])
    return cl

def achar_bordas(bw):
    """Acha as bordas esquerda/direita da tabela usando as linhas verticais."""
    v = cv2.morphologyEx(bw, cv2.MORPH_OPEN,
                         cv2.getStructuringElement(cv2.MORPH_RECT, (1, 120)))
    proj = v.sum(axis=0) / 255.0
    xs = [x for x in range(len(proj)) if proj[x] > 300]
    cands = [int(np.mean(c)) for c in _clusters(xs)]
    melhor, score = None, -1
    for L in cands:
        for R in cands:
            if not 1300 <= R - L <= 1520:
                continue
            esperados = [L + f * (R - L) for f in COL_FRACS]
            s = sum(any(abs(c - e) < 14 for c in cands) for e in esperados)
            if s > score:
                melhor, score = (L, R), s
    return melhor, score

def limpar_linhas(bw):
    """Remove as linhas da grade (mantém texto e sublinhados curtos)."""
    v = cv2.morphologyEx(bw, cv2.MORPH_OPEN,
                         cv2.getStructuringElement(cv2.MORPH_RECT, (1, 60)))
    hz = cv2.morphologyEx(bw, cv2.MORPH_OPEN,
                          cv2.getStructuringElement(cv2.MORPH_RECT, (120, 1)))
    linhas = cv2.dilate(cv2.bitwise_or(v, hz), np.ones((3, 3), np.uint8))
    limpo = cv2.bitwise_and(bw, cv2.bitwise_not(linhas))
    return cv2.medianBlur(limpo, 3)

def ocr(img_bin_inv, whitelist=None, lang="eng", psm=7, escala=2.5):
    """OCR de um recorte (texto branco sobre preto -> inverte)."""
    if img_bin_inv.size == 0:
        return ""
    im = 255 - img_bin_inv
    im = cv2.resize(im, None, fx=escala, fy=escala, interpolation=cv2.INTER_CUBIC)
    im = cv2.copyMakeBorder(im, 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=255)
    cfg = f"--psm {psm}"
    if whitelist:
        cfg += f" -c tessedit_char_whitelist={whitelist}"
    try:
        return pytesseract.image_to_string(im, lang=lang, config=cfg).strip()
    except pytesseract.TesseractError:
        return ""

def segmentar_linhas(limpo, x0, x1, min_h=14):
    """Retorna lista de (y0, y1) de faixas com tinta entre x0 e x1."""
    reg = limpo[:, x0:x1]
    tinta = (reg > 0).sum(axis=1)
    ys = np.where(tinta >= 2)[0]
    if len(ys) == 0:
        return []
    runs = []
    for c in _clusters(ys, gap=4):
        if c[-1] - c[0] + 1 >= min_h:
            runs.append((c[0], c[-1] + 1))
    return runs

def parse_num(txt):
    """'-3.3870' / '33870' -> -3.387. Todos os valores têm 4 casas decimais."""
    if not txt:
        return None
    neg = txt.strip().startswith("-") or txt.strip().startswith("—")
    d = re.sub(r"\D", "", txt)
    if len(d) < 5:
        return None
    v = int(d) / 1e4
    return -v if neg else v

def _strip_tokens(limpo, y0, y1, xa, xb, escala=2.5, psm=7):
    """OCR de uma faixa horizontal; devolve [(texto, x_centro_na_folha)]."""
    crop = limpo[max(0, y0 - 3): y1 + 3, xa:xb]
    im = 255 - crop
    im = cv2.resize(im, None, fx=escala, fy=escala, interpolation=cv2.INTER_CUBIC)
    im = cv2.copyMakeBorder(im, 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=255)
    cfg = f"--psm {psm} -c tessedit_char_whitelist={WL_NUM}"
    try:
        d = pytesseract.image_to_data(im, lang="eng", config=cfg,
                                      output_type=pytesseract.Output.DICT)
    except pytesseract.TesseractError:
        return []
    toks = []
    for t, x, w, conf in zip(d["text"], d["left"], d["width"], d["conf"]):
        t = t.strip()
        if t:
            cx = xa + ((x + w / 2.0) - 12) / escala
            toks.append((t, cx))
    return toks

def ler_numeros(limpo, y0, y1, bounds):
    """Lê medido, nominal, desvio, tol+, tol- de uma linha.

    `bounds` tem 7 posições: [0, b_desc|med, b_med|nom, b_nom|des, b_des|tol+,
    b_tol+|tol-, b_tol-|sit]. Faz uma leitura da faixa inteira e, se faltar
    algum valor, completa célula a célula."""
    nomes = ["medido", "nominal", "desvio", "tol_mais", "tol_menos"]
    cols = [(bounds[1 + i], bounds[2 + i]) for i in range(5)]
    vals = {n: None for n in nomes}
    xa, xb = int(bounds[1]) + 4, int(bounds[6]) + 6
    for escala in (2.5, 3.2):
        toks = _strip_tokens(limpo, y0, y1, xa, xb, escala)
        achados = []
        for t, cx in toks:
            ms = RE_NUM.findall(t)
            if len(ms) == 1:
                achados.append((ms[0], cx))
            elif len(ms) > 1:   # números colados
                step = (xb - xa) / 6.0
                achados += [(m, cx + (k - (len(ms) - 1) / 2) * step * 0.9)
                            for k, m in enumerate(ms)]
            else:
                v = parse_num(t)
                if v is not None:
                    achados.append((t, cx))
        tmp = {}
        for t, cx in achados:
            for i, (a, b) in enumerate(cols):
                if a - 6 <= cx < b + 6 and nomes[i] not in tmp:
                    tmp[nomes[i]] = parse_num(t)
                    break
        for n in nomes:
            if vals[n] is None and tmp.get(n) is not None:
                vals[n] = tmp[n]
        if all(vals[n] is not None for n in nomes):
            break
    # completa o que faltou, célula a célula
    for i, n in enumerate(nomes):
        if vals[n] is None:
            a, b = int(cols[i][0]) + 4, int(cols[i][1]) + (8 if i == 4 else -2)
            for escala in (2.5, 3.5):
                v = parse_num(ocr(limpo[max(0, y0 - 3): y1 + 3, a:b], WL_NUM, escala=escala))
                if v is not None:
                    vals[n] = v
                    break
    return vals

def _sim(a, b):
    return difflib.SequenceMatcher(None, a, b).ratio()

def medoide(textos):
    textos = [t for t in textos if t]
    if not textos:
        return ""
    cont = collections.Counter(textos)
    top, n = cont.most_common(1)[0]
    if n >= 2 and n > len(textos) / 2:
        return top
    return max(textos, key=lambda a: sum(_sim(a, b) for b in textos))

def voto_num(valores):
    v = [round(x, 4) for x in valores if x is not None]
    if not v:
        return None
    return collections.Counter(v).most_common(1)[0][0]

def normaliza_desc(s):
    s = s.upper().replace(" ", "_").replace(",", "_").replace(".", "_").strip("_")
    s = re.sub(r"_+", "_", s)
    partes = s.split("_")
    p0 = partes[0]
    if re.fullmatch(r"[0-9OQ]+[B8]?", p0):
        p0 = p0.replace("O", "0").replace("Q", "0")
        if len(p0) >= 3 and p0.endswith("8"):
            p0 = p0[:-1] + "B"
    partes[0] = p0
    s = "_".join(partes)
    s = re.sub(r"F[O0Q]O", "FDO", s)
    s = re.sub(r"(?<=\d)B(?=(ENT|FDO))", "B_", s)
    s = re.sub(r"(ENT|FDO)(?=(PRO|Z|X))", r"\1_", s)
    s = re.sub(r"(?<=_)([ZX])(?=PRO)", r"\1_", s)
    s = re.sub(r"_+", "_", s).strip("_")
    return s

def _sim(a, b):
    return difflib.SequenceMatcher(None, a, b).ratio()


def fix_desc(d):
    """Confusões de OCR típicas deste relatório (B/0/8, S/5, 3/8)."""
    d = re.sub(r"^B[O0]B", "80B", d)
    d = re.sub(r"^31B_", "81B_", d)
    return re.sub(r"LOC[S5]", "LOC5", d)


def processar_folha(g, debug_dir=None, tag=""):
    """OCR de uma folha: devolve as linhas de dados (descrição + 5 números)."""
    bw = binarizar(g)
    bordas, _ = achar_bordas(bw)
    if bordas is None:
        raise RuntimeError(f"Não achei a grade da tabela na folha {tag}")
    L, R = bordas
    b = [L] + [L + f * (R - L) for f in COL_FRACS]
    # b[1]=simb|desc  b[2]=desc|medido  b[3]=med|nom  b[4]=nom|des  b[5]=des|tol+
    # b[6]=tol+|tol-  b[7]=tol-|situacao
    limpo = limpar_linhas(bw)
    runs = segmentar_linhas(limpo, int(b[2]) + 5, int(b[6]) - 5)
    numb = [0, b[2], b[3], b[4], b[5], b[6], b[7]]
    dx0, dx1 = int(b[1]) + 6, int(b[2]) - 4
    nomes = ("medido", "nominal", "desvio", "tol_mais", "tol_menos")

    def tentar_dado(y0, y1):
        nums = ler_numeros(limpo, y0, y1, numb)
        if sum(nums[k] is not None for k in nomes) < 4:
            return None
        desc = ocr(limpo[max(0, y0 - 3): y1 + 3, dx0:dx1], WL_DESC)
        return {"tipo": "dado", "descricao_raw": desc, **nums}

    itens = []
    for (y0, y1) in runs:
        h = y1 - y0
        if h > 45:                       # possível fusão de 2+ linhas: tenta dividir
            n = int(round((h - 24) / 36.5)) + 1
            if n >= 2:
                ys = np.linspace(y0, y1 - 24, n)
                partes = [tentar_dado(int(a), int(a) + 24) for a in ys]
                if sum(p is not None for p in partes) >= 2:
                    itens += [p for p in partes if p is not None]
                    continue
        d = tentar_dado(y0, y1)
        if d:
            itens.append(d)
    if debug_dir:
        os.makedirs(debug_dir, exist_ok=True)
        vis = cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)
        for x in b + [R]:
            cv2.line(vis, (int(x), 0), (int(x), vis.shape[0]), (255, 0, 0), 1)
        cv2.imwrite(os.path.join(debug_dir, f"{tag}.png"), vis)
    return itens


def ocr_bruto(pdf, cache_dir, debug_dir=None):
    """OCR de todas as folhas, com cache em JSON (uma folha por arquivo)."""
    os.makedirs(cache_dir, exist_ok=True)
    folhas = []
    for idx, (n, lado, g) in enumerate(renderizar(pdf)):
        arq = os.path.join(cache_dir, f"folha_{idx:03d}.json")
        if os.path.exists(arq):
            folhas.append(json.load(open(arq, encoding="utf-8")))
            continue
        itens = processar_folha(g, debug_dir, tag=f"f{idx:03d}")
        d = {"idx": idx, "pagina": n, "lado": lado, "itens": itens}
        json.dump(d, open(arq, "w", encoding="utf-8"), ensure_ascii=False)
        folhas.append(d)
        print(f"  folha {idx + 1}: página {n}{lado} - {len(itens)} linhas", flush=True)
    return folhas


# --------------------------------------------------------------------------
# Consolidação
# --------------------------------------------------------------------------
def alinhar(descs, ref):
    """Alinha as descrições lidas de uma peça à lista-modelo (Needleman-Wunsch)."""
    n, m, gap = len(descs), len(ref), -0.4

    def s(i, j):
        v = _sim(descs[i], ref[j])
        return v * 2 - 1 if v >= 0.5 else -1
    S = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        S[i][0] = i * gap
    for j in range(1, m + 1):
        S[0][j] = j * gap
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            S[i][j] = max(S[i - 1][j - 1] + s(i - 1, j - 1), S[i - 1][j] + gap, S[i][j - 1] + gap)
    i, j, out = n, m, [None] * m
    while i > 0 and j > 0:
        if abs(S[i][j] - (S[i - 1][j - 1] + s(i - 1, j - 1))) < 1e-9:
            out[j - 1] = i - 1
            i, j = i - 1, j - 1
        elif abs(S[i][j] - (S[i - 1][j] + gap)) < 1e-9:
            i -= 1
        else:
            j -= 1
    return out


def consolidar(folhas):
    pecas = []
    for k in range(0, len(folhas), HALVES_PER_PART):
        linhas = [it for f in folhas[k:k + HALVES_PER_PART] for it in f["itens"]
                  if it["tipo"] == "dado"]
        pecas.append(linhas)
    n = collections.Counter(len(p) for p in pecas).most_common(1)[0][0]
    ok = [p for p in pecas if len(p) == n]

    # --- valores constantes de cada linha: voto entre as peças ---------------
    ref = []
    for r in range(n):
        descs = [fix_desc(normaliza_desc(p[r]["descricao_raw"])) for p in ok]
        nv = []
        for p in ok:
            li = p[r]
            nv.append(li["nominal"])
            if li["medido"] is not None and li["desvio"] is not None:
                nv.append(round(li["medido"] - li["desvio"], 4))
        ref.append({
            "d": medoide(descs), "N": voto_num(nv),
            "tp": voto_num([p[r]["tol_mais"] for p in ok]),
            "tm": voto_num([abs(p[r]["tol_menos"]) if p[r]["tol_menos"] is not None else None
                            for p in ok])})
    for x in ref:                        # tol+ negativo só vale se o intervalo for válido
        if x["tp"] is not None and x["tm"] is not None and x["tp"] < -x["tm"] - 1e-4:
            x["tp"] = abs(x["tp"])
    # mediana do desvio por linha (só leituras aritmeticamente consistentes)
    med = []
    for r in range(n):
        v = [p[r]["desvio"] for p in ok
             if p[r]["medido"] is not None and p[r]["desvio"] is not None
             and ref[r]["N"] is not None
             and abs(p[r]["medido"] - ref[r]["N"] - p[r]["desvio"]) <= TOL_ARIT]
        med.append(sorted(v)[len(v) // 2] if v else 0.0)
    rd = [x["d"] for x in ref]

    # --- grupo de cada linha, pelos marcadores ---------------------------------
    grupo, inicio, marcas = [None] * n, 0, []
    for g, mk in MARCADORES:
        pos = max(range(inicio, n), key=lambda i: _sim(rd[i], mk))
        marcas.append((g, pos))
        inicio = pos + 1
    for k, (g, i) in enumerate(marcas):
        fim = marcas[k + 1][1] if k + 1 < len(marcas) else n
        for x in range(i, fim):
            grupo[x] = g

    # --- linhas finais ------------------------------------------------------------
    saida = []
    for pi, p in enumerate(pecas, 1):
        al = alinhar([fix_desc(normaliza_desc(l["descricao_raw"])) for l in p], rd)
        for r in range(n):
            R = ref[r]
            N = R["N"]
            li = p[al[r]] if al[r] is not None else None
            m = d = None
            nota = []
            if li is None:
                nota.append("linha_nao_lida")
            else:
                m, d = li["medido"], li["desvio"]
                if m is not None and d is not None and N is not None:
                    esc = None
                    for mm, dd in [(m, d), (-m, d), (m, -d), (-m, -d)]:
                        if abs(mm - N - dd) <= TOL_ARIT:
                            esc = (mm, dd)
                            break
                    if esc is None:      # um dos dois está errado: fica o mais plausível
                        da = round(m - N, 4)
                        if abs(da - med[r]) <= abs(d - med[r]):
                            esc = (m, da)
                            nota.append("desvio_recalculado")
                        else:
                            esc = (round(N + d, 4), d)
                            nota.append("medido_recalculado")
                    elif esc != (m, d):
                        nota.append("sinal_corrigido")
                    m, d = esc
                elif m is None and d is not None and N is not None:
                    m = round(N + d, 4)
                    nota.append("medido_recalculado")
                elif d is None and m is not None and N is not None:
                    d = round(m - N, 4)
                    nota.append("desvio_recalculado")
                else:
                    nota.append("valor_ausente")
            # faixa [0, tol+]: valor negativo é impossível (menos espúrio do OCR)
            if m is not None and d is not None and N == 0 and R["tm"] == 0 and (m < 0 or d < 0):
                m, d = abs(m), abs(d)
                nota.append("sinal_corrigido")
            saida.append({"peca": pi, "grupo": grupo[r], "descricao": R["d"],
                          "medido": m, "nominal": N, "desvio": d,
                          "tol_mais": R["tp"], "tol_menos": R["tm"],
                          "obs": ";".join(sorted(set(nota)))})
    return saida, [len(p) for p in pecas], n


# --------------------------------------------------------------------------
# Saída e linha de comando
# --------------------------------------------------------------------------
def gravar(pasta, saida, sep, dec):
    os.makedirs(pasta, exist_ok=True)

    def f(v):
        return "" if v is None else f"{v:.4f}".replace(".", dec)

    def abrir(nome):
        return open(os.path.join(pasta, nome), "w", newline="", encoding="utf-8-sig")
    arquivos = []
    for g in sorted({x["grupo"] for x in saida}):
        nome = f"grupo_{g}_{NOMES_GRUPO.get(g, '')}.csv".replace("_.csv", ".csv")
        with abrir(nome) as fh:
            w = csv.writer(fh, delimiter=sep)
            w.writerow(["Peça", "Descrição", "Medido", "Nominal", "Desvio", "Tol+", "Tol-"])
            for x in saida:
                if x["grupo"] == g:
                    w.writerow([x["peca"], x["descricao"], f(x["medido"]), f(x["nominal"]),
                                f(x["desvio"]), f(x["tol_mais"]), f(x["tol_menos"])])
        arquivos.append(nome)
    with abrir("revisar.csv") as fh:
        w = csv.writer(fh, delimiter=sep)
        w.writerow(["Grupo", "Peça", "Descrição", "Medido", "Nominal", "Desvio",
                    "Tol+", "Tol-", "Observação"])
        for x in saida:
            if x["obs"]:
                w.writerow([x["grupo"], x["peca"], x["descricao"], f(x["medido"]),
                            f(x["nominal"]), f(x["desvio"]), f(x["tol_mais"]),
                            f(x["tol_menos"]), x["obs"]])
    return arquivos


def main():
    ap = argparse.ArgumentParser(description="Extrai tabelas por grupo de PDFs escaneados")
    ap.add_argument("pdf")
    ap.add_argument("-o", "--saida", default="saida_csv", help="pasta de saída dos CSVs")
    ap.add_argument("--cache", default=None, help="pasta de cache do OCR (padrão: <saida>/_cache)")
    ap.add_argument("--debug", default=None, help="pasta para imagens de depuração")
    ap.add_argument("--padrao-us", action="store_true",
                    help="separador ',' e decimal '.' (padrão: ';' e ',' para Excel BR)")
    a = ap.parse_args()
    sep, dec = (",", ".") if a.padrao_us else (";", ",")
    cache = a.cache or os.path.join(a.saida, "_cache")

    print("Lendo o PDF (OCR). Na primeira vez leva alguns minutos...")
    folhas = ocr_bruto(a.pdf, cache, a.debug)
    saida, linhas_por_peca, n = consolidar(folhas)
    arquivos = gravar(a.saida, saida, sep, dec)

    print(f"\n{len(linhas_por_peca)} peças, {n} características cada.")
    for i, k in enumerate(linhas_por_peca, 1):
        if k != n:
            print(f"  AVISO peça {i}: {k} linhas lidas (esperado {n}); "
                  f"as faltantes ficam em branco e aparecem em revisar.csv")
    nrev = sum(1 for x in saida if x["obs"])
    print(f"{nrev} linhas com observação em revisar.csv")
    print("Arquivos gerados em", os.path.abspath(a.saida) + ":")
    for nome in arquivos + ["revisar.csv"]:
        print("  ", nome)


if __name__ == "__main__":
    main()