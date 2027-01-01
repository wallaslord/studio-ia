"""STUDIO-IA v6.9 — OAuth YouTube double mode Web/Bureau."""
import asyncio
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from server import agents
from server.app import app

CID = "123456789012-abcdef.apps.googleusercontent.com"
SECRET = "GOCSPX-test-secret-v69"
WEB = "http://127.0.0.1:7895/oauth/youtube/callback"
BUREAU = "http://127.0.0.1:7895"
RACINE = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def dossier_tmp(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path))
    yield tmp_path


def fichier_google(type_client):
    return json.dumps({type_client: {
        "client_id": CID, "client_secret": SECRET,
        "project_id": "studio-ia-test",
        "redirect_uris": [WEB if type_client == "web"
                          else "http://localhost"]}})


def transport_capture(vues):
    def handler(request):
        corps = parse_qs(request.content.decode())
        vues.append(corps["redirect_uri"])
        return httpx.Response(200, json={
            "access_token": "acces", "refresh_token": "refresh",
            "expires_in": 3600})
    return httpx.MockTransport(handler)


def test_import_web_autorisation_et_echange_meme_uri():
    r = agents.importer_client_secret_google(
        fichier_google("web"), "client_secret.json")
    assert r["youtube_client_type"] == "web"
    assert r["oauth_configure"] is True
    assert r["redirect_uri"] == WEB
    assert "Mode Web" in r["message"] and WEB in r["message"]
    assert SECRET not in json.dumps(r)
    connexion = agents.etat_connexion_youtube()
    assert connexion["mode"] == "web"
    assert connexion["oauth_configure"] is True
    assert connexion["redirect_uri"] == WEB
    carte = next(c for c in agents.cles_api_etat()
                 if c["service"] == "youtube")
    assert carte["oauth_configure"] is True
    assert carte["youtube_redirect_uri"] == WEB
    autorisation = agents.url_autorisation_youtube()
    params = parse_qs(urlparse(autorisation["url"]).query)
    assert params["redirect_uri"] == [WEB]
    assert autorisation["mode"] == "web"
    vues = []
    resultat = asyncio.run(agents.terminer_autorisation_youtube(
        "code-web", params["state"][0],
        transport=transport_capture(vues)))
    assert vues == [[WEB]]
    assert resultat["redirect_uri"] == WEB
    assert resultat["refresh_automatique"] is True


def test_import_bureau_inchange():
    r = agents.importer_client_secret_google(
        fichier_google("installed"), "client_secret.json")
    assert r["youtube_client_type"] == "bureau"
    assert r["oauth_configure"] is True
    assert r["redirect_uri"] == BUREAU
    autorisation = agents.url_autorisation_youtube()
    params = parse_qs(urlparse(autorisation["url"]).query)
    assert params["redirect_uri"] == [BUREAU]
    assert "/oauth/youtube/callback" not in autorisation["url"]
    vues = []
    resultat = asyncio.run(agents.terminer_autorisation_youtube(
        "code-bureau", params["state"][0],
        transport=transport_capture(vues)))
    assert vues == [[BUREAU]]
    assert resultat["redirect_uri"] == BUREAU


def test_echange_manuel_force_uri_selon_type():
    agents.importer_client_secret_google(
        fichier_google("web"), "client_secret.json")
    vues = []
    r = asyncio.run(agents.echanger_code_oauth(
        "youtube", "code", BUREAU,
        transport=transport_capture(vues)))
    assert r["redirect_uri"] == WEB
    assert vues == [[WEB]]


def test_version_diagnostic_et_callbacks():
    agents.importer_client_secret_google(
        fichier_google("web"), "client_secret.json")
    with TestClient(app) as client:
        version = client.get("/api/version")
        assert version.status_code == 200
        assert version.json()["version"] == "6.19"
        assert version.json()["mode"] == "web"
        assert version.json()["redirect_uri"] == WEB
        assert version.headers["x-studio-version"] == "6.19"
        etat = client.get("/api/etat")
        assert etat.status_code == 200
        assert etat.json()["version"] == "6.19"
        assert etat.json()["youtube_connexion"]["redirect_uri"] == WEB
        page = client.get("/")
        assert page.status_code == 200 and "v6.19" in page.text
        js = client.get("/assets/studio.js?v=6.19")
        assert js.status_code == 200
        assert "RETOUR_YOUTUBE_WEB" in js.text
        assert "bloqué volontairement" not in js.text
        # Callback Web sans state valide : page d'erreur propre, pas 404.
        callback = client.get("/oauth/youtube/callback",
                              params={"code": "x", "state": "faux"})
        assert callback.status_code == 200
        assert "à refaire" in callback.text
        racine = client.get("/", params={"code": "x", "state": "faux"})
        assert racine.status_code == 200
        assert "à refaire" in racine.text


def test_installateur_preuve_v69():
    installateur = (RACINE.parent / "INSTALLER_STUDIO_IA.command") \
        .read_text(encoding="utf-8")
    assert "studio-ia-v618.tar.gz" in installateur
    assert "tests/test_v618.py" in installateur
    assert 'd.get("version") == "6.19"' in installateur
    assert WEB in installateur and BUREAU in installateur
    assert "STUDIO-IA v6.19 EN LIGNE" in installateur
    lanceur = (RACINE / "LANCER_STUDIO_IA.command").read_text(
        encoding="utf-8")
    assert "STUDIO-IA v6.19 démarre" in lanceur
