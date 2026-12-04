"""Classificação pedagógica.

Camadas (da mais barata e confiável para a mais cara):
 1. Regras determinísticas — ex.: no ENEM a área sai do número da questão e do ano.
 2. Modelo de linguagem barato (provedor trocável) com saída JSON restrita à taxonomia.
 3. Segunda opinião de OUTRO provedor só quando a confiança é baixa ou as regras discordam.
 4. Revisão humana quando os dois modelos discordam ou a confiança continua baixa.

Nenhuma chamada de API é feita sem chave configurada; sem chave, o classificador devolve só
o resultado das regras e marca o restante como pendente.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import yaml

from ..models import Classificacao, Dificuldade, Questao

TAXONOMIA = yaml.safe_load((Path(__file__).parent / "taxonomia.yaml").read_text(encoding="utf-8"))


# ----------------------------------------------------------------- 1. regras
def area_enem(ano: int, numero: int) -> str | None:
    """Ordem das áreas no ENEM (formato de 180 questões, a partir de 2009).
    2009–2016: 1–45 CH, 46–90 CN | 91–135 LC, 136–180 MT
    2017+:     1–45 LC, 46–90 CH | 91–135 CN, 136–180 MT
    Confirme a ordem no próprio caderno antes de confiar (ex.: edições de reaplicação)."""
    if ano < 2009 or not 1 <= numero <= 180:
        return None
    if ano <= 2016:
        ordem = ["ciencias_humanas", "ciencias_da_natureza", "linguagens", "matematica"]
    else:
        ordem = ["linguagens", "ciencias_humanas", "ciencias_da_natureza", "matematica"]
    return ordem[(numero - 1) // 45]


# ----------------------------------------------------------------- 2. provedores
class Provedor(Protocol):
    nome: str
    def completar_json(self, sistema: str, usuario: str, imagens: list[bytes] | None = None) -> tuple[dict, int, int]:
        """Devolve (json, tokens_entrada, tokens_saida)."""


@dataclass
class Precos:
    entrada_por_mtok: float
    saida_por_mtok: float

    def custo(self, tin: int, tout: int) -> float:
        return tin / 1e6 * self.entrada_por_mtok + tout / 1e6 * self.saida_por_mtok


class ProvedorAnthropic:
    """Usa o SDK oficial; nome do modelo e preços vêm de configuração (não fixos no código)."""
    def __init__(self, modelo: str = "claude-haiku-5-5"):
        import anthropic  # instalado só se for usar
        self.cli = anthropic.Anthropic()  # lê ANTHROPIC_API_KEY
        self.modelo = modelo
        self.nome = f"anthropic:{modelo}"

    def completar_json(self, sistema, usuario, imagens=None):
        import base64
        conteudo = [{"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                  "data": base64.b64encode(i).decode()}} for i in (imagens or [])]
        conteudo.append({"type": "text", "text": usuario})
        r = self.cli.messages.create(
            model=self.modelo, max_tokens=800,
            system=[{"type": "text", "text": sistema, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": conteudo}],
        )
        txt = "".join(b.text for b in r.content if b.type == "text")
        return _json_de(txt), r.usage.input_tokens, r.usage.output_tokens


class ProvedorGemini:
    def __init__(self, modelo: str = "gemini-3.1-flash-lite"):
        from google import genai
        self.cli = genai.Client()  # lê GEMINI_API_KEY
        self.modelo = modelo
        self.nome = f"google:{modelo}"

    def completar_json(self, sistema, usuario, imagens=None):
        from google.genai import types
        partes = [types.Part.from_bytes(data=i, mime_type="image/png") for i in (imagens or [])] + [usuario]
        r = self.cli.models.generate_content(
            model=self.modelo, contents=partes,
            config=types.GenerateContentConfig(system_instruction=sistema, response_mime_type="application/json"),
        )
        u = r.usage_metadata
        return _json_de(r.text), u.prompt_token_count, u.candidates_token_count


def _json_de(txt: str) -> dict:
    txt = txt.strip()
    if txt.startswith("```"):
        txt = txt.split("\n", 1)[1].rsplit("```", 1)[0]
    return json.loads(txt[txt.find("{"): txt.rfind("}") + 1])


# ----------------------------------------------------------------- prompt
def _caminhos_validos() -> list[str]:
    out = []
    def rec(no, pref):
        for k, v in (no or {}).items():
            c = f"{pref}/{k}" if pref else k
            out.append(c)
            if isinstance(v, dict):
                rec(v, c)
            elif isinstance(v, list):
                out.extend(f"{c}/{s}" for s in v)
    rec(TAXONOMIA["taxonomia"], "")
    return out


CAMINHOS = set(_caminhos_validos())

SISTEMA = """Você classifica questões de vestibulares brasileiros. Responda SOMENTE com JSON:
{"caminho": "<um caminho da lista>", "habilidades": ["ENEM:<AREA>:H<n>"], "dificuldade": "facil|medio|dificil",
 "tipo_raciocinio": ["..."], "prerequisitos": ["..."], "confianca": 0.0-1.0, "justificativa": "<1 frase>"}
Regras:
- "caminho" deve ser exatamente um item da lista abaixo (o mais específico possível).
- Dificuldade: considere número de etapas, abstração, conhecimentos prévios e leitura exigida;
  NUNCA use apenas o tamanho do enunciado.
- Se a questão depende de uma imagem que você não vê, diga isso na justificativa e use confianca <= 0.5.
- Não invente habilidades; se não tiver certeza, deixe a lista vazia.
Lista de caminhos válidos:
""" + "\n".join(sorted(CAMINHOS))


def montar_usuario(q: Questao) -> str:
    alts = "\n".join(f"{a.letra}) {a.texto}" for a in q.alternativas)
    apoio = f"Texto de apoio:\n{q.texto_apoio}\n\n" if q.texto_apoio else ""
    figs = f"[A questão contém {len(q.imagens)} figura(s).]\n" if q.imagens else ""
    return f"{q.banca} {q.ano}, questão {q.numero}.\n{apoio}{figs}Enunciado:\n{q.enunciado}\n\nAlternativas:\n{alts}"


# ----------------------------------------------------------------- orquestração
LIMIAR_CONFIANCA = 0.75


def classificar(q: Questao, principal: Provedor | None = None, segundo: Provedor | None = None,
                registrar_custo=None) -> Classificacao:
    c = Classificacao()
    area_regra = area_enem(q.ano, q.numero) if q.banca == "ENEM" else None
    if area_regra:
        c.area = area_regra
        c.confianca = 0.3  # área sozinha não basta para validar
    if principal is None:
        c.divergencias.append("sem_provedor_configurado")
        return c

    r1 = _chamar(principal, q, registrar_custo)
    _aplicar(c, r1, principal.nome)
    if area_regra and c.area and not str(r1.get("caminho", "")).startswith(area_regra):
        c.divergencias.append(f"area_regra={area_regra} modelo={r1.get('caminho')}")
        c.confianca = min(c.confianca, 0.5)
    if r1.get("caminho") not in CAMINHOS:
        c.divergencias.append(f"caminho_fora_da_taxonomia:{r1.get('caminho')}")
        c.confianca = min(c.confianca, 0.3)

    if c.confianca < LIMIAR_CONFIANCA and segundo is not None:
        r2 = _chamar(segundo, q, registrar_custo)
        if r2.get("caminho") == r1.get("caminho"):
            media = (float(r1.get("confianca", 0)) + float(r2.get("confianca", 0))) / 2
            c.confianca = min(0.9, media + 0.15)  # concordância entre provedores independentes
            c.modelo += f"+{segundo.nome}"
        else:
            c.divergencias.append(f"modelos_divergem:{r1.get('caminho')}|{r2.get('caminho')}")
            c.confianca = min(c.confianca, 0.4)
    return c


def _chamar(p: Provedor, q: Questao, registrar_custo) -> dict:
    try:
        r, tin, tout = p.completar_json(SISTEMA, montar_usuario(q))
    except Exception as e:  # noqa: BLE001
        return {"erro": str(e), "confianca": 0}
    if registrar_custo:
        registrar_custo(p.nome, q.id, tin, tout)
    return r


def _aplicar(c: Classificacao, r: dict, modelo: str) -> None:
    partes = str(r.get("caminho", "")).split("/")
    nomes = ["area", "disciplina", "assunto", "subassunto"]
    for nome, val in zip(nomes, partes):
        setattr(c, nome, val)
    c.habilidades = [h for h in r.get("habilidades", []) if isinstance(h, str) and h.startswith("ENEM:")]
    d = r.get("dificuldade")
    c.dificuldade = Dificuldade(d) if d in ("facil", "medio", "dificil") else None
    c.tipo_raciocinio = list(r.get("tipo_raciocinio", []))[:5]
    c.prerequisitos = list(r.get("prerequisitos", []))[:8]
    c.confianca = float(r.get("confianca", 0))
    c.modelo = modelo


def provedores_do_ambiente() -> tuple[Provedor | None, Provedor | None]:
    p1 = ProvedorAnthropic(os.getenv("BQ_MODELO_PRINCIPAL", "claude-haiku-5-5")) if os.getenv("ANTHROPIC_API_KEY") else None
    p2 = ProvedorGemini(os.getenv("BQ_MODELO_SEGUNDO", "gemini-3.1-flash-lite")) if os.getenv("GEMINI_API_KEY") else None
    if p1 is None and p2 is not None:
        p1, p2 = p2, None
    return p1, p2
