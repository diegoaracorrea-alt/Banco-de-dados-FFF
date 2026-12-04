"""Processa em lote a 1ª fase da FUVEST baixada (uma versão por ano)."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .answers.gabarito import ler_gabarito_fuvest
from .extract.pipeline import extrair_prova, salvar_jsonl

RAIZ = Path("data")


def main() -> None:
    db = sqlite3.connect(RAIZ / "estado.sqlite3")
    caminho = dict(db.execute("SELECT url, caminho FROM documentos WHERE status='ok'"))
    resumos = []
    for s in json.load(open(RAIZ / "selecao_fuvest.json")):
        versao = s["versao"] or "V"
        if s["prova"] not in caminho:
            print(json.dumps({"ano": s["ano"], "erro": "prova_nao_baixada"}), flush=True)
            continue
        gab = None
        if s["gabaritos"] and s["gabaritos"][0] in caminho:
            gab = ler_gabarito_fuvest(str(RAIZ / caminho[s["gabaritos"][0]]), s["ano"], versao)
            gab.dia = None
            if not gab.respostas:
                gab = None
        qs, r = extrair_prova(str(RAIZ / caminho[s["prova"]]), banca="FUVEST", instituicao="Universidade de São Paulo",
                              ano=s["ano"], prova=f"FUVEST {s['ano']} 1ª fase versão {versao}", dia=None, versao=versao,
                              gabarito=gab, dir_midias=RAIZ / "midias", fonte_url=s["prova"], inicio_lingua=None)
        salvar_jsonl(qs, RAIZ / "jsonl" / f"fuvest_{s['ano']}_f1.jsonl")
        esperado = 100 if s["ano"] <= 2006 else 90
        resumos.append({"ano": s["ano"], "versao": versao, "questoes": len(qs), "esperado": esperado,
                        "gabarito": len(gab.respostas) if gab else 0, "validadas": r["validadas"],
                        "revisao": r["revisao"], "pendentes": r["pendentes"], "com_midia": r["com_midia"],
                        "faltando": sorted(set(range(1, esperado + 1)) - {q.numero for q in qs})[:12]})
        print(json.dumps(resumos[-1], ensure_ascii=False), flush=True)
    json.dump(resumos, open(RAIZ / "resumo_lote_fuvest.json", "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
