-- Gerado a partir de config/sources.yaml
INSERT INTO fonte (id,instituicao,url_oficial,licenca_declarada,observacoes) VALUES
  ('inep_enem','Inep — Exame Nacional do Ensino Médio','https://www.gov.br/inep/pt-br/areas-de-atuacao/avaliacao-e-exames-educacionais/enem/provas-e-gabaritos','Rodapé do portal gov.br: CC BY-ND 3.0 (conteúdo do site)','CC BY-ND proíbe obras derivadas: reestruturar/recortar questões pode ser considerado derivação. Os cadernos também contêm textos, imagens e charges de terceiros com direitos próprios. Exige parecer jurídico antes de redistribuir. Coletar e armazenar para análise interna é o uso de menor risco.'),
  ('fuvest','USP — Fundação Universitária para o Vestibular','https://www.fuvest.br/acervo-vestibular-{ano}/','Nenhum aviso de licença na página do acervo','Sem licença declarada = todos os direitos reservados por padrão. Pedir autorização formal.'),
  ('comvest_unicamp','Unicamp — Comvest','https://www.comvest.unicamp.br/','A Comvest mantém FAQ sobre reprodução de questões (não pôde ser lido automaticamente)','Ler o FAQ manualmente e solicitar autorização. Não coletar páginas bloqueadas por robots.'),
  ('vunesp_unesp','Unesp — Fundação Vunesp','https://www.vunesp.com.br/ (Editais e Documentos)',NULL,'Conteúdo atrás de login não deve ser coletado. Verificar termos de uso.'),
  ('uerj','UERJ — Vestibular Estadual','https://www.vestibular.uerj.br/',NULL,NULL),
  ('ita','Instituto Tecnológico de Aeronáutica','https://www.vestibular.ita.br/',NULL,'Muitas fórmulas e figuras: exigirá rota VLM/OCR de fórmulas'),
  ('ime','Instituto Militar de Engenharia','a localizar (site oficial do concurso de admissão)',NULL,NULL),
  ('ufpr','UFPR — Núcleo de Concursos','a localizar',NULL,NULL),
  ('ufrgs','UFRGS — Coperse','https://www.ufrgs.br/coperse/concurso-vestibular-anteriores/',NULL,'A Coperse VENDE livros de provas comentadas e conjuntos de provas (alguns anos com download gratuito). Indica valor comercial: pedir autorização antes de qualquer redistribuição.'),
  ('ufmg','UFMG — Copeve','https://backend.copeve.ufmg.br/uploads/ (ex.: Caderno_1_SERIADO_UFMG_2025_*.pdf)',NULL,'Nomes de arquivo com hash: depende de página-índice para descobrir links'),
  ('unb_cebraspe','UnB — Cebraspe (PAS e vestibular)','https://cdn.cebraspe.org.br/pas/arquivos/ (ex.: PAS1247_001_03.pdf)',NULL,'Formato Certo/Errado + tipos A/B/C/D: esquema próprio (tipo=certo_errado)'),
  ('unifesp','Unifesp','a localizar (vestibular via Vunesp em anos anteriores; hoje majoritariamente Enem/Sisu)',NULL,NULL),
  ('puc','PUC (SP/RJ/PR/RS — vestibulares distintos)','ex.: PUC-SP via Nucvest (www.nucvest.com.br)',NULL,NULL),
  ('mackenzie','Universidade Presbiteriana Mackenzie','a localizar',NULL,'Instituição privada: assumir todos os direitos reservados')
ON CONFLICT (id) DO NOTHING;
