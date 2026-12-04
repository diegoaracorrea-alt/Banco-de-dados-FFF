"""Estado da coleta (SQLite local) + armazenamento endereçado por conteúdo.

- Execução incremental: URL já baixada com sucesso e mesmo ETag/Last-Modified é pulada.
- Retomada: itens 'baixando' voltam para a fila; arquivos .part são continuados.
- Deduplicação: o arquivo final é nomeado pelo SHA-256; o mesmo PDF em duas URLs é guardado uma vez.
- Integridade: cabeçalho %PDF, abertura com PyMuPDF e contagem de páginas > 0.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS documentos (
  url TEXT PRIMARY KEY,
  fonte_id TEXT NOT NULL,
  banca TEXT, ano INTEGER, fase TEXT, dia TEXT, caderno TEXT, tipo_doc TEXT, rotulo TEXT,
  status TEXT NOT NULL DEFAULT 'pendente',  -- pendente|baixando|ok|erro|bloqueado_robots|invalido
  sha256 TEXT, caminho TEXT, bytes INTEGER, paginas INTEGER,
  etag TEXT, last_modified TEXT,
  tentativas INTEGER DEFAULT 0, erro TEXT,
  descoberto_em REAL, atualizado_em REAL
);
CREATE INDEX IF NOT EXISTS ix_doc_status ON documentos(status);
CREATE INDEX IF NOT EXISTS ix_doc_sha ON documentos(sha256);
CREATE TABLE IF NOT EXISTS eventos (
  ts REAL, nivel TEXT, etapa TEXT, url TEXT, mensagem TEXT, dados TEXT
);
"""


@dataclass
class DocDescoberto:
    url: str
    fonte_id: str
    banca: str
    ano: int
    tipo_doc: str               # prova | gabarito | outro
    rotulo: str = ""
    fase: str | None = None
    dia: str | None = None
    caderno: str | None = None
    extra: dict = field(default_factory=dict)


class Estado:
    def __init__(self, raiz: Path):
        self.raiz = raiz
        raiz.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(raiz / "estado.sqlite3")
        self.db.executescript(SCHEMA)

    def log(self, nivel: str, etapa: str, msg: str, url: str | None = None, **dados) -> None:
        self.db.execute(
            "INSERT INTO eventos VALUES (?,?,?,?,?,?)",
            (time.time(), nivel, etapa, url, msg, json.dumps(dados, ensure_ascii=False)),
        )
        self.db.commit()

    def registrar(self, d: DocDescoberto) -> bool:
        cur = self.db.execute(
            """INSERT OR IGNORE INTO documentos
               (url,fonte_id,banca,ano,fase,dia,caderno,tipo_doc,rotulo,descoberto_em,atualizado_em)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (d.url, d.fonte_id, d.banca, d.ano, d.fase, d.dia, d.caderno, d.tipo_doc, d.rotulo,
             time.time(), time.time()),
        )
        self.db.commit()
        return cur.rowcount == 1

    def recuperar_interrompidos(self) -> int:
        cur = self.db.execute("UPDATE documentos SET status='pendente' WHERE status='baixando'")
        self.db.commit()
        return cur.rowcount

    def fila(self, max_tentativas: int = 5) -> list[sqlite3.Row]:
        self.db.row_factory = sqlite3.Row
        rows = self.db.execute(
            "SELECT * FROM documentos WHERE status IN ('pendente','erro') AND tentativas < ? ORDER BY ano DESC",
            (max_tentativas,),
        ).fetchall()
        self.db.row_factory = None
        return rows

    def marcar(self, url: str, **campos) -> None:
        campos["atualizado_em"] = time.time()
        sets = ",".join(f"{k}=?" for k in campos)
        self.db.execute(f"UPDATE documentos SET {sets} WHERE url=?", (*campos.values(), url))
        self.db.commit()

    def resumo(self) -> dict:
        return dict(self.db.execute("SELECT status, COUNT(*) FROM documentos GROUP BY status").fetchall())


def sha256_arquivo(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def validar_pdf(p: Path) -> tuple[bool, int, str]:
    """(ok, paginas, motivo)."""
    with open(p, "rb") as f:
        if f.read(5) != b"%PDF-":
            return False, 0, "cabecalho_nao_pdf"
    try:
        import pymupdf

        with pymupdf.open(p) as doc:
            n = doc.page_count
            if n == 0:
                return False, 0, "pdf_sem_paginas"
            doc.load_page(n - 1)  # força leitura do fim (detecta truncamento)
            return True, n, ""
    except Exception as e:  # noqa: BLE001
        return False, 0, f"pdf_corrompido: {e}"
