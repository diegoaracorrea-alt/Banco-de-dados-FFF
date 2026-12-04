"""Leitura do PDF com PyMuPDF em um fluxo ordenado de elementos (texto, imagem, desenho),
respeitando colunas e removendo cabeçalho/rodapé repetidos.

Também diagnostica cada página para o roteador decidir a estratégia:
- camada de texto ausente/pobre  -> OCR (Tesseract) ou VLM
- muitos desenhos vetoriais/fontes matemáticas -> recortar como imagem + VLM para LaTeX
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

import pymupdf

PROTEGIDO = re.compile(r"^\s*QUEST[ÃA]O\s*[\d#]", re.I)  # nunca tratar início de questão como cabeçalho
FONTES_MATEMATICAS = re.compile(r"symbol|math|cmsy|cmmi|cmex|mt ?extra|euclid|stix|mathematicalpi", re.I)


@dataclass
class Elemento:
    tipo: str                 # texto | imagem | desenho
    pagina: int               # 1-based
    coluna: int
    bbox: tuple[float, float, float, float]
    texto: str = ""
    negrito: bool = False
    fontes: set[str] = field(default_factory=set)
    xref: int | None = None   # imagem raster

    @property
    def y0(self) -> float:
        return self.bbox[1]


@dataclass
class DiagnosticoPagina:
    pagina: int
    n_chars: int
    n_imagens: int
    n_desenhos: int
    fontes_matematicas: bool
    colunas: int
    estrategia: str = "texto"  # texto | ocr | vlm


def _colunas(page: pymupdf.Page, blocos) -> tuple[int, float]:
    """Detecta 1 ou 2 colunas pela distribuição de x0 dos blocos de texto."""
    meio = page.rect.width / 2
    esq = sum(1 for b in blocos if b["bbox"][2] <= meio + 5)
    dir_ = sum(1 for b in blocos if b["bbox"][0] >= meio - 5)
    largos = sum(1 for b in blocos if b["bbox"][0] < meio - 20 and b["bbox"][2] > meio + 20)
    if esq >= 2 and dir_ >= 2 and largos <= max(2, 0.25 * len(blocos)):
        return 2, meio
    return 1, meio


def _coluna_de(bbox, ncol: int, meio: float) -> int:
    if ncol == 1:
        return 0
    if bbox[0] < meio - 20 and bbox[2] > meio + 20:
        return -1  # elemento largo que atravessa as colunas (ex.: título, tabela larga)
    return 0 if (bbox[0] + bbox[2]) / 2 < meio else 1


def _faixas_repetidas(doc: pymupdf.Document, margem: float = 0.08) -> set[str]:
    """Textos que aparecem no topo/rodapé de várias páginas (cabeçalho de caderno, nº de página)."""
    cont: Counter[str] = Counter()
    for page in doc:
        h = page.rect.height
        for b in page.get_text("blocks"):
            x0, y0, x1, y1, txt = b[:5]
            if y1 < h * margem or y0 > h * (1 - margem):
                chave = re.sub(r"\d+", "#", " ".join(txt.split()))
                if chave and not PROTEGIDO.match(chave):
                    cont[chave] += 1
    lim = max(2, doc.page_count // 3)
    return {k for k, v in cont.items() if v >= lim}


def ler_documento(caminho: str, paginas: list[int] | None = None):
    """Devolve (elementos ordenados, diagnósticos, doc)."""
    doc = pymupdf.open(caminho)
    repetidos = _faixas_repetidas(doc)
    elementos: list[Elemento] = []
    diags: list[DiagnosticoPagina] = []

    for pno in range(doc.page_count):
        if paginas and (pno + 1) not in paginas:
            continue
        page = doc[pno]
        h = page.rect.height
        d = page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)
        blocos_txt = [b for b in d["blocks"] if b.get("type") == 0]
        ncol, meio = _colunas(page, blocos_txt)
        fontes_pag: set[str] = set()
        n_chars = 0
        pag_elems: list[Elemento] = []

        for b in blocos_txt:
            for ln in b["lines"]:
                spans = [s for s in ln["spans"] if s["text"].strip()]
                if not spans:
                    continue
                texto = "".join(s["text"] for s in ln["spans"]).strip()
                bbox = tuple(ln["bbox"])
                chave = re.sub(r"\d+", "#", " ".join(texto.split()))
                if (bbox[3] < h * 0.08 or bbox[1] > h * 0.92) and chave in repetidos:
                    continue
                fontes = {s["font"] for s in spans}
                fontes_pag |= fontes
                n_chars += len(texto)
                negrito = all(("Bold" in s["font"]) or (s["flags"] & 16) for s in spans)
                pag_elems.append(Elemento("texto", pno + 1, _coluna_de(bbox, ncol, meio), bbox,
                                          texto, negrito, fontes))

        imgs = page.get_image_info(xrefs=True)
        for im in imgs:
            bb = tuple(im["bbox"])
            if (bb[2] - bb[0]) < 25 or (bb[3] - bb[1]) < 25:   # ícones/marcadores
                continue
            if bb[3] < h * 0.08 or bb[1] > h * 0.92:            # logotipos de cabeçalho/rodapé
                continue
            pag_elems.append(Elemento("imagem", pno + 1, _coluna_de(bb, ncol, meio), bb, xref=im.get("xref")))

        # desenhos vetoriais agrupados (gráficos, figuras geométricas, tabelas com bordas)
        n_des = 0
        for grupo in _agrupar_desenhos(page):
            n_des += 1
            pag_elems.append(Elemento("desenho", pno + 1, _coluna_de(grupo, ncol, meio), grupo))

        # ordem de leitura: elementos largos (-1) no topo pela posição y; depois coluna 0, depois coluna 1
        pag_elems.sort(key=lambda e: (0 if e.coluna == -1 and e.y0 < h * 0.2 else (e.coluna if e.coluna >= 0 else 0), e.y0, e.bbox[0]))
        elementos.extend(pag_elems)

        mat = any(FONTES_MATEMATICAS.search(f) for f in fontes_pag)
        est = "texto"
        if n_chars < 200 and (imgs or n_des):
            est = "ocr"  # página escaneada ou texto convertido em curvas
        elif mat or n_des > 3:
            est = "vlm"  # há conteúdo que a camada de texto representa mal
        diags.append(DiagnosticoPagina(pno + 1, n_chars, len(imgs), n_des, mat, ncol, est))
    return elementos, diags, doc


def _agrupar_desenhos(page: pymupdf.Page, min_lado: float = 40) -> list[tuple]:
    """Une retângulos de desenhos próximos em regiões; descarta linhas soltas (separadores)."""
    rects = []
    for dr in page.get_drawings():
        r = dr["rect"]
        if r.width < 2 and r.height < 2:
            continue
        rects.append(pymupdf.Rect(r))
    grupos: list[pymupdf.Rect] = []
    for r in rects:
        r2 = pymupdf.Rect(r.x0 - 6, r.y0 - 6, r.x1 + 6, r.y1 + 6)
        for g in grupos:
            if g.intersects(r2):
                g |= r
                break
        else:
            grupos.append(pymupdf.Rect(r))
    # segunda passada para fundir grupos que passaram a se tocar
    mudou = True
    while mudou:
        mudou = False
        for i in range(len(grupos)):
            for j in range(i + 1, len(grupos)):
                if grupos[i].intersects(grupos[j]):
                    grupos[i] |= grupos[j]
                    grupos.pop(j)
                    mudou = True
                    break
            if mudou:
                break
    h = page.rect.height
    return [tuple(g) for g in grupos
            if g.width >= min_lado and g.height >= min_lado and not (g.y1 < h * 0.08 or g.y0 > h * 0.92)
            and not (g.height < 6 or g.width > page.rect.width * 0.95 and g.height > h * 0.9)]


def recortar_regiao(doc: pymupdf.Document, pagina: int, bbox, dpi: int = 200) -> bytes:
    page = doc[pagina - 1]
    pix = page.get_pixmap(clip=pymupdf.Rect(bbox), dpi=dpi)
    return pix.tobytes("png")
