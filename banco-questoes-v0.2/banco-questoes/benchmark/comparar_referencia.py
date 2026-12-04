"""Compara a extração com um dataset de referência independente (ENEM 2024, MIT, github.com/piresramon/gpt-4-enem).

O pareamento é feito pelo CONTEÚDO das alternativas (não pelo número), porque cada cor de caderno
embaralha a ordem das questões. Métricas:
  cobertura            = questões da referência encontradas na extração
  alternativas_exatas  = as 5 alternativas idênticas após normalização (espaços, aspas, hífens)
  alternativas_~       = similaridade média das alternativas (difflib)
  enunciado_~          = similaridade do enunciado (só questões sem placeholder de imagem na referência)
  gabarito_igual       = gabarito oficial associado == rótulo da referência
"""
from __future__ import annotations

import difflib
import json
import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from bq.answers.gabarito import ler_gabarito_pdf  # noqa: E402
from bq.extract.pipeline import extrair_prova  # noqa: E402


def norm(t: str) -> str:
    t = unicodedata.normalize("NFKC", t or "").replace("\xa0", " ")
    t = re.sub(r"[“”\"'’‘]", "", t)
    t = re.sub(r"[‐‑–—-]", "-", t)
    t = re.sub(r"\s+", " ", t).strip().lower()
    return t


def sim(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, norm(a), norm(b), autojunk=False).ratio()


def main(ref_jsonl: str, provas: list[tuple[str, str, str]], ano: int) -> dict:
    ref = [json.loads(l) for l in open(ref_jsonl, encoding="utf-8")]
    extraidas = []
    for pdf, gab, dia in provas:
        g = ler_gabarito_pdf(gab, ano, dia, None, idiomas_1a5=True)
        qs, _ = extrair_prova(pdf, banca="ENEM", instituicao="Inep", ano=ano, prova="bench", dia=dia,
                              gabarito=g, dir_midias=Path("/tmp/bench_midias"))
        extraidas += qs
    idx = {}
    for q in extraidas:
        idx.setdefault(norm(" ".join(a.texto for a in q.alternativas))[:400], q)

    res = []
    for r in ref:
        chave = norm(" ".join(r["alternatives"]))[:400]
        q = idx.get(chave)
        if q is None:  # pareamento aproximado
            melhor, s_m = None, 0.0
            for q2 in extraidas:
                s = sim(" ".join(a.texto for a in q2.alternativas), " ".join(r["alternatives"]))
                if s > s_m:
                    melhor, s_m = q2, s
            q = melhor if s_m >= 0.85 else None
            par_aprox = True
        else:
            par_aprox = False
        if q is None:
            res.append({"id": r["id"], "achada": False})
            continue
        alts_q = [a.texto for a in q.alternativas]
        exatas = len(alts_q) == 5 and all(norm(a) == norm(b) for a, b in zip(alts_q, r["alternatives"]))
        tem_img = "[[placeholder]]" in r["question"]
        enun_ref = re.sub(r"\[\[placeholder\]\]|^#+ ", "", r["question"], flags=re.M)
        res.append({
            "id": r["id"], "achada": True, "questao": q.id,
            "alternativas_exatas": exatas,
            "sim_alternativas": round(sum(sim(a, b) for a, b in zip(alts_q, r["alternatives"])) / 5, 3) if len(alts_q) == 5 else 0,
            "sim_enunciado": None if tem_img else round(sim(q.enunciado, enun_ref), 3),
            "ref_tem_figura": tem_img, "extraiu_midia": bool(q.imagens),
            "gabarito_igual": (q.gabarito == r["label"]) if (q.gabarito and not par_aprox) else None,
            "par_aproximado": par_aprox,
            "status": q.status_validacao.value,
        })
    achadas = [x for x in res if x["achada"]]
    se = [x["sim_enunciado"] for x in achadas if x["sim_enunciado"] is not None]
    gi = [x["gabarito_igual"] for x in achadas if x["gabarito_igual"] is not None]
    fig = [x for x in achadas if x["ref_tem_figura"]]
    ref_transcrita = [r for r in ref if re.search(r"(fração|numerador|elevado a| vezes |por cento|metros\.|gramas\.)", " ".join(r["alternatives"]))]
    resumo = {
        "ref_com_alternativas_transcritas_por_extenso": len(ref_transcrita),
        "referencia": len(ref), "extraidas": len(extraidas),
        "cobertura": round(len(achadas) / len(ref), 3),
        "alternativas_exatas": round(sum(x["alternativas_exatas"] for x in achadas) / len(achadas), 3),
        "sim_alternativas_media": round(sum(x["sim_alternativas"] for x in achadas) / len(achadas), 3),
        "sim_enunciado_media": round(sum(se) / len(se), 3) if se else None,
        "enunciado_sim_ge_0_9": round(sum(s >= 0.9 for s in se) / len(se), 3) if se else None,
        "gabarito_igual": round(sum(gi) / len(gi), 3) if gi else None, "n_gabarito_comparado": len(gi),
        "questoes_com_figura_ref": len(fig),
        "figura_detectada": round(sum(x["extraiu_midia"] for x in fig) / len(fig), 3) if fig else None,
        "nao_achadas": [x["id"] for x in res if not x["achada"]],
        "piores_enunciados": sorted(((x["sim_enunciado"], x["id"], x["questao"]) for x in achadas if x["sim_enunciado"] is not None))[:8],
    }
    return {"resumo": resumo, "detalhe": res}


if __name__ == "__main__":
    ref, ano = sys.argv[1], int(sys.argv[2])
    provas = [tuple(a.split(",")) for a in sys.argv[3:]]
    out = main(ref, provas, ano)
    print(json.dumps(out["resumo"], ensure_ascii=False, indent=1))
    Path("benchmark").mkdir(exist_ok=True)
    Path(f"benchmark/resultado_ref_{ano}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
