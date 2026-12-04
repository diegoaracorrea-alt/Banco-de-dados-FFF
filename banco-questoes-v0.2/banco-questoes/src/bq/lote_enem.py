"""Processa em lote todas as provas ENEM baixadas: extrai, associa gabarito, salva JSONL e resumo por prova.

  python -m bq.lote_enem            # usa data/selecao_enem.json + data/estado.sqlite3
"""
from __future__ import annotations

import json
import sqlite3
import time
import traceback
from pathlib import Path

from .answers.gabarito import ler_gabarito_pdf
from .extract.pipeline import extrair_prova, salvar_jsonl

RAIZ = Path("data")


def inicio_lingua(ano: int, dia: str) -> int | None:
    if ano >= 2017:
        return 1 if dia == "1" else None
    if 2010 <= ano <= 2016:
        return 91 if dia == "2" else None
    return None  # 2009: sem opção de língua estrangeira


def main() -> None:
    db = sqlite3.connect(RAIZ / "estado.sqlite3")
    caminho = {u: c for u, c in db.execute("SELECT url, caminho FROM documentos WHERE status='ok'")}
    selecao = json.load(open(RAIZ / "selecao_enem.json"))
    resumos = []
    for s in selecao:
        pdf = caminho.get(s["prova"])
        if not pdf:
            resumos.append({**s, "erro": "prova_nao_baixada"})
            continue
        il = inicio_lingua(s["ano"], s["dia"])
        gabs = [caminho[g] for g in s["gabaritos"] if g in caminho]
        gab = None
        if gabs:
            gab = ler_gabarito_pdf(str(RAIZ / gabs[0]), s["ano"], s["dia"], None,
                                   idiomas_1a5=il is not None, inicio_lingua=il or 1, cor=s["cor"])
            # gabaritos extras do mesmo caderno servem de conferência
            for extra in gabs[1:]:
                g2 = ler_gabarito_pdf(str(RAIZ / extra), s["ano"], s["dia"], None, il is not None, il or 1)
                for k, v in g2.respostas.items():
                    if k in gab.respostas and gab.respostas[k] != v:
                        gab.conflitos.append(f"{k}: {gab.respostas[k]} vs {v} ({Path(extra).name})")
                        gab.chaves_conflito.add(k)
        versao = f"cd{s['caderno']}-{(s['cor'] or '').lower()}"
        t0 = time.time()
        try:
            qs, r = extrair_prova(str(RAIZ / pdf), banca="ENEM", instituicao="Inep", ano=s["ano"],
                                  prova=f"ENEM {s['ano']} {s['fase']} dia {s['dia']} {versao}",
                                  dia=s["dia"], versao=versao, gabarito=gab, dir_midias=RAIZ / "midias",
                                  fonte_url=s["prova"], inicio_lingua=il)
        except Exception as e:  # noqa: BLE001
            resumos.append({**s, "erro": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-800:]})
            continue
        for q in qs:  # código único também por aplicação
            if s["fase"] != "regular":
                q.id = q.id.replace(f"ENEM-{s['ano']}-", f"ENEM-{s['ano']}PPL-", 1)
        salvar_jsonl(qs, RAIZ / "jsonl" / f"enem_{s['ano']}_{s['fase']}_d{s['dia']}.jsonl")
        esperado = 45 * 2 + (5 if il else 0)
        resumos.append({
            "ano": s["ano"], "fase": s["fase"], "dia": s["dia"], "versao": versao,
            "questoes": len(qs), "esperado": esperado,
            "gabarito": bool(gab), "respostas_gabarito": len(gab.respostas) if gab else 0,
            "conflitos_gabarito": len(gab.conflitos) if gab else 0,
            "validadas": r["validadas"], "revisao": r["revisao"], "pendentes": r["pendentes"],
            "com_midia": r["com_midia"], "paginas": r["paginas"], "seg": round(time.time() - t0, 1),
            "faltando": sorted(set(range(1, 91) if s["dia"] == "1" else range(91, 181)) - {q.numero for q in qs})[:15],
        })
        print(json.dumps(resumos[-1], ensure_ascii=False), flush=True)
    json.dump(resumos, open(RAIZ / "resumo_lote_enem.json", "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
