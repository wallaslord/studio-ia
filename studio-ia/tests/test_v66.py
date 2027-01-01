import asyncio
import json
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from server import agents
from server.app import app

CID = "123456789012-abcdef.apps.googleusercontent.com"
SECRET = "secret-google-test-v66"


@pytest.fixture(autouse=True)
def dossier_tmp(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path))
    yield tmp_path


def contenu_google_bureau():
    # Fichier réel d'un client « Application de bureau » déjà téléchargé
    # par Wallas : redirect_uris contient http://localhost, sans port.
    return json.dumps({"installed": {
        "client_id": CID, "client_secret": SECRET,
        "project_id": "studio-ia-test",
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": ["http://localhost"]}})


def test_redirect_uri_bureau_boucle_locale_sans_chemin():
    # Cause v6.5 : /oauth/youtube/callback -> Erreur 400
    # redirect_uri_mismatch. Google Bureau n'accepte que
    # http://127.0.0.1:port, sans chemin ni slash final.
    assert agents.YOUTUBE_REDIRECT_URI == "http://127.0.0.1:7895"
    agents.importer_client_secret_google(
        contenu_google_bureau(), "client_secret.json")
    autorisation = agents.url_autorisation_youtube()
    params = parse_qs(urlparse(autorisation["url"]).query)
    assert params["redirect_uri"] == ["http://127.0.0.1:7895"]
    assert autorisation["redirect_uri"] == "http://127.0.0.1:7895"
    assert "/oauth/youtube/callback" not in autorisation["url"]
    assert "localhost" not in autorisation["url"]
    assert SECRET not in autorisation["url"]


def test_echange_code_meme_redirect_uri_exacte_et_refresh():
    agents.importer_client_secret_google(
        contenu_google_bureau(), "client_secret.json")
    autorisation = agents.url_autorisation_youtube()
    state = parse_qs(urlparse(autorisation["url"]).query)["state"][0]

    def handler(request):
        corps = parse_qs(request.content.decode())
        assert corps["redirect_uri"] == ["http://127.0.0.1:7895"]
        assert corps["grant_type"] == ["authorization_code"]
        return httpx.Response(200, json={
            "access_token": "acces-youtube", "refresh_token": "refresh-yt",
            "expires_in": 3600})

    r = asyncio.run(agents.terminer_autorisation_youtube(
        "code-google", state, transport=httpx.MockTransport(handler)))
    assert r["connecte"] and r["refresh_automatique"]
    assert agents._jeton("youtube_refresh") == "refresh-yt"


def test_state_invalide_refuse_v66():
    agents.importer_client_secret_google(
        contenu_google_bureau(), "client_secret.json")
    agents.url_autorisation_youtube()
    with pytest.raises(agents.ErreurStudio, match="expirée ou non reconnue"):
        asyncio.run(agents.terminer_autorisation_youtube(
            "code", "mauvais-state"))


def test_retour_google_sur_racine_sans_chemin(monkeypatch):
    appels = []

    async def faux_terminer(code, state, transport=None):
        appels.append((code, state))
        return {"connecte": True}

    monkeypatch.setattr(agents, "terminer_autorisation_youtube",
                        faux_terminer)
    with TestClient(app) as client:
        # Page normale sans paramètres OAuth.
        r = client.get("/")
        assert r.status_code == 200 and "STUDIO" in r.text
        # Retour Google boucle locale : racine + code + state.
        r = client.get("/", params={"code": "code-google",
                                    "state": "etat-valide",
                                    "scope": "youtube"})
        assert r.status_code == 200
        assert "Chaîne YouTube connectée" in r.text
        assert appels == [("code-google", "etat-valide")]
        # Refus Google sur la racine.
        r = client.get("/", params={"error": "access_denied",
                                    "state": "etat-valide"})
        assert r.status_code == 200
        assert "Autorisation YouTube à refaire" in r.text
        # Alias historique toujours fonctionnel, mais plus utilisé
        # dans l'URL d'autorisation.
        r = client.get("/oauth/youtube/callback",
                       params={"error": "access_denied"})
        assert r.status_code == 200
        assert "Autorisation YouTube à refaire" in r.text
