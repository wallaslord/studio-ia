"""STUDIO-IA v5.1 — correctif « audio mais pas d'image ».

QC bloquant : piste vidéo, dimensions, image réellement visible
(échantillon de pixels), replis qui conservent la voix, image distante
en échec remplacée par une planche locale, erreur persistée lisible.
"""
import asyncio
import io
import math
import os
import pathlib
import shutil
import struct
import subprocess
import sys
import wave

import httpx
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")

from server import agents, documentaire as docu  # noqa: E402

FFMPEG = shutil.which("ffmpeg")
besoin_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg absent")


@pytest.fixture(autouse=True)
def stockage_temporaire(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path / "contenu"))
    yield


def _visuel_local():
    # v6.16 : vrai plan vidéo en mouvement (avant : photo unique,
    # 100 % photos animées refusé par le QC vraie vidéo).
    chemin = pathlib.Path(os.environ["STUDIO_IA_DIR"]) / "plan-test.mp4"
    chemin.parent.mkdir(parents=True, exist_ok=True)
    if FFMPEG and not chemin.exists():
        subprocess.run(
            [FFMPEG, "-y", "-v", "error", "-f", "lavfi",
             "-i", "testsrc2=size=720x1280:rate=15:duration=6",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", str(chemin)],
            check=True)
    return str(chemin)


async def _voix_publiable(texte, sortie):
    with wave.open(str(sortie), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000)
        w.writeframes(b"".join(
            struct.pack("<h", int(12000 * math.sin(
                2 * math.pi * 220 * i / 24000)))
            for i in range(int(24000 * 2.2))))
    return {"ok": True, "publiable": True, "moteur": "voix de test",
            "voix_id": "test", "credit_description": "",
            "debit_mesure_mots_min": 132.0}


def _script_court():
    visuel = {"visuel_local": _visuel_local(),
              "visuel": {"type": "video", "source": "Wikimedia Commons",
                         "licence": "Public domain", "largeur": 720,
                         "hauteur": 1280,
                         "attribution": "Archive libre de test"}}
    return {"titre": "Une vraie image visible",
            "accroche": "Regarde", "description": "d", "hashtags": [],
            "duree_secondes": 6,
            "scenes": [
                {"titre": "s1", "texte": "Première scène avec image.",
                 "duree": 3, **visuel},
                {"titre": "s2", "texte": "Deuxième scène avec image.",
                 "duree": 3, **visuel}]}


@besoin_ffmpeg
def test_qc_rejette_audio_seul_et_image_noire(tmp_path):
    audio_seul = tmp_path / "audio.mp4"
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-t", "2",
                    "-i", "sine=frequency=440:sample_rate=44100",
                    "-c:a", "aac", str(audio_seul)], check=True)
    controle = agents.inspecter_video(FFMPEG, audio_seul)
    assert controle["ok"] is False
    assert controle["piste_video"] is False

    noir = tmp_path / "noir.mp4"
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-t", "2",
                    "-i", "color=c=0x1b0636:s=1080x1920:r=30",
                    "-f", "lavfi", "-t", "2", "-i",
                    "anullsrc=channel_layout=stereo:sample_rate=44100",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                    "-shortest", str(noir)], check=True)
    controle = agents.inspecter_video(FFMPEG, noir)
    assert controle["piste_video"] is True
    assert controle["image_visible"] is False  # l'ancien bug v5
    assert controle["ok"] is False


@besoin_ffmpeg
def test_production_classique_image_reelle_prouvee(monkeypatch):
    monkeypatch.setattr(agents, "_synthese_vocale", _voix_publiable)
    item = agents.ajouter(_script_court(), "sujet image", "tiktok")
    produit = asyncio.run(agents.produire_video(item["id"]))
    qc = produit["video"]["qc"]
    assert qc["ok"] is True
    assert qc["piste_video"] is True and qc["piste_audio"] is True
    assert qc["image_visible"] is True
    assert qc["visuels_reels"] == 2
    assert qc["voix_publiable"] is True
    assert qc["composition_visuels"]["part_photos"] == 0.0
    assert max(e["moyenne"] for e in qc["echantillons_pixels"]) >= 40
    assert pathlib.Path(produit["video"]["miniature"]).exists()


@besoin_ffmpeg
def test_repli_sans_pillow_conserve_la_voix(monkeypatch):
    async def fausse_voix(texte, sortie):
        with wave.open(str(sortie), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(44100)
            frames = b"".join(
                struct.pack("<h", int(12000 * math.sin(
                    2 * math.pi * 330 * i / 44100)))
                for i in range(44100 * 2))
            w.writeframes(frames)
        return {"moteur": "voix test", "ok": True, "publiable": True,
                "voix_id": "test", "credit_description": ""}

    monkeypatch.setattr(agents, "_synthese_vocale", fausse_voix)
    # Filtre/image en échec simulé : Pillow « absent ».
    monkeypatch.setattr(agents, "_image_scene_locale",
                        lambda *a, **k: False)
    item = agents.ajouter(_script_court(), "sujet repli", "tiktok")
    produit = asyncio.run(agents.produire_video(item["id"]))
    qc = produit["video"]["qc"]
    assert qc["ok"] is True and qc["image_visible"] is True
    assert qc["visuels_reels"] == 2
    assert qc["voix_publiable"] is True
    assert qc["composition_visuels"]["part_photos"] == 0.0
    # La voix n'est pas remplacée par du silence dans le repli.
    proc = subprocess.run(
        [FFMPEG, "-hide_banner", "-i", produit["video"]["chemin"],
         "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True, text=True)
    assert "mean_volume: -inf" not in proc.stderr


def _jpeg_bytes(couleur, taille=(800, 800)):
    from PIL import Image
    tampon = io.BytesIO()
    Image.new("RGB", taille, couleur).save(tampon, "JPEG", quality=92)
    return tampon.getvalue()


def test_image_distante_echec_noire_ou_valide(tmp_path):
    def transport(reponse):
        return httpx.MockTransport(lambda req: reponse)

    dest = tmp_path / "photo.jpg"
    # 404 : échec propre, l'appelant mettra la planche locale.
    assert asyncio.run(docu._telecharger_photo(
        "https://example.org/x.jpg", dest,
        transport=transport(httpx.Response(404)))) is False
    # Image quasi noire : refusée, jamais un trou noir dans le film.
    assert asyncio.run(docu._telecharger_photo(
        "https://example.org/noire.jpg", dest,
        transport=transport(httpx.Response(
            200, content=_jpeg_bytes((4, 2, 10)))))) is False
    # Image valide et visible : convertie en vrai JPEG.
    assert asyncio.run(docu._telecharger_photo(
        "https://example.org/ok.jpg", dest,
        transport=transport(httpx.Response(
            200, content=_jpeg_bytes((90, 60, 180)))))) is True
    assert dest.exists() and dest.stat().st_size > 1000


@besoin_ffmpeg
def test_erreur_production_persistee_et_lisible(monkeypatch):
    monkeypatch.setattr(agents, "trouver_ffmpeg", lambda: None)
    item = agents.ajouter(_script_court(), "sujet erreur", "tiktok")
    with pytest.raises(agents.ErreurStudio):
        asyncio.run(agents.produire_video(item["id"]))
    relu = agents.charger()["file"][0]
    assert relu["statut"] == "echec"
    assert relu["video"] is None  # jamais présenté comme prêt
    assert "ffmpeg introuvable" in relu["erreur_production"]["message"]


def test_interface_erreur_et_reessayer():
    js = (ROOT / "web" / "assets" / "studio.js").read_text(encoding="utf-8")
    css = (ROOT / "web" / "assets" / "studio.css").read_text(encoding="utf-8")
    lanceur = (ROOT / "LANCER_STUDIO_IA.command").read_text(encoding="utf-8")
    assert "erreur_production" in js
    assert "Réessayer la production" in js
    assert "erreur-production" in css
    # Le lanceur complète un ancien .venv sans Pillow.
    assert "import PIL" in lanceur
    assert "pip install" in lanceur
