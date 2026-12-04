# banco-questoes — v0.1

Pipeline de coleta, extração, estruturação, gabarito, classificação e auditoria de questões de vestibulares.

## O que já funciona (testado)
| Módulo | Situação | Como foi testado |
|---|---|---|
| Catálogo de fontes (`config/sources.yaml`) | 14 bancas mapeadas, 2 com coleta implementada (INEP/ENEM e FUVEST) | URLs encontradas em pesquisa web em 04/12/2026 |
| Coletor (`bq.collector`) | robots.txt, limite por host, novas tentativas com backoff, retomada (.part + Range), dedup por SHA-256, verificação de PDF, log em SQLite, execução incremental | servidor HTTP local: 4 URLs → 2 ok (1 arquivo, dedup), 1 inválido, 1 bloqueado por robots |
| Extrator (`bq.extract`) | PyMuPDF: colunas, cabeçalho/rodapé, questões, alternativas, textos de apoio compartilhados, ENEM inglês/espanhol, recorte de imagens e gráficos vetoriais, diagnóstico por página (texto/VLM/OCR) | **só com PDF sintético** — falta benchmark com provas reais |
| Gabarito (`bq.answers`) | leitura por linhas da tabela, anuladas, conflitos, bloqueio por versão diferente | PDF sintético |
| Esquema (`bq.models`) | Pydantic: impede `validada` com alternativas/gabarito faltando | testes unitários |
| Classificador (`bq.classify`) | regras ENEM (área pelo número), provedor trocável (Anthropic/Gemini), segunda opinião, revisão humana | modelos falsos (sem chave de API configurada) |
| Auditoria (`bq.quality`) | nota 0–100 com penalidades explícitas, duplicatas, figura ausente, OCR suspeito | testes unitários |
| Banco (`sql/`) | PostgreSQL 16: 18 tabelas, gatilho que bloqueia validação sem gabarito, histórico, custos, painel | carga real em PostgreSQL 16, idempotente |

`pytest`: 12 testes passando (incluindo PostgreSQL com `BQ_TEST_DSN`).

## Rodar
```bash
pip install -e ".[dev]"
docker compose up -d            # postgres + redis + minio
export BQ_TEST_DSN=postgresql://bq:bq@localhost/bq && pytest -q

python -m bq.cli descobrir --fonte inep_enem --anos 2023 2024
python -m bq.cli baixar --limite 10
python -m bq.cli extrair data/pdfs/ENEM/2023/<sha>.pdf --banca ENEM --ano 2023 --dia 1 --versao azul \
       --gabarito data/pdfs/ENEM/2023/<sha_gab>.pdf --idiomas-1a5 --saida out/enem2023d1.jsonl
python -m bq.cli auditar out/enem2023d1.jsonl
python -m bq.cli carregar out/enem2023d1.jsonl --dsn $BQ_TEST_DSN --fonte inep_enem --url <url-oficial>
python benchmark/rodar_benchmark.py benchmark/manifesto.yaml
```
Classificação por IA: defina `ANTHROPIC_API_KEY` e/ou `GEMINI_API_KEY` (nenhum gasto acontece sem chave).

## Limitações conhecidas (v0.1)
- Sem benchmark em PDF real ainda: os números de precisão **não existem** até rodar `benchmark/`.
- Rota VLM/OCR só marca a questão (`+vlm_pendente`); a chamada multimodal para LaTeX/estrutura é a próxima etapa.
- Questões discursivas, somatória (UFSC/UEM) e Certo/Errado (Cebraspe) têm tipo no esquema, mas não têm perfil de segmentação.
- Parecer jurídico pendente para qualquer redistribuição (ver `situacao_juridica` na tabela `fonte`).
