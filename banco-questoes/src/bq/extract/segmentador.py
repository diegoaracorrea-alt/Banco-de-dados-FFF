"""Segmentação de questões a partir do fluxo de elementos.

Perfis por banca definem como reconhecer início de questão e alternativas. A confiança
de cada questão é calculada por regras explícitas (não é um número "inventado").
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

from .layout import Elemento, recortar_regiao


@dataclass
class Perfil:
    nome: str
    inicio_questao: re.Pattern
    alternativa: re.Pattern
    n_alternativas: int | None = 5
    texto_compartilhado: re.Pattern = re.compile(
        r"^(?:TEXTO|Texto|Leia|LEIA|Considere|CONSIDERE)\b.*?(?:quest(?:ões|oes)|QUEST(?:ÕES|OES))\s*(?:de\s*)?(\d{1,3})\s*(?:a|e|até)\s*(\d{1,3})",
    )
    ruido: re.Pattern = re.compile(r"^(\*[A-Z0-9]+\*|LC\s*-\s*\d+º dia.*|CH\s*-.*|CN\s*-.*|MT\s*-.*|Página \d+.*)$")


PERFIS = {
    # ENEM: "QUESTÃO 01" em destaque; alternativas como letra isolada ou "A texto"
    "ENEM": Perfil(
        "ENEM",
        re.compile(r"^QUEST[ÃA]O\s*0*(\d{1,3})\b", re.I),
        re.compile(r"^\(?([A-E])[\)\.]?(?:\s+(.*)|$)"),
    ),
    # Genérico: "Questão 12", "12.", "12)" (número em negrito exigido para evitar falsos positivos)
    "GENERICO": Perfil(
        "GENERICO",
        re.compile(r"^(?:QUEST[ÃA]O\s*)?0*(\d{1,3})\s*[\.\)\-–]?\s*$|^QUEST[ÃA]O\s*0*(\d{1,3})\b", re.I),
        re.compile(r"^\(?([a-eA-E])[\)\.]\s*(.*)$"),
    ),
}


@dataclass
class QuestaoBruta:
    numero: int
    pagina_inicio: int
    linhas: list[str] = field(default_factory=list)
    alternativas: dict[str, list[str]] = field(default_factory=dict)
    midias: list[Elemento] = field(default_factory=list)
    paginas: set[int] = field(default_factory=set)
    texto_apoio_id: str | None = None
    idioma: str | None = None   # ENEM: questões 1–5 existem em inglês e em espanhol no mesmo caderno
    alertas: list[str] = field(default_factory=list)
    _alt_atual: str | None = None


def _num_inicio(perfil: Perfil, e: Elemento) -> int | None:
    m = perfil.inicio_questao.match(e.texto)
    if not m:
        return None
    if perfil.nome == "GENERICO" and not e.negrito and not e.texto.upper().startswith("QUEST"):
        return None
    n = next(g for g in m.groups() if g)
    return int(n)


def segmentar(elementos: list[Elemento], perfil: Perfil) -> tuple[list[QuestaoBruta], dict[str, str]]:
    questoes: list[QuestaoBruta] = []
    atual: QuestaoBruta | None = None
    textos_apoio: dict[str, str] = {}
    apoio_aberto: tuple[str, int, int, list[str]] | None = None   # id, de, até, linhas

    for e in elementos:
        if e.tipo == "texto":
            if perfil.ruido.match(e.texto):
                continue
            n = _num_inicio(perfil, e)
            # aceita só numeração crescente plausível (evita "Questão 3" citada no meio de um texto)
            reinicio_idioma = (perfil.nome == "ENEM" and n == 1 and atual is not None and atual.numero == 5
                               and atual.idioma != "espanhol")
            if n is not None and (atual is None or reinicio_idioma or n == atual.numero + 1
                                  or (n > atual.numero and n - atual.numero <= 3)):
                if atual is not None and n - atual.numero > 1:
                    atual.alertas.append(f"salto_numeracao_{atual.numero}_para_{n}")
                anterior = atual
                atual = QuestaoBruta(n, e.pagina)
                atual.paginas.add(e.pagina)
                if perfil.nome == "ENEM" and n <= 5:
                    if reinicio_idioma:
                        atual.idioma = "espanhol"
                        for q in questoes:
                            if q.numero <= 5 and q.idioma is None:
                                q.idioma = "ingles"
                    elif anterior is not None and anterior.idioma == "espanhol":
                        atual.idioma = "espanhol"
                if apoio_aberto and apoio_aberto[1] <= n <= apoio_aberto[2]:
                    atual.texto_apoio_id = apoio_aberto[0]
                questoes.append(atual)
                resto = perfil.inicio_questao.sub("", e.texto, count=1).strip()
                if resto:
                    atual.linhas.append(resto)
                continue

            m_ap = perfil.texto_compartilhado.match(e.texto)
            if m_ap:
                de, ate = int(m_ap.group(1)), int(m_ap.group(2))
                tid = f"apoio_{de}_{ate}"
                apoio_aberto = (tid, de, ate, [e.texto])
                textos_apoio[tid] = e.texto
                continue
            if apoio_aberto and (atual is None or atual.numero < apoio_aberto[1]):
                # texto entre o cabeçalho "Texto para as questões X a Y" e a questão X
                textos_apoio[apoio_aberto[0]] += "\n" + e.texto
                continue

            if atual is None:
                continue  # capa / instruções
            atual.paginas.add(e.pagina)
            m = perfil.alternativa.match(e.texto)
            if m and _parece_alternativa(atual, m.group(1).upper()):
                letra = m.group(1).upper()
                atual._alt_atual = letra
                atual.alternativas[letra] = [m.group(2).strip()] if m.group(2) else []
            elif atual._alt_atual:
                atual.alternativas[atual._alt_atual].append(e.texto)
            else:
                atual.linhas.append(e.texto)
        else:  # imagem ou desenho
            if atual is None:
                continue
            atual.paginas.add(e.pagina)
            if atual._alt_atual:
                e.texto = f"alternativa:{atual._alt_atual}"
            atual.midias.append(e)
    return questoes, textos_apoio


def _parece_alternativa(q: QuestaoBruta, letra: str) -> bool:
    """Alternativas precisam aparecer em ordem A, B, C... (evita 'A' de início de frase)."""
    esperada = "ABCDE"[len(q.alternativas)] if len(q.alternativas) < 5 else None
    return letra == esperada


def confianca(q: QuestaoBruta, perfil: Perfil, estrategias_paginas: set[str]) -> tuple[float, list[str]]:
    alertas = list(q.alertas)
    score = 1.0
    if perfil.n_alternativas and len(q.alternativas) != perfil.n_alternativas:
        alertas.append(f"alternativas_{len(q.alternativas)}")
        score -= 0.4
    vazias = [k for k, v in q.alternativas.items() if not " ".join(v).strip()
              and not any(m.texto == f"alternativa:{k}" for m in q.midias)]
    if vazias:
        alertas.append("alternativas_vazias_" + "".join(vazias))
        score -= 0.2
    if len(" ".join(q.linhas)) < 30 and not q.midias:
        alertas.append("enunciado_curto")
        score -= 0.3
    if len(q.paginas) > 2:
        alertas.append("questao_em_mais_de_2_paginas")
        score -= 0.1
    if "vlm" in estrategias_paginas:
        alertas.append("pagina_com_formulas_ou_graficos")
        score -= 0.15
    if "ocr" in estrategias_paginas:
        alertas.append("pagina_sem_texto_requer_ocr")
        score -= 0.5
    if any("�" in l for l in q.linhas):
        alertas.append("caracteres_corrompidos")
        score -= 0.2
    return max(0.0, round(score, 2)), alertas


def salvar_midias(q: QuestaoBruta, doc, dir_saida, prefixo: str) -> list[dict]:
    """Recorta cada imagem/desenho como PNG (preserva o vínculo com a questão)."""
    out = []
    for i, m in enumerate(q.midias):
        png = recortar_regiao(doc, m.pagina, m.bbox)
        sha = hashlib.sha256(png).hexdigest()
        caminho = dir_saida / f"{sha}.png"
        caminho.parent.mkdir(parents=True, exist_ok=True)
        if not caminho.exists():
            caminho.write_bytes(png)
        out.append({
            "id": f"{prefixo}_m{i+1}", "pagina": m.pagina, "bbox": tuple(round(v, 1) for v in m.bbox),
            "sha256": sha, "caminho": str(caminho), "papel": m.texto or "enunciado",
        })
    return out
