"""Utilidades de OCR compartilhadas pelos extratores novos (não usa o extrator.py)."""
from __future__ import annotations

import os
import re
from pathlib import Path

import cv2
import numpy as np
import pytesseract
from pdf2image import convert_from_path, pdfinfo_from_path

from ..config import settings

DPI = 300
WL_NUM = "-0123456789."


def configurar():
    """Aponta o pytesseract para o Tesseract da configuração (idempotente)."""
    for nome, p in (("Poppler", settings.poppler_path),
                    ("Tesseract", settings.tesseract_cmd),
                    ("tessdata", settings.tessdata_dir)):
        if not Path(p).exists():
            raise FileNotFoundError(f"{nome} não encontrado em: {p}")
    os.environ["TESSDATA_PREFIX"] = str(Path(settings.tessdata_dir).resolve())
    pytesseract.pytesseract.tesseract_cmd = str(settings.tesseract_cmd)


def n_paginas(pdf: Path) -> int:
    return int(pdfinfo_from_path(str(pdf), poppler_path=str(settings.poppler_path))["Pages"])


def renderizar_pagina(pdf: Path, n: int, dpi: int = DPI) -> np.ndarray:
    """Página n (1-based) em tons de cinza. Uma por vez, para poupar memória."""
    pg = convert_from_path(str(pdf), dpi=dpi, first_page=n, last_page=n,
                           poppler_path=str(settings.poppler_path))[0]
    return np.array(pg.convert("L"))


def palavras(g: np.ndarray, psm: int = 11) -> list[dict]:
    """Palavras da imagem toda, com posição: {t, x, y, w, h, cx, cy, conf}."""
    d = pytesseract.image_to_data(g, lang="eng", config=f"--psm {psm}",
                                  output_type=pytesseract.Output.DICT)
    out = []
    for t, x, y, w, h, c in zip(d["text"], d["left"], d["top"], d["width"],
                                d["height"], d["conf"]):
        t = t.strip()
        if t:
            out.append({"t": t, "x": x, "y": y, "w": w, "h": h,
                        "cx": x + w / 2, "cy": y + h / 2, "conf": float(c)})
    return out


def _limpar(crop: np.ndarray) -> np.ndarray:
    """Binariza o recorte e remove as linhas de grade (texto branco sobre preto)."""
    bw = cv2.adaptiveThreshold(crop, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                               cv2.THRESH_BINARY_INV, 35, 15)
    h, w = bw.shape
    kv = max(15, int(h * 0.7))
    kh = max(40, int(w * 0.7))
    v = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, kv)))
    hz = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (kh, 1)))
    linhas = cv2.dilate(cv2.bitwise_or(v, hz), np.ones((3, 3), np.uint8))
    return cv2.medianBlur(cv2.bitwise_and(bw, cv2.bitwise_not(linhas)), 3)


def ocr_recorte(g: np.ndarray, x0, y0, x1, y1, whitelist: str | None = None,
                psm: int = 7, escala: float = 2.5) -> str:
    H, W = g.shape
    x0, y0, x1, y1 = max(0, int(x0)), max(0, int(y0)), min(W, int(x1)), min(H, int(y1))
    if x1 - x0 < 8 or y1 - y0 < 8:
        return ""
    im = 255 - _limpar(g[y0:y1, x0:x1])
    im = cv2.resize(im, None, fx=escala, fy=escala, interpolation=cv2.INTER_CUBIC)
    im = cv2.copyMakeBorder(im, 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=255)
    cfg = f"--psm {psm}"
    if whitelist:
        cfg += f" -c tessedit_char_whitelist={whitelist}"
    try:
        return pytesseract.image_to_string(im, lang="eng", config=cfg).strip()
    except pytesseract.TesseractError:
        return ""


RE_NUM = re.compile(r"-?\d+\.\d+")


def ler_numero(g, x0, y0, x1, y1, casas: int | None = None) -> float | None:
    """Lê um número decimal de um recorte (2 tentativas com escalas diferentes)."""
    for escala in (2.5, 3.5):
        txt = ocr_recorte(g, x0, y0, x1, y1, WL_NUM, escala=escala)
        m = RE_NUM.search(txt.replace(" ", ""))
        if m and (casas is None or len(m.group().split(".")[1]) == casas):
            return float(m.group())
    return None


def endireitar(g: np.ndarray, max_graus: float = 3.0) -> np.ndarray:
    """Corrige a inclinação do scan pela mediana do ângulo das linhas horizontais
    longas (molduras e tabelas). Sem linhas confiáveis, devolve a imagem como está."""
    bw = cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                               cv2.THRESH_BINARY_INV, 35, 15)
    hz = cv2.morphologyEx(bw, cv2.MORPH_OPEN,
                          cv2.getStructuringElement(cv2.MORPH_RECT, (150, 1)))
    linhas = cv2.HoughLinesP(hz, 1, np.pi / 1800, threshold=200,
                             minLineLength=max(400, g.shape[1] // 4), maxLineGap=25)
    if linhas is None:
        return g
    ang = []
    for x1, y1, x2, y2 in linhas.reshape(-1, 4):
        a = np.degrees(np.arctan2(y2 - y1, x2 - x1))
        if abs(a) <= max_graus:
            ang.append(a)
    if len(ang) < 3:
        return g
    a = float(np.median(ang))
    if abs(a) < 0.08:
        return g
    h, w = g.shape
    M = cv2.getRotationMatrix2D((w / 2, h / 2), a, 1.0)
    return cv2.warpAffine(g, M, (w, h), flags=cv2.INTER_CUBIC,
                          borderMode=cv2.BORDER_CONSTANT, borderValue=255)
