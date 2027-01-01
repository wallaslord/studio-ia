"""STUDIO-IA v6.9 — TikTok Sandbox Login Kit + Content Posting."""
import asyncio
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from server import agents
from server.app import app

RACINE = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def dossier_tmp(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path))
    yield tmp_path


def test_sandbox_identifiants_separes_et_url_pkce():
    r = agents.enregistrer_identifiants_tiktok(
        "sandbox", "sandbox-key-test", "sandbox-secret-test")
    assert r["environnement"] == "sandbox"
    assert r["configure"] is True
    assert "sandbox-secret-test" not in json.dumps(r)
    assert agents._jeton("tiktok_client_key") == ""
    auth = agents.url_autorisation_tiktok("sandbox")
    params = parse_qs(urlparse(auth["url"]).query)
    assert auth["url"].startswith("https://www.tiktok.com/v2/auth/authorize/")
    assert params["client_key"] == ["sandbox-key-test"]
    assert params["scope"] == ["user.info.basic,user.info.profile,user.info.stats,video.list,video.upload,video.publish"]
    assert params["redirect_uri"] == [
        "http://127.0.0.1:7895/oauth/tiktok/callback"]
    assert params["code_challenge_method"] == ["S256"]
    assert params["code_challenge"][0]
    assert params["state"][0]


def test_callback_echange_pkce_et_user_info():
    agents.enregistrer_identifiants_tiktok(
        "sandbox", "sandbox-key-test", "sandbox-secret-test")
    auth = agents.url_autorisation_tiktok("sandbox")
    state = parse_qs(urlparse(auth["url"]).query)["state"][0]
    vues = []

    def handler(request):
        vues.append((request.method, str(request.url)))
        if "oauth/token" in str(request.url):
            corps = parse_qs(request.content.decode())
            assert corps["client_key"] == ["sandbox-key-test"]
            assert corps["redirect_uri"] == [
                "http://127.0.0.1:7895/oauth/tiktok/callback"]
            assert corps["code_verifier"][0]
            return httpx.Response(200, json={
                "access_token": "acces-sandbox",
                "refresh_token": "refresh-sandbox", "expires_in": 86400,
                "scope": "user.info.basic,video.upload,video.publish"})
        assert "user/info" in str(request.url)
        return httpx.Response(200, json={"data": {"user": {
            "open_id": "open-test", "display_name": "Wallas Test"}}})

    resultat = asyncio.run(agents.terminer_autorisation_tiktok(
        "code-test", state, transport=httpx.MockTransport(handler)))
    assert resultat["connecte"] is True
    assert resultat["display_name"] == "Wallas Test"
    assert agents._jeton("tiktok_sandbox") == "acces-sandbox"
    assert agents._jeton("tiktok") == ""
    assert len(vues) == 2


def test_direct_sandbox_autorise_sans_audit_production_bloque():
    agents.enregistrer_identifiants_tiktok("sandbox", "k", "s")
    r = agents.regler_mode_publication(tiktok_mode="direct")
    assert r["reglages"]["tiktok_mode"] == "direct"
    agents.enregistrer_identifiants_tiktok("production", "k2", "s2")
    agents.regler_mode_publication(tiktok_mode="brouillon")
    with pytest.raises(agents.ErreurStudio):
        agents.regler_mode_publication(tiktok_mode="direct")


def test_routes_et_interface_sandbox():
    client = TestClient(app)
    r = client.post("/api/tiktok/identifiants", json={
        "environnement": "sandbox", "client_key": "k-test",
        "client_secret": "s-test"})
    assert r.status_code == 200
    assert "s-test" not in r.text
    r = client.get("/api/tiktok/connexion")
    assert r.status_code == 200 and r.json()["configure"] is True
    r = client.get("/api/tiktok/autorisation?environnement=sandbox")
    assert r.status_code == 200
    assert "user.info.profile" in r.json()["url"] and "user.info.stats" in r.json()["url"] and "video.list" in r.json()["url"]
    html = (RACINE / "web" / "index.html").read_text(encoding="utf-8")
    js = (RACINE / "web" / "assets" / "studio.js").read_text(encoding="utf-8")
    assert "tiktok-sandbox-section" in html
    assert "http://127.0.0.1:7895/oauth/tiktok/callback" in html
    assert "data-connecter-tiktok" in html
    assert "/api/tiktok/autorisation" in js
    assert agents.STUDIO_VERSION in ("6.9", "6.10", "6.11", "6.12", "6.15", "6.16", "6.19")
