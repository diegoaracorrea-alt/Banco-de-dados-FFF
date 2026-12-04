"""Orquestrador da coleta: descobrir -> baixar -> verificar -> armazenar."""
from __future__ import annotations

import hashlib
import logging
import shutil
from pathlib import Path

from .fontes import DESCOBRIDORES, URL_ANO
from .http import BloqueadoPorRobots, ClienteEducado
from .store import Estado, sha256_arquivo, validar_pdf

log = logging.getLogger("bq.coletor")


class Coletor:
    def __init__(self, raiz: Path, cliente: ClienteEducado | None = None):
        self.raiz = raiz
        self.estado = Estado(raiz)
        self.cli = cliente or ClienteEducado()
        self.dir_pdf = raiz / "pdfs"          # em produção: bucket S3/R2 (mesma chave)
        self.dir_tmp = raiz / "tmp"

    def descobrir(self, fonte_id: str, anos: list[int]) -> int:
        novos = 0
        for ano in anos:
            url = URL_ANO[fonte_id].format(ano=ano)
            try:
                html = self.cli.get_html(url)
            except BloqueadoPorRobots:
                self.estado.log("aviso", "descoberta", "bloqueado por robots.txt", url)
                continue
            except Exception as e:  # noqa: BLE001
                self.estado.log("erro", "descoberta", str(e), url)
                continue
            docs = DESCOBRIDORES[fonte_id](html, ano, url)
            for d in docs:
                novos += self.estado.registrar(d)
            self.estado.log("info", "descoberta", f"{len(docs)} links PDF", url, ano=ano)
        return novos

    def baixar_pendentes(self, limite: int | None = None, so_tipos=("prova", "gabarito")) -> dict:
        rec = self.estado.recuperar_interrompidos()
        if rec:
            log.info("%d downloads interrompidos voltaram para a fila", rec)
        feitos = 0
        for row in self.estado.fila():
            if limite is not None and feitos >= limite:
                break
            if row["tipo_doc"] not in so_tipos:
                continue
            self._baixar_um(row)
            feitos += 1
        return self.estado.resumo()

    def _baixar_um(self, row) -> None:
        url = row["url"]
        part = self.dir_tmp / (hashlib.sha1(url.encode()).hexdigest() + ".part")  # estável entre execuções
        self.estado.marcar(url, status="baixando", tentativas=row["tentativas"] + 1)
        try:
            meta = self.cli.baixar(url, part)
        except BloqueadoPorRobots:
            self.estado.marcar(url, status="bloqueado_robots")
            return
        except Exception as e:  # noqa: BLE001
            self.estado.marcar(url, status="erro", erro=str(e)[:500])
            self.estado.log("erro", "download", str(e), url)
            return
        ok, paginas, motivo = validar_pdf(part)
        if not ok:
            self.estado.marcar(url, status="invalido", erro=motivo)
            self.estado.log("erro", "integridade", motivo, url)
            part.unlink(missing_ok=True)
            return
        sha = sha256_arquivo(part)
        destino = self.dir_pdf / row["banca"] / str(row["ano"]) / f"{sha}.pdf"
        destino.parent.mkdir(parents=True, exist_ok=True)
        if destino.exists():  # mesmo conteúdo já armazenado (duplicata em outra URL)
            part.unlink()
            self.estado.log("info", "dedup", "conteúdo já armazenado", url, sha256=sha)
        else:
            shutil.move(part, destino)
        self.estado.marcar(
            url, status="ok", sha256=sha, caminho=str(destino.relative_to(self.raiz)),
            bytes=destino.stat().st_size, paginas=paginas,
            etag=meta.get("etag"), last_modified=meta.get("last_modified"), erro=None,
        )
        self.estado.log("info", "download", "ok", url, sha256=sha, paginas=paginas)

    def registrar_local(self, caminho: Path, fonte_id: str, banca: str, ano: int, tipo_doc: str,
                        dia: str | None = None, caderno: str | None = None, origem_url: str | None = None) -> str:
        """Para PDFs obtidos manualmente (upload, pedido formal etc.): mesma verificação e armazenamento."""
        from .store import DocDescoberto

        ok, paginas, motivo = validar_pdf(caminho)
        if not ok:
            raise ValueError(f"{caminho}: {motivo}")
        sha = sha256_arquivo(caminho)
        destino = self.dir_pdf / banca / str(ano) / f"{sha}.pdf"
        destino.parent.mkdir(parents=True, exist_ok=True)
        if not destino.exists():
            shutil.copy2(caminho, destino)
        url = origem_url or f"local://{caminho.name}"
        self.estado.registrar(DocDescoberto(url=url, fonte_id=fonte_id, banca=banca, ano=ano,
                                            tipo_doc=tipo_doc, dia=dia, caderno=caderno, rotulo=caminho.name))
        self.estado.marcar(url, status="ok", sha256=sha, caminho=str(destino.relative_to(self.raiz)),
                           bytes=destino.stat().st_size, paginas=paginas)
        return sha
