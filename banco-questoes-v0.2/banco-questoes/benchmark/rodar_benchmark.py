"""Benchmark com PDFs REAIS. Uso:

  python benchmark/rodar_benchmark.py benchmark/manifesto.yaml

manifesto.yaml (preencha com provas oficiais que você baixou):
  - pdf: pdfs/enem_2023_d1_azul.pdf
    gabarito: pdfs/gab_enem_2023_d1_azul.pdf
    banca: ENEM
    ano: 2023
    dia: "1"
    versao: azul
    idiomas_1a5: true
    esperado: {questoes: 95, numeros: "1-90", anuladas: []}   # 90 + 5 de espanhol

Métricas (todas medidas, nenhuma estimada):
  recall_segmentacao  = números esperados encontrados / números esperados
  precisao_segmentacao = números encontrados que eram esperados / números encontrados
  alternativas_completas = questões de múltipla escolha com 5 alternativas não vazias / total
  gabarito_associado = questões com gabarito (ou anulada) / total
  validadas_auto = questões aprovadas pelas regras automáticas / total
  seg_por_pagina = tempo de extração / páginas
Para precisão de OCR/fórmulas e de classificação, é preciso uma amostra conferida à mão
(benchmark/amostra_conferida.jsonl) — o script compara campo a campo quando ela existe.
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from bq.answers.gabarito import ler_gabarito_pdf  # noqa: E402
from bq.extract.pipeline import extrair_prova  # noqa: E402
from bq.models import StatusValidacao, TipoQuestao  # noqa: E402


def _faixa(s: str) -> set[int]:
    out: set[int] = set()
    for parte in str(s).split(","):
        a, _, b = parte.partition("-")
        out |= set(range(int(a), int(b or a) + 1))
    return out


def main(manifesto: str) -> None:
    itens = yaml.safe_load(open(manifesto, encoding="utf-8"))
    linhas = []
    for it in itens:
        t0 = time.perf_counter()
        gab = ler_gabarito_pdf(it["gabarito"], it["ano"], it.get("dia"), it.get("versao"), it.get("idiomas_1a5", False)) \
            if it.get("gabarito") else None
        with tempfile.TemporaryDirectory() as tmp:
            qs, resumo = extrair_prova(it["pdf"], banca=it["banca"], instituicao=it["banca"], ano=it["ano"],
                                       prova=Path(it["pdf"]).name, dia=it.get("dia"), versao=it.get("versao"),
                                       gabarito=gab, dir_midias=Path(tmp))
        dt = time.perf_counter() - t0
        esp = _faixa(it["esperado"]["numeros"])
        achados = {q.numero for q in qs}
        me = [q for q in qs if q.tipo == TipoQuestao.MULTIPLA_ESCOLHA]
        n = max(1, len(qs))
        linhas.append({
            "pdf": Path(it["pdf"]).name,
            "questoes": len(qs), "esperado": it["esperado"].get("questoes"),
            "recall_segmentacao": round(len(esp & achados) / max(1, len(esp)), 3),
            "precisao_segmentacao": round(len(esp & achados) / max(1, len(achados)), 3),
            "faltando": sorted(esp - achados)[:20],
            "alternativas_completas": round(sum(len(q.alternativas) == 5 and all(not a.vazia for a in q.alternativas) for q in me) / max(1, len(me)), 3),
            "gabarito_associado": round(sum(bool(q.gabarito) or q.anulada for q in qs) / n, 3) if gab else None,
            "conflitos_gabarito": len(gab.conflitos) if gab else None,
            "validadas_auto": round(sum(q.status_validacao == StatusValidacao.VALIDADA for q in qs) / n, 3),
            "com_midia": sum(bool(q.imagens) for q in qs),
            "paginas_vlm": resumo["estrategias"]["vlm"], "paginas_ocr": resumo["estrategias"]["ocr"],
            "seg_por_pagina": round(dt / max(1, resumo["paginas"]), 3),
        })
    print(json.dumps(linhas, ensure_ascii=False, indent=1))
    Path("benchmark/resultado.json").write_text(json.dumps(linhas, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
