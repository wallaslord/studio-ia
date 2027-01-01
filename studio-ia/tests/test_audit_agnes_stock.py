"""Audit Agnes + stock (v6.15) : régressions en mock fidèle.

Aucune vraie clé, aucun réseau : httpx.MockTransport reproduit le
schéma officiel agnes-video-2.5-flash et les réponses stock.
"""
import asyncio
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import httpx  # noqa: E402
import pytest  # noqa: E402
from server import agnes, moteur_video  # noqa: E402

MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 50000


def _run(coro):
    return asyncio.run(coro)


# ——— Agnes : schéma, auth, erreurs ———

def test_corps_reference_et_limites():
    c = agnes.corps_requete("x", 99, "paysage",
                            images=["https://ex.fr/a.jpg"])
    assert c["mode"] == "reference" and c["seconds"] == "12"
    assert c["aspect_ratio"] == "16:9"
    with pytest.raises(ValueError):
        agnes.corps_requete("x", 8, "portrait",
                            images=[f"https://ex.fr/{i}.jpg" for i in range(6)])
    with pytest.raises(ValueError):  # keyframe + reference incompatibles
        agnes.corps_requete("x", 8, "portrait", "https://ex.fr/a.jpg",
                            images=["https://ex.fr/b.jpg"])


def test_cle_bearer_normalisee_et_cache_seed_frame():
    assert agnes.nettoyer_cle(' Bearer "abc123" ') == "abc123"
    base = agnes.cle_plan("p", 8, "portrait")
    assert base != agnes.cle_plan("p", 8, "portrait", seed=42)
    assert base != agnes.cle_plan("p", 8, "portrait",
                                  image_depart_url="https://ex.fr/a.jpg")


@pytest.mark.parametrize("statut,mot", [
    (400, "corriger"), (401, "recopier la clé"), (402, "aucun payant"),
    (403, "aucun payant"), (429, "attendre"), (503, "panne temporaire")])
def test_erreurs_creation_exactes_bloquantes(tmp_path, statut, mot):
    def handler(req):
        assert req.headers["authorization"] == "Bearer FAKE"
        return httpx.Response(statut, json={"detail": "size must be 720P"})
    r = _run(agnes.generer_plan("p", 8, "portrait", "Bearer FAKE", tmp_path,
                                transport=httpx.MockTransport(handler),
                                intervalle_s=0))
    assert not r["ok"] and r["code_http"] == statut and r["bloquant"]
    assert mot in r["erreur"] and "FAKE" not in r["erreur"]


def test_polling_401_terminal_pas_900s(tmp_path):
    appels = []

    def handler(req):
        appels.append(req.method)
        if req.method == "POST":
            return httpx.Response(200, json={"video_id": "v1",
                                             "status": "queued"})
        return httpx.Response(401, json={"detail": "invalid api key"})
    r = _run(agnes.generer_plan("p", 8, "portrait", "FAKE", tmp_path,
                                transport=httpx.MockTransport(handler),
                                intervalle_s=0, delai_max_s=900))
    assert appels == ["POST", "GET"]  # avant : boucle 15 min
    assert r["code_http"] == 401 and "recopier la clé" in r["erreur"]


def test_polling_ignore_url_avant_completed_et_reprise(tmp_path):
    suivis = {"n": 0}

    def handler(req):
        if req.method == "POST":
            return httpx.Response(200, json={"video_id": "v1",
                                             "status": "queued",
                                             "url": "https://cdn/preview.jpg"})
        if "agnesapi" in str(req.url):
            suivis["n"] += 1
            assert "model_name=agnes-video-2.5-flash" in str(req.url)
            if suivis["n"] == 1:
                return httpx.Response(200, json={
                    "status": "processing",
                    "url": "https://cdn/preview.jpg"})
            return httpx.Response(200, json={"status": "completed",
                                             "url": "/clip.mp4"})
        return httpx.Response(200, content=MP4,
                              headers={"content-type": "video/mp4"})

    async def dormir(_s):
        pass
    r = _run(agnes.generer_plan("p", 8, "portrait", "FAKE", tmp_path,
                                transport=httpx.MockTransport(handler),
                                intervalle_s=0, dormir=dormir))
    assert r["ok"] and suivis["n"] == 2
    assert agnes.fichier_mp4_valide(r["chemin_local"])


def test_html_refuse_et_cache_corrompu_purge(tmp_path):
    def handler(req):
        if req.method == "POST":
            return httpx.Response(200, json={"video_id": "v2",
                                             "status": "completed",
                                             "url": "https://cdn/clip.mp4"})
        return httpx.Response(200, content=b"<html>login</html>" * 2000,
                              headers={"content-type": "text/html"})
    r = _run(agnes.generer_plan("p", 8, "portrait", "FAKE", tmp_path,
                                transport=httpx.MockTransport(handler),
                                intervalle_s=0))
    assert not r["ok"] and "page" in r["erreur"]
    assert not list((tmp_path / "agnes").glob("*.mp4"))


def test_horloge_future_attente_bornee(tmp_path):
    attentes = []

    async def dormir(s):
        attentes.append(s)
    (tmp_path / "agnes_file.json").write_text(json.dumps(
        {"plans": {}, "derniere_creation": 1000 + 86400}))
    r = _run(agnes.generer_plan(
        "p", 8, "portrait", "FAKE", tmp_path,
        transport=httpx.MockTransport(
            lambda req: httpx.Response(402, json={})),
        intervalle_s=65, horloge=lambda: 1000.0, dormir=dormir))
    assert attentes and attentes[0] <= 65  # avant : 86465 s
    assert r["code_http"] == 402


def test_media_plan_paysage_dimensions():
    m = agnes.media_plan({"chemin_local": "/x.mp4"}, "S", 8, "paysage")
    assert (m["largeur"], m["hauteur"]) == (1280, 704)


# ——— Stock Pixabay / Pexels / Coverr ———

def test_stock_erreurs_nommees_et_coverr_premium_ecarte():
    notes, requetes = [], []

    def handler(req):
        requetes.append(str(req.url))
        if "pixabay" in str(req.url):
            return httpx.Response(429, text="rate")
        if "coverr" in str(req.url):
            return httpx.Response(200, json={"hits": [
                {"title": "premium", "is_premium": True, "duration": 9,
                 "urls": {"mp4": "https://cdn/wm.mp4"}},
                {"title": "city street", "is_premium": False,
                 "duration": 9, "width": 720, "height": 1280,
                 "urls": {"mp4": "https://cdn/ok.mp4",
                          "mp4_download": "https://cdn/original.mp4"}}]})
        return httpx.Response(401, text="bad key")
    medias = _run(moteur_video.rechercher_stock_scene(
        ["ville"], {"pexels": "FAKE", "pixabay": "FAKE", "coverr": "FAKE"},
        nombre=2, transport=httpx.MockTransport(handler), notes=notes))
    assert [m["url"] for m in medias] == ["https://cdn/ok.mp4"]
    assert any("Pexels HTTP 401" in n and "recopier" in n for n in notes)
    assert any("Pixabay HTTP 429" in n for n in notes)
    # per_page Pixabay jamais < 3 (HTTP 400), q bornée
    assert "per_page=15" in requetes[1]


def test_pixabay_orientation_et_gros_fichier():
    def handler(req):
        assert "video_type=film" in str(req.url)
        return httpx.Response(200, json={"hits": [
            {"tags": "city", "duration": 10, "pageURL": "https://p/1",
             "user": "u", "videos": {
                 "large": {"url": "https://cdn/4k.mp4", "width": 3840,
                           "height": 2160, "size": 200_000_000},
                 "medium": {"url": "https://cdn/med.mp4", "width": 1280,
                            "height": 720, "size": 5_000_000}}},
            {"tags": "city vertical", "duration": 10,
             "pageURL": "https://p/2", "user": "u", "videos": {
                 "medium": {"url": "https://cdn/vert.mp4", "width": 720,
                            "height": 1280}}}]})
    medias = _run(moteur_video.rechercher_stock_scene(
        ["city"], {"pixabay": "FAKE"}, orientation="portrait", nombre=2,
        transport=httpx.MockTransport(handler)))
    assert medias[0]["url"] == "https://cdn/vert.mp4"
    assert all("4k" not in m["url"] for m in medias)


def test_telecharger_video_html_refusee_sans_partiel(tmp_path):
    def handler(req):
        return httpx.Response(200, content=b"<html>err</html>" * 2000,
                              headers={"content-type": "text/html"})
    dest = tmp_path / "v.mp4"
    r = _run(moteur_video.telecharger_visuel(
        {"type": "video", "source": "Pexels", "url": "https://ex.fr/v.mp4"},
        dest, transport=httpx.MockTransport(handler)))
    assert not r["ok"] and not dest.exists()
    assert not list(tmp_path.glob("*.part"))


def test_pertinence_mots_entiers():
    media = {"titre": "partie de merci", "type": "video", "source": "Pexels"}
    assert moteur_video.score_pertinence(media, "art mer") == 0


def test_photos_stock_pour_articles():
    def handler(req):
        if "pexels" in str(req.url):
            assert "/v1/search" in str(req.url)
            return httpx.Response(200, json={"photos": [{
                "alt": "laboratory", "url": "https://pexels/p/1",
                "photographer": "Ada", "width": 1600, "height": 900,
                "src": {"large": "https://cdn/photo.jpg"}}]})
        return httpx.Response(200, json={"hits": []})
    res = _run(moteur_video.rechercher_visuels_reels(
        ["laboratory"], nombre=4, orientation="landscape",
        cles={"pexels": "FAKE"}, transport=httpx.MockTransport(handler),
        images_seulement=True))
    images = [v for v in res["visuels"] if v["type"] == "image"]
    assert images and images[0]["url"] == "https://cdn/photo.jpg"
    assert images[0]["licence"] == "Pexels License"


def test_polling_200_illisible_terminal(tmp_path):
    appels = {"n": 0}

    def handler(req):
        appels["n"] += 1
        if req.method == "POST":
            return httpx.Response(200, json={"video_id": "v9",
                                             "status": "queued"})
        return httpx.Response(200, content=b"<html>proxy</html>",
                              headers={"content-type": "text/html"})

    async def dormir(_s):
        pass
    r = _run(agnes.generer_plan("p", 8, "portrait", "FAKE", tmp_path,
                                transport=httpx.MockTransport(handler),
                                intervalle_s=0, dormir=dormir))
    assert not r["ok"] and "illisible" in r["erreur"]
    assert appels["n"] <= 8
