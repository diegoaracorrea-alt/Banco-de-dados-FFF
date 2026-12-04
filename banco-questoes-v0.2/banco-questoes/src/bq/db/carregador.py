"""Carga idempotente das questões no PostgreSQL (upsert por código)."""
from __future__ import annotations

import json

import psycopg

from ..models import Questao


def carregar(dsn: str, questoes: list[Questao], *, fonte_id: str, url_origem: str, storage_key: str,
             gabarito_doc: dict | None = None, edicao: str = "regular", fase: str | None = None,
             dia: str | None = None) -> dict:
    if not questoes:
        return {"inseridas": 0}
    q0 = questoes[0]
    if gabarito_doc is None and q0.hash_gabarito:
        gabarito_doc = {"url": q0.fonte_gabarito, "sha256": q0.hash_gabarito, "storage_key": q0.fonte_gabarito}
    with psycopg.connect(dsn) as con, con.cursor() as cur:
        cur.execute("INSERT INTO banca (sigla,nome) VALUES (%s,%s) ON CONFLICT (sigla) DO NOTHING", (q0.banca, q0.instituicao))
        cur.execute("SELECT id FROM banca WHERE sigla=%s", (q0.banca,))
        banca_id = cur.fetchone()[0]
        cur.execute(
            """INSERT INTO documento (fonte_id,url_origem,sha256,storage_key,tipo)
               VALUES (%s,%s,%s,%s,'prova') ON CONFLICT (sha256) DO UPDATE SET url_origem=EXCLUDED.url_origem
               RETURNING id""", (fonte_id, url_origem, q0.hash_documento, storage_key))
        doc_id = cur.fetchone()[0]
        gab_doc_id = None
        if gabarito_doc:
            cur.execute(
                """INSERT INTO documento (fonte_id,url_origem,sha256,storage_key,tipo)
                   VALUES (%s,%s,%s,%s,'gabarito') ON CONFLICT (sha256) DO UPDATE SET tipo='gabarito'
                   RETURNING id""", (fonte_id, gabarito_doc["url"], gabarito_doc["sha256"], gabarito_doc["storage_key"]))
            gab_doc_id = cur.fetchone()[0]
        cur.execute(
            """INSERT INTO prova (banca_id,ano,edicao,fase,dia,versao,documento_id)
               VALUES (%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (banca_id,ano,edicao,fase,dia,versao) DO UPDATE SET documento_id=EXCLUDED.documento_id
               RETURNING id""", (banca_id, q0.ano, edicao, fase, dia, q0.versao_caderno, doc_id))
        prova_id = cur.fetchone()[0]

        n = 0
        for q in questoes:
            idioma = "ingles" if q.id.endswith("-ingles") else ("espanhol" if q.id.endswith("-espanhol") else None)
            apoio_id = None
            if q.texto_apoio:
                cur.execute("INSERT INTO texto_apoio (prova_id,rotulo,conteudo) VALUES (%s,%s,%s) ON CONFLICT (prova_id,rotulo) DO UPDATE SET conteudo=EXCLUDED.conteudo RETURNING id",
                            (prova_id, q.texto_apoio_id, q.texto_apoio))
                apoio_id = cur.fetchone()[0]
            hc = q.hash_conteudo()
            cur.execute("SELECT id FROM questao WHERE hash_conteudo=%s AND canonica_id IS NULL AND codigo<>%s LIMIT 1", (hc, q.id))
            r = cur.fetchone()
            canonica = r[0] if r else None
            cur.execute(
                """INSERT INTO questao (codigo,prova_id,numero,idioma_variante,tipo,enunciado,texto_apoio_id,
                     pagina_origem,paginas,formulas_latex,metodo_extracao,confianca_extracao,alertas,hash_conteudo,
                     canonica_id,status)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'pendente')
                   ON CONFLICT (codigo) DO UPDATE SET enunciado=EXCLUDED.enunciado, alertas=EXCLUDED.alertas,
                     confianca_extracao=EXCLUDED.confianca_extracao, atualizado_em=now()
                   RETURNING id""",
                (q.id, prova_id, q.numero, idioma, q.tipo.value, q.enunciado, apoio_id, q.pagina_origem, q.paginas,
                 q.formulas, q.metodo_extracao, q.confianca_extracao, q.alertas, hc, canonica))
            qid = cur.fetchone()[0]
            cur.execute("DELETE FROM alternativa WHERE questao_id=%s", (qid,))
            for a in q.alternativas:
                cur.execute("INSERT INTO alternativa (questao_id,letra,texto) VALUES (%s,%s,%s)", (qid, a.letra, a.texto))
            for ordem, m in enumerate(q.imagens, 1):
                cur.execute("""INSERT INTO midia (sha256,storage_key) VALUES (%s,%s)
                               ON CONFLICT (sha256) DO UPDATE SET storage_key=EXCLUDED.storage_key RETURNING id""",
                            (m.sha256, m.caminho))
                mid = cur.fetchone()[0]
                cur.execute("""INSERT INTO questao_midia (questao_id,midia_id,papel,ordem,pagina,bbox)
                               VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                            (qid, mid, m.papel, ordem, m.pagina, list(m.bbox)))
            if gab_doc_id and (q.gabarito or q.anulada):
                cur.execute("""UPDATE gabarito SET vigente=false WHERE prova_id=%s AND numero=%s
                               AND coalesce(idioma_variante,'')=coalesce(%s,'') AND vigente
                               AND (resposta IS DISTINCT FROM %s OR anulada<>%s)""",
                            (prova_id, q.numero, idioma, q.gabarito, q.anulada))
                cur.execute("""INSERT INTO gabarito (prova_id,numero,idioma_variante,resposta,anulada,documento_id)
                               SELECT %s,%s,%s,%s,%s,%s WHERE NOT EXISTS (SELECT 1 FROM gabarito WHERE prova_id=%s
                               AND numero=%s AND coalesce(idioma_variante,'')=coalesce(%s,'') AND vigente)""",
                            (prova_id, q.numero, idioma, q.gabarito, q.anulada, gab_doc_id, prova_id, q.numero, idioma))
            # status só sobe depois de alternativas e gabarito gravados (o gatilho confere)
            status = q.status_validacao.value
            if status in ("validada", "aprovada") and not gab_doc_id and not q.anulada:
                status = "pendente"  # sem documento de gabarito rastreável não há validação
            cur.execute("UPDATE questao SET status=%s WHERE id=%s", (status, qid))
            if q.status_validacao.value == "revisao_humana":
                cur.execute("INSERT INTO revisao (questao_id,motivo) VALUES (%s,%s)", (qid, q.alertas or ["baixa_confianca"]))
            cur.execute("INSERT INTO evento_processamento (etapa,nivel,documento_id,questao_id,mensagem,dados) VALUES ('extracao','info',%s,%s,'carregada',%s)",
                        (doc_id, qid, json.dumps({"confianca": q.confianca_extracao, "alertas": q.alertas})))
            n += 1
        con.commit()
    return {"inseridas": n, "prova_id": prova_id}
