-- Banco de questões — esquema v1 (PostgreSQL 15+: usa UNIQUE NULLS NOT DISTINCT)
-- Arquivos (PDFs, imagens) ficam em object storage; aqui só chaves, hashes e metadados.
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- ---------------------------------------------------------------- fontes e direitos
CREATE TABLE fonte (
  id               text PRIMARY KEY,                 -- 'inep_enem', 'fuvest'...
  instituicao      text NOT NULL,
  url_oficial      text NOT NULL,
  licenca_declarada text,                            -- ex.: 'CC BY-ND 3.0 (rodapé gov.br)'
  situacao_juridica text NOT NULL DEFAULT 'nao_avaliada'
    CHECK (situacao_juridica IN ('nao_avaliada','uso_interno','autorizada','licenca_aberta','proibida')),
  pode_redistribuir boolean NOT NULL DEFAULT false,
  documento_autorizacao text,                        -- chave do PDF/email de autorização
  observacoes      text,
  atualizado_em    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE banca (
  id    serial PRIMARY KEY,
  sigla text UNIQUE NOT NULL,                        -- ENEM, FUVEST, UNICAMP...
  nome  text NOT NULL
);

-- ---------------------------------------------------------------- documentos e provas
CREATE TABLE documento (
  id            bigserial PRIMARY KEY,
  fonte_id      text NOT NULL REFERENCES fonte(id),
  url_origem    text NOT NULL,
  sha256        char(64) NOT NULL UNIQUE,            -- deduplicação de arquivos
  storage_key   text NOT NULL,                       -- s3://bucket/pdfs/ENEM/2023/<sha>.pdf
  tipo          text NOT NULL CHECK (tipo IN ('prova','gabarito','gabarito_definitivo','resolucao','outro')),
  bytes         bigint, paginas int,
  etag text, last_modified text,
  coletado_em   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON documento (fonte_id);

CREATE TABLE prova (
  id          bigserial PRIMARY KEY,
  banca_id    int NOT NULL REFERENCES banca(id),
  ano         smallint NOT NULL CHECK (ano BETWEEN 1960 AND 2100),
  edicao      text NOT NULL DEFAULT 'regular',        -- regular | reaplicacao_ppl | 2o_semestre...
  fase        text,                                   -- '1', '2', 'qualificacao_1'...
  dia         text,
  versao      text,                                   -- cor/caderno (Azul, Q, V1...)
  versao_canonica_id bigint REFERENCES prova(id),     -- outras cores apontam para a canônica
  documento_id bigint REFERENCES documento(id),
  n_questoes_esperado int,
  UNIQUE NULLS NOT DISTINCT (banca_id, ano, edicao, fase, dia, versao)
);

-- ---------------------------------------------------------------- taxonomia e habilidades
CREATE TABLE assunto (                                 -- árvore: área > disciplina > assunto > subassunto
  id        serial PRIMARY KEY,
  pai_id    int REFERENCES assunto(id),
  nivel     text NOT NULL CHECK (nivel IN ('area','disciplina','assunto','subassunto')),
  nome      text NOT NULL,
  caminho   text NOT NULL UNIQUE                       -- 'matematica/geometria/geometria_plana'
);
CREATE INDEX ON assunto (pai_id);

CREATE TABLE habilidade (
  codigo     text PRIMARY KEY,                         -- 'ENEM:MT:H21', 'BNCC:EM13MAT307'
  matriz     text NOT NULL,                            -- ENEM | BNCC | FUVEST...
  area       text,
  competencia text,
  descricao  text NOT NULL
);

-- ---------------------------------------------------------------- questões
CREATE TABLE texto_apoio (
  id        bigserial PRIMARY KEY,
  prova_id  bigint NOT NULL REFERENCES prova(id) ON DELETE CASCADE,
  rotulo    text,                                       -- 'Texto para as questões 3 a 5'
  conteudo  text NOT NULL,
  UNIQUE NULLS NOT DISTINCT (prova_id, rotulo)
);

CREATE TABLE questao (
  id               bigserial PRIMARY KEY,
  codigo           text NOT NULL UNIQUE,                -- ENEM-2023-1-azul-012-ingles
  prova_id         bigint NOT NULL REFERENCES prova(id),
  numero           smallint NOT NULL CHECK (numero > 0),
  idioma_variante  text,                                -- ingles | espanhol (ENEM 1–5)
  tipo             text NOT NULL CHECK (tipo IN ('multipla_escolha','multiplas_respostas','somatoria','certo_errado','discursiva')),
  enunciado        text NOT NULL,
  texto_apoio_id   bigint REFERENCES texto_apoio(id),
  pagina_origem    smallint NOT NULL,
  paginas          smallint[] NOT NULL DEFAULT '{}',
  formulas_latex   text[] NOT NULL DEFAULT '{}',
  metodo_extracao  text NOT NULL,
  confianca_extracao real NOT NULL CHECK (confianca_extracao BETWEEN 0 AND 1),
  pontuacao_qualidade real CHECK (pontuacao_qualidade BETWEEN 0 AND 100),
  alertas          text[] NOT NULL DEFAULT '{}',
  hash_conteudo    char(64) NOT NULL,                   -- normalizado: mesma questão em outra cor
  canonica_id      bigint REFERENCES questao(id),       -- duplicatas apontam para a canônica
  status           text NOT NULL DEFAULT 'pendente'
    CHECK (status IN ('pendente','revisao_humana','validada','aprovada','rejeitada')),
  criado_em        timestamptz NOT NULL DEFAULT now(),
  atualizado_em    timestamptz NOT NULL DEFAULT now(),
  UNIQUE NULLS NOT DISTINCT (prova_id, numero, idioma_variante)
);
CREATE INDEX ON questao (status);
CREATE INDEX ON questao (hash_conteudo);
CREATE INDEX questao_enunciado_trgm ON questao USING gin (enunciado gin_trgm_ops);  -- quase-duplicatas

CREATE TABLE alternativa (
  questao_id bigint NOT NULL REFERENCES questao(id) ON DELETE CASCADE,
  letra      text NOT NULL,                              -- A–E, 01/02/04 (somatória), C/E
  texto      text NOT NULL DEFAULT '',
  PRIMARY KEY (questao_id, letra)
);

CREATE TABLE midia (
  id          bigserial PRIMARY KEY,
  sha256      char(64) NOT NULL UNIQUE,
  storage_key text NOT NULL,
  largura int, altura int,
  descricao_alt text                                     -- texto alternativo (acessibilidade/busca)
);

CREATE TABLE questao_midia (
  questao_id  bigint NOT NULL REFERENCES questao(id) ON DELETE CASCADE,
  midia_id    bigint NOT NULL REFERENCES midia(id),
  papel       text NOT NULL DEFAULT 'enunciado',          -- enunciado | alternativa:A | texto_apoio
  ordem       smallint NOT NULL DEFAULT 1,
  pagina      smallint NOT NULL,
  bbox        real[4] NOT NULL,
  PRIMARY KEY (questao_id, midia_id, papel)
);

-- ---------------------------------------------------------------- gabaritos (com histórico)
CREATE TABLE gabarito (
  id           bigserial PRIMARY KEY,
  prova_id     bigint NOT NULL REFERENCES prova(id),
  numero       smallint NOT NULL,
  idioma_variante text,
  resposta     text,                                      -- NULL se anulada
  anulada      boolean NOT NULL DEFAULT false,
  definitivo   boolean NOT NULL DEFAULT false,            -- preliminar x definitivo (pós-recursos)
  documento_id bigint NOT NULL REFERENCES documento(id),  -- rastreabilidade obrigatória
  vigente      boolean NOT NULL DEFAULT true,
  registrado_em timestamptz NOT NULL DEFAULT now(),
  CHECK (anulada OR resposta IS NOT NULL)
);
CREATE UNIQUE INDEX gabarito_vigente_unico ON gabarito (prova_id, numero, coalesce(idioma_variante,'')) WHERE vigente;

-- ---------------------------------------------------------------- classificação (versionada)
CREATE TABLE classificacao (
  id            bigserial PRIMARY KEY,
  questao_id    bigint NOT NULL REFERENCES questao(id) ON DELETE CASCADE,
  assunto_id    int REFERENCES assunto(id),
  dificuldade   text CHECK (dificuldade IN ('facil','medio','dificil')),
  tipo_raciocinio text[] NOT NULL DEFAULT '{}',
  prerequisitos text[] NOT NULL DEFAULT '{}',
  confianca     real NOT NULL CHECK (confianca BETWEEN 0 AND 1),
  origem        text NOT NULL,                            -- 'modelo:claude-haiku-5-5@prompt_v1' | 'humano:<usuario>'
  vigente       boolean NOT NULL DEFAULT true,
  criado_em     timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX classificacao_vigente ON classificacao (questao_id) WHERE vigente;

CREATE TABLE classificacao_habilidade (
  classificacao_id bigint NOT NULL REFERENCES classificacao(id) ON DELETE CASCADE,
  habilidade      text NOT NULL REFERENCES habilidade(codigo),
  PRIMARY KEY (classificacao_id, habilidade)
);

-- ---------------------------------------------------------------- auditoria, revisão, custos
CREATE TABLE historico_alteracao (
  id         bigserial PRIMARY KEY,
  tabela     text NOT NULL,
  registro   text NOT NULL,
  campo      text,
  valor_antigo jsonb, valor_novo jsonb,
  autor      text NOT NULL,                               -- usuario ou 'pipeline@versao'
  motivo     text,
  em         timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE revisao (
  id          bigserial PRIMARY KEY,
  questao_id  bigint NOT NULL REFERENCES questao(id),
  motivo      text[] NOT NULL,
  prioridade  smallint NOT NULL DEFAULT 3,
  status      text NOT NULL DEFAULT 'aberta' CHECK (status IN ('aberta','em_andamento','resolvida','descartada')),
  revisor     text,
  criado_em   timestamptz NOT NULL DEFAULT now(),
  resolvido_em timestamptz
);
CREATE INDEX ON revisao (status, prioridade);

CREATE TABLE evento_processamento (
  id          bigserial PRIMARY KEY,
  etapa       text NOT NULL,                              -- coleta | extracao | gabarito | classificacao | auditoria
  nivel       text NOT NULL,
  documento_id bigint REFERENCES documento(id),
  questao_id  bigint REFERENCES questao(id),
  mensagem    text NOT NULL,
  dados       jsonb,
  em          timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON evento_processamento (etapa, em);

CREATE TABLE custo_api (
  id          bigserial PRIMARY KEY,
  provedor    text NOT NULL, modelo text NOT NULL, etapa text NOT NULL,
  questao_id  bigint REFERENCES questao(id),
  tokens_entrada int NOT NULL, tokens_saida int NOT NULL,
  custo_usd   numeric(12,6) NOT NULL,
  em          timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------- painel
CREATE VIEW painel AS
SELECT
  (SELECT count(*) FROM documento WHERE tipo='prova')                       AS pdfs_prova,
  (SELECT count(*) FROM questao)                                            AS questoes_extraidas,
  (SELECT count(*) FROM questao WHERE canonica_id IS NULL)                  AS questoes_unicas,
  (SELECT count(*) FROM questao WHERE status IN ('validada','aprovada'))    AS aprovadas,
  (SELECT count(*) FROM questao WHERE status IN ('pendente','revisao_humana')) AS pendentes,
  (SELECT round(100.0*count(*) FILTER (WHERE canonica_id IS NOT NULL)/nullif(count(*),0),2) FROM questao) AS taxa_duplicidade_pct,
  (SELECT round(sum(custo_usd)/nullif((SELECT count(*) FROM questao),0),6) FROM custo_api) AS custo_medio_usd_questao;

CREATE VIEW distribuicao_banca AS
SELECT b.sigla, p.ano, count(q.*) AS questoes,
       count(*) FILTER (WHERE q.status IN ('validada','aprovada')) AS aprovadas
FROM questao q JOIN prova p ON p.id=q.prova_id JOIN banca b ON b.id=p.banca_id
GROUP BY 1,2;

-- Regra de banco (defesa em profundidade): questão 'validada' de múltipla escolha precisa de
-- alternativas preenchidas (texto ou imagem) e de gabarito vigente (ou estar anulada).
CREATE FUNCTION checar_validacao() RETURNS trigger AS $$
DECLARE n int; g int;
BEGIN
  IF NEW.status IN ('validada','aprovada') AND NEW.tipo = 'multipla_escolha' THEN
    SELECT count(*) INTO n FROM alternativa a WHERE a.questao_id = NEW.id
      AND (length(trim(a.texto)) > 0 OR EXISTS (SELECT 1 FROM questao_midia m
           WHERE m.questao_id = NEW.id AND m.papel = 'alternativa:' || a.letra));
    SELECT count(*) INTO g FROM gabarito
      WHERE prova_id = NEW.prova_id AND numero = NEW.numero
        AND coalesce(idioma_variante,'') = coalesce(NEW.idioma_variante,'') AND vigente;
    IF n < 2 OR g = 0 THEN
      RAISE EXCEPTION 'questao % nao pode ser %: % alternativas preenchidas, % gabaritos vigentes',
        NEW.codigo, NEW.status, n, g;
    END IF;
  END IF;
  RETURN NEW;
END $$ LANGUAGE plpgsql;

CREATE TRIGGER trg_checar_validacao BEFORE UPDATE OF status ON questao
  FOR EACH ROW EXECUTE FUNCTION checar_validacao();
