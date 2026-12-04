"""Fixtures SINTÉTICAS para testes unitários de mecânica do código.
Elas NÃO medem qualidade em provas reais — isso é feito em benchmark/ com PDFs oficiais."""
import sys
from pathlib import Path

import pymupdf
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def _pdf_prova(caminho: Path) -> Path:
    doc = pymupdf.open()
    W, H = 595, 842
    col = [(40, 280), (315, 555)]

    def escrever(page, x0, x1, y, texto, bold=False, size=9.5):
        r = pymupdf.Rect(x0, y, x1, y + 400)
        fonte = "hebo" if bold else "helv"
        rc = page.insert_textbox(r, texto, fontsize=size, fontname=fonte)
        usado = 400 - rc if rc >= 0 else 400
        return y + usado + 6

    # página 1: capa
    p = doc.new_page(width=W, height=H)
    p.insert_text((200, 300), "CADERNO DE QUESTÕES — FIXTURE", fontsize=16)
    # páginas 2-3: questões em duas colunas
    q = 1
    for _ in range(2):
        page = doc.new_page(width=W, height=H)
        page.insert_text((40, 30), "ENEM FIXTURE * 1º DIA * CADERNO 1 * AZUL", fontsize=7)
        page.insert_text((280, 830), f"Página {doc.page_count}", fontsize=7)
        for x0, x1 in col:
            y = 50
            for _k in range(2):
                y = escrever(page, x0, x1, y, f"QUESTÃO {q:02d}", bold=True, size=11)
                y = escrever(page, x0, x1, y, f"Enunciado da questão {q}: considere a situação descrita e "
                                               "responda com base nos dados apresentados no texto.")
                if q == 3:  # figura vetorial (gráfico) dentro da questão 3
                    page.draw_rect(pymupdf.Rect(x0 + 10, y, x0 + 180, y + 90), color=(0, 0, 0))
                    page.draw_line((x0 + 20, y + 80), (x0 + 170, y + 15))
                    y += 100
                for letra in "ABCDE":  # letra em span separado, como nos cadernos reais (marcador gráfico)
                    page.insert_text((x0, y + 9), letra, fontsize=9.5, fontname="helv")
                    y = escrever(page, x0 + 14, x1, y, f"alternativa {letra.lower()} da questão {q}.")
                y += 14
                q += 1
    doc.save(caminho)
    return caminho


def _pdf_gabarito(caminho: Path, respostas: dict[int, str]) -> Path:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 50), "GABARITO — FIXTURE — 1º DIA — CADERNO AZUL", fontsize=10)
    y = 80
    for n, r in respostas.items():
        page.insert_text((60, y), str(n), fontsize=10)
        page.insert_text((120, y), r, fontsize=10)
        y += 16
    doc.save(caminho)
    return caminho


@pytest.fixture
def pdf_prova(tmp_path):
    return _pdf_prova(tmp_path / "prova.pdf")


@pytest.fixture
def pdf_gabarito(tmp_path):
    return _pdf_gabarito(tmp_path / "gab.pdf", {1: "A", 2: "C", 3: "Anulado", 4: "E", 5: "B", 6: "D", 7: "A", 8: "B"})
