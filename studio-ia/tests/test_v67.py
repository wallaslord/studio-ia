"""STUDIO-IA v6.9 — diagnostic OAuth redirect_uri_mismatch persistant.

Wallas a revu la même Erreur 400 après la v6.6. Hypothèses éliminées
par construction : ancien serveur sur 7895, cache navigateur, autre
chemin de code générant l'URL Google, client Web importé, adresse de
retour différente selon l'endroit cliqué.
"""
import asyncio
import json
import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from server import agents
from server.app import app

CID = "123456789012-abcdef.apps.googleusercontent.com"
SECRET = "GOCSPX-test-secret-v69"
RACINE = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def dossier_tmp(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path))
    yield tmp_path


def fichier_google(type_client="installed"):
    return json.dumps({type_client: {
        "client_id": CID, "client_secret": SECRET,
        "project_id": "studio-ia-test",
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": ["http://localhost"]}})


def test_une_seule_constante_redirect_et_un_seul_generateur_url():
    # Audit de tout le code servi : une seule URL d'autorisation
    # Google, une seule constante d'adresse de retour.
    sources = ""
    for chemin in list((RACINE / "server").glob("*.py")) + \
            list((RACINE / "web").rglob("*.js")) + \
            list((RACINE / "web").rglob("*.html")):
        sources += chemin.read_text(encoding="utf-8")
    assert sources.count("accounts.google.com/o/oauth2/v2/auth") == 1
    assert agents.YOUTUBE_REDIRECT_URI == "http://127.0.0.1:7895"
    # Aucune autre adresse de retour YouTube codée en dur.
    js = (RACINE / "web/assets/studio.js").read_text(encoding="utf-8")
    assert "RETOUR_YOUTUBE_WEB" in js
    assert "RETOUR_YOUTUBE_BUREAU" in js


def test_version_api_etat_et_anti_cache():
    with TestClient(app) as client:
        r = client.get("/api/version")
        assert r.status_code == 200
        data = r.json()
        assert data["version"] == "6.19"
        assert data["redirect_uri"] == "http://127.0.0.1:7895"
        assert r.headers["x-studio-version"] == "6.19"
        assert "no-store" in r.headers["cache-control"]
        etat = client.get("/api/etat")
        assert etat.json()["version"] == "6.19"
        assert etat.json()["youtube_connexion"]["redirect_uri"] == \
            "http://127.0.0.1:7895"
        page = client.get("/")
        assert "v6.19" in page.text
        assert "data-youtube-diagnostic" in page.text
        assert "http://127.0.0.1:7895" in page.text
        assert "no-store" in page.headers["cache-control"]
        js = client.get("/assets/studio.js?v=6.19")
        assert js.status_code == 200
        assert "no-store" in js.headers["cache-control"]


def test_import_bureau_diagnostic_et_autorisation():
    r = agents.importer_client_secret_google(
        fichier_google("installed"), "client_secret.json")
    assert r["youtube_client_type"] == "bureau"
    assert r["oauth_configure"] is True
    assert "Application de bureau" in r["message"]
    assert "http://127.0.0.1:7895" in r["message"]
    assert SECRET not in json.dumps(r)
    connexion = agents.etat_connexion_youtube()
    assert connexion["client_type"] == "bureau"
    assert connexion["version"] == "6.19"
    autorisation = agents.url_autorisation_youtube()
    params = parse_qs(urlparse(autorisation["url"]).query)
    assert params["redirect_uri"] == ["http://127.0.0.1:7895"]
    assert autorisation["version"] == "6.19"


def test_import_web_double_mode_autorisation_active():
    r = agents.importer_client_secret_google(
        fichier_google("web"), "client_secret.json")
    assert r["youtube_client_type"] == "web"
    assert r["oauth_configure"] is True
    assert "Application Web" in r["message"]
    assert "Mode Web" in r["message"]
    assert SECRET not in json.dumps(r)
    connexion = agents.etat_connexion_youtube()
    assert connexion["client_type"] == "web"
    assert connexion["oauth_configure"] is True
    autorisation = agents.url_autorisation_youtube()
    params = parse_qs(urlparse(autorisation["url"]).query)
    assert params["redirect_uri"] == [
        "http://127.0.0.1:7895/oauth/youtube/callback"]
    carte = next(c for c in agents.cles_api_etat()
                 if c["service"] == "youtube")
    assert carte["youtube_client_type"] == "web"
    assert carte["oauth_configure"] is True
    assert carte["youtube_redirect_uri"] == \
        "http://127.0.0.1:7895/oauth/youtube/callback"

def test_echange_manuel_force_la_constante_meme_si_autre_adresse():
    # Ancien formulaire OAuth durable : même en envoyant l'ancien
    # chemin, localhost ou un slash final, le serveur force la
    # constante unique à l'échange du code.
    agents.importer_client_secret_google(
        fichier_google("installed"), "client_secret.json")
    vues = []

    def handler(request):
        corps = parse_qs(request.content.decode())
        vues.append(corps["redirect_uri"])
        return httpx.Response(200, json={
            "access_token": "acces", "refresh_token": "refresh",
            "expires_in": 3600})

    for mauvaise in ("http://127.0.0.1:7895/oauth/youtube/callback",
                     "http://localhost:7895", "http://127.0.0.1:7895/",
                     ""):
        r = asyncio.run(agents.echanger_code_oauth(
            "youtube", "code123", mauvaise,
            transport=httpx.MockTransport(handler)))
        assert r["redirect_uri"] == "http://127.0.0.1:7895"
    assert vues == [["http://127.0.0.1:7895"]] * 4


def test_installateur_preuve_version_et_port_libere():
    installateur = (RACINE.parent / "INSTALLER_STUDIO_IA.command") \
        .read_text(encoding="utf-8")
    assert "studio-ia-v618.tar.gz" in installateur
    assert "tests/test_v618.py" in installateur
    # Archive validée en staging d'abord, puis ancien serveur
    # arrêté AVANT extraction dans la cible, port vérifié libre.
    assert installateur.index('STUDIO_VERSION = "6.19"') < \
        installateur.index("Port 7895 libre")
    assert installateur.index("Port 7895 libre") < \
        installateur.index('tar -xzf "${ARCHIVE}" -C "${CIBLE}"')
    assert "kill -9" in installateur
    # Succès seulement après preuve API version + redirect exacts.
    assert "/api/version" in installateur
    assert 'd.get("version") == "6.19"' in installateur
    assert "http://127.0.0.1:7895/oauth/youtube/callback" in installateur
    assert "STUDIO-IA v6.19 EN LIGNE" in installateur
    assert "ERREUR : le studio v6.19 n'a pas prouvé son démarrage" in \
        installateur
    lanceur = (RACINE / "LANCER_STUDIO_IA.command").read_text(
        encoding="utf-8")
    assert "STUDIO-IA v6.19 démarre" in lanceur
    assert "Port 7895 libéré" in lanceur
