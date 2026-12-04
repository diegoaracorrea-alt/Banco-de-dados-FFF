"""PDF de prova (+ gabarito opcional) -> lista de Questao validada pelo esquema.

Rotas de extração (decididas por página em layout.ler_documento):
  texto -> PyMuPDF (grátis, rápido; serve para PDFs nativos digitais)
  vlm   -> página com fórmulas/gráficos: a questão é extraída por texto, as regiões
           gráficas são recortadas como PNG e a questão é marcada para estruturação
           por modelo multimodal (classify.providers) — fila separada, com custo controlado
  ocr   -> página sem camada de texto: Tesseract (por) ou VLM; aqui só marca e não valida
"""
from __future__ import annotations

import json
from pathlib import Path

from ..models import Alternativa, Midia, Questao, StatusValidacao, TipoQuestao
from ..collector.store import sha256_arquivo
from ..answers.gabarito import Gabarito, associar
from .layout import ler_documento
from .segmentador import PERFIS, confianca, salvar_midias, segmentar

LIMIAR_VALIDACAO = 0.85


def extrair_prova(pdf: str, *, banca: str, instituicao: str, ano: int, prova: str,
                  dia: str | None = None, versao: str | None = None, gabarito: Gabarito | None = None,
                  dir_midias: Path = Path("data/midias"), fonte_url: str | None = None,
                  inicio_lingua: int | None = 1) -> tuple[list[Questao], dict]:
    perfil = PERFIS.get(banca, PERFIS["GENERICO"])
    elementos, diags, doc = ler_documento(pdf)
    est_por_pag = {d.pagina: d.estrategia for d in diags}
    brutas, apoios = segmentar(elementos, perfil, inicio_lingua if banca == "ENEM" else None)
    sha_doc = sha256_arquivo(Path(pdf))
    sha_gab = sha256_arquivo(Path(gabarito.fonte)) if gabarito is not None and gabarito.fonte else None

    assoc = {}
    if gabarito is not None:
        for a in associar(brutas, gabarito, ano, dia, versao):
            assoc[(a.numero, getattr(a, "chave"))] = a

    questoes: list[Questao] = []
    vistos: set[str] = set()
    for qb in brutas:
        sufixo = f"-{qb.idioma}" if qb.idioma else ""
        qid = f"{banca}-{ano}-{dia or 'u'}-{(versao or 'v').lower()}-{qb.numero:03d}{sufixo}"
        if qid in vistos:
            qb.alertas.append("numero_repetido")
            qid += "-dup"
        vistos.add(qid)
        conf, alertas = confianca(qb, perfil, {est_por_pag.get(p, "texto") for p in qb.paginas})
        midias = [Midia(**m) for m in salvar_midias(qb, doc, dir_midias, qid)]
        chave = f"{qb.numero}:{qb.idioma}" if qb.idioma else str(qb.numero)
        a = assoc.get((qb.numero, chave))
        gab, anulada = (a.gabarito, a.anulada) if a else (None, False)
        if a and a.motivo != "ok":
            alertas.append(f"gabarito_{a.motivo}")

        q = Questao(
            id=qid, banca=banca, instituicao=instituicao, ano=ano, prova=prova, versao_caderno=versao,
            numero=qb.numero, tipo=TipoQuestao.MULTIPLA_ESCOLHA if qb.alternativas else TipoQuestao.DISCURSIVA,
            enunciado="\n".join(qb.linhas).strip(),
            texto_apoio=apoios.get(qb.texto_apoio_id) if qb.texto_apoio_id else None,
            texto_apoio_id=qb.texto_apoio_id,
            alternativas=[Alternativa(letra=k, texto=" ".join(v).strip(),
                                      imagens=[m.id for m in midias if m.papel == f"alternativa:{k}"])
                          for k, v in qb.alternativas.items()],
            gabarito=gab, anulada=anulada, imagens=midias, pagina_origem=qb.pagina_inicio,
            paginas=sorted(qb.paginas), fonte_pdf=fonte_url or pdf, hash_documento=sha_doc,
            fonte_gabarito=gabarito.fonte if gabarito is not None else None, hash_gabarito=sha_gab,
            metodo_extracao="pymupdf_texto" + ("+vlm_pendente" if "pagina_com_formulas_ou_graficos" in alertas else ""),
            confianca_extracao=conf, alertas=alertas,
        )
        probs = q.problemas_estruturais(perfil.n_alternativas if q.tipo == TipoQuestao.MULTIPLA_ESCOLHA else None)
        q.alertas = sorted(set(q.alertas + probs))
        if not probs and conf >= LIMIAR_VALIDACAO:
            q.status_validacao = StatusValidacao.VALIDADA
        elif probs or conf < 0.6:
            q.status_validacao = StatusValidacao.REVISAO_HUMANA
        Questao.model_validate(q.model_dump())  # revalida (impede VALIDADA com problemas)
        questoes.append(q)

    resumo = {
        "pdf": pdf, "paginas": len(diags),
        "estrategias": {k: sum(1 for d in diags if d.estrategia == k) for k in ("texto", "vlm", "ocr")},
        "questoes": len(questoes),
        "validadas": sum(q.status_validacao == StatusValidacao.VALIDADA for q in questoes),
        "revisao": sum(q.status_validacao == StatusValidacao.REVISAO_HUMANA for q in questoes),
        "pendentes": sum(q.status_validacao == StatusValidacao.PENDENTE for q in questoes),
        "com_midia": sum(bool(q.imagens) for q in questoes),
        "numeros": [q.numero for q in questoes],
    }
    return questoes, resumo


def salvar_jsonl(questoes: list[Questao], destino: Path) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    with open(destino, "w", encoding="utf-8") as f:
        for q in questoes:
            f.write(json.dumps(q.model_dump(mode="json"), ensure_ascii=False) + "\n")
