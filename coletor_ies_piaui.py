"""Coletor de publicações dos portais da UFPI, UESPI e IFPI."""
from __future__ import annotations

import csv
import json
import logging
import os
import re
import ssl
import time
from dataclasses import dataclass
from pathlib import Path
from urllib import robotparser
from urllib.parse import urljoin, urlparse

import httpx
import truststore
from bs4 import BeautifulSoup
from pydantic import BaseModel, HttpUrl, ValidationError, field_validator

# ----------------------------------------------------------------- Config
USER_AGENT = "ColetorIESPiaui/1.0 (atividade academica; ADS)"
TIMEOUT = 15.0
INTERVALO_S = 2.0          # rate limiting entre requisições
MIN_REGISTROS = 5
SAIDA_JSON = Path("ies_piaui_dados.json")
SAIDA_CSV = Path("ies_piaui_dados.csv")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("coleta.log", encoding="utf-8"),
    ],
)
log = logging.getLogger("coletor")


@dataclass(frozen=True)
class Portal:
    sigla: str
    nome: str
    url: str
    bloco: str      # seletor de cada notícia
    link: str       # seletor do título/link dentro do bloco
    resumo: str     # seletor do resumo (opcional)
    data: str       # seletor da data (opcional)


PORTAIS: list[Portal] = [
    Portal("UFPI", "Universidade Federal do Piauí", "https://ufpi.br/",
           "div.newsflash-container", "h2.newsflash-title a",
           "div.text-overlay p", ""),
    Portal("UESPI", "Universidade Estadual do Piauí", "https://uespi.br/",
           "article.eael-grid-post", "h5.eael-entry-title a.eael-grid-post-link",
           "div.eael-entry-content p", "span.eael-entry-meta-date"),
    Portal("IFPI", "Instituto Federal do Piauí",
           "https://www.ifpi.edu.br/noticias",
           "div.tileItem", "h2.tileHeadline a.summary.url",
           "p.tileBody", "span.documentByLine"),
]


# ----------------------------------------------------------------- Modelo
class PublicacaoIES(BaseModel):
    instituicao: str
    titulo: str
    url: HttpUrl
    resumo: str = ""
    data: str = ""

    @field_validator("instituicao", "titulo", "resumo", "data", mode="before")
    @classmethod
    def limpar(cls, v: object) -> str:
        return " ".join(str(v or "").split())

    @field_validator("titulo")
    @classmethod
    def titulo_nao_vazio(cls, v: str) -> str:
        if not v:
            raise ValueError("título vazio")
        return v


# ----------------------------------------------------------------- Etapa 1
def permitido_por_robots(url: str, timeout: float = TIMEOUT) -> bool:
    """Consulta o robots.txt (com timeout) e registra o resultado."""
    p = urlparse(url)
    robots_url = f"{p.scheme}://{p.netloc}/robots.txt"
    try:
        ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        r = httpx.get(robots_url, timeout=timeout, follow_redirects=True,
                      headers={"User-Agent": USER_AGENT}, verify=ctx)
        rp = robotparser.RobotFileParser()
        if r.status_code >= 400:
            log.info("robots.txt indisponível (%s) em %s: liberado por padrão",
                     r.status_code, p.netloc)
            return True
        rp.parse(r.text.splitlines())
        ok = rp.can_fetch(USER_AGENT, url)
        log.info("robots.txt %s -> %s para %s",
                 p.netloc, "PERMITIDO" if ok else "BLOQUEADO", url)
        return ok
    except Exception as exc:  # falha de rede não deve derrubar a coleta
        log.warning("Falha ao ler robots.txt de %s: %s (seguindo)", p.netloc, exc)
        return True


# ----------------------------------------------------------------- Etapa 2
def _texto(el) -> str:
    return " ".join(el.get_text(" ", strip=True).split()) if el else ""


def _resumir(texto: str, limite: int = 250) -> str:
    """Corta o texto no limite, sem quebrar palavra."""
    if len(texto) <= limite:
        return texto
    return texto[:limite].rsplit(" ", 1)[0] + "…"


def _extrair_data(texto: str) -> str:
    """Pega só dd/mm/aaaa; se não achar, devolve o texto original."""
    m = re.search(r"\d{2}/\d{2}/\d{4}", texto)
    return m.group(0) if m else texto


def extrair_html(html: str, portal: Portal) -> list[dict]:
    """Parsing do HTML (estático ou renderizado) com BeautifulSoup."""
    soup = BeautifulSoup(html, "html.parser")
    itens: list[dict] = []
    vistos: set[str] = set()
    for bloco in soup.select(portal.bloco):
        a = bloco.select_one(portal.link)
        if not a or not a.get("href"):
            continue
        url = urljoin(portal.url, a["href"].strip())
        if url in vistos:
            continue
        vistos.add(url)
        resumo = _texto(bloco.select_one(portal.resumo)) if portal.resumo else ""
        data = _texto(bloco.select_one(portal.data)) if portal.data else ""
        itens.append({
            "instituicao": portal.sigla,
            "titulo": _texto(a),
            "url": url,
            "resumo": _resumir(resumo),
            "data": _extrair_data(data),
        })
    return itens


def coletar_estatico(client: httpx.Client, portal: Portal) -> list[dict]:
    r = client.get(portal.url)
    r.raise_for_status()
    return extrair_html(r.text, portal)


# ----------------------------------------------------------------- Etapa 3
def coletar_selenium(portal: Portal) -> list[dict]:
    """Fallback dinâmico: Chrome headless com esperas explícitas."""
    from selenium import webdriver
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.support.ui import WebDriverWait

    opts = webdriver.ChromeOptions()
    opts.add_argument("--headless=new")
    opts.add_argument(f"--user-agent={USER_AGENT}")
    opts.add_argument("--disable-gpu")
    opts.page_load_strategy = "eager"   # não espera imagens/recursos externos
    driver = webdriver.Chrome(options=opts)
    try:
        driver.set_page_load_timeout(30)  # limite explícito de carregamento
        driver.get(portal.url)
        WebDriverWait(driver, 15).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, portal.link))
        )
        return extrair_html(driver.page_source, portal)
    finally:
        driver.quit()


# ----------------------------------------------------------------- Etapa 4
def validar(registros: list[dict]) -> list[PublicacaoIES]: 
    validos: list[PublicacaoIES] = []
    for reg in registros:
        try:
            validos.append(PublicacaoIES(**reg))
        except ValidationError as exc:
            log.warning("Registro inválido descartado (%s): %s",
                        reg.get("url"), exc.errors()[0]["msg"])
    return validos


def coletar_portal(client: httpx.Client, portal: Portal) -> list[PublicacaoIES]:
    """Coleta um portal isolando qualquer falha."""
    if not permitido_por_robots(portal.url):
        log.warning("%s: bloqueado pelo robots.txt, pulando", portal.sigla)
        return []

    registros: list[dict] = []
    try:
        registros = coletar_estatico(client, portal)
        log.info("%s: %d itens no HTML estático", portal.sigla, len(registros))
    except Exception as exc:
        log.error("%s: falha na coleta estática: %s", portal.sigla, exc)

    # FORCAR_SELENIUM=1 serve só para demonstrar o fallback
    forcar = os.getenv("FORCAR_SELENIUM") == "1"
    if not registros or forcar:
        log.info("%s: acionando fallback Selenium%s", portal.sigla,
                 " (forçado)" if forcar else "")
        try:
            via_selenium = coletar_selenium(portal)
            log.info("%s: %d itens via Selenium", portal.sigla, len(via_selenium))
            if via_selenium:
                registros = via_selenium
        except Exception as exc:
            log.error("%s: fallback Selenium falhou: %s", portal.sigla, exc)

    return validar(registros)


# ----------------------------------------------------------------- Etapa 5
def exportar(dados: list[PublicacaoIES]) -> None:
    linhas = [{**d.model_dump(), "url": str(d.url)} for d in dados]
    with SAIDA_JSON.open("w", encoding="utf-8") as f:
        json.dump(linhas, f, ensure_ascii=False, indent=2)

    campos = ["instituicao", "titulo", "url", "resumo", "data"]
    with SAIDA_CSV.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=campos)
        w.writeheader()
        w.writerows(linhas)
    log.info("Exportados %d registros para %s e %s",
             len(linhas), SAIDA_JSON, SAIDA_CSV)


# ----------------------------------------------------------------- Main
def main() -> None:
    ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    consolidado: list[PublicacaoIES] = []

    with httpx.Client(verify=ctx, timeout=TIMEOUT, follow_redirects=True,
                      headers={"User-Agent": USER_AGENT}) as client:
        for i, portal in enumerate(PORTAIS):
            if i:
                time.sleep(INTERVALO_S)  # rate limiting
            try:
                consolidado.extend(coletar_portal(client, portal)[:MIN_REGISTROS * 2])
            except Exception as exc:
                log.error("%s: erro inesperado: %s", portal.sigla, exc)

    exportar(consolidado)


if __name__ == "__main__":
    main()