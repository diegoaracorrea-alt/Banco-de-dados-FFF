"""Leitura de gabaritos oficiais e associação com questões extraídas.

Princípios:
- Nunca inventar resposta. Se não houver gabarito inequívoco, a questão fica sem gabarito
  e vai para revisão.
- Gabarito e caderno precisam ter a MESMA versão (ano, dia, cor/caderno).
- Questões anuladas são registradas como anuladas, não como "sem resposta".
- Divergências (ex.: duas leituras diferentes para o mesmo número) bloqueiam a associação.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import pymupdf

RESP = re.compile(r"^(?:[A-E]|ANULAD[AO]|ANULADA\*?|X|\*|C|E)$", re.I)


@dataclass
class Gabarito:
    ano: int | None
    dia: str | None
    versao: str | None                      # cor/caderno/tipo de prova
    respostas: dict[str, str] = field(default_factory=dict)  # chave "12" ou "1:ingles"
    anuladas: set[str] = field(default_factory=set)
    conflitos: list[str] = field(default_factory=list)
    chaves_conflito: set[str] = field(default_factory=set)
    fonte: str = ""


def _linhas_por_y(words, tol: float = 3.0):
    linhas: list[list] = []
    for w in sorted(words, key=lambda w: ((w[1] + w[3]) / 2, w[0])):
        yc = (w[1] + w[3]) / 2
        if linhas and abs(linhas[-1][0] - yc) <= tol:
            linhas[-1][1].append(w)
        else:
            linhas.append([yc, [w]])
    return [sorted(ws, key=lambda w: w[0]) for _, ws in linhas]


CORES_GAB = ["AZUL", "AMARELO", "BRANCO", "ROSA", "CINZA", "VERDE", "LARANJA"]


def ler_gabarito_pdf(caminho: str, ano: int | None = None, dia: str | None = None,
                     versao: str | None = None, idiomas_1a5: bool = False, inicio_lingua: int = 1,
                     cor: str | None = None) -> Gabarito:
    """Lê tabelas de gabarito: para cada linha visual, pareia 'número' com as respostas à direita.

    idiomas_1a5: ENEM (2010+) — linhas 1 a 5 têm duas respostas (inglês, espanhol).
    Funciona também quando a tabela está em várias colunas lado a lado (ex.: 1–45 | 46–90).
    """
    g = Gabarito(ano, dia, versao, fonte=caminho)
    with pymupdf.open(caminho) as doc:
        # Tabela com uma coluna por cor (ENEM 2009): descobre a ordem das cores no cabeçalho
        cab = re.findall(r"\b(AZUL|AMARELO|BRANCO|ROSA|CINZA)\b", doc[0].get_text().upper()[:400])
        ordem = list(dict.fromkeys(cab))
        multi = len(ordem) >= 2 and bool(cor) and cor.upper() in ordem
        if len(ordem) >= 2 and not multi:
            g.conflitos.append("tabela_com_varias_cores_sem_cor_definida")
        for page in doc:
            for linha in _linhas_por_y(page.get_text("words")):
                toks = [w[4].strip().upper().rstrip(".") for w in linha]
                if multi:
                    pares = [(toks[i], toks[i + 1]) for i in range(len(toks) - 1)
                             if re.fullmatch(r"\d{1,3}", toks[i]) and RESP.match(toks[i + 1])]
                    if len(pares) == len(ordem):
                        n, r = pares[ordem.index(cor.upper())]
                        _registrar(g, int(n), [r], idiomas_1a5, inicio_lingua)
                    continue
                i = 0
                while i < len(toks):
                    t = toks[i]
                    if re.fullmatch(r"\d{1,3}", t) and 1 <= int(t) <= 200:
                        resp = []
                        j = i + 1
                        while j < len(toks) and RESP.match(toks[j]) and len(resp) < 2:
                            resp.append(toks[j])
                            j += 1
                        if resp:
                            _registrar(g, int(t), resp, idiomas_1a5, inicio_lingua)
                            i = j
                            continue
                    i += 1
    return g


def _registrar(g: Gabarito, n: int, resp: list[str], idiomas_1a5: bool, inicio_lingua: int = 1) -> None:
    pares = []
    if idiomas_1a5 and inicio_lingua <= n <= inicio_lingua + 4 and len(resp) == 2:
        pares = [(f"{n}:ingles", resp[0]), (f"{n}:espanhol", resp[1])]
    else:
        pares = [(str(n), resp[0])]
    for chave, r in pares:
        if r.startswith("ANULAD") or r in ("X", "*"):
            g.anuladas.add(chave)
            r = "ANULADA"
        if chave in g.respostas and g.respostas[chave] != r:
            g.conflitos.append(f"{chave}: {g.respostas[chave]} vs {r}")
            g.chaves_conflito.add(chave)
        g.respostas[chave] = r


@dataclass
class Associacao:
    numero: int
    chave: str
    gabarito: str | None
    anulada: bool
    motivo: str  # ok | sem_entrada | conflito | versao_incompativel


def associar(questoes: list, gab: Gabarito, ano: int, dia: str | None, versao: str | None) -> list[Associacao]:
    """questoes: objetos com .numero e .idioma (opcional)."""
    if gab.ano and ano and gab.ano != ano:
        return [Associacao(q.numero, str(q.numero), None, False, "versao_incompativel") for q in questoes]
    if gab.dia and dia and gab.dia != dia:
        return [Associacao(q.numero, str(q.numero), None, False, "versao_incompativel") for q in questoes]
    if gab.versao and versao and _norm(gab.versao) != _norm(versao):
        return [Associacao(q.numero, str(q.numero), None, False, "versao_incompativel") for q in questoes]
    conflitantes = gab.chaves_conflito
    out = []
    for q in questoes:
        chave = f"{q.numero}:{q.idioma}" if getattr(q, "idioma", None) else str(q.numero)
        if chave in conflitantes:
            out.append(Associacao(q.numero, chave, None, False, "conflito"))
        elif chave in gab.anuladas:
            out.append(Associacao(q.numero, chave, None, True, "ok"))
        elif chave in gab.respostas:
            out.append(Associacao(q.numero, chave, gab.respostas[chave], False, "ok"))
        else:
            out.append(Associacao(q.numero, chave, None, False, "sem_entrada"))
    return out


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def ler_gabarito_fuvest(caminho: str, ano: int, versao: str | None) -> Gabarito:
    """Gabarito da 1ª fase da FUVEST com várias versões na mesma tabela.
    Formato A (até ~2022): linha = RESPOSTA seguida do nº da questão em cada grupo (V K Q X Z).
    Formato B (2023+):     linha = pares (nº, resposta) por versão (V1..V4 ou K, Q...)."""
    g = Gabarito(ano, "1", versao, fonte=caminho)
    with pymupdf.open(caminho) as doc:
        texto = " ".join(p.get_text() for p in doc).upper()
        grupos = re.findall(r"GRUPO\s+([A-Z]\d?)\b", texto)
        provas = re.findall(r"(?:PROVA|TIPO|VERS[ÃA]O)\s+([A-Z]\d?)\b", texto)
        ordem = list(dict.fromkeys(grupos or provas))
        v = (versao or "").upper()
        if v not in ordem:
            g.conflitos.append(f"versao_{v}_ausente_no_gabarito:{ordem}")
            return g
        k = ordem.index(v)
        for page in doc:
            for linha in _linhas_por_y(page.get_text("words")):
                bruto = [re.sub(r"[‐‑–—]", "-", w[4].strip().upper().rstrip(".")) for w in linha if w[4].strip()]
                toks = []
                for t in bruto:  # "01-" + "E" -> "01-E" (2014–2018)
                    if toks and re.fullmatch(r"\d{1,3}-", toks[-1]):
                        toks[-1] += t
                    else:
                        toks.append(t)
                i = 0
                pares = []
                while i < len(toks):
                    t = toks[i]
                    if RESP.match(t) and i + len(ordem) < len(toks) + 1 and all(
                            re.fullmatch(r"\d{1,3}", x) for x in toks[i + 1:i + 1 + len(ordem)]) and grupos:
                        nums = toks[i + 1:i + 1 + len(ordem)]
                        _registrar(g, int(nums[k]), [t], False)
                        i += 1 + len(ordem)
                        continue
                    m = re.fullmatch(r"(\d{1,3})-([A-E]|X|\*|ANULAD[AO])", t)  # formato C (2011–2018): "V 01-B"
                    if m and i > 0 and toks[i - 1] == v:
                        _registrar(g, int(m.group(1)), [m.group(2)], False)
                        i += 1
                        continue
                    if re.fullmatch(r"\d{1,3}", t) and i + 1 < len(toks) and RESP.match(toks[i + 1]):
                        pares.append((int(t), toks[i + 1]))
                        i += 2
                        continue
                    i += 1
                if pares and not grupos and not any(re.fullmatch(r"\d{1,3}-\S+", x) for x in toks):
                    por_versao = len(pares) // len(ordem) if len(pares) % len(ordem) == 0 else None
                    if por_versao:
                        for n, r in pares[k * por_versao:(k + 1) * por_versao]:
                            _registrar(g, n, [r], False)
    return g
