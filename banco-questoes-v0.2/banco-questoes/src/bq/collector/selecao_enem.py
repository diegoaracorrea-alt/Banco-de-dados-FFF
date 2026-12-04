"""Escolhe, para cada (ano, aplicação, dia), UM caderno de prova sem variante de acessibilidade
e o(s) gabarito(s) correspondente(s). As demais cores trazem as mesmas questões em outra ordem,
então ficam registradas no catálogo mas marcadas como 'ignorado' (não são baixadas).
"""
from __future__ import annotations

import re
import sqlite3

from .fontes import CORES, VARIANTES_ACESSIBILIDADE

# Numeração padrão de cadernos -> cor (aplicação regular; reaplicação/PPL 13–20 segue o mesmo ciclo).
# Usada só quando o nome do arquivo não traz a cor; o gabarito ainda é conferido depois (nº de questões).
COR_PADRAO = {1: "AZUL", 2: "AMARELO", 3: "BRANCO", 4: "ROSA", 5: "AMARELO", 6: "CINZA", 7: "AZUL", 8: "ROSA",
              9: "LARANJA", 10: "VERDE", 11: "LARANJA", 12: "VERDE",
              13: "AZUL", 14: "AMARELO", 15: "BRANCO", 16: "ROSA", 17: "AMARELO", 18: "CINZA", 19: "AZUL", 20: "ROSA"}
OUTRA_APLICACAO = re.compile(r"_D[3-9]_|2_APL|2_APLICACAO|_2APL|_2\.PDF$|ENEM2017_2_|^P2_")


def _info(url: str, rotulo: str) -> dict:
    nome = url.rsplit("/", 1)[-1].upper()
    rot = (rotulo or "").upper()
    cad = (re.search(r"CD(\d+)", nome) or re.search(r"CADERNO_?(\d+)", nome) or re.search(r"CAD_(\d+)", nome)
           or re.match(r"(\d{2})_", nome))
    dia = (re.search(r"(?:_D|DIA_?)([12])(?:_|\b|[A-Z])", nome))
    dia = dia.group(1) if dia else ("1" if "SABADO" in nome else "2" if "DOMINGO" in nome else None)
    n = int(cad.group(1)) if cad else None
    if dia is None and n:
        dia = "1" if n in (1, 2, 3, 4, 9, 10, 13, 14, 15, 16) else "2"
    cor = next((c for c in CORES if c in nome), None)
    var = next((v for v in VARIANTES_ACESSIBILIDADE + ("AMPLIA", "BAIXA_PPL") if v in nome or v in rot), None)
    if OUTRA_APLICACAO.search(nome):
        var = "outra_aplicacao"
    if cor is None and n in COR_PADRAO and n not in (9, 10, 11, 12):
        cor = COR_PADRAO[n]
    return {"caderno": n, "dia": dia, "cor": cor, "variante": var}


def selecionar(db: sqlite3.Connection) -> list[dict]:
    rows = db.execute("SELECT url, ano, fase, tipo_doc, rotulo FROM documentos WHERE fonte_id='inep_enem'").fetchall()
    grupos: dict[tuple, dict] = {}
    for url, ano, fase, tipo, rot in rows:
        i = _info(url, rot)
        if tipo == "outro" or i["dia"] is None or i["variante"]:
            continue
        g = grupos.setdefault((ano, fase, i["dia"]), {"provas": [], "gabs": []})
        g["provas" if tipo == "prova" else "gabs"].append((url, i))
    escolha = []
    for (ano, fase, dia), g in sorted(grupos.items()):
        provas = [p for p in g["provas"] if "COM_GAB" not in p[0].upper()]
        # "com_gab" (2010) é o caderno com a resposta marcada graficamente: não é tabela legível -> não usado
        g["gabs"] = [x for x in g["gabs"] if "COM_GAB" not in x[0].upper()]
        if not provas:
            continue
        provas.sort(key=lambda p: ("DIGITAL" in p[0].upper(), p[1]["caderno"] or 99, p[0]))
        def casar(ip):
            return [x for x in g["gabs"]
                    if (ip["caderno"] and x[1]["caderno"] == ip["caderno"])
                    or (ip["cor"] and x[1]["cor"] == ip["cor"] and (x[1]["caderno"] is None or ip["caderno"] is None))]
        # prefere o primeiro caderno que tenha gabarito correspondente
        url_p, ip = next(((u, i) for u, i in provas if casar(i)), provas[0])
        gabs = casar(ip)
        digital = "DIGITAL" in url_p.upper()
        gabs = [x for x in gabs if ("DIGITAL" in x[0].upper()) == digital] or gabs
        if not gabs:  # gabarito único do dia (ex.: 2009) — leitura exigirá a coluna da cor certa
            gabs = [x for x in g["gabs"] if x[1]["caderno"] is None and x[1]["cor"] is None]
        escolha.append({"ano": ano, "fase": fase, "dia": dia, "prova": url_p, "cor": ip["cor"],
                        "caderno": ip["caderno"], "gabaritos": [x[0] for x in gabs]})
    return escolha


def aplicar(db: sqlite3.Connection, escolha: list[dict]) -> None:
    manter = {e["prova"] for e in escolha} | {u for e in escolha for u in e["gabaritos"]}
    for (url,) in db.execute("SELECT url FROM documentos WHERE fonte_id='inep_enem'").fetchall():
        st = "pendente" if url in manter else "ignorado"
        db.execute("UPDATE documentos SET status=? WHERE url=? AND status IN ('pendente','ignorado')", (st, url))
    for e in escolha:
        db.execute("UPDATE documentos SET caderno=?, dia=? WHERE url=?", (f"{e['caderno']}-{e['cor']}", e["dia"], e["prova"]))
        for u in e["gabaritos"]:
            db.execute("UPDATE documentos SET caderno=?, dia=? WHERE url=?", (f"{e['caderno']}-{e['cor']}", e["dia"], u))
    db.commit()
