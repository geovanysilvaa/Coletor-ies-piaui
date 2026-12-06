"""Testes do coletor (sem acesso à internet)."""
import csv
import json
from unittest.mock import MagicMock

import httpx
import pytest
from pydantic import ValidationError

import coletor_ies_piaui as c

HTML_IFPI = """
<div id="content-core">
  <div class="tileItem">
    <div class="tileContent">
      <h2 class="tileHeadline">
        <a class="summary url" href="/noticias/exemplo-1">  Título   Um </a>
      </h2>
    </div>
    <span class="documentByLine">publicado 04/12/2026 16h57 Notícia</span>
  </div>
  <div class="tileItem">
    <h2 class="tileHeadline">
      <a class="summary url" href="https://www.ifpi.edu.br/noticias/exemplo-2">Título Dois</a>
    </h2>
  </div>
</div>
"""

PORTAL_IFPI = next(p for p in c.PORTAIS if p.sigla == "IFPI")


# ---------------------------------------------------------------- CT-01
def test_extrair_html_titulo_e_url_absoluta():
    itens = c.extrair_html(HTML_IFPI, PORTAL_IFPI)
    assert len(itens) == 2
    assert itens[0]["titulo"] == "Título Um"
    assert itens[0]["url"] == "https://www.ifpi.edu.br/noticias/exemplo-1"
    assert itens[0]["data"] == "04/12/2026"
    assert itens[1]["url"].startswith("https://")


def test_extrair_html_remove_duplicados():
    html = HTML_IFPI + HTML_IFPI
    assert len(c.extrair_html(html, PORTAL_IFPI)) == 2


# ---------------------------------------------------------------- CT-02
def test_robots_bloqueado(monkeypatch):
    resp = MagicMock(status_code=200, text="User-agent: *\nDisallow: /")
    monkeypatch.setattr(c.httpx, "get", lambda *a, **k: resp)
    assert c.permitido_por_robots("https://exemplo.br/noticias") is False


def test_robots_permitido(monkeypatch):
    resp = MagicMock(status_code=200, text="User-agent: *\nAllow: /")
    monkeypatch.setattr(c.httpx, "get", lambda *a, **k: resp)
    assert c.permitido_por_robots("https://exemplo.br/noticias") is True


def test_portal_bloqueado_nao_e_raspado(monkeypatch):
    monkeypatch.setattr(c, "permitido_por_robots", lambda *a, **k: False)
    estatico = MagicMock()
    monkeypatch.setattr(c, "coletar_estatico", estatico)
    assert c.coletar_portal(MagicMock(), PORTAL_IFPI) == []
    estatico.assert_not_called()


# ---------------------------------------------------------------- CT-03
def test_falha_em_um_portal_nao_derruba_os_outros(monkeypatch, tmp_path):
    monkeypatch.setattr(c, "SAIDA_JSON", tmp_path / "d.json")
    monkeypatch.setattr(c, "SAIDA_CSV", tmp_path / "d.csv")
    monkeypatch.setattr(c, "INTERVALO_S", 0)
    monkeypatch.setattr(c.time, "sleep", lambda *_: None)

    def falso(client, portal):
        if portal.sigla == "UFPI":
            raise httpx.ReadTimeout("timeout")
        return c.validar([{
            "instituicao": portal.sigla, "titulo": "ok",
            "url": "https://exemplo.br/a", "resumo": "", "data": "",
        }])

    monkeypatch.setattr(c, "coletar_portal", falso)
    c.main()
    dados = json.loads((tmp_path / "d.json").read_text(encoding="utf-8"))
    assert {d["instituicao"] for d in dados} == {"UESPI", "IFPI"}


def test_erro_http_500_vira_lista_vazia(monkeypatch):
    monkeypatch.setattr(c, "permitido_por_robots", lambda *a, **k: True)

    def erro(client, portal):
        raise httpx.HTTPStatusError("500", request=MagicMock(), response=MagicMock())

    monkeypatch.setattr(c, "coletar_estatico", erro)
    monkeypatch.setattr(c, "coletar_selenium", lambda p: [])
    assert c.coletar_portal(MagicMock(), PORTAL_IFPI) == []


# ---------------------------------------------------------------- CT-04
def test_fallback_selenium_quando_estatico_vazio(monkeypatch):
    monkeypatch.setattr(c, "permitido_por_robots", lambda *a, **k: True)
    monkeypatch.setattr(c, "coletar_estatico", lambda client, p: [])
    selenium = MagicMock(return_value=[{
        "instituicao": "IFPI", "titulo": "Via Selenium",
        "url": "https://www.ifpi.edu.br/noticias/x", "resumo": "", "data": "",
    }])
    monkeypatch.setattr(c, "coletar_selenium", selenium)
    resultado = c.coletar_portal(MagicMock(), PORTAL_IFPI)
    selenium.assert_called_once()
    assert resultado[0].titulo == "Via Selenium"


def test_selenium_nao_e_acionado_se_estatico_funciona(monkeypatch):
    monkeypatch.setattr(c, "permitido_por_robots", lambda *a, **k: True)
    monkeypatch.setattr(c, "coletar_estatico", lambda client, p: [{
        "instituicao": "IFPI", "titulo": "ok",
        "url": "https://www.ifpi.edu.br/noticias/x", "resumo": "", "data": "",
    }])
    selenium = MagicMock()
    monkeypatch.setattr(c, "coletar_selenium", selenium)
    c.coletar_portal(MagicMock(), PORTAL_IFPI)
    selenium.assert_not_called()


# ---------------------------------------------------------------- CT-05
def test_modelo_limpa_espacos_e_valida_url():
    p = c.PublicacaoIES(instituicao=" UFPI ", titulo="  Olá   mundo ",
                        url="https://ufpi.br/a")
    assert p.titulo == "Olá mundo"
    assert p.instituicao == "UFPI"


@pytest.mark.parametrize("url", ["", "nao-e-url", "/relativa"])
def test_modelo_rejeita_url_invalida(url):
    with pytest.raises(ValidationError):
        c.PublicacaoIES(instituicao="UFPI", titulo="x", url=url)


def test_modelo_rejeita_titulo_vazio():
    with pytest.raises(ValidationError):
        c.PublicacaoIES(instituicao="UFPI", titulo="   ", url="https://ufpi.br/a")


def test_exportar_json_e_csv_utf8(monkeypatch, tmp_path):
    monkeypatch.setattr(c, "SAIDA_JSON", tmp_path / "d.json")
    monkeypatch.setattr(c, "SAIDA_CSV", tmp_path / "d.csv")
    dados = [c.PublicacaoIES(instituicao="UFPI", titulo="Seleção e Inscrição",
                             url="https://ufpi.br/a", data="04/12/2026")]
    c.exportar(dados)

    j = json.loads((tmp_path / "d.json").read_text(encoding="utf-8"))
    assert j[0]["titulo"] == "Seleção e Inscrição"

    with (tmp_path / "d.csv").open(encoding="utf-8-sig", newline="") as f:
        linhas = list(csv.DictReader(f))
    assert list(linhas[0].keys()) == ["instituicao", "titulo", "url", "resumo", "data"]
    assert linhas[0]["titulo"] == "Seleção e Inscrição"