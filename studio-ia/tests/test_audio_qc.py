"""Audio réel : une piste présente mais silencieuse ne passe plus.

Bug « aucun son chez Wallas » : le QC ne vérifiait que la présence
d'une piste audio ; un WAV TTS silencieux ou le repli anullsrc
produisait une vidéo « prête » muette. Ces tests prouvent la mesure
de volume (volumedetect), la validation du WAV avant montage, la
normalisation finale et le diagnostic « Tester l'audio ».
"""
import asyncio
import math
import os
import pathlib
import shutil
import struct
import subprocess
import sys
import wave

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")

from server import agents, voix as voix_module  # noqa: E402

FFMPEG = shutil.which("ffmpeg")
besoin_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg absent")


@pytest.fixture(autouse=True)
def stockage_temporaire(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path / "contenu"))
    yield


def _wav(chemin, amplitude=12000, duree=2.0, frequence=44100):
    with wave.open(str(chemin), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(frequence)
        w.writeframes(b"".join(
            struct.pack("<h", int(amplitude * math.sin(
                2 * math.pi * 330 * i / frequence)))
            for i in range(int(frequence * duree))))
    return chemin


# ——— Parsing volumedetect ———

def test_analyser_volume_silence_infini():
    r = agents.analyser_volume_ffmpeg(
        "[Parsed_volumedetect_0 @ 0x1] mean_volume: -inf dB\n"
        "[Parsed_volumedetect_0 @ 0x1] max_volume: -inf dB\n")
    assert r["volume_moyen_db"] is None
    assert r["volume_max_db"] is None
    assert r["audio_audible"] is False and r["silencieux"] is True


def test_analyser_volume_audible_et_seuils():
    r = agents.analyser_volume_ffmpeg(
        "mean_volume: -18.4 dB\nmax_volume: -1.5 dB\n")
    assert r["volume_moyen_db"] == -18.4 and r["volume_max_db"] == -1.5
    assert r["audio_audible"] is True
    # Trop faible : moyen sous -50 ou crête sous -40 = inaudible.
    assert agents.analyser_volume_ffmpeg(
        "mean_volume: -55.0 dB\nmax_volume: -20.0 dB")["audio_audible"] \
        is False
    assert agents.analyser_volume_ffmpeg(
        "mean_volume: -30.0 dB\nmax_volume: -45.0 dB")["audio_audible"] \
        is False
    # Aux seuils exacts : audible.
    assert agents.analyser_volume_ffmpeg(
        "mean_volume: -50.0 dB\nmax_volume: -40.0 dB")["audio_audible"] \
        is True
    # Sortie illisible : jamais audible par défaut.
    assert agents.analyser_volume_ffmpeg("")["audio_audible"] is False


# ——— Validation WAV voix ———

def test_valider_wav_silencieux_refuse(tmp_path):
    chemin = _wav(tmp_path / "silence.wav", amplitude=0)
    r = voix_module.valider_wav(chemin)
    assert r["ok"] is False
    assert "silencieuse" in r["raison"]
    assert r["volume_moyen_db"] is None and r["volume_max_db"] is None


def test_valider_wav_audible_et_trop_faible(tmp_path):
    r = voix_module.valider_wav(_wav(tmp_path / "voix.wav"))
    assert r["ok"] is True
    assert r["volume_moyen_db"] > -20 and r["volume_max_db"] > -10
    assert r["duree_secondes"] == 2.0
    faible = voix_module.valider_wav(
        _wav(tmp_path / "faible.wav", amplitude=10))
    assert faible["ok"] is False and "inaudible" in faible["raison"]


def test_valider_wav_absent_court_illisible(tmp_path):
    assert voix_module.valider_wav(tmp_path / "absent.wav")["ok"] is False
    court = voix_module.valider_wav(
        _wav(tmp_path / "court.wav", duree=0.1))
    assert court["ok"] is False and "trop courte" in court["raison"]
    faux = tmp_path / "faux.wav"
    faux.write_bytes(b"pas un wav" * 500)
    assert voix_module.valider_wav(faux)["ok"] is False


def test_synthese_moteur_silencieux_passe_au_suivant(tmp_path, monkeypatch):
    """Kokoro écrit un WAV silencieux -> Piper audible prend le relais."""
    monkeypatch.setattr(voix_module, "_fichiers_voix",
                        lambda voix, dossier: [tmp_path / "modele"])

    def kokoro_silencieux(texte, sortie, fichiers):
        _wav(sortie, amplitude=0)
        return True

    async def piper_audible(texte, sortie, modele, voix):
        _wav(sortie, amplitude=12000)
        return True

    monkeypatch.setattr(voix_module, "_synthese_kokoro", kokoro_silencieux)
    monkeypatch.setattr(voix_module, "_synthese_piper", piper_audible)
    r = asyncio.run(voix_module.synthese(
        "Bonjour Wallas.", tmp_path / "sortie.wav", tmp_path))
    assert r["ok"] is True
    assert r["voix_id"] != "kokoro_ff_siwis"
    assert r["validation"]["ok"] is True


# ——— QC vidéo : volume mesuré, silence refusé ———

def _video(tmp_path, nom, source_audio):
    film = tmp_path / nom
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-t", "2",
         "-i", "color=c=0x4c1d95:s=1080x1920:r=10",
         "-f", "lavfi", "-t", "2", "-i", source_audio,
         "-c:v", "libx264", "-pix_fmt", "yuv420p",
         *agents.params_audio_final(), "-shortest",
         "-movflags", "+faststart", str(film)],
        check=True)
    return film


@besoin_ffmpeg
def test_qc_refuse_piste_audio_silencieuse(tmp_path):
    film = _video(tmp_path, "muet.mp4",
                  "anullsrc=channel_layout=stereo:sample_rate=44100")
    controle = agents.inspecter_video(FFMPEG, film)
    assert controle["piste_audio"] is True       # la piste existe…
    assert controle["audio_audible"] is False    # …mais elle est muette
    # Silence AAC mesuré ~-91 dB (pas -inf après encodage).
    assert controle["volume_moyen_db"] is None or \
        controle["volume_moyen_db"] < agents.SEUIL_VOLUME_MOYEN_DB
    assert controle["ok"] is False
    assert any("silencieuse/inaudible" in p
               for p in controle["problemes"])
    # Segment intermédiaire sans voix : toléré explicitement seulement.
    controle_seg = agents.inspecter_video(
        FFMPEG, film, exiger_audio_audible=False)
    assert controle_seg["ok"] is True


@besoin_ffmpeg
def test_qc_accepte_audio_audible_et_expose_volume(tmp_path):
    film = _video(tmp_path, "son.mp4",
                  "sine=frequency=440:sample_rate=44100")
    controle = agents.inspecter_video(FFMPEG, film)
    assert controle["ok"] is True
    assert controle["audio_audible"] is True
    assert controle["volume_moyen_db"] >= agents.SEUIL_VOLUME_MOYEN_DB
    assert controle["volume_max_db"] >= agents.SEUIL_VOLUME_MAX_DB
    assert controle["codec_audio"] == "aac"
    assert controle["frequence_audio"] == 44100
    assert controle["canaux_audio"] == "stereo"
    # faststart : moov avant mdat (démarrage lecteur web immédiat).
    brut = film.read_bytes()
    assert 0 < brut.index(b"moov") < brut.index(b"mdat")


def test_chaine_audio_finale_uniforme():
    assert agents.params_audio_final() == [
        "-c:a", "aac", "-b:a", "160k", "-ac", "2", "-ar", "44100"]
    assert "loudnorm=I=-16" in agents.FILTRE_LOUDNORM
    assert "aresample=44100" in agents.FILTRE_LOUDNORM


# ——— Production réelle : rejet avant montage + film audible ———

def _plan_video(chemin):
    """Vrai plan en mouvement (v6.16) : clip testsrc2 généré par
    ffmpeg, jamais une photo animée — le QC refuse >20 % de photos."""
    chemin = pathlib.Path(chemin)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    if not chemin.exists():
        subprocess.run(
            [FFMPEG, "-y", "-v", "error", "-f", "lavfi",
             "-i", "testsrc2=size=720x1280:rate=15:duration=6",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", str(chemin)],
            check=True)
    return chemin


def _item_avec_visuel_local():
    # v6.16 : plan vidéo réel par scène (avant : 100 % photos,
    # refusé à juste titre par le QC vraie vidéo).
    chemin = _plan_video(
        pathlib.Path(os.environ["STUDIO_IA_DIR"]) / "plan-test.mp4")
    visuel = {"visuel_local": str(chemin),
              "visuel": {"type": "video", "source": "Wikimedia Commons",
                         "licence": "Public domain", "largeur": 720,
                         "hauteur": 1280,
                         "attribution": "Archive libre de test"}}
    script = {"titre": "Audio audible prouvé", "accroche": "Écoute",
              "description": "d", "hashtags": [], "duree_secondes": 6,
              "scenes": [
                  {"titre": "s1", "texte": "Première scène parlée.",
                   "duree": 3, **visuel},
                  {"titre": "s2", "texte": "Deuxième scène parlée.",
                   "duree": 3, **visuel}]}
    return agents.ajouter(script, "sujet audio", "tiktok")


@besoin_ffmpeg
def test_production_voix_silencieuse_refusee_avant_montage(monkeypatch):
    async def voix_muette(texte, sortie):
        _wav(sortie, amplitude=0)
        return {"moteur": "moteur test muet", "ok": True,
                "publiable": True}

    monkeypatch.setattr(agents, "_synthese_vocale", voix_muette)
    item = _item_avec_visuel_local()
    with pytest.raises(agents.ErreurStudio) as exc:
        asyncio.run(agents.produire_video(item["id"]))
    assert "refusée avant montage" in str(exc.value)
    assert "silencieuse" in str(exc.value)


@besoin_ffmpeg
def test_production_reelle_audio_audible_normalise(monkeypatch):
    async def voix_audible(texte, sortie):
        _wav(sortie, amplitude=9000, duree=2.0)
        return {"moteur": "voix test", "ok": True, "publiable": True}

    monkeypatch.setattr(agents, "_synthese_vocale", voix_audible)
    item = _item_avec_visuel_local()
    produit = asyncio.run(agents.produire_video(item["id"]))
    qc = produit["video"]["qc"]
    assert qc["ok"] is True and qc["audio_audible"] is True
    assert qc["voix_publiable"] is True
    assert qc["composition_visuels"]["part_photos"] == 0.0
    # loudnorm -16 LUFS : volume moyen nettement audible, pas -38 dB.
    assert qc["volume_moyen_db"] > -30
    assert qc["volume_max_db"] > -15
    assert qc["codec_audio"] == "aac"
    assert qc["frequence_audio"] == 44100
    assert qc["canaux_audio"] == "stereo"
    assert abs(qc["duree_reelle"] - qc["duree_secondes"]) < 1.5
    brut = pathlib.Path(produit["video"]["chemin"]).read_bytes()
    assert 0 < brut.index(b"moov") < brut.index(b"mdat")


# ——— Diagnostic « Tester l'audio » ———

@besoin_ffmpeg
def test_tester_audio_voix_audible(monkeypatch):
    async def voix_audible(texte, sortie):
        _wav(sortie, amplitude=9000, duree=2.0)
        return {"moteur": "voix test audible", "ok": True,
                "publiable": True}

    monkeypatch.setattr(agents, "_synthese_vocale", voix_audible)
    r = asyncio.run(agents.tester_audio())
    assert r["ok"] is True
    assert r["ffmpeg"]["present"] is True and r["ffmpeg"]["aac"] is True
    assert r["voix"]["ok"] is True
    assert r["volume"]["audio_audible"] is True
    assert r["volume"]["codec_audio"] == "aac"
    assert r["volume"]["canaux_audio"] == "stereo"
    assert agents.chemin_test_audio().exists()


@besoin_ffmpeg
def test_tester_audio_voix_absente_tonalite_audible(monkeypatch):
    async def voix_absente(texte, sortie):
        return {"moteur": "aucune voix locale audible : détail exact",
                "ok": False, "publiable": False}

    monkeypatch.setattr(agents, "_synthese_vocale", voix_absente)
    r = asyncio.run(agents.tester_audio())
    assert r["ok"] is False                    # voix cassée, dit honnêtement
    assert r["voix"]["ok"] is False
    assert r["volume"]["audio_audible"] is True  # mais le son fichier marche
    assert "voix est absente" in r["message"]


@besoin_ffmpeg
def test_routes_audio_test(monkeypatch):
    from fastapi.testclient import TestClient
    from server.app import app

    async def voix_audible(texte, sortie):
        _wav(sortie, amplitude=9000, duree=2.0)
        return {"moteur": "voix test", "ok": True, "publiable": True}

    monkeypatch.setattr(agents, "_synthese_vocale", voix_audible)
    client = TestClient(app)
    r = client.post("/api/audio/test", json={})
    assert r.status_code == 200
    corps = r.json()
    assert corps["ok"] is True
    assert corps["volume"]["audio_audible"] is True
    assert corps["url"] == "/api/audio/test/fichier"
    fichier = client.get("/api/audio/test/fichier")
    assert fichier.status_code == 200
    assert fichier.headers["content-type"].startswith("video/mp4")
    assert len(fichier.content) > 10000
