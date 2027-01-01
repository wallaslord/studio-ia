"""v6.3 : UX clés API, navigation visible, Kokoro robuste, Meta officiel."""
import asyncio
import json
import os
import pathlib
import re
import sys

import httpx
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")
os.environ.setdefault("STUDIO_IA_AUTO_VOIX", "0")

from server import agents, voix  # noqa: E402


@pytest.fixture(autouse=True)
def stockage(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path / "contenu"))
    monkeypatch.setenv("STUDIO_IA_AUTO_VOIX", "0")
    voix._ETAT_INSTALLATION.update({
        "en_cours": False, "voix": None, "message": "", "termine": False,
        "erreur": "", "etape": "", "progression": 0, "detail_technique": "",
        "repli": False, "voix_installee": None, "date": None})
    yield


def test_navigation_complete_visible_1440x900():
    html = (ROOT / "web/index.html").read_text(encoding="utf-8")
    css = (ROOT / "web/assets/studio.css").read_text(encoding="utf-8")
    nav = re.search(r'<nav class="nav".*?</nav>', html, re.S).group(0)
    items = re.findall(r'class="nav-item[^"]*"[^>]*>(.*?)</a>', nav, re.S)
    labels = [re.sub(r"<[^>]+>", " ", x) for x in items]
    labels = [" ".join(x.split()) for x in labels]
    for attendu in ("Accueil", "Agents", "Vidéos", "Documentaire", "UGC",
                    "Revenus", "Centre", "Usine", "Finances", "Rapport",
                    "Connecteurs", "🔑 Mes clés API", "🎙 Voix",
                    "Réseaux sociaux", "Comptes"):
        assert any(attendu in label for label in labels), labels
    assert len(items) == 15  # + UGC (2026-12-30)
    # Calcul déterministe du rendu CSS v6.3 à la hauteur de Wallas.
    hauteur = 8 + 38 + 6 + len(items) * 32 + (len(items) - 1) * 2 \
        + 40 + 6 + 32 + 8
    assert hauteur <= 900
    assert ".sidebar{width:178px;height:100dvh" in css
    assert "overflow:hidden" in css
    assert "@media (max-height:900px)" in css
    assert 'id="cles-section"' in html
    assert 'id="voix-section"' in html
    assert 'id="demarrage-section"' in html


def test_cartes_cles_ordre_parcours_et_secret_jamais_affiche():
    cartes = agents.cles_api_etat()
    assert [c["service"] for c in cartes[:5]] == [
        "pexels", "youtube", "tiktok", "instagram", "facebook"]
    for carte in cartes:
        assert carte["sert_a"] and carte["url_obtenir"].startswith("https://")
        assert carte["libelle_obtenir"] and carte["etapes"]
        assert carte["connectee"] is False
    agents.enregistrer_cle_api("pexels", "SECRET-PEXELS-TEST")
    cartes = agents.cles_api_etat()
    pexels = cartes[0]
    assert pexels["configuree"] is True
    assert pexels["connectee"] is False  # pas encore testée : pas de faux OK
    assert "SECRET-PEXELS-TEST" not in json.dumps(cartes)
    assert "SECRET-PEXELS-TEST" not in json.dumps(agents.tableau_de_bord())


def test_test_cle_pexels_mock_officiel_et_checklist():
    agents.enregistrer_cle_api("pexels", "SECRET-PEXELS-TEST")
    vu = {}

    def handler(request):
        vu["url"] = str(request.url)
        vu["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"videos": []})

    r = asyncio.run(agents.tester_cle_api(
        "pexels", transport=httpx.MockTransport(handler)))
    assert r["ok"] and "Pexels" in r["message"]
    assert vu["url"].startswith("https://api.pexels.com/videos/search")
    assert vu["auth"] == "SECRET-PEXELS-TEST"
    assert agents.cles_api_etat()[0]["connectee"] is True
    etapes = agents.parcours_demarrage()
    assert [e["id"] for e in etapes] == [
        "test_video", "pexels", "voix", "youtube", "tiktok"]
    assert etapes[1]["fait"] is True
    assert etapes[0]["fait"] is False


def test_test_cle_refusee_message_francais_sans_secret():
    agents.enregistrer_cle_api("pexels", "MAUVAISE-CLE")
    transport = httpx.MockTransport(
        lambda request: httpx.Response(401, json={"error": "bad"}))
    r = asyncio.run(agents.tester_cle_api("pexels", transport=transport))
    assert r["ok"] is False
    assert "refusée" in r["message"]
    assert "MAUVAISE-CLE" not in json.dumps(r)
    assert agents.cles_api_etat()[0]["connectee"] is False


def test_routes_cles_et_demarrage():
    from fastapi.testclient import TestClient
    from server.app import app
    with TestClient(app) as client:
        r = client.get("/api/cles")
        assert r.status_code == 200
        assert r.json()["cles_api"][0]["service"] == "pexels"
        r = client.post("/api/cles", json={
            "service": "instagram", "cle": "JETON-SECRET",
            "identifiant": "17841400000000000"})
        assert r.status_code == 200
        assert "JETON-SECRET" not in r.text
        insta = next(c for c in r.json()["cles_api"]
                     if c["service"] == "instagram")
        assert insta["configuree"] and insta["id_configure"]
        assert client.get("/api/demarrage").status_code == 200
        assert client.get("/").status_code == 200


def test_kokoro_echec_paquet_bascule_piper_visible(tmp_path):
    appels = []

    def installer_paquet(v):
        appels.append(("paquet", v["id"]))
        if v["moteur"] == "kokoro":
            raise RuntimeError(
                "ERROR: No matching distribution found for onnxruntime")

    def telecharger(nom, url, cible, dossier, v, debut, fin):
        appels.append(("telecharger", v["id"], nom))
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_bytes(b"x" * 20000)

    def verifier(v, dossier):
        appels.append(("verifier", v["id"]))

    r = voix.installer_voix(
        "kokoro_ff_siwis", tmp_path,
        _installer_paquet_test=installer_paquet,
        _telecharger_test=telecharger,
        _verifier_test=verifier, _synchrone=True)
    inst = r["installation"]
    assert inst["termine"] is True and inst["repli"] is True
    assert inst["voix_installee"] == "piper_gilles"
    assert "Piper Gilles" in inst["message"]
    assert "onnxruntime" in inst["detail_technique"]
    assert ("verifier", "piper_gilles") in appels
    persiste = json.loads(
        (tmp_path / "voix" / "installation.json").read_text())
    assert persiste["repli"] is True


def test_modele_present_sans_moteur_n_est_pas_pret(tmp_path, monkeypatch):
    base = tmp_path / "voix"
    base.mkdir()
    (base / "kokoro-v1.0.int8.onnx").write_bytes(b"x" * 20000)
    (base / "voices-v1.0.bin").write_bytes(b"x" * 20000)
    monkeypatch.setattr(voix, "_moteur_present", lambda v: False)
    etat = voix.etat_voix(tmp_path)
    kokoro = next(v for v in etat["voix"] if v["id"] == "kokoro_ff_siwis")
    assert kokoro["modele_present"] is True
    assert kokoro["installee"] is False
    assert "Réparer" in kokoro["probleme"]


def test_specs_intel_borne_onnxruntime(monkeypatch):
    monkeypatch.setattr(voix.sys, "platform", "darwin")
    monkeypatch.setattr(voix.platform, "machine", lambda: "x86_64")
    specs = voix._specs_paquets(voix.voix_par_id("kokoro_ff_siwis"))
    assert "onnxruntime>=1.20.1,<1.24" in specs
    requirements = (ROOT / "requirements-voix.txt").read_text()
    assert "onnxruntime>=1.20.1,<1.24" in requirements
    lanceur = (ROOT / "LANCER_STUDIO_IA.command").read_text()
    assert "pip install -q -r requirements-voix.txt" not in lanceur


def _item_pret(tmp_path, duree=60):
    video = tmp_path / "video.mp4"
    video.write_bytes(b"video-test" * 1000)
    etat = agents.charger()
    item = {
        "id": "item-meta", "plateforme": "youtube", "sujet": "Sujet",
        "script": {"titre": "Titre", "description": "Desc",
                   "hashtags": ["#test"], "duree_secondes": duree},
        "statut": "pret_a_publier",
        "video": {"chemin": str(video), "duree_secondes": duree,
                  "qc": {"ok": True, "piste_video": True,
                         "image_visible": True, "visuels_reels": 3,
                         "audio_audible": True, "voix_ok": True,
                         "voix_publiable": True, "duree_conforme": True,
                         "composition_visuels": {"part_photos": 0.0}}},
        "publications": {},
    }
    etat["file"] = [item]
    agents.sauver(etat)
    return item


def test_instagram_officiel_mock_et_anti_double(tmp_path):
    _item_pret(tmp_path)
    agents.enregistrer_cle_api("instagram", "JETON-META", "123456")
    appels = []

    def handler(request):
        appels.append((request.method, str(request.url),
                       request.content.decode()))
        if request.method == "POST" and "/media" in str(request.url) \
                and "media_publish" not in str(request.url):
            return httpx.Response(200, json={"id": "container1"})
        if "status_code" in str(request.url):
            return httpx.Response(200, json={"status_code": "FINISHED"})
        return httpx.Response(200, json={"id": "media1"})

    transport = httpx.MockTransport(handler)
    with pytest.raises(agents.ErreurStudio, match="URL publique HTTPS"):
        asyncio.run(agents.publier_meta(
            "item-meta", "instagram", "", transport=transport,
            delai_poll=0))
    item = asyncio.run(agents.publier_meta(
        "item-meta", "instagram", "https://exemple.fr/video.mp4",
        transport=transport, delai_poll=0))
    assert item["publications"]["instagram"]["id"] == "media1"
    assert any("media_type=REELS" in c[2] for c in appels)
    assert any("creation_id=container1" in c[2] for c in appels)
    with pytest.raises(agents.ErreurStudio, match="anti-double"):
        asyncio.run(agents.publier_meta(
            "item-meta", "instagram", "https://exemple.fr/video.mp4",
            transport=transport, delai_poll=0))


def test_facebook_reels_officiel_mock(tmp_path):
    _item_pret(tmp_path, duree=60)
    agents.enregistrer_cle_api("facebook", "JETON-PAGE", "987654")
    appels = []

    def handler(request):
        appels.append((request.method, str(request.url),
                       request.headers.get("upload-phase"),
                       request.content[:200].decode(errors="ignore")))
        if "upload_phase=start" in request.content.decode(errors="ignore"):
            return httpx.Response(200, json={
                "video_id": "fb1",
                "upload_url": "https://rupload.facebook.com/video-upload/fb1"})
        return httpx.Response(200, json={"success": True})

    item = asyncio.run(agents.publier_meta(
        "item-meta", "facebook", "",
        transport=httpx.MockTransport(handler)))
    assert item["publications"]["facebook"]["id"] == "fb1"
    assert any("video_reels" in c[1] for c in appels)
    assert any("upload_phase=finish" in c[3] for c in appels)


def test_meta_bloque_sans_validation_qc_pause(tmp_path):
    item = _item_pret(tmp_path)
    agents.enregistrer_cle_api("facebook", "JETON", "123")
    etat = agents.charger()
    etat["file"][0]["statut"] = "en_validation"
    agents.sauver(etat)
    with pytest.raises(agents.ErreurStudio, match="Valide"):
        asyncio.run(agents.publier_meta(item["id"], "facebook"))
    etat = agents.charger()
    etat["file"][0]["statut"] = "pret_a_publier"
    etat["reglages"]["pause_urgence"] = True
    agents.sauver(etat)
    with pytest.raises(agents.ErreurStudio, match="Pause"):
        asyncio.run(agents.publier_meta(item["id"], "facebook"))


def test_ui_cles_voix_meta_sans_bouton_mort():
    html = (ROOT / "web/index.html").read_text(encoding="utf-8")
    js = (ROOT / "web/assets/studio.js").read_text(encoding="utf-8")
    for texte in ("🔑 Mes clés API", "🎙 Voix", "Réseaux sociaux",
                  "Pour démarrer", "cles-api-liste", "demarrage-liste"):
        assert texte in html
    for texte in ("/api/cles", "/api/cles/tester", "/api/publier-meta/",
                  "/api/test-production",
                  "data-cle-enregistrer", "data-cle-tester",
                  "data-meta-publier", "voix-progression",
                  "Réparer l’installation"):
        assert texte in js
    assert "Comptes → Enregistrer un jeton" not in html + js
