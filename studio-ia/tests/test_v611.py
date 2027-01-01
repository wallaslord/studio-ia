"""v6.11 — PKCE TikTok Desktop hex + erreurs OAuth exactes."""
import asyncio, hashlib, json
from urllib.parse import parse_qs, urlparse
import httpx, pytest
from fastapi.testclient import TestClient
from server import agents
from server.app import app

@pytest.fixture(autouse=True)
def dossier_tmp(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path)); yield tmp_path

def _auth():
    agents.enregistrer_identifiants_tiktok("sandbox", "cle-test", "secret-test")
    a = agents.url_autorisation_tiktok("sandbox")
    return a, parse_qs(urlparse(a["url"]).query)

def test_challenge_hex_tiktok_desktop_et_verifier_disque():
    _, p = _auth()
    verifier = agents._jeton("tiktok_pkce_verifier")  # coffre disque
    assert 43 <= len(verifier) <= 128
    assert p["code_challenge"] == [hashlib.sha256(verifier.encode()).hexdigest()]
    assert len(p["code_challenge"][0]) == 64
    assert agents.STUDIO_VERSION in ("6.11", "6.12", "6.15", "6.16", "6.19")

def test_succes_mock_corps_exact_et_verifier_supprime():
    _, p = _auth(); state = p["state"][0]
    def handler(req):
        if "oauth/token" in str(req.url):
            assert req.headers["content-type"].startswith(
                "application/x-www-form-urlencoded")
            c = parse_qs(req.content.decode())
            assert c["grant_type"] == ["authorization_code"]
            assert c["client_key"] == ["cle-test"]
            assert c["client_secret"] == ["secret-test"]
            assert c["code"] == ["code-test"]
            assert c["redirect_uri"] == [
                "http://127.0.0.1:7895/oauth/tiktok/callback"]
            assert hashlib.sha256(
                c["code_verifier"][0].encode()).hexdigest() == \
                p["code_challenge"][0]
            return httpx.Response(200, json={
                "access_token": "acces", "refresh_token": "refresh",
                "expires_in": 7200, "open_id": "oid",
                "scope": "user.info.basic,video.upload,video.publish"})
        return httpx.Response(200, json={"data": {"user": {
            "open_id": "oid", "display_name": "Test"}}})
    r = asyncio.run(agents.terminer_autorisation_tiktok(
        "code-test", state, transport=httpx.MockTransport(handler)))
    assert r["connecte"] is True
    assert agents._jeton("tiktok_sandbox") == "acces"
    assert agents._jeton("tiktok_pkce_verifier") == ""
    journal = json.dumps(agents.charger()["journal"])
    assert "tiktok_oauth_ok" in journal and "secret-test" not in journal

@pytest.mark.parametrize("statut,code,desc", [
    (200, "invalid_grant", "Code verifier mismatch."),
    (401, "invalid_client", "Client secret is incorrect."),
    (200, "invalid_request",
     "Redirect_uri is not matched with the uri when requesting code."),
])
def test_erreurs_tiktok_exactes_page_et_journal(statut, code, desc):
    _, p = _auth(); state = p["state"][0]
    def handler(req):
        return httpx.Response(statut, json={
            "error": code, "error_description": desc, "log_id": "LOG123"})
    with pytest.raises(agents.ErreurStudio) as e:
        asyncio.run(agents.terminer_autorisation_tiktok(
            "code-test", state, transport=httpx.MockTransport(handler)))
    msg = str(e.value)
    assert code in msg and desc in msg and "LOG123" in msg
    assert "secret-test" not in msg and "sans jeton" not in msg
    journal = json.dumps(agents.charger()["journal"])
    assert code in journal and desc in journal
    assert "secret-test" not in journal
    assert agents._jeton("tiktok_sandbox") == ""

def test_callback_error_description_exacte_echappee():
    c = TestClient(app, raise_server_exceptions=False)
    r = c.get("/oauth/tiktok/callback", params={
        "error": "access_denied",
        "error_description": "Refus <script>alert(1)</script>"})
    assert "access_denied" in r.text and "Refus" in r.text
    assert "<script>alert(1)</script>" not in r.text
