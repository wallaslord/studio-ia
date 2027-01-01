"""STUDIO-IA v5.2 — revue complète A-Z sur preuve Mac réelle.

Preuve du 2026-12-30 : carte « piste vidéo non · image visible non »
mais « Prête à publier » + bouton Publier. Ces tests verrouillent :
capacités ffmpeg par micro-rendu, repli codec natif, QC échec qui
bloque statut/validation/publication/pilote, erreur exacte visible,
bouton diagnostic, cohérence des parcours.
"""
import asyncio
import os
import pathlib
import math
import shutil
import struct
import subprocess
import sys
import wave

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")

from server import agents  # noqa: E402

FFMPEG = shutil.which("ffmpeg")
besoin_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg absent")


@pytest.fixture(autouse=True)
def stockage_temporaire(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path / "contenu"))
    agents._CAPACITES_CACHE.clear()
    yield
    agents._CAPACITES_CACHE.clear()


def _plan_video():
    # v6.16 : vrai plan en mouvement, pas une photo (QC >20 %
    # photos bloquant). Sans ffmpeg, les tests sans production
    # gardent un chemin factice jamais monté.
    chemin = pathlib.Path(os.environ["STUDIO_IA_DIR"]) / "plan-test.mp4"
    chemin.parent.mkdir(parents=True, exist_ok=True)
    if FFMPEG and not chemin.exists():
        subprocess.run(
            [FFMPEG, "-y", "-v", "error", "-f", "lavfi",
             "-i", "testsrc2=size=720x1280:rate=15:duration=6",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", str(chemin)],
            check=True)
    return chemin


async def _voix_publiable(texte, sortie):
    """Voix publiable simulée : WAV audible réel mesuré par le QC."""
    with wave.open(str(sortie), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000)
        w.writeframes(b"".join(
            struct.pack("<h", int(12000 * math.sin(
                2 * math.pi * 220 * i / 24000)))
            for i in range(int(24000 * 2.2))))
    return {"ok": True, "publiable": True, "moteur": "voix de test",
            "voix_id": "test", "credit_description": "",
            "debit_mesure_mots_min": 132.0}


def _script():
    chemin = _plan_video()
    return {"titre": "Sujet test", "accroche": "Regarde",
            "description": "d", "hashtags": [], "duree_secondes": 3,
            "scenes": [{"titre": "s1", "texte": "Une scène de test.",
                        "duree": 3, "visuel_local": str(chemin),
                        "visuel": {"type": "video",
                                   "source": "Wikimedia Commons",
                                   "licence": "Public domain",
                                   "largeur": 720, "hauteur": 1280,
                                   "attribution": "Archive libre"}}]}


def _item_qc_echec():
    item = agents.ajouter(_script(), "sujet qc", "tiktok")
    etat = agents.charger()
    for it in etat["file"]:
        if it["id"] == item["id"]:
            it["statut"] = "pret_a_publier"
            it["video"] = {"chemin": "/tmp/x.mp4",
                           "qc": {"ok": False, "piste_video": False,
                                  "image_visible": False,
                                  "format": "1080x1920"}}
    agents.sauver(etat)
    return item["id"]


def test_qc_echec_normalise_en_echec_jamais_prete():
    item_id = _item_qc_echec()
    etat = agents.charger()
    item = next(i for i in etat["file"] if i["id"] == item_id)
    assert item["statut"] == "echec"
    assert item["erreur_production"]["message"]
    assert agents.qc_ok(item) is False
    # reprendre_echecs ne ressuscite plus un échec QC.
    agents.sauver(etat)
    agents.reprendre_echecs()
    item = next(i for i in agents.charger()["file"] if i["id"] == item_id)
    assert item["statut"] == "echec"


def test_qc_echec_bloque_validation_et_publication():
    item_id = _item_qc_echec()
    with pytest.raises(agents.ErreurStudio):
        agents.valider(item_id)
    with pytest.raises(agents.ErreurStudio) as exc:
        asyncio.run(agents.publier(item_id))
    assert "bloquée" in str(exc.value) or "validation" in str(exc.value)


def test_prete_sans_video_retourne_en_validation():
    item = agents.ajouter(_script(), "sujet sans video", "youtube")
    etat = agents.charger()
    for it in etat["file"]:
        if it["id"] == item["id"]:
            it["statut"] = "pret_a_publier"
            it["video"] = None
    agents.sauver(etat)
    item2 = next(i for i in agents.charger()["file"]
                 if i["id"] == item["id"])
    assert item2["statut"] == "en_validation"


@besoin_ffmpeg
def test_capacites_micro_rendu_reel():
    caps = agents.capacites_ffmpeg(FFMPEG, forcer=True)
    assert caps["micro_rendu_ok"] is True
    assert caps["codec_retenu"] in ("libx264", "mpeg4")
    assert caps["version"]


@besoin_ffmpeg
def test_bouton_diagnostic_produit_video_reelle():
    resultat = asyncio.run(agents.tester_production_video())
    assert resultat["ok"] is True
    assert resultat["qc"]["piste_video"] is True
    assert resultat["qc"]["image_visible"] is True
    assert pathlib.Path(resultat["chemin"]).exists()


@besoin_ffmpeg
def test_production_codec_natif_mpeg4_sans_libx264(monkeypatch):
    """Simule un ffmpeg imageio sans libx264 ni filtres exotiques :
    la production doit quand même sortir une vraie piste vidéo."""
    monkeypatch.setattr(agents, "capacites_ffmpeg", lambda f, forcer=False: {
        "ffmpeg": f, "version": "simulé", "libx264": False,
        "mpeg4": True, "aac": True, "zoompan": False,
        "subtitles": False, "drawtext": False,
        "codec_retenu": "mpeg4", "micro_rendu_ok": True})
    monkeypatch.setattr(agents, "_synthese_vocale", _voix_publiable)
    item = agents.ajouter(_script(), "sujet mpeg4", "tiktok")
    produit = asyncio.run(agents.produire_video(item["id"]))
    assert produit["video"]["qc"]["ok"] is True
    assert produit["video"]["qc"]["piste_video"] is True
    assert produit["video"]["qc"]["image_visible"] is True
    assert produit["video"]["qc"]["codec"] == "mpeg4"
    assert produit["video"]["qc"]["voix_publiable"] is True
    assert produit["video"]["qc"]["composition_visuels"][
        "part_photos"] == 0.0


@besoin_ffmpeg
def test_echec_ffmpeg_erreur_exacte_visible_et_statut_echec(
        tmp_path, monkeypatch):
    faux = tmp_path / "ffmpeg"
    faux.write_text("#!/bin/sh\necho 'ERREUR_EXACTE_DU_MAC' >&2\nexit 1\n")
    faux.chmod(0o755)
    monkeypatch.setattr(agents, "trouver_ffmpeg", lambda: str(faux))
    monkeypatch.setattr(agents, "capacites_ffmpeg", lambda f, forcer=False: {
        "ffmpeg": f, "codec_retenu": "mpeg4", "zoompan": False,
        "subtitles": False, "micro_rendu_ok": False})
    # Plan généré AVANT de casser ffmpeg, voix publiable simulée :
    # l'échec doit venir du montage, pas du QC photos/voix.
    script = _script()
    monkeypatch.setattr(agents, "_synthese_vocale", _voix_publiable)
    item = agents.ajouter(script, "sujet echec", "tiktok")
    with pytest.raises(agents.ErreurStudio):
        asyncio.run(agents.produire_video(item["id"]))
    item2 = next(i for i in agents.charger()["file"]
                 if i["id"] == item["id"])
    assert item2["statut"] == "echec"
    assert item2["video"] is None
    assert "ERREUR_EXACTE_DU_MAC" in \
        item2["erreur_production"]["detail_technique"]


def test_interface_aucun_publier_sans_qc_et_bouton_test():
    js = (ROOT / "web/assets/studio.js").read_text(encoding="utf-8")
    html = (ROOT / "web/index.html").read_text(encoding="utf-8")
    assert "qcOk(v) && v.statut === 'pret_a_publier'" in js
    assert "Échec de production" in js
    assert "detail-technique" in js
    assert "btn-test-production" in html and "btn-test-production" in js
    assert "/api/test-production" in js


def test_routes_parcours_principaux_repondent():
    from fastapi.testclient import TestClient
    from server.app import app
    client = TestClient(app)
    assert client.get("/").status_code == 200
    assert client.get("/api/etat").status_code == 200
    assert client.get("/api/quotas").status_code == 200
    assert client.get("/api/sante-connecteurs").status_code == 200
    assert client.get("/api/apprentissage").status_code == 200
    assert client.get("/api/outils-github").status_code == 200
    assert client.get("/api/documentaires").status_code == 200
    # Publier un item inexistant : erreur propre, jamais 500.
    r = client.post("/api/publier/inexistant", json={})
    assert r.status_code in (400, 404, 409)
    r = client.post("/api/valider/inexistant", json={})
    assert r.status_code in (400, 404, 409)
