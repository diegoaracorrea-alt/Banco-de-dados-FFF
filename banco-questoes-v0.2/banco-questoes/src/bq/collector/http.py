"""Cliente HTTP educado: respeita robots.txt, limita taxa por host, tenta de novo com
backoff e retoma downloads parciais (HTTP Range)."""
from __future__ import annotations

import logging
import os
import time
import urllib.robotparser
from pathlib import Path
from urllib.parse import urlparse

import requests

log = logging.getLogger("bq.http")

USER_AGENT = (
    "BancoQuestoesBot/0.1 (+coleta educacional; contato: defina-um-email@exemplo.com) "
    "python-requests"
)


class BloqueadoPorRobots(Exception):
    pass


class ClienteEducado:
    def __init__(self, intervalo_min_s: float = 3.0, timeout: float = 60.0, tentativas: int = 4):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = USER_AGENT
        # Alguns servidores (ex.: download.inep.gov.br) não enviam o certificado intermediário.
        # BQ_CA_BUNDLE aponta para um bundle com o intermediário oficial adicionado (verificação continua ativa).
        self.verify = os.getenv("BQ_CA_BUNDLE", True)  # passado em cada chamada: a variável REQUESTS_CA_BUNDLE do ambiente teria precedência sobre session.verify
        self.intervalo = intervalo_min_s
        self.timeout = timeout
        self.tentativas = tentativas
        self._ultimo: dict[str, float] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}

    # ---------------- robots + rate limit ----------------
    def permitido(self, url: str) -> bool:
        host = urlparse(url).scheme + "://" + urlparse(url).netloc
        if host not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                r = self.s.get(host + "/robots.txt", timeout=20, verify=self.verify)
                if r.status_code == 200:
                    rp.parse(r.text.splitlines())
                    self._robots[host] = rp
                else:  # sem robots.txt => permitido
                    self._robots[host] = None
            except requests.RequestException as e:
                log.warning("robots.txt inacessível em %s (%s) — tratando como NÃO permitido", host, e)
                return False
        rp = self._robots[host]
        return True if rp is None else rp.can_fetch(USER_AGENT, url)

    def _esperar(self, url: str) -> None:
        host = urlparse(url).netloc
        dt = time.monotonic() - self._ultimo.get(host, 0)
        if dt < self.intervalo:
            time.sleep(self.intervalo - dt)
        self._ultimo[host] = time.monotonic()

    def _req(self, metodo: str, url: str, **kw) -> requests.Response:
        if not self.permitido(url):
            raise BloqueadoPorRobots(url)
        espera = 2.0
        for i in range(1, self.tentativas + 1):
            self._esperar(url)
            try:
                r = self.s.request(metodo, url, timeout=self.timeout, verify=self.verify, **kw)
                if r.status_code in (429, 500, 502, 503, 504):
                    raise requests.HTTPError(f"HTTP {r.status_code}", response=r)
                return r
            except requests.RequestException as e:
                if i == self.tentativas:
                    raise
                ra = getattr(getattr(e, "response", None), "headers", {}).get("Retry-After")
                pausa = float(ra) if ra and ra.isdigit() else espera
                log.warning("falha %s (%s), tentativa %d/%d, aguardando %.0fs", url, e, i, self.tentativas, pausa)
                time.sleep(pausa)
                espera *= 2
        raise RuntimeError("inalcançável")

    # ---------------- API pública ----------------
    def get_html(self, url: str) -> str:
        r = self._req("GET", url)
        r.raise_for_status()
        r.encoding = r.apparent_encoding or r.encoding
        return r.text

    def head(self, url: str) -> requests.Response:
        return self._req("HEAD", url, allow_redirects=True)

    def baixar(self, url: str, destino_parcial: Path) -> dict:
        """Baixa para arquivo .part, retomando se já existir. Devolve metadados HTTP."""
        destino_parcial.parent.mkdir(parents=True, exist_ok=True)
        ja = destino_parcial.stat().st_size if destino_parcial.exists() else 0
        headers = {"Range": f"bytes={ja}-"} if ja else {}
        r = self._req("GET", url, headers=headers, stream=True)
        if r.status_code == 416:  # já completo
            return {"status": 416, "retomado": True}
        r.raise_for_status()
        modo = "ab" if (ja and r.status_code == 206) else "wb"
        with open(destino_parcial, modo) as f:
            for bloco in r.iter_content(1 << 16):
                f.write(bloco)
        return {
            "status": r.status_code,
            "etag": r.headers.get("ETag"),
            "last_modified": r.headers.get("Last-Modified"),
            "content_type": r.headers.get("Content-Type"),
            "retomado": modo == "ab",
        }
