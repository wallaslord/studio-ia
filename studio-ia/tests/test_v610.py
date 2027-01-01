"""v6.10 — le code d'autorisation ne bloque plus l'écran TikTok."""
import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse
import pytest
from fastapi.testclient import TestClient
from server import agents
from server.app import app
RACINE = Path(__file__).resolve().parent.parent

@pytest.fixture(autouse=True)
def dossier_tmp(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path)); yield tmp_path

def test_champ_code_non_requis_et_flux_sans_code():
    html = (RACINE/"web"/"index.html").read_text(encoding="utf-8")
    champ = re.search(r'<input name="code"[^>]*>', html).group(0)
    assert "required" not in champ
    js = (RACINE/"web"/"assets"/"studio.js").read_text(encoding="utf-8")
    assert "/api/tiktok/autorisation?environnement=sandbox" in js
    assert agents.STUDIO_VERSION in ("6.10", "6.11", "6.12", "6.15", "6.16", "6.19")

def test_cle_secret_seuls_url_autorisation_complete():
    c = TestClient(app)
    r = c.post("/api/tiktok/identifiants", json={"environnement":"sandbox",
        "client_key":"cle-test","client_secret":"secret-test"})
    assert r.status_code == 200 and "secret-test" not in r.text
    r = c.get("/api/tiktok/autorisation?environnement=sandbox")
    assert r.status_code == 200
    p = parse_qs(urlparse(r.json()["url"]).query)
    assert p["scope"] == ["user.info.basic,user.info.profile,user.info.stats,video.list,video.upload,video.publish"]
    assert p["redirect_uri"] == ["http://127.0.0.1:7895/oauth/tiktok/callback"]
    assert p["code_challenge_method"] == ["S256"] and p["code_challenge"][0]
    assert p["state"][0] and p["client_key"] == ["cle-test"]
