import ssl

import httpx
import truststore
from bs4 import BeautifulSoup

PORTAIS = {
    "IFPI": ("https://www.ifpi.edu.br/noticias",
             "div.tileItem h2.tileHeadline a.summary.url"),
    "UFPI": ("https://ufpi.br/",
             "div.newsflash-container h2.newsflash-title a"),
    "UESPI": ("https://uespi.br/",
              "article.eael-grid-post h5.eael-entry-title a.eael-grid-post-link"),
}

headers = {"User-Agent": "ColetorIESPiaui/1.0 (atividade academica)"}

# Usa o repositório de certificados do Windows (como o navegador)
ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)

with httpx.Client(verify=ctx, timeout=15.0,
                  follow_redirects=True, headers=headers) as client:
    for nome, (url, seletor) in PORTAIS.items():
        try:
            r = client.get(url)
            soup = BeautifulSoup(r.text, "html.parser")
            print(f"{nome}: status {r.status_code}, {len(soup.select(seletor))} itens")
        except Exception as e:
            print(f"{nome}: ERRO {e}")