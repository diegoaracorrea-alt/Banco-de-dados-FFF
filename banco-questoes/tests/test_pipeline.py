import os

import pytest

from bq.answers.gabarito import Gabarito, associar, ler_gabarito_pdf
from bq.classify.classificador import CAMINHOS, area_enem, classificar
from bq.collector.fontes import fuvest, inep_enem
from bq.collector.store import validar_pdf
from bq.extract.pipeline import extrair_prova
from bq.models import Alternativa, Questao, StatusValidacao
from bq.quality.auditoria import auditar

# ---------------------------------------------------------------- coleta (HTML com URLs reais do INEP/FUVEST)
HTML_INEP = """<table>
<tr><td>1º Dia - Caderno 1 - Azul</td>
<td><a href="https://download.inep.gov.br/educacao_basica/enem/provas/2018/2018_PV_impresso_D1_CD1.pdf">Prova</a></td>
<td><a href="https://download.inep.gov.br/educacao_basica/enem/gabaritos/2018/GAB_ENEM_2018_DIA_1_AZUL.pdf">Gabarito</a></td></tr>
<tr><td>1º Dia - Caderno 1 - Azul (Ampliada)</td>
<td><a href="https://download.inep.gov.br/educacao_basica/enem/provas/2018/1DIA_AMPLIADA_01_AZUL_BAIXA.pdf">Prova</a></td></tr>
<tr><td>2º Dia - Caderno 17 - Amarelo - Reaplicação/PPL</td>
<td><a href="https://download.inep.gov.br/educacao_basica/enem/provas/2018/2018_PV_reaplicacao_PPL_D2_CD17.pdf">Prova</a></td></tr>
<tr><td><a href="/inep/pt-br/outra-pagina">não é pdf</a></td></tr>
</table>"""


def test_descoberta_inep():
    docs = inep_enem(HTML_INEP, 2018, "https://www.gov.br/inep/x/2018")
    assert len(docs) == 4
    prova, gab, ampl, ppl = docs
    assert (prova.tipo_doc, prova.dia, prova.caderno) == ("prova", "1", "1-AZUL")
    assert gab.tipo_doc == "gabarito" and gab.dia == "1" and gab.extra["cor"] == "AZUL"
    assert ampl.extra["variante"] == "AMPLIADA"
    assert ppl.fase == "reaplicacao_ppl" and ppl.dia == "2" and ppl.caderno.startswith("17")


def test_descoberta_fuvest():
    html = """<ul><li>Prova 1º Dia <a href="/wp-content/uploads/fuvest_1999_prova_primeira_fase_dia_1.pdf">PDF</a></li>
    <li>Gabarito <a href="/wp-content/uploads/fuvest_1999_1fase_gab_1.pdf">PDF</a></li>
    <li>Manual <a href="/wp-content/uploads/fuvest_1999_manual.pdf">PDF</a></li></ul>"""
    docs = fuvest(html, 1999, "https://www.fuvest.br/acervo-vestibular-1999/")
    assert [d.tipo_doc for d in docs] == ["prova", "gabarito", "outro"]
    assert docs[0].fase == "1" and docs[0].dia == "1"
    assert docs[0].url == "https://www.fuvest.br/wp-content/uploads/fuvest_1999_prova_primeira_fase_dia_1.pdf"


def test_integridade_pdf(tmp_path, pdf_prova):
    assert validar_pdf(pdf_prova)[0]
    falso = tmp_path / "falso.pdf"
    falso.write_text("<html>erro 404</html>")
    assert validar_pdf(falso) == (False, 0, "cabecalho_nao_pdf")
    truncado = tmp_path / "trunc.pdf"
    truncado.write_bytes(pdf_prova.read_bytes()[:600])
    assert not validar_pdf(truncado)[0]


# ---------------------------------------------------------------- extração (fixture sintética)
def test_segmentacao_duas_colunas_e_gabarito(tmp_path, pdf_prova, pdf_gabarito):
    gab = ler_gabarito_pdf(str(pdf_gabarito), ano=2099, dia="1", versao="azul")
    assert gab.respostas["2"] == "C" and "3" in gab.anuladas
    qs, resumo = extrair_prova(str(pdf_prova), banca="ENEM", instituicao="Inep", ano=2099,
                               prova="fixture", dia="1", versao="azul", gabarito=gab, dir_midias=tmp_path / "m")
    assert [q.numero for q in qs] == list(range(1, 9)), resumo
    for q in qs:
        assert [a.letra for a in q.alternativas] == list("ABCDE")
        assert f"alternativa e da questão {q.numero}" in q.alternativas[4].texto
        assert "CADERNO 1" not in q.enunciado  # cabeçalho removido
    q3 = qs[2]
    assert q3.anulada and q3.gabarito is None
    assert len(q3.imagens) == 1 and q3.imagens[0].pagina == 2
    assert "pagina_com_formulas_ou_graficos" not in q3.alertas or q3.status_validacao != StatusValidacao.VALIDADA
    assert qs[1].gabarito == "C" and qs[1].status_validacao == StatusValidacao.VALIDADA


def test_gabarito_de_outra_versao_nao_associa(tmp_path, pdf_prova, pdf_gabarito):
    gab = ler_gabarito_pdf(str(pdf_gabarito), ano=2099, dia="1", versao="amarelo")
    qs, _ = extrair_prova(str(pdf_prova), banca="ENEM", instituicao="Inep", ano=2099,
                          prova="fixture", dia="1", versao="azul", gabarito=gab, dir_midias=tmp_path / "m")
    assert all(q.gabarito is None for q in qs)
    assert all("gabarito_versao_incompativel" in q.alertas for q in qs)
    assert all(q.status_validacao != StatusValidacao.VALIDADA for q in qs)


def test_conflito_de_gabarito_bloqueia():
    g = Gabarito(2099, "1", "azul")
    from bq.answers.gabarito import _registrar
    _registrar(g, 7, ["A"], False)
    _registrar(g, 7, ["B"], False)

    class Q:
        numero, idioma = 7, None
    a = associar([Q()], g, 2099, "1", "azul")[0]
    assert a.gabarito is None and a.motivo == "conflito"


# ---------------------------------------------------------------- esquema
def test_nao_valida_questao_incompleta():
    base = dict(id="x", banca="ENEM", instituicao="Inep", ano=2020, prova="p", numero=1, enunciado="Enunciado suficientemente longo.",
                pagina_origem=1, fonte_pdf="f", hash_documento="h")
    with pytest.raises(ValueError):
        Questao(**base, alternativas=[Alternativa(letra=l, texto=l) for l in "ABCD"], gabarito="A",
                status_validacao=StatusValidacao.VALIDADA)
    with pytest.raises(ValueError):
        Questao(**base, alternativas=[Alternativa(letra=l, texto=l) for l in "ABCDE"], gabarito=None,
                status_validacao=StatusValidacao.VALIDADA)
    ok = Questao(**base, alternativas=[Alternativa(letra=l, texto=l) for l in "ABCDE"], gabarito="B",
                 status_validacao=StatusValidacao.VALIDADA)
    assert ok.problemas_estruturais() == []


# ---------------------------------------------------------------- classificação e auditoria
def test_area_enem_por_numero():
    assert area_enem(2023, 1) == "linguagens" and area_enem(2023, 60) == "ciencias_humanas"
    assert area_enem(2023, 100) == "ciencias_da_natureza" and area_enem(2023, 180) == "matematica"
    assert area_enem(2015, 1) == "ciencias_humanas" and area_enem(2015, 100) == "linguagens"
    assert area_enem(2005, 10) is None
    assert "matematica/matematica/geometria_plana/areas" in CAMINHOS


def test_classificador_sem_chave_nao_inventa():
    q = Questao(id="x", banca="ENEM", instituicao="Inep", ano=2023, prova="p", numero=150, enunciado="...",
                pagina_origem=1, fonte_pdf="f", hash_documento="h")
    c = classificar(q, principal=None)
    assert c.area == "matematica" and c.assunto is None and "sem_provedor_configurado" in c.divergencias


def test_classificador_divergencia_vai_para_revisao():
    class Fake:
        def __init__(self, nome, caminho, conf):
            self.nome, self.caminho, self.conf = nome, caminho, conf
        def completar_json(self, s, u, imagens=None):
            return {"caminho": self.caminho, "confianca": self.conf, "dificuldade": "medio"}, 1000, 100
    q = Questao(id="x", banca="ENEM", instituicao="Inep", ano=2023, prova="p", numero=150, enunciado="...",
                pagina_origem=1, fonte_pdf="f", hash_documento="h")
    c = classificar(q, Fake("a", "matematica/matematica/funcoes", 0.6), Fake("b", "matematica/matematica/algebra", 0.9))
    assert c.confianca <= 0.4 and any("modelos_divergem" in d for d in c.divergencias)
    c2 = classificar(q, Fake("a", "matematica/matematica/funcoes", 0.6), Fake("b", "matematica/matematica/funcoes", 0.7))
    assert c2.confianca >= 0.75 and c2.assunto == "funcoes"


def test_auditoria_detecta_duplicata_e_figura_ausente(tmp_path, pdf_prova):
    qs, _ = extrair_prova(str(pdf_prova), banca="ENEM", instituicao="Inep", ano=2099, prova="fixture",
                          dir_midias=tmp_path / "m")
    dup = qs[0].model_copy(update={"id": "copia"})
    sem_fig = qs[1].model_copy(update={"id": "semfig", "enunciado": "Observe o gráfico abaixo e responda."})
    rel = auditar(qs + [dup, sem_fig])
    assert [qs[0].id, "copia"] in rel["grupos_duplicados"]
    assert "midia_ausente_suspeita" in rel["por_questao"]["semfig"]["alertas"]
    assert rel["por_questao"][qs[0].id]["nota"] < 100  # sem gabarito => penalizada


# ---------------------------------------------------------------- banco (só roda com BQ_TEST_DSN)
@pytest.mark.skipif(not os.getenv("BQ_TEST_DSN"), reason="defina BQ_TEST_DSN para testar com PostgreSQL")
def test_carga_postgres(tmp_path, pdf_prova, pdf_gabarito):
    import psycopg
    from bq.db.carregador import carregar
    dsn = os.environ["BQ_TEST_DSN"]
    with psycopg.connect(dsn, autocommit=True) as con:
        con.execute("INSERT INTO fonte (id,instituicao,url_oficial) VALUES ('fixture','Fixture','local') ON CONFLICT DO NOTHING")
    gab = ler_gabarito_pdf(str(pdf_gabarito), ano=2099, dia="1", versao="azul")
    qs, _ = extrair_prova(str(pdf_prova), banca="ENEM", instituicao="Inep", ano=2099, prova="fixture",
                          dia="1", versao="azul", gabarito=gab, dir_midias=tmp_path / "m")
    r = carregar(dsn, qs, fonte_id="fixture", url_origem="local://prova.pdf", storage_key="pdfs/x.pdf",
                 gabarito_doc={"url": "local://gab.pdf", "sha256": "f" * 64, "storage_key": "pdfs/g.pdf"}, dia="1")
    assert r["inseridas"] == 8
    r2 = carregar(dsn, qs, fonte_id="fixture", url_origem="local://prova.pdf", storage_key="pdfs/x.pdf",
                  gabarito_doc={"url": "local://gab.pdf", "sha256": "f" * 64, "storage_key": "pdfs/g.pdf"}, dia="1")
    assert r2["inseridas"] == 8  # idempotente
    with psycopg.connect(dsn) as con:
        n, val = con.execute("SELECT count(*), count(*) FILTER (WHERE status='validada') FROM questao WHERE codigo LIKE 'ENEM-2099%'").fetchone()
        assert n == 8 and val >= 6
        # o gatilho impede validar questão sem gabarito vigente
        con.execute("DELETE FROM gabarito WHERE numero=2")
        with pytest.raises(psycopg.errors.RaiseException):
            con.execute("UPDATE questao SET status='pendente' WHERE codigo LIKE 'ENEM-2099%-002'")
            con.execute("UPDATE questao SET status='validada' WHERE codigo LIKE 'ENEM-2099%-002'")
