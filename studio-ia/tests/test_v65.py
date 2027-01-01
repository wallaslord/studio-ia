import asyncio
import json
import os
import stat
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from server import agents
from server.app import app

ROOT = Path(__file__).resolve().parent.parent
CID = "123456789012-abcdef.apps.googleusercontent.com"
SECRET = "GOCSPX-secret-a-ne-jamais-afficher"


@pytest.fixture(autouse=True)
def dossier_tmp(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path))
    yield tmp_path


def contenu_google():
    return json.dumps({"installed": {
        "client_id": CID, "client_secret": SECRET,
        "project_id": "studio-ia-test",
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": ["http://localhost"]}})


def test_import_client_secret_google_coffre_sans_reaffichage(dossier_tmp):
    r = agents.importer_client_secret_google(
        contenu_google(), "client_secret_123.json")
    assert r["ok"] and "✅ YouTube configuré" in r["message"]
    assert agents._jeton("youtube_client_id") == CID
    assert agents._jeton("youtube_client_secret") == SECRET
    assert stat.S_IMODE(os.stat(dossier_tmp / "coffre.json").st_mode) == 0o600
    for sortie in (json.dumps(r), json.dumps(agents.cles_api_etat()),
                   (dossier_tmp / "etat.json").read_text()):
        assert SECRET not in sortie
        assert CID not in sortie
    carte = next(c for c in r["cles_api"] if c["service"] == "youtube")
    assert carte["oauth_configure"] is True
    assert carte["chaine_connectee"] is False


@pytest.mark.parametrize("contenu,nom", [
    ("pas du json", "client_secret.json"),
    (json.dumps({"installed": {"client_id": CID}}), "client_secret.json"),
    (json.dumps({"installed": {"client_id": "avec espace",
                               "client_secret": SECRET}}),
     "client_secret.json"),
    (contenu_google(), "client_secret.pdf"),
    ("x" * 200001, "client_secret.json"),
])
def test_import_google_invalide_refus_propre(contenu, nom):
    with pytest.raises(agents.ErreurStudio) as exc:
        agents.importer_client_secret_google(contenu, nom)
    assert SECRET not in str(exc.value)
    assert not agents._jeton("youtube_client_secret")


def test_import_tiktok_json_et_txt_sans_copier_coller():
    r = agents.importer_identifiants_fichier(
        "tiktok", json.dumps({"client_key": "cle-tiktok",
                              "client_secret": "secret-tiktok"}),
        "tiktok.json")
    assert "✅ TikTok configuré" in r["message"]
    assert "secret-tiktok" not in json.dumps(r)
    r = agents.importer_identifiants_fichier(
        "tiktok", "client_key=cle2\nclient_secret=secret2", "tiktok.txt")
    assert agents._jeton("tiktok_client_key") == "cle2"


def test_url_autorisation_et_callback_mocke_complet():
    agents.importer_client_secret_google(contenu_google(),
                                         "client_secret.json")
    autorisation = agents.url_autorisation_youtube()
    assert autorisation["url"].startswith(
        "https://accounts.google.com/o/oauth2/v2/auth?")
    assert "youtube.upload" in autorisation["url"]
    assert "127.0.0.1%3A7895" in autorisation["url"]
    assert SECRET not in autorisation["url"]
    from urllib.parse import parse_qs, urlparse
    state = parse_qs(urlparse(autorisation["url"]).query)["state"][0]

    def handler(request):
        assert request.url.host == "oauth2.googleapis.com"
        corps = request.content.decode()
        assert "grant_type=authorization_code" in corps
        assert "code=code-google" in corps
        return httpx.Response(200, json={
            "access_token": "acces-youtube", "refresh_token": "refresh-youtube",
            "expires_in": 3600})
    r = asyncio.run(agents.terminer_autorisation_youtube(
        "code-google", state, transport=httpx.MockTransport(handler)))
    assert r["connecte"] and r["refresh_automatique"]
    assert agents._jeton("youtube") == "acces-youtube"
    assert "acces-youtube" not in json.dumps(r)


def test_callback_state_invalide_refuse():
    agents.importer_client_secret_google(contenu_google(),
                                         "client_secret.json")
    agents.url_autorisation_youtube()
    with pytest.raises(agents.ErreurStudio, match="expirée ou non reconnue"):
        asyncio.run(agents.terminer_autorisation_youtube(
            "code", "mauvais-state"))


def test_tester_connexion_youtube_mockee():
    agents.enregistrer_jeton("youtube", "acces-youtube")
    agents.enregistrer_jeton("youtube_expire", "9999999999")

    def handler(request):
        assert request.headers["authorization"] == "Bearer acces-youtube"
        return httpx.Response(200, json={"items": [{
            "id": "UC123", "snippet": {"title": "Chaîne de Wallas"}}]})
    r = asyncio.run(agents.tester_connexion_youtube(
        transport=httpx.MockTransport(handler)))
    assert r["ok"] and r["chaine"]["titre"] == "Chaîne de Wallas"
    assert "acces-youtube" not in json.dumps(r)


def test_routes_import_autorisation_callback_et_test():
    with TestClient(app) as client:
        r = client.post("/api/youtube/importer-client-secret", json={
            "service": "youtube", "nom_fichier": "client_secret.json",
            "contenu": contenu_google()})
        assert r.status_code == 200, r.text
        assert "✅ YouTube configuré" in r.json()["message"]
        assert SECRET not in r.text and CID not in r.text
        r = client.get("/api/youtube/connexion")
        assert r.status_code == 200 and r.json()["configure"] is True
        r = client.get("/api/youtube/autorisation")
        assert r.status_code == 200 and SECRET not in r.text
        r = client.get("/oauth/youtube/callback",
                       params={"error": "access_denied"})
        assert r.status_code == 200
        assert "Autorisation YouTube à refaire" in r.text
        r = client.post("/api/youtube/tester-connexion", json={})
        assert r.status_code >= 400
        assert "Autoriser ma chaîne" in r.json()["erreur"]


def test_ui_import_drag_drop_3_etapes_deux_endroits():
    html = (ROOT / "web/index.html").read_text(encoding="utf-8")
    js = (ROOT / "web/assets/studio.js").read_text(encoding="utf-8")
    css = (ROOT / "web/assets/studio.css").read_text(encoding="utf-8")
    for texte in (
            "YouTube en un clic — aucun copier-coller",
            "1. Télécharger au format JSON",
            "2. Importer ici",
            "3. Autoriser ma chaîne",
            "Importer le fichier Google (client_secret.json)",
            "Glisse le fichier Google ici",
            "data-import-youtube", "data-zone-import-youtube",
            "data-autoriser-youtube", "data-tester-youtube",
            "data-import-oauth", "Importer le fichier d'identifiants"):
        assert texte in html + js, texte
    # Bouton présent dans Réseaux sociaux (HTML) ET carte Mes clés API (JS).
    assert html.count("data-import-youtube") >= 1
    assert js.count("data-import-youtube") >= 2
    assert "fichier.text()" in js
    assert "dataTransfer" in js and "'drop'" in js
    assert "/api/youtube/importer-client-secret" in js
    assert "/api/youtube/autorisation" in js
    assert "/api/youtube/tester-connexion" in js
    assert ".zone-import.survol" in css
    # Secours manuel : plus aucun champ OAuth long obligatoire.
    assert 'name="client_id" type="password" autocomplete="off" required' not in html
    assert 'name="client_secret" type="password" autocomplete="off" required' not in html
