# banco-questoes — v0.2

Pipeline de coleta, extração, estruturação, gabarito, classificação e auditoria de questões de vestibulares.

## Resultado da 1ª execução real (04/12/2026)

| | ENEM 2009–2025 | FUVEST 1ª fase 2005–2026 | Total |
|---|---|---|---|
| PDFs baixados (oficiais) | 112 (61 provas + gabaritos) | 40 | 152 (≈410 MB) |
| Questões extraídas | 5.633 | 1.518 | **7.151** |
| Validadas automaticamente | 3.189 | 1.108 | **4.297** |
| Pendentes (fórmula / layout incerto) | 440 | 122 | 562 |
| Revisão humana | 2.004 | 288 | 2.292 |
| Gabaritos oficiais associados | 4.315 | 1.510 | 5.825 |
| Figuras recortadas (PNG) | — | — | 3.340 |

Por que tantas em revisão no ENEM: 1.232 são de provas **sem gabarito oficial publicado** na página do Inep
(reaplicação/PPL 2010, 2012, 2015–2017, 2019 e ENEM 2010 regular, cujo gabarito só existe marcado no caderno).
O sistema não inventa resposta: sem gabarito oficial, a questão não é validada.

### Qualidade medida (não estimada)
1. **Benchmark independente — ENEM 2024 vs. dataset github.com/piresramon/gpt-4-enem (MIT):**
   - gabarito igual à referência em **121 de 121** pares não ambíguos (os 4 "erros" do relatório bruto vêm de um único
     pareamento ambíguo com alternativas-imagem);
   - figura detectada em 97,7% das questões que têm figura;
   - alternativas idênticas à referência em 85,6% dos pares; similaridade média das alternativas 0,994;
   - cobertura do pareamento 81% — limitada pela própria referência, que transcreve fórmulas por extenso
     ("fração, numerador…", "3,0 metros"), impossibilitando o pareamento automático de parte de Matemática/Natureza.
2. **Auditoria de consistência** (600 questões validadas sorteadas por banca, conferidas contra a camada de texto do PDF):
   - ENEM: **589/600 (98,2%)** sem alternativa trocada, cortada ou contaminada;
   - FUVEST: **553/600 (92,2%)** — os erros restantes são quadros "Note e adote" ao lado das alternativas e
     frações empilhadas. **Recomendação: revisão humana por amostragem da FUVEST antes de publicar.**

### Limitações conhecidas
- Fórmulas: frações empilhadas e radicais viram texto linear; essas questões são marcadas (`formula_reconstruir`,
  `fonte_matematica`, `possivel_fracao_ou_formula_linearizada`) e ficam pendentes para a rota multimodal (não implementada:
  exige chave de API e autorização de gasto).
- Fontes sem mapa Unicode (PPL antigos, FUVEST 2010/2012) → `texto_codificacao_quebrada` (precisa de OCR).
- FUVEST 2006 (PDF sem marcação de negrito), 2018 (gabarito em imagem), 2019/2021/2022 (prova não localizada) ficaram de fora.
- Unicamp: robots.txt proíbe todo o site (`Disallow: /`) → coleta automática não é permitida.
- Classificação pedagógica por IA não rodou (sem chave de API). A área do ENEM já sai pela regra do número da questão.
- **Direitos:** material coletado para uso interno. Publicar exige autorização/parecer (ver tabela `fonte`).

## Rodar
```bash
pip install -e ".[dev]"
docker compose up -d                                  # postgres + redis + minio
export BQ_CA_BUNDLE=$(python -m certifi)              # e acrescente config/certs/*.pem (intermediário do Inep)
python -m bq.cli descobrir --fonte inep_enem --anos 2009 2010 ... 2025
python -c "import sqlite3,json; from bq.collector.selecao_enem import selecionar,aplicar; db=sqlite3.connect('data/estado.sqlite3'); e=selecionar(db); aplicar(db,e); json.dump(e,open('data/selecao_enem.json','w'))"
python -m bq.cli baixar
python -m bq.lote_enem                                # gera data/jsonl/*.jsonl + data/resumo_lote_enem.json
python -m bq.lote_fuvest
python benchmark/comparar_referencia.py <ref.jsonl> 2024 "<prova>,<gabarito>,1" "<prova>,<gabarito>,2"
pytest -q                                             # 12 testes (BQ_TEST_DSN para incluir o PostgreSQL)
```
Banco pronto: `gunzip -c bq_dump.sql.gz | psql -d bq`.
