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
FONTES_MARCADOR = re.compile(r"pi(std)?\b|pistd|symbol|zapf|ding|wingding", re.I)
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
    tamanho: float = 0.0         # maior corpo de fonte da linha
    num_negrito: int | None = None  # linha que começa com número em negrito ("06 Texto...") — FUVEST antiga
    formula: bool = False        # linha com frações empilhadas/índices: texto linear não é confiável
    marcador: str | None = None  # letra de alternativa desenhada com fonte de símbolos (ex.: ENEM "BundesbahnPi")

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
        vistos: set[str] = set()
        for b in page.get_text("dict")["blocks"]:
            for ln in b.get("lines", []):
                x0, y0, x1, y1 = ln["bbox"]
                if y1 < h * margem or y0 > h * (1 - margem):
                    txt = "".join(s["text"] for s in ln["spans"])
                    chave = re.sub(r"\d+", "#", " ".join(txt.split()))
                    if chave and not PROTEGIDO.match(chave) and chave not in vistos:
                        vistos.add(chave)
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

        # rótulos "Questão" isolados (ENEM 2009): eles e o número ao lado nunca são cabeçalho
        rotulos = [ln["bbox"] for b in blocos_txt for ln in b["lines"]
                   if re.fullmatch(r"QUEST[ÃA]O", "".join(s["text"] for s in ln["spans"]).strip(), re.I)]

        def _protegido(texto, bb):
            if PROTEGIDO.match(texto) or re.fullmatch(r"QUEST[ÃA]O", texto, re.I):
                return True
            return bool(re.fullmatch(r"\d{1,3}", texto)) and any(
                abs(bb[1] - r[1]) < 5 and 0 <= bb[0] - r[2] < 60 for r in rotulos)

        for b in blocos_txt:
            fila = list(b["lines"])
            i_ln = 0
            while i_ln < len(fila) + len(b.get("_extra", [])):
                todas = fila + b.get("_extra", [])
                ln = todas[i_ln]
                i_ln += 1
                if ln.get("_ja"):
                    continue
                ln["_ja"] = True
                spans = [s for s in ln["spans"] if s["text"].strip()]
                if not spans:
                    continue
                dx, dy = ln.get("dir", (1, 0))
                if abs(dy) > 0.1 or dx < 0:
                    continue  # texto rotacionado (faixas laterais com o nome da área, códigos de barras)
                if re.fullmatch(r"[•·▪■□◦\s]+", "".join(s["text"] for s in spans)):
                    continue
                # alternativas lado a lado ("25 min.   D  1,5 min."): quebra a linha no marcador do meio
                corte = None
                ult = None  # último span não vazio (espaços entre regiões viram spans próprios)
                for k in range(1, len(ln["spans"])):
                    sp = ln["spans"][k]
                    if ln["spans"][k - 1]["text"].strip():
                        ult = ln["spans"][k - 1]
                    ant = ult or ln["spans"][k - 1]
                    if re.fullmatch(r"\(?[B-E][\)\.]?", sp["text"].strip()) and (
                            FONTES_MARCADOR.search(sp["font"]) or sp["bbox"][0] - ant["bbox"][2] > 15):
                        corte = k
                        break
                    if sp["text"].strip() and ant["text"].strip() and sp["bbox"][0] - ant["bbox"][2] > 24:
                        corte = k  # duas regiões na mesma linha (ex.: alternativa + quadro "Note e adote")
                        break
                if corte is not None:
                    for parte in (ln["spans"][:corte], ln["spans"][corte:]):
                        sub = dict(ln, spans=parte, bbox=(parte[0]["bbox"][0], ln["bbox"][1], parte[-1]["bbox"][2], ln["bbox"][3]))
                        b.setdefault("_extra", []).append(sub)
                    continue
                # expoentes (flag 1 = sobrescrito no PyMuPDF) viram ^{...}: "2^{19}" em vez de "219"
                partes = []
                fracao = False
                for sp in ln["spans"]:
                    t = (sp["text"].replace("\u2009", " ").replace("\u202f", " ").replace("\x03", " ")
                         .replace("\x00", "\ufffd"))  # NUL = glifo sem Unicode: vira marca de caractere corrompido
                    anterior = "".join(partes)
                    if sp["flags"] & 1 and t.strip() and t.strip() not in ("º", "ª", "o", "a"):
                        if anterior.strip() and not anterior.endswith(" "):
                            partes.append("^{" + t.strip() + "}")  # expoente colado: 2^{19}, m^{2}
                            continue
                        fracao = True  # "sobrescrito" solto no início/após espaço = numerador de fração
                    partes.append(t)
                texto = "".join(partes).strip()
                bases = {round(sp["origin"][1]) for sp in spans if not sp["flags"] & 1}
                formula = fracao or (len(bases) > 1 and (max(bases) - min(bases)) > 2.5)
                bbox = tuple(ln["bbox"])
                chave = re.sub(r"\d+", "#", " ".join(texto.split()))
                grande_negrito = (re.match(r"\{?\s*\d{1,3}\s*\}?", texto) is not None
                                  and max(sp["size"] for sp in spans) >= 8.5
                                  and all(("Bold" in sp["font"]) or (sp["flags"] & 16) for sp in spans))
                if ((bbox[3] < h * 0.08 or bbox[1] > h * 0.92) and chave in repetidos
                        and not _protegido(texto, bbox) and not grande_negrito):
                    continue
                fontes = {s["font"] for s in spans}
                fontes_pag |= fontes
                n_chars += len(texto)
                negrito = all(("Bold" in s["font"]) or (s["flags"] & 16) for s in spans)
                s0 = spans[0]
                num_negrito = None
                prefixo = ""
                for sp in spans:  # spans iniciais em negrito: "06" ou "{", "02", "}"
                    chaves = sp["text"].strip() in ("{", "}")
                    if not (("Bold" in sp["font"]) or ("Black" in sp["font"]) or (sp["flags"] & 16)) or (
                            sp["size"] < 8.5 and not chaves):
                        break
                    prefixo += sp["text"].replace("\x03", " ")
                    if len(prefixo.strip()) >= 4:
                        break
                m0 = re.fullmatch(r"\{?\s*0*(\d{1,3})\s*\}?\.?", prefixo.strip())
                if m0:
                    num_negrito = int(m0.group(1))
                marcador = None
                if re.fullmatch(r"\(?[A-E][\)\.]?", s0["text"].strip()) and (
                        FONTES_MARCADOR.search(s0["font"]) or s0["text"].endswith("\t") or len(spans) > 1
                        or len(spans) == 1 and texto.strip("().\t ") == s0["text"].strip("().\t ")):
                    marcador = s0["text"].strip().strip("().")
                pag_elems.append(Elemento("texto", pno + 1, _coluna_de(bbox, ncol, meio), bbox,
                                          texto, negrito, fontes, marcador=marcador, formula=formula,
                                          tamanho=max(sp["size"] for sp in spans), num_negrito=num_negrito))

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
        # linhas da mesma "faixa" vertical (centro a até ~3pt) ficam juntas e são lidas da esquerda p/ direita
        pag_elems.sort(key=lambda e: (0 if e.coluna == -1 and e.y0 < h * 0.2 else (e.coluna if e.coluna >= 0 else 0),
                                      round((e.bbox[1] + e.bbox[3]) / 2 / 4), e.bbox[0], (e.bbox[2] - e.bbox[0])))
        fundidos: list[Elemento] = []
        for e in pag_elems:
            u = fundidos[-1] if fundidos else None
            if (u is not None and e.tipo == u.tipo == "texto" and e.coluna == u.coluna and not e.marcador
                    and abs((e.bbox[1] + e.bbox[3]) / 2 - (u.bbox[1] + u.bbox[3]) / 2) < 2.5
                    and 0 <= e.bbox[0] - u.bbox[2] < 12 and not PROTEGIDO.match(e.texto)):
                u.texto = f"{u.texto} {e.texto}"
                u.bbox = (u.bbox[0], min(u.bbox[1], e.bbox[1]), e.bbox[2], max(u.bbox[3], e.bbox[3]))
                u.formula = u.formula or e.formula
                u.fontes |= e.fontes
                continue
            fundidos.append(e)
        elementos.extend(fundidos)
    # fontes que usam "¬" no lugar do espaço (FUVEST 2026): troca só quando é sistemático no documento
    total = sum(len(e.texto) for e in elementos) or 1
    if sum(e.texto.count("¬") for e in elementos) / total > 0.005:
        for e in elementos:
            e.texto = re.sub(r"\s*¬\s*", " ", e.texto).strip()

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
