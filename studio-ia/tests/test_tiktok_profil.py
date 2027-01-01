"""Données compte TikTok : profil/stats/vues, repli honnête sans scopes."""
import asyncio
import json
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from server import agents
from server.app import app

RACINE = Path(__file__).resolve().parent.parent
SCOPES = ("user.info.basic,user.info.profile,user.info.stats,"
          "video.list,video.upload,video.publish")


@pytest.fixture(autouse=True)
def dossier_tmp(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path))
    yield tmp_path


def _connecter(expire_dans=3600):
    agents.enregistrer_identifiants_tiktok("sandbox", "cle-test",
                                           "secret-test")
    agents.enregistrer_jeton("tiktok_sandbox", "acces-test")
    agents.enregistrer_jeton("tiktok_sandbox_refresh", "refresh-test")
    agents.enregistrer_jeton("tiktok_sandbox_expire",
                             str(int(time.time()) + expire_dans))


def _refus_scope(message="Scope not authorized."):
    return httpx.Response(403, json={"data": {}, "error": {
        "code": "scope_not_authorized", "message": message,
        "log_id": "LOG-SCOPE-1"}})


def test_scopes_autorisation_et_note_reautorisation():
    agents.enregistrer_identifiants_tiktok("sandbox", "cle-test",
                                           "secret-test")
    auth = agents.url_autorisation_tiktok("sandbox")
    params = parse_qs(urlparse(auth["url"]).query)
    assert params["scope"] == [SCOPES]
    assert auth["scopes"] == SCOPES.split(",")
    for scope in ("user.info.profile", "user.info.stats", "video.list"):
        assert scope in auth["note_scopes"]
    assert "Sandbox ET Production" in auth["note_scopes"]
    assert "ré-autoriser" in auth["note_scopes"]
    connexion = agents.etat_connexion_tiktok()
    assert connexion["scopes"] == SCOPES.split(",")
    assert connexion["note_scopes"] == auth["note_scopes"]


def test_profil_complet_stats_et_vues_recentes():
    _connecter()
    vues = []

    def handler(req):
        vues.append(req)
        assert req.headers["authorization"] == "Bearer acces-test"
        if "/v2/user/info/" in str(req.url):
            champs = parse_qs(urlparse(str(req.url)).query)["fields"][0]
            assert champs == ("display_name,username,avatar_url,"
                              "bio_description,is_verified,"
                              "follower_count,following_count,"
                              "likes_count,video_count")
            return httpx.Response(200, json={"data": {"user": {
                "display_name": "Doc Choc", "username": "doc2choc25",
                "avatar_url": "https://exemple.test/avatar.jpg",
                "bio_description": "Bio réelle", "is_verified": False,
                "follower_count": 2541, "following_count": 87,
                "likes_count": 41230, "video_count": 63}},
                "error": {"code": "ok", "message": "", "log_id": "L1"}})
        assert req.method == "POST"
        assert "/v2/video/list/" in str(req.url)
        champs = parse_qs(urlparse(str(req.url)).query)["fields"][0]
        assert champs == ("id,title,view_count,like_count,"
                          "comment_count,share_count,create_time")
        assert json.loads(req.content) == {"max_count": 20}
        return httpx.Response(200, json={"data": {"videos": [{
            "id": "v1", "title": "Vidéo récente", "view_count": 12345,
            "like_count": 678, "comment_count": 9, "share_count": 4,
            "create_time": 1767225600}]},
            "error": {"code": "ok", "message": "", "log_id": "L2"}})

    r = asyncio.run(agents.profil_tiktok(
        transport=httpx.MockTransport(handler)))
    assert r["ok"] is True and r["connecte"] is True
    assert r["environnement"] == "sandbox"
    assert r["stats_disponibles"] is True
    assert r["videos_disponibles"] is True
    assert r["reautorisation_requise"] is False
    assert r["erreur_exacte"] == "" and r["videos_erreur_exacte"] == ""
    assert r["profil"]["username"] == "doc2choc25"
    assert r["profil"]["follower_count"] == 2541
    assert r["profil"]["following_count"] == 87
    assert r["profil"]["likes_count"] == 41230
    assert r["profil"]["video_count"] == 63
    assert r["videos"][0]["view_count"] == 12345
    assert len(vues) == 2
    cache = agents.charger()["reglages"]["tiktok_profil_cache"]
    assert cache["profil"]["follower_count"] == 2541
    assert cache["videos"][0]["view_count"] == 12345
    assert "acces-test" not in json.dumps(cache)
    assert agents.charger()["reglages"]["tiktok_display_name"] == "Doc Choc"


def test_refus_scope_repli_basic_erreur_exacte_jeton_intact():
    _connecter()

    def handler(req):
        if "/v2/user/info/" in str(req.url):
            champs = parse_qs(urlparse(str(req.url)).query)["fields"][0]
            if "follower_count" in champs:
                return _refus_scope()
            assert champs == "open_id,union_id,avatar_url,display_name"
            return httpx.Response(200, json={"data": {"user": {
                "open_id": "oid", "union_id": "uid",
                "avatar_url": "https://exemple.test/a.jpg",
                "display_name": "Doc Choc"}},
                "error": {"code": "ok", "message": "", "log_id": "L"}})
        return _refus_scope("Video list scope not authorized.")

    r = asyncio.run(agents.profil_tiktok(
        transport=httpx.MockTransport(handler)))
    assert r["ok"] is True and r["connecte"] is True
    assert r["profil"]["display_name"] == "Doc Choc"
    assert r["profil"]["avatar_url"].endswith("/a.jpg")
    # Aucun chiffre inventé : tout ce qui est refusé vaut None.
    assert r["profil"]["username"] == ""
    assert r["profil"]["follower_count"] is None
    assert r["profil"]["likes_count"] is None
    assert r["profil"]["video_count"] is None
    assert r["stats_disponibles"] is False
    assert r["videos"] == [] and r["videos_disponibles"] is False
    assert r["reautorisation_requise"] is True
    assert "scope_not_authorized" in r["erreur_exacte"]
    assert "Scope not authorized." in r["erreur_exacte"]
    assert "LOG-SCOPE-1" in r["erreur_exacte"]
    assert "Video list scope not authorized." in r["videos_erreur_exacte"]
    assert "ré-autoriser" in r["message"]
    assert agents._jeton("tiktok_sandbox") == "acces-test"


def test_stats_ok_mais_video_list_refusee():
    _connecter()

    def handler(req):
        if "/v2/user/info/" in str(req.url):
            return httpx.Response(200, json={"data": {"user": {
                "display_name": "Doc", "username": "doc2choc25",
                "follower_count": 10, "following_count": 2,
                "likes_count": 30, "video_count": 4}},
                "error": {"code": "ok", "message": "", "log_id": "L"}})
        return _refus_scope()

    r = asyncio.run(agents.profil_tiktok(
        transport=httpx.MockTransport(handler)))
    assert r["stats_disponibles"] is True
    assert r["profil"]["follower_count"] == 10
    assert r["videos"] == [] and r["videos_disponibles"] is False
    assert "scope_not_authorized" in r["videos_erreur_exacte"]
    assert r["reautorisation_requise"] is True


def test_non_connecte_aucun_appel_et_route_honnete():
    def handler(req):  # ne doit jamais être appelé
        raise AssertionError("appel TikTok sans compte connecté")

    r = asyncio.run(agents.profil_tiktok(
        transport=httpx.MockTransport(handler)))
    assert r["ok"] is False and r["connecte"] is False
    assert r["profil"] is None and r["videos"] == []
    assert "non connecté" in r["message"]
    reponse = TestClient(app).get("/api/tiktok/profil")
    assert reponse.status_code == 200
    assert reponse.json()["connecte"] is False
    assert reponse.json()["profil"] is None
    assert reponse.headers["cache-control"].startswith("no-store")


def test_jeton_expire_renouvele_avant_profil():
    _connecter(expire_dans=-10)

    def handler(req):
        if "oauth/token" in str(req.url):
            corps = parse_qs(req.content.decode())
            assert corps["grant_type"] == ["refresh_token"]
            assert corps["client_key"] == ["cle-test"]
            return httpx.Response(200, json={
                "access_token": "acces-neuf",
                "refresh_token": "refresh-neuf", "expires_in": 86400,
                "scope": SCOPES})
        assert req.headers["authorization"] == "Bearer acces-neuf"
        if "/v2/user/info/" in str(req.url):
            return httpx.Response(200, json={"data": {"user": {
                "display_name": "Doc", "username": "doc2choc25",
                "follower_count": 1}},
                "error": {"code": "ok", "message": "", "log_id": "L"}})
        return httpx.Response(200, json={"data": {"videos": []},
            "error": {"code": "ok", "message": "", "log_id": "L"}})

    r = asyncio.run(agents.profil_tiktok(
        transport=httpx.MockTransport(handler)))
    assert r["ok"] is True and r["profil"]["follower_count"] == 1
    assert agents._jeton("tiktok_sandbox") == "acces-neuf"


def test_interface_carte_et_comptes():
    html = (RACINE / "web" / "index.html").read_text(encoding="utf-8")
    js = (RACINE / "web" / "assets" / "studio.js").read_text(
        encoding="utf-8")
    css = (RACINE / "web" / "assets" / "studio.css").read_text(
        encoding="utf-8")
    assert "data-tiktok-profil" in html
    assert "data-rafraichir-tiktok-profil" in html
    assert "user.info.profile" in html and "user.info.stats" in html
    assert "video.list" in html and "ré-autoriser" in html
    assert "/api/tiktok/profil" in js
    assert "data-tiktok-profil" in js  # carte TikTok (monétisation)
    for libelle in ("Abonnés", "Abonnements", "J'aime totaux",
                    "Vues récentes", "follower_count", "view_count",
                    "erreur_exacte", "reautorisation_requise"):
        assert libelle in js
    assert ".tiktok-profil" in css and ".tiktok-avatar" in css
