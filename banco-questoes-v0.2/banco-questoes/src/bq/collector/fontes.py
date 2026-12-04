"""Descoberta de documentos por fonte. Cada função recebe HTML já baixado (testável offline)
e devolve DocDescoberto. Nada aqui inventa URLs: só lê links presentes na página oficial."""
from __future__ import annotations

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from .store import DocDescoberto

CORES = ["AZUL", "AMARELO", "BRANCO", "ROSA", "CINZA", "VERDE", "LARANJA", "ROXO"]
VARIANTES_ACESSIBILIDADE = ("AMPLIADA", "SUPER", "LEDOR", "LIBRAS", "BRAILE", "BRAILLE", "NVDA", "LEITOR DE TELA")


def _links_pdf(html: str, base: str):
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.find_all("a", href=True):
        href = urljoin(base, a["href"].strip())
        if href.lower().split("?")[0].endswith(".pdf"):
            # rótulo = texto do link + texto da linha/célula onde ele está
            contexto = a.find_parent(["tr", "li", "p"]) or a
            yield href, " ".join(contexto.get_text(" ").split()), " ".join(a.get_text(" ").split())


# --------------------------------------------------------------------- INEP / ENEM
def inep_enem(html: str, ano: int, base: str) -> list[DocDescoberto]:
    docs = []
    for url, ctx, txt in _links_pdf(html, base):
        if "inep.gov.br" not in url:
            continue
        nome = url.rsplit("/", 1)[-1].upper()
        rot = f"{ctx} | {txt}".upper()
        if "REDACAO" in nome or "REDAÇÃO" in rot.split("|")[-1]:
            tipo = "outro"
        elif ("/GABARITOS/" in url.upper() or nome.startswith("GAB") or "_GB_" in nome
              or "COM_GAB" in nome or txt.upper().startswith("GABARITO")):
            tipo = "gabarito"
        else:
            tipo = "prova"
        dia = None
        m = re.search(r"(?:_D|DIA_?)([12])(?:_|\b)", nome) or re.search(r"([12])[ºO°]?\s*DIA", rot)
        if m:
            dia = m.group(1)
        if not dia:
            m = re.search(r"([12])DIA", nome)
            dia = m.group(1) if m else None
        cad = re.search(r"CD(\d+)", nome) or re.search(r"CADERNO_?(\d+)", nome) or re.search(r"CADERNO\s*(\d+)", rot)
        cor = next((c for c in CORES if c in nome or c in rot), None)
        variante = next((v for v in VARIANTES_ACESSIBILIDADE if v in nome or v in rot), None)
        aplicacao = "reaplicacao_ppl" if ("REAPLICACAO" in nome or "PPL" in nome or "_P2_" in nome) else "regular"
        docs.append(DocDescoberto(
            url=url, fonte_id="inep_enem", banca="ENEM", ano=ano, tipo_doc=tipo,
            rotulo=(txt or ctx)[:200], fase=aplicacao, dia=dia,
            caderno=f"{cad.group(1) if cad else '?'}-{cor or '?'}",
            extra={"variante": variante, "cor": cor},
        ))
    return docs


# --------------------------------------------------------------------- FUVEST
def fuvest(html: str, ano: int, base: str) -> list[DocDescoberto]:
    docs = []
    for url, ctx, txt in _links_pdf(html, base):
        if "fuvest.br" not in url:
            continue
        nome = url.rsplit("/", 1)[-1].lower()
        if "gab" in nome:
            tipo = "gabarito"
        elif "prova" in nome:
            tipo = "prova"
        else:
            tipo = "outro"  # manuais, listas, estatísticas — registrados mas não extraídos
        fase = "1" if ("primeira_fase" in nome or "1fase" in nome) else ("2" if "2fase" in nome or "segunda" in nome else None)
        dia = re.search(r"dia_?(\d)", nome) or re.search(r"gab_?(\d)", nome)
        docs.append(DocDescoberto(
            url=url, fonte_id="fuvest", banca="FUVEST", ano=ano, tipo_doc=tipo,
            rotulo=(txt or ctx)[:200], fase=fase, dia=dia.group(1) if dia else None,
        ))
    return docs


DESCOBRIDORES = {"inep_enem": inep_enem, "fuvest": fuvest}

URL_ANO = {
    "inep_enem": "https://www.gov.br/inep/pt-br/areas-de-atuacao/avaliacao-e-exames-educacionais/enem/provas-e-gabaritos/{ano}",
    "fuvest": "https://www.fuvest.br/acervo-vestibular-{ano}/",
}
