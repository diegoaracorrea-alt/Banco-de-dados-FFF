"""Segmentação de questões a partir do fluxo de elementos.

Perfis por banca definem como reconhecer início de questão e alternativas. A confiança
de cada questão é calculada por regras explícitas (não é um número "inventado").
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

from .layout import FONTES_MATEMATICAS, Elemento, recortar_regiao


@dataclass
class Perfil:
    nome: str
    inicio_questao: re.Pattern
    alternativa: re.Pattern
    n_alternativas: int | None = 5
    texto_compartilhado: re.Pattern = re.compile(
        r"^(?:TEXTO|Texto|Leia|LEIA|Considere|CONSIDERE)\b.*?(?:quest(?:ões|oes)|QUEST(?:ÕES|OES))\s*(?:de\s*)?(\d{1,3})\s*(?:a|e|até)\s*(\d{1,3})",
    )
    ruido: re.Pattern = re.compile(
        r"^(\*[A-Z0-9]+\*|LC\s*-\s*\d+º dia.*|CH\s*-.*|CN\s*-.*|MT\s*-.*|Página \d+.*)$"
        r"|\d\s*º\s*DIA\s*•\s*CADERNO\s*\d+"            # rodapé/cabeçalho do ENEM em qualquer posição
        r"|^[vVkKqQxXzZ]\d?$"                                 # letra da versão da prova (FUVEST) no rodapé
        r"|(ENEM\d{4}){2,}|^Questões de \d+ a \d+.*$|^\(?opção (inglês|espanhol)\)?$"
        r"|^•?\s*(LINGUAGENS, CÓDIGOS|CIÊNCIAS HUMANAS E|CIÊNCIAS DA NATUREZA E|MATEMÁTICA E SUAS)[^.]*TECNOLOGIAS[^.]*$")


PERFIS = {
    # ENEM: "QUESTÃO 01" em destaque; alternativas como letra isolada ou "A texto"
    "ENEM": Perfil(
        "ENEM",
        re.compile(r"^QUEST[ÃA]O\s*0*(\d{1,3})\b", re.I),
        re.compile(r"^\(?([A-E])[\)\.]?(?:\s+(.*)|$)"),
    ),
    # FUVEST: número em negrito grande ("06", "{02}"); alternativas "a)" ou "(A)"
    "FUVEST": Perfil(
        "FUVEST",
        re.compile(r"^\{?\s*0*(\d{1,2})\s*\}?$"),
        re.compile(r"^\(([a-eA-E])\)\s*(.*)$|^([a-eA-E])\)\s*(.*)$"),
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
    linhas_geo: list[tuple] = field(default_factory=list)  # (x0, coluna, pagina) de cada linha do enunciado
    alternativas: dict[str, list[str]] = field(default_factory=dict)
    midias: list[Elemento] = field(default_factory=list)
    paginas: set[int] = field(default_factory=set)
    texto_apoio_id: str | None = None
    idioma: str | None = None
    tem_formula: bool = False
    sobra_apos_ultima: list[str] = field(default_factory=list)
    fonte_matematica: bool = False   # ENEM: questões 1–5 existem em inglês e em espanhol no mesmo caderno
    alertas: list[str] = field(default_factory=list)
    _alt_atual: str | None = None
    _pag_alt: int = 0
    _x_alt: float = 0.0
    encerrada: bool = False


def _num_inicio(perfil: Perfil, e: Elemento) -> int | None:
    if perfil.nome == "FUVEST":
        return e.num_negrito if (e.num_negrito and 1 <= e.num_negrito <= 120) else None
    m = perfil.inicio_questao.match(e.texto)
    if not m:
        return None
    if perfil.nome == "GENERICO" and not e.negrito and not e.texto.upper().startswith("QUEST"):
        return None
    if perfil.nome == "FUVEST":
        return e.num_negrito if (e.num_negrito and 1 <= e.num_negrito <= 120) else None
    n = int(next(g for g in m.groups() if g))
    return n if 1 <= n <= 200 else None


def segmentar(elementos: list[Elemento], perfil: Perfil, inicio_lingua: int | None = 1) -> tuple[list[QuestaoBruta], dict[str, str]]:
    """inicio_lingua: nº da 1ª questão de língua estrangeira (ENEM: 1 a partir de 2017; 91 em 2010–2016; None se não há)."""
    L0 = inicio_lingua
    # Se o documento desenha as letras das alternativas com fonte própria, só esses marcadores contam
    # (evita que "A part of the main." vire alternativa A).
    usa_marcador = perfil.nome == "ENEM" and sum(1 for e in elementos if e.tipo == "texto" and e.marcador) >= 10
    questoes: list[QuestaoBruta] = []
    atual: QuestaoBruta | None = None
    textos_apoio: dict[str, str] = {}
    apoio_aberto: tuple[str, int, int, list[str]] | None = None   # id, de, até, linhas

    pendente_rotulo = False
    for e in elementos:
        if e.tipo == "texto":
            if perfil.ruido.search(e.texto):
                continue
            if re.fullmatch(r"QUEST[ÃA]O", e.texto.strip(), re.I):
                pendente_rotulo = True  # 2009: "Questão" numa linha e o número na seguinte
                continue
            if pendente_rotulo:
                pendente_rotulo = False
                if re.fullmatch(r"\d{1,3}", e.texto.strip()):
                    e.texto = f"QUESTÃO {e.texto.strip()}"
            n = _num_inicio(perfil, e)
            # aceita só numeração crescente plausível (evita "Questão 3" citada no meio de um texto)
            reinicio_idioma = (L0 is not None and n == L0 and atual is not None and atual.numero == L0 + 4
                               and atual.idioma != "espanhol")
            if n is not None and (atual is None or reinicio_idioma or n == atual.numero + 1
                                  or (n > atual.numero and n - atual.numero <= 3)):
                if atual is not None and n - atual.numero > 1:
                    atual.alertas.append(f"salto_numeracao_{atual.numero}_para_{n}")
                anterior = atual
                atual = QuestaoBruta(n, e.pagina)
                atual.paginas.add(e.pagina)
                if L0 is not None and L0 <= n <= L0 + 4:
                    if reinicio_idioma:
                        atual.idioma = "espanhol"
                        for q in questoes:
                            if L0 <= q.numero <= L0 + 4 and q.idioma is None:
                                q.idioma = "ingles"
                    elif anterior is not None and anterior.idioma == "espanhol":
                        atual.idioma = "espanhol"
                if apoio_aberto and apoio_aberto[1] <= n <= apoio_aberto[2]:
                    atual.texto_apoio_id = apoio_aberto[0]
                questoes.append(atual)
                if perfil.nome == "FUVEST":
                    resto = re.sub(r"^\{?\s*\d{1,3}\s*\}?\.?\s*", "", e.texto, count=1).strip()
                else:
                    resto = perfil.inicio_questao.sub("", e.texto, count=1).strip()
                if resto:
                    atual.linhas.append(resto)
                    atual.linhas_geo.append((e.bbox[0], e.coluna, e.pagina))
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

            if atual is None or atual.encerrada:
                continue  # capa / instruções / folha de rascunho após a última questão
            if (perfil.n_alternativas and atual._alt_atual == "ABCDE"[perfil.n_alternativas - 1]
                    and e.pagina > atual._pag_alt):
                atual.encerrada = True  # última alternativa já começou e a página mudou sem nova questão
                continue
            atual.paginas.add(e.pagina)
            if e.formula:
                atual.tem_formula = True
            if any(FONTES_MATEMATICAS.search(f) for f in e.fontes):
                atual.fonte_matematica = True
            m = perfil.alternativa.match(e.texto)
            if (usa_marcador or perfil.nome == "ENEM") and not e.marcador:
                m = None  # ENEM: alternativa só com marcador separado; sem marcador -> inferência por recuo
            # duas alternativas na mesma linha: "25 min.     D   1,5 min."
            if atual._alt_atual and m is None:
                lado = re.match(r"^(.*?\S)\s{2,}\(?([B-E])[\)\.]?\s+(.*)$", e.texto)
                prox = "ABCDE"[len(atual.alternativas)] if len(atual.alternativas) < 5 else None
                if lado and lado.group(2) == prox:
                    atual.alternativas[atual._alt_atual].append(lado.group(1))
                    atual._alt_atual = prox
                    atual._pag_alt = e.pagina
                    atual.alternativas[prox] = [lado.group(3)]
                    continue
            if usa_marcador and e.marcador and e.texto.strip().strip("().") == e.marcador and e.marcador in atual.alternativas \
                    and " ".join(atual.alternativas[e.marcador]).strip():
                continue  # marcador gráfico repetido depois do texto da alternativa
            # ENEM: a letra aparece duas vezes (marcador gráfico + texto: "A" e depois "A  os lixões...")
            if m and m.group(1) is None:
                m = re.match(r"^\(?([a-eA-E])\)\s*(.*)$", e.texto)
            if (m and atual._alt_atual == m.group(1).upper()
                    and not " ".join(atual.alternativas[atual._alt_atual]).strip()):
                if m.group(2):
                    atual.alternativas[atual._alt_atual] = [m.group(2).strip()]
                continue
            if m and m.lastindex and m.lastindex > 2 and m.group(1) is None:  # 2º formato do regex
                m = re.match(r"^\(?([a-eA-E])\)\s*(.*)$", e.texto)
            if m and _parece_alternativa(atual, m.group(1).upper()):
                letra = m.group(1).upper()
                atual._alt_atual = letra
                atual._pag_alt = e.pagina
                atual._x_alt = e.bbox[0]
                resto = (m.group(2) or "").strip()
                lado = re.match(r"^(.*?\S)\s{2,}\(?([B-E])[\)\.]?\s+(.*)$", m.group(2) or "")
                nxt = "ABCDE"["ABCDE".index(letra) + 1] if letra != "E" else None
                if lado and lado.group(2) == nxt:
                    atual.alternativas[letra] = [lado.group(1)]
                    atual.alternativas[nxt] = [lado.group(3)]
                    atual._alt_atual = nxt
                    continue
                atual.alternativas[letra] = [resto] if resto else []
            elif atual._alt_atual and e.pagina == atual._pag_alt and e.bbox[0] > atual._x_alt + 140 \
                    and e.coluna == -1 or (atual._alt_atual and e.pagina == atual._pag_alt
                                           and e.bbox[0] > atual._x_alt + 90 and perfil.nome == "FUVEST"):
                # quadro ao lado das alternativas ("Note e adote"): faz parte do enunciado
                atual.linhas.append(e.texto)
                atual.linhas_geo.append((e.bbox[0], e.coluna, e.pagina))
            elif atual._alt_atual:
                corrente = " ".join(atual.alternativas[atual._alt_atual]).rstrip()
                ultima = perfil.n_alternativas and atual._alt_atual == "ABCDE"[perfil.n_alternativas - 1]
                if ultima and corrente.endswith((".", "?", "!")) and not e.texto[:1].islower():
                    # depois do ponto final da última alternativa vem fonte/legenda de outra questão
                    atual.sobra_apos_ultima.append(e.texto)
                    continue
                atual.alternativas[atual._alt_atual].append(e.texto)
            else:
                atual.linhas.append(e.texto)
                atual.linhas_geo.append((e.bbox[0], e.coluna, e.pagina))
        else:  # imagem ou desenho
            if atual is None or atual.encerrada:
                continue
            atual.paginas.add(e.pagina)
            if atual._alt_atual:
                e.texto = f"alternativa:{atual._alt_atual}"
            atual.midias.append(e)
    for q in questoes:
        if perfil.nome == "ENEM" and perfil.n_alternativas and not q.alternativas \
                and len(q.linhas) == len(q.linhas_geo):
            _inferir_alternativas_por_recuo(q, perfil.n_alternativas)
    return questoes, textos_apoio


def _inferir_alternativas_por_recuo(q: QuestaoBruta, n: int) -> None:
    """Formato sem letra em texto (ENEM 2010: letras desenhadas). As alternativas são as últimas linhas,
    recuadas em relação ao enunciado; cada uma termina com ponto. Só aceita se der exatamente n grupos."""
    if len(q.linhas) < n + 1:
        return
    ultimo = q.linhas_geo[-1]
    base = min(g[0] for g in q.linhas_geo if g[1] == ultimo[1] and g[2] == ultimo[2])
    k = len(q.linhas)
    while k > 0 and q.linhas_geo[k - 1][0] >= base + 4 and q.linhas_geo[k - 1][1] == ultimo[1]:
        k -= 1
    cauda = q.linhas[k:]
    grupos: list[list[str]] = []
    for linha in cauda:
        if not grupos or grupos[-1][-1].rstrip().endswith((".", ";", "?", "!")):
            grupos.append([linha])
        else:
            grupos[-1].append(linha)
    if len(grupos) == n:
        q.alternativas = {"ABCDE"[i]: g for i, g in enumerate(grupos)}
        q.linhas = q.linhas[:k]
        q.linhas_geo = q.linhas_geo[:k]
        q.alertas.append("alternativas_inferidas_por_recuo")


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
    if "alternativas_inferidas_por_recuo" in q.alertas:
        score -= 0.2  # heurística de layout: não valida sozinha
    if q.tem_formula:
        alertas.append("formula_reconstruir")  # frações/índices empilhados: precisa da rota multimodal
        score -= 0.3
    if q.fonte_matematica:
        alertas.append("fonte_matematica")  # símbolos em fonte especial: conferir/reconstruir em LaTeX
        score -= 0.2
    if "ocr" in estrategias_paginas:
        alertas.append("pagina_sem_texto_requer_ocr")
        score -= 0.5
    textos_alt = [" ".join(v).strip() for v in q.alternativas.values()]
    if len(textos_alt) >= 3 and len(set(textos_alt)) == 1 and textos_alt[0]:
        alertas.append("alternativas_identicas")  # típico de alternativas em forma de gráfico
        score -= 0.5
    def _rotulo(t: str) -> bool:
        toks = t.split()
        nums = [x for x in toks if re.fullmatch(r"\d+([.,]\d+)?", x)]
        return (len(nums) >= 6 and len(nums) / max(1, len(toks)) > 0.6) or bool(
            re.search(r"\b(Tempo|tempo)\b.*\((min|s|h)\)", t))
    if sum(_rotulo(t) for t in textos_alt) >= 2:
        alertas.append("alternativa_parece_rotulo_de_grafico")
        score -= 0.5
    if any(re.search(r"(Disponível em|Acesso em|Acesso: em|https?://)", t) for t in textos_alt):
        alertas.append("alternativa_com_referencia_de_fonte")  # alternativas-imagem com crédito: texto não é a alternativa
        score -= 0.5
    import unicodedata as _ud
    ruins = sum(1 for t in textos_alt + q.linhas for ch in t
                if _ud.category(ch) in ("Cc", "Cn", "Co") and ch not in "\n\t" or "\u02b0" <= ch <= "\u02ff")
    if ruins:
        alertas.append("texto_codificacao_quebrada")
        score -= 0.6
    if len(textos_alt) == 5 and sum(bool(re.fullmatch(r"[\d\s,.;:+−\-–×/()]+", t)) and len(t.split()) >= 3
                                    for t in textos_alt) >= 3:
        alertas.append("possivel_fracao_ou_formula_linearizada")  # "16 2 9" = 16√2/9 ou fração empilhada
        score -= 0.3
    if len(textos_alt) == 5:
        conj = [set(t.lower().split()) for t in textos_alt]
        comuns = set.intersection(*conj) if all(conj) else set()
        if all(len(c) >= 3 for c in conj) and sum(c == conj[0] for c in conj) >= 3:  # permutações das mesmas palavras
            alertas.append("alternativas_em_tabela")  # mesmas palavras em ordens diferentes: tabela/quadro
            score -= 0.5
    texto_total = " ".join(q.linhas) + " " + " ".join(textos_alt)
    estranhos = len(re.findall(r"[£¢§¶ß¤¥¬†‡‰ƒ]", texto_total))
    if estranhos / max(1, len(texto_total)) > 0.02:
        alertas.append("texto_codificacao_quebrada")  # fonte sem mapa Unicode: exige OCR
        score -= 0.6
    if q.sobra_apos_ultima:
        alertas.append("texto_apos_ultima_alternativa_descartado")
    if any("�" in l for l in q.linhas):
        alertas.append("caracteres_corrompidos")
        score -= 0.2
    return max(0.0, round(score, 2)), alertas


def salvar_midias(q: QuestaoBruta, doc, dir_saida, prefixo: str) -> list[dict]:
    """Recorta cada imagem/desenho como PNG (preserva o vínculo com a questão)."""
    out = []
    for i, m in enumerate(q.midias):
        try:
            png = recortar_regiao(doc, m.pagina, m.bbox)
        except Exception:  # noqa: BLE001  (região degenerada / imagem corrompida)
            q.alertas.append("midia_falhou_recorte")
            continue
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
