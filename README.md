# Coletor IES Piauí

Web scraper que coleta notícias e comunicados dos portais da UFPI, UESPI e IFPI.

## Funcionalidades
- Consulta o `robots.txt` antes de coletar, com User-Agent descritivo e rate limiting
- Coleta estática com HTTPX + BeautifulSoup4
- Fallback dinâmico com Selenium (`--headless=new`, `WebDriverWait`, `driver.quit()`)
- Validação com Pydantic v2 (`PublicacaoIES`)
- Falha em um portal não interrompe os demais
- Exporta `ies_piaui_dados.json` e `ies_piaui_dados.csv` (UTF-8)

## Como executar
    python -m venv .venv
    .venv\Scripts\Activate.ps1
    pip install -r requirements.txt
    python coletor_ies_piaui.py

## Testes
    pytest -v

## Observações
- O Selenium exige o Google Chrome instalado e só é acionado se o HTML estático vier vazio.
- O `truststore` é usado para validar certificados com o repositório do Windows (necessário para o ufpi.br).
- O log da execução fica em `coleta.log`.
