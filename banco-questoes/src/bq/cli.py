"""Linha de comando.

  python -m bq.cli descobrir --fonte inep_enem --anos 2022 2023
  python -m bq.cli baixar --limite 10
  python -m bq.cli registrar caminho.pdf --fonte inep_enem --banca ENEM --ano 2023 --tipo prova --dia 1 --caderno azul
  python -m bq.cli extrair prova.pdf --banca ENEM --ano 2023 --dia 1 --versao azul [--gabarito gab.pdf] --saida out.jsonl
  python -m bq.cli auditar out.jsonl
  python -m bq.cli carregar out.jsonl --dsn postgresql://... --fonte inep_enem --url URL
  python -m bq.cli status
"""
from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

from .models import Questao

RAIZ = Path("data")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="bq")
    sub = ap.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("descobrir"); d.add_argument("--fonte", required=True); d.add_argument("--anos", type=int, nargs="+", required=True)
    b = sub.add_parser("baixar"); b.add_argument("--limite", type=int)
    r = sub.add_parser("registrar"); r.add_argument("pdf"); r.add_argument("--fonte", required=True); r.add_argument("--banca", required=True)
    r.add_argument("--ano", type=int, required=True); r.add_argument("--tipo", required=True); r.add_argument("--dia"); r.add_argument("--caderno"); r.add_argument("--url")
    e = sub.add_parser("extrair"); e.add_argument("pdf"); e.add_argument("--banca", required=True); e.add_argument("--instituicao", default="")
    e.add_argument("--ano", type=int, required=True); e.add_argument("--dia"); e.add_argument("--versao"); e.add_argument("--gabarito")
    e.add_argument("--idiomas-1a5", action="store_true", help="ENEM 2010+: gabarito com inglês/espanhol nas questões 1–5")
    e.add_argument("--saida", required=True); e.add_argument("--url")
    a = sub.add_parser("auditar"); a.add_argument("jsonl")
    c = sub.add_parser("carregar"); c.add_argument("jsonl"); c.add_argument("--dsn", required=True); c.add_argument("--fonte", required=True)
    c.add_argument("--url", required=True); c.add_argument("--storage-key", default=""); c.add_argument("--dia")
    sub.add_parser("status")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    if args.cmd in ("descobrir", "baixar", "registrar", "status"):
        from .collector.coletor import Coletor
        col = Coletor(RAIZ)
        if args.cmd == "descobrir":
            print("novos:", col.descobrir(args.fonte, args.anos))
        elif args.cmd == "baixar":
            print(col.baixar_pendentes(args.limite))
        elif args.cmd == "registrar":
            print(col.registrar_local(Path(args.pdf), args.fonte, args.banca, args.ano, args.tipo, args.dia, args.caderno, args.url))
        print(json.dumps(col.estado.resumo(), ensure_ascii=False))

    elif args.cmd == "extrair":
        from .answers.gabarito import ler_gabarito_pdf
        from .extract.pipeline import extrair_prova, salvar_jsonl
        gab = ler_gabarito_pdf(args.gabarito, args.ano, args.dia, args.versao, args.idiomas_1a5) if args.gabarito else None
        if gab and gab.conflitos:
            print("ATENÇÃO conflitos no gabarito:", gab.conflitos)
        qs, resumo = extrair_prova(args.pdf, banca=args.banca, instituicao=args.instituicao or args.banca, ano=args.ano,
                                   prova=f"{args.banca} {args.ano} dia {args.dia or '-'} {args.versao or ''}".strip(),
                                   dia=args.dia, versao=args.versao, gabarito=gab, dir_midias=RAIZ / "midias", fonte_url=args.url)
        salvar_jsonl(qs, Path(args.saida))
        print(json.dumps(resumo, ensure_ascii=False, indent=1))

    elif args.cmd == "auditar":
        from .quality.auditoria import auditar
        qs = [Questao.model_validate_json(l) for l in open(args.jsonl, encoding="utf-8")]
        rel = auditar(qs)
        print(json.dumps({k: v for k, v in rel.items() if k != "por_questao"}, ensure_ascii=False, indent=1, default=dict))

    elif args.cmd == "carregar":
        from .db.carregador import carregar
        qs = [Questao.model_validate_json(l) for l in open(args.jsonl, encoding="utf-8")]
        print(carregar(args.dsn, qs, fonte_id=args.fonte, url_origem=args.url, storage_key=args.storage_key, dia=args.dia))


if __name__ == "__main__":
    main()
