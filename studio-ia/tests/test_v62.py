"""v6.2 : OAuth durable (échange + refresh), WordPress Basic, UI complète."""
import asyncio
import base64
import os
import pathlib
import sys

import httpx
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")

from server import agents, usine  # noqa: E402


@pytest.fixture(autouse=True)
def stockage(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path / "contenu"))
    yield


def _transport(reponses):
    appels = []

    def handler(request):
        appels.append((str(request.url), request.content.decode()))
        return reponses.pop(0)

    return httpx.MockTransport(handler), appels


def test_oauth_youtube_echange_et_refresh_automatique():
    transport, appels = _transport([
        httpx.Response(200, json={"access_token": "acces1",
                                  "refresh_token": "refresh1",
                                  "expires_in": 3600}),
        httpx.Response(200, json={"access_token": "acces2",
                                  "expires_in": 3600}),
    ])
    r = asyncio.run(agents.echanger_code_oauth(
        "youtube", "code123", "http://127.0.0.1:7895/",
        "cid", "secret", transport=transport))
    assert r["connecte"] and r["refresh_automatique"]
    assert agents._jeton("youtube") == "acces1"
    assert agents._jeton("youtube_refresh") == "refresh1"
    # Jeton encore valide : aucun appel réseau.
    assert asyncio.run(agents._jeton_frais("youtube",
                                           transport=transport)) == "acces1"
    assert len(appels) == 1
    # Expiré : refresh automatique.
    agents.enregistrer_jeton("youtube_expire", "1")
    assert asyncio.run(agents._jeton_frais("youtube",
                                           transport=transport)) == "acces2"
    assert "grant_type=refresh_token" in appels[1][1]
    assert "refresh_token=refresh1" in appels[1][1]


def test_oauth_tiktok_client_key_et_refus_propre():
    transport, appels = _transport([
        httpx.Response(200, json={"access_token": "tt1",
                                  "refresh_token": "ttr",
                                  "expires_in": 86400}),
    ])
    r = asyncio.run(agents.echanger_code_oauth(
        "tiktok", "code", "https://exemple.fr/callback",
        "cle", "secret", transport=transport))
    assert r["connecte"]
    assert "client_key=cle" in appels[0][1]
    transport2, _ = _transport([httpx.Response(400, text="bad code")])
    with pytest.raises(agents.ErreurStudio):
        asyncio.run(agents.echanger_code_oauth(
            "tiktok", "mauvais", "", transport=transport2))


def test_wordpress_basic_auth_utilisateur_app_password(monkeypatch):
    etat = agents.charger()
    etat["articles"] = [{"id": "a1", "titre": "T", "meta_description": "M",
                         "export": {"html": "/tmp/x.html"}}]
    agents.sauver(etat)
    pathlib.Path("/tmp/x.html").write_text(
        "<html><body>corps</body></html>", encoding="utf-8")
    agents.enregistrer_jeton("wordpress", "wallas:abcd efgh ijkl")
    vu = {}

    def handler(request):
        vu["auth"] = request.headers.get("authorization")
        return httpx.Response(201, json={"id": 7, "link": "https://s.fr/a"})

    art = asyncio.run(usine.publier_article(
        "a1", "https://s.fr", transport=httpx.MockTransport(handler)))
    attendu = "Basic " + base64.b64encode(
        b"wallas:abcdefghijkl").decode()
    assert vu["auth"] == attendu
    assert art["publication"]["statut"] == "brouillon_wordpress"


def test_ui_oauth_et_toutes_options_jeton():
    html = (ROOT / "web/index.html").read_text(encoding="utf-8")
    js = (ROOT / "web/assets/studio.js").read_text(encoding="utf-8")
    assert 'id="form-oauth"' in html and "/api/oauth/echanger" in js
    for valeur in ("coverr", "instagram", "facebook", "wordpress",
                   "pexels", "youtube", "tiktok"):
        assert f'value="{valeur}"' in html
