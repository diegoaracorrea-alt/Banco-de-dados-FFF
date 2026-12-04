"""Auditoria automática e pontuação de qualidade (0–100) por questão.

Cada penalidade é explícita, para o painel mostrar POR QUE uma questão perdeu pontos.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict

from ..models import Questao, StatusValidacao, TipoQuestao

PENALIDADES = {
    "enunciado_vazio_ou_curto": 40,
    "sem_gabarito": 30,
    "gabarito_incompativel": 40,
    "alternativa_vazia": 25,
    "alternativas_fora_de_ordem": 25,
    "caractere_corrompido": 20,
    "pagina_com_formulas_ou_graficos": 10,
    "fonte_matematica": 15,
    "formula_reconstruir": 20,
    "alternativas_inferidas_por_recuo": 10,
    "pagina_sem_texto_requer_ocr": 40,
    "questao_em_mais_de_2_paginas": 5,
    "numero_repetido": 30,
    "enunciado_cortado": 25,
    "possivel_erro_ocr": 10,
    "midia_ausente_suspeita": 20,
    "duplicata": 0,  # não reduz qualidade, só marca
}

REF_FIGURA = re.compile(r"\b(figura|gráfico|grafico|tabela|imagem|mapa|charge|tirinha|esquema|ilustra)", re.I)
OCR_SUSPEITO = re.compile(r"[^\w\s.,;:!?()\[\]{}\"'%/+\-=<>°ºª§$€£@#&*–—…“”‘’´`^~|\\]")


def auditar(questoes: list[Questao]) -> dict:
    por_hash: dict[str, list[str]] = defaultdict(list)
    for q in questoes:
        por_hash[q.hash_conteudo()].append(q.id)

    numeros = Counter((q.prova, q.numero, getattr(q, "versao_caderno", None), q.id.rsplit("-", 1)[-1]
                       if q.id.endswith(("ingles", "espanhol")) else "") for q in questoes)
    resultado = {}
    for q in questoes:
        alertas = set(q.alertas)
        alertas |= set(q.problemas_estruturais(5 if q.tipo == TipoQuestao.MULTIPLA_ESCOLHA else None))
        if REF_FIGURA.search(q.enunciado) and not q.imagens:
            alertas.add("midia_ausente_suspeita")
        txt = q.enunciado.rstrip()
        if txt and txt[-1] not in ".?!:;)”\"" and not q.alternativas and q.tipo != TipoQuestao.DISCURSIVA:
            alertas.add("enunciado_cortado")
        estranhos = len(OCR_SUSPEITO.findall(q.enunciado))
        if q.enunciado and estranhos / max(1, len(q.enunciado)) > 0.02:
            alertas.add("possivel_erro_ocr")
        if len(por_hash[q.hash_conteudo()]) > 1:
            alertas.add("duplicata")
        nota = 100 - sum(PENALIDADES.get(a.split(":")[0], 5) for a in alertas
                         if not a.startswith(("alternativas_", "gabarito_ok")))
        if any(a.startswith("alternativas_") and a[13:].isdigit() for a in alertas):
            nota -= 30
        nota = max(0, min(100, nota))
        resultado[q.id] = {"nota": nota, "alertas": sorted(alertas)}
    return {
        "por_questao": resultado,
        "grupos_duplicados": [ids for ids in por_hash.values() if len(ids) > 1],
        "nota_media": round(sum(r["nota"] for r in resultado.values()) / max(1, len(resultado)), 1),
        "contagem_alertas": Counter(a for r in resultado.values() for a in r["alertas"]),
        "status": Counter(q.status_validacao.value for q in questoes),
    }
