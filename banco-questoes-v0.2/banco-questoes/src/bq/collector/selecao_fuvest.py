"""FUVEST 1ª fase: escolhe uma versão de prova por ano e o gabarito da 1ª fase."""
from __future__ import annotations

import re
import sqlite3

EXCLUIR = re.compile(r"simulado|locais|guia|manual|corte|chamada|inscrit|qase|resolucao|edital|isencao|treineiro", re.I)
FASE1 = re.compile(r"primeira_fase|1fase|fase1|fase_1|1_fase|1a_fase", re.I)


def selecionar(db: sqlite3.Connection) -> list[dict]:
    rows = db.execute("SELECT url, ano, tipo_doc FROM documentos WHERE fonte_id='fuvest'").fetchall()
    por_ano: dict[int, dict] = {}
    for url, ano, tipo in rows:
        nome = url.rsplit("/", 1)[-1]
        if EXCLUIR.search(nome) or not FASE1.search(nome):
            continue
        g = por_ano.setdefault(ano, {"provas": [], "gabs": []})
        if "gab" in nome.lower():
            g["gabs"].append(url)
        elif "prova" in nome.lower() or re.search(r"_V\d?\.pdf$|-V\d\.pdf$", nome):
            g["provas"].append(url)
    out = []
    for ano, g in sorted(por_ano.items()):
        if not g["provas"]:
            continue
        prova = sorted(g["provas"])[0]
        m = re.search(r"[_-](V\d?|K|Q|X|Z)\.pdf$", prova)
        out.append({"ano": ano, "prova": prova, "versao": m.group(1) if m else None, "gabaritos": sorted(g["gabs"])[:1]})
    return out


def aplicar(db: sqlite3.Connection, escolha: list[dict]) -> None:
    manter = {e["prova"] for e in escolha} | {u for e in escolha for u in e["gabaritos"]}
    for (url,) in db.execute("SELECT url FROM documentos WHERE fonte_id='fuvest'").fetchall():
        db.execute("UPDATE documentos SET status=? WHERE url=? AND status IN ('pendente','ignorado')",
                   ("pendente" if url in manter else "ignorado", url))
    db.commit()
