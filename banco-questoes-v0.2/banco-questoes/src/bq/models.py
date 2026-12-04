"""Esquema canônico de questão (Pydantic v2).

Regra central: uma questão só pode ter status VALIDADA se passar em todas as
checagens estruturais. Questões incompletas ficam PENDENTE ou REVISAO_HUMANA,
nunca são "promovidas" silenciosamente.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, field_validator, model_validator


class TipoQuestao(str, Enum):
    MULTIPLA_ESCOLHA = "multipla_escolha"        # uma correta (ENEM, FUVEST 1ª fase)
    MULTIPLAS_RESPOSTAS = "multiplas_respostas"  # mais de uma correta
    SOMATORIA = "somatoria"                      # 01, 02, 04, 08... (UFSC, UEM, UEPG)
    CERTO_ERRADO = "certo_errado"                # Cebraspe / PAS-UnB
    DISCURSIVA = "discursiva"                    # 2ª fase FUVEST, Unicamp, UERJ


class StatusValidacao(str, Enum):
    PENDENTE = "pendente"              # recém-extraída
    REVISAO_HUMANA = "revisao_humana"  # baixa confiança ou inconsistência
    VALIDADA = "validada"              # passou em todas as regras automáticas
    APROVADA = "aprovada"              # validada + conferida por humano
    REJEITADA = "rejeitada"


class Dificuldade(str, Enum):
    FACIL = "facil"
    MEDIO = "medio"
    DIFICIL = "dificil"


LETRAS = ["A", "B", "C", "D", "E"]


class Alternativa(BaseModel):
    letra: str
    texto: str = ""
    imagens: list[str] = Field(default_factory=list)  # ids de mídia

    @field_validator("letra")
    @classmethod
    def _letra(cls, v: str) -> str:
        v = v.strip().upper()
        if not re.fullmatch(r"[A-E]|0[1-9]|[1-6][0-9]", v):
            raise ValueError(f"letra/código inválido: {v}")
        return v

    @property
    def vazia(self) -> bool:
        return not self.texto.strip() and not self.imagens


class Midia(BaseModel):
    id: str
    pagina: int
    bbox: tuple[float, float, float, float]
    sha256: str
    caminho: str  # chave no object storage
    largura: int = 0
    altura: int = 0
    papel: str = "enunciado"  # enunciado | alternativa | texto_apoio


class Classificacao(BaseModel):
    area: Optional[str] = None
    disciplina: Optional[str] = None
    assunto: Optional[str] = None
    subassunto: Optional[str] = None
    habilidades: list[str] = Field(default_factory=list)      # ex.: ENEM:MT:H21, BNCC:EM13MAT307
    competencias: list[str] = Field(default_factory=list)
    dificuldade: Optional[Dificuldade] = None
    tipo_raciocinio: list[str] = Field(default_factory=list)
    prerequisitos: list[str] = Field(default_factory=list)
    confianca: float = 0.0
    modelo: Optional[str] = None
    divergencias: list[str] = Field(default_factory=list)


class Questao(BaseModel):
    id: str
    banca: str
    instituicao: str
    ano: int = Field(ge=1960, le=2100)
    prova: str                      # ex.: "ENEM 2023 — 1º dia — Caderno Azul"
    versao_caderno: Optional[str] = None
    numero: int = Field(ge=1)
    tipo: TipoQuestao = TipoQuestao.MULTIPLA_ESCOLHA
    enunciado: str = ""
    texto_apoio: Optional[str] = None
    texto_apoio_id: Optional[str] = None  # compartilhado entre questões ("Texto para as questões 3 a 5")
    alternativas: list[Alternativa] = Field(default_factory=list)
    gabarito: Optional[str] = None
    anulada: bool = False
    imagens: list[Midia] = Field(default_factory=list)
    formulas: list[str] = Field(default_factory=list)   # LaTeX
    pagina_origem: int = Field(ge=1)
    paginas: list[int] = Field(default_factory=list)
    fonte_pdf: str
    hash_documento: str
    fonte_gabarito: Optional[str] = None     # URL/caminho do PDF de gabarito usado
    hash_gabarito: Optional[str] = None
    metodo_extracao: str = "pymupdf_texto"
    confianca_extracao: float = Field(ge=0.0, le=1.0, default=0.0)
    alertas: list[str] = Field(default_factory=list)
    classificacao: Optional[Classificacao] = None
    status_validacao: StatusValidacao = StatusValidacao.PENDENTE

    # ---------- utilidades ----------
    def hash_conteudo(self) -> str:
        """Hash do conteúdo normalizado: detecta a mesma questão em cadernos de cores diferentes."""
        partes = [normalizar(self.enunciado)] + sorted(normalizar(a.texto) for a in self.alternativas)
        return hashlib.sha256("\n".join(partes).encode()).hexdigest()

    def problemas_estruturais(self, n_alternativas_esperado: int | None = 5) -> list[str]:
        p: list[str] = []
        if len(self.enunciado.strip()) < 15 and not self.imagens:
            p.append("enunciado_vazio_ou_curto")
        if self.tipo == TipoQuestao.MULTIPLA_ESCOLHA:
            letras = [a.letra for a in self.alternativas]
            if n_alternativas_esperado and len(letras) != n_alternativas_esperado:
                p.append(f"alternativas_{len(letras)}_de_{n_alternativas_esperado}")
            if letras != LETRAS[: len(letras)]:
                p.append("alternativas_fora_de_ordem")
            if any(a.vazia for a in self.alternativas):
                p.append("alternativa_vazia")
            if not self.anulada:
                if self.gabarito is None:
                    p.append("sem_gabarito")
                elif self.gabarito not in letras:
                    p.append("gabarito_incompativel")
        if "�" in self.enunciado or any("�" in a.texto for a in self.alternativas):
            p.append("caractere_corrompido")
        return p

    @model_validator(mode="after")
    def _impedir_validacao_indevida(self) -> "Questao":
        if self.status_validacao in (StatusValidacao.VALIDADA, StatusValidacao.APROVADA):
            probs = self.problemas_estruturais()
            if probs:
                raise ValueError(
                    f"Questão {self.id} não pode ser {self.status_validacao.value}: {probs}"
                )
        return self


def normalizar(t: str) -> str:
    t = unicodedata.normalize("NFKC", t or "").lower()
    t = re.sub(r"\s+", " ", t)
    return t.strip()
