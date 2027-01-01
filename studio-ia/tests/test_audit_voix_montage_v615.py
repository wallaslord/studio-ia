"""Audit v6.15 — voix/script/durée/montage/QC.

Défauts reproduits puis corrigés (voir rapport d'audit) : nombres
mal dits et troncature silencieuse, modèle vide « installé », repli
cloud avant local et causes d'échec perdues, amplification d'un
quasi-silence Kokoro, script trop long jamais borné, sujet verrouillé
en sous-chaînes, pertinence visuelle gonflée par le type, horodatage
ASS invalide et blocs non proportionnels, double fondu, boxblur
exigé en repli minimal, loudnorm absent en silence, QC photos
contourné par le documentaire, vidéo sans voix publiable « prête »,
caches périmés. Aucune publication, aucun réseau.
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
os.environ.setdefault("STUDIO_IA_AUTO_VOIX", "0")

from server import agents, cadrage, documentaire, moteur_video  # noqa: E402
from server import voix  # noqa: E402

FFMPEG = shutil.which("ffmpeg")


@pytest.fixture(autouse=True)
def stockage_temporaire(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path / "contenu"))
    monkeypatch.setenv("STUDIO_IA_AUTO_VOIX", "0")
    yield


def _wav(chemin, duree=1.0, amplitude=12000, frequence=24000):
    with wave.open(str(chemin), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(frequence)
        w.writeframes(b"".join(
            struct.pack("<h", int(amplitude * math.sin(
                2 * math.pi * 220 * i / frequence)))
            for i in range(int(frequence * duree))))
    return chemin


# ——— Voix : texte dit, modèles, replis ———

def test_nombres_dits_correctement():
    dit = voix.preparer_texte_voix(
        "En 2026, 3,14 et 1 000 000 d'habitants à 12h30, le 1er mai, "
        "le 2e jour, -5 degrés, entre 1914-1918.")
    assert "deux mille vingt-six" in dit
    assert "trois virgule quatorze" in dit
    assert "un million" in dit and "zéro zéro" not in dit
    assert "douze heures trente" in dit
    assert "premier mai" in dit and "deuxième jour" in dit
    assert "moins cinq degrés" in dit
    assert "moins mille" not in dit  # plage de dates, pas un négatif


def test_texte_voix_jamais_tronque_en_silence():
    long = " ".join(["mot"] * 2000) + " finunique."
    dit = voix.preparer_texte_voix(long)
    assert len(dit) > 3000 and "finunique" in dit


def test_modele_vide_ou_sans_config_pas_installe(tmp_path, monkeypatch):
    base = tmp_path / "voix"
    base.mkdir()
    (base / "kokoro-v1.0.int8.onnx").write_bytes(b"")
    (base / "voices-v1.0.bin").write_bytes(b"")
    monkeypatch.setattr(voix, "_moteur_present", lambda v: True)
    etat = voix.etat_voix(tmp_path)
    kokoro = next(v for v in etat["voix"] if v["id"] == "kokoro_ff_siwis")
    assert kokoro["installee"] is False
    assert kokoro["modele_present"] is False
    # Piper sans sa config .onnx.json n'est pas prêt non plus.
    (base / "fr_FR-gilles-medium.onnx").write_bytes(b"x" * 20000)
    gilles = next(v for v in voix.etat_voix(tmp_path)["voix"]
                  if v["id"] == "piper_gilles")
    assert gilles["installee"] is False
    (base / "fr_FR-gilles-medium.onnx.json").write_bytes(b"{}" * 100)
    gilles = next(v for v in voix.etat_voix(tmp_path)["voix"]
                  if v["id"] == "piper_gilles")
    assert gilles["installee"] is True


def test_installer_deja_present_verifie_et_repare(tmp_path, monkeypatch):
    base = tmp_path / "voix"
    base.mkdir()
    (base / "kokoro-v1.0.int8.onnx").write_bytes(b"x" * 20000)
    (base / "voices-v1.0.bin").write_bytes(b"x" * 20000)
    monkeypatch.setattr(voix, "_moteur_present", lambda v: True)
    appels = []

    def verifier_casse(v, dossier):
        appels.append("verifier")
        if len(appels) == 1:
            raise RuntimeError("modèle corrompu")

    def telecharger(nom, url, cible, dossier, v, debut, fin):
        appels.append(("telecharger", nom))
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_bytes(b"y" * 20000)

    r = voix.installer_voix(
        "kokoro_ff_siwis", tmp_path,
        _installer_paquet_test=lambda v: None,
        _telecharger_test=telecharger,
        _verifier_test=verifier_casse, _synchrone=True)
    assert r["installation"]["termine"] is True
    assert ("telecharger", "kokoro-v1.0.int8.onnx") in appels


def test_repli_local_avant_cloud_et_causes_exactes(tmp_path, monkeypatch):
    ordre = []
    monkeypatch.setattr(voix, "_fichiers_voix",
                        lambda v, d: [tmp_path / "modele"])

    async def edge(texte, sortie, v):
        ordre.append(v["id"])
        return False, "Edge TTS : réseau injoignable (test)"

    def kokoro(texte, sortie, fichiers):
        ordre.append("kokoro_ff_siwis")
        return False, "Kokoro : modèle corrompu (test)"

    async def piper(texte, sortie, modele, v):
        ordre.append(v["id"])
        if v["id"] == "piper_mls":
            _wav(sortie)
            return True, ""
        return False, "Piper : échec test"

    monkeypatch.setattr(voix, "_synthese_edge", edge)
    monkeypatch.setattr(voix, "_synthese_kokoro", kokoro)
    monkeypatch.setattr(voix, "_synthese_piper", piper)
    monkeypatch.setattr(voix.shutil, "which", lambda nom: None)
    r = asyncio.run(voix.synthese(
        "Bonjour le monde entier ici.", tmp_path / "v.wav", tmp_path,
        choix="piper_gilles"))
    assert r["ok"] and r["voix_id"] == "piper_mls"
    # Choix local en échec -> autres locaux d'abord, cloud jamais
    # essayé avant eux (ici pas essayé du tout).
    assert ordre == ["piper_gilles", "kokoro_ff_siwis", "piper_mls"]
    assert any("modèle corrompu" in x for x in r["raisons_replis"])


def test_kokoro_quasi_silence_non_amplifie(tmp_path, monkeypatch):
    # Un Kokoro quasi muet ne doit pas être gonflé jusqu'à passer
    # le QC d'audibilité : la validation doit le refuser.
    import types
    faux = types.ModuleType("kokoro_onnx")

    class FauxKokoro:
        def __init__(self, *a):
            pass

        def create(self, phrase, voice, speed, lang):
            import numpy as np
            return np.full(24000, 0.0005, dtype=np.float32), 24000

    faux.Kokoro = FauxKokoro
    monkeypatch.setitem(sys.modules, "kokoro_onnx", faux)
    voix._KOKORO_CACHE.clear()
    sortie = tmp_path / "kokoro.wav"
    ok, _raison = voix._synthese_kokoro(
        "Bonjour.", sortie, [tmp_path / "m.onnx", tmp_path / "v.bin"])
    assert ok  # fichier écrit…
    assert voix.valider_wav(sortie)["ok"] is False  # …mais refusé QC
    voix._KOKORO_CACHE.clear()


def test_debit_calibre_corrompu_ignore():
    etat = agents.charger()
    etat["reglages"]["voix"] = "edge_denise"
    for valeur in (10000, "abc", float("nan"), -50):
        etat["reglages"]["debit_voix_par_voix"] = {"edge_denise": valeur}
        agents.sauver(etat)
        debit = agents.debit_voix()
        assert 90 <= debit["mots_min"] <= 230
    etat["reglages"]["debit_voix_par_voix"] = {"edge_denise": 150}
    agents.sauver(etat)
    assert agents.debit_voix()["mots_min"] == 150


# ——— Script / durée / sujet ———

def test_script_trop_long_borne_haute():
    fait = " ".join(
        ["Marie Curie radioactivite laboratoire Paris decouverte "
         "importante histoire science"] * 30) + "."
    script = agents.script_local(
        "Marie Curie radioactivite", "youtube", 60, faits=[fait])
    assert script["mots_script"] <= script["mots_cible"] * 1.10
    assert abs(script["duree_estimee_secondes"] - 60) <= 6


def test_documentaire_trop_long_borne_haute():
    phrases = [
        "Marie Curie et la radioactivite ont transforme le "
        "laboratoire de Paris avec une decouverte majeure documentee "
        "par les archives de la science francaise pendant plusieurs "
        "annees de recherche patiente et rigoureuse numero %d." % i
        for i in range(10)]
    sources = [{"titre": "Marie Curie", "url": "https://exemple.fr",
                "extrait": " ".join(phrases)}]
    script = documentaire.construire_script(
        "Marie Curie radioactivite", sources, duree_secondes=60)
    assert script["mots_script"] <= script["mots_cible"] * 1.10
    assert script["duree_conforme"] is True


def test_sujet_verrouille_mots_entiers_et_titre():
    # « mer » dans « merci » ne prouve pas le sujet.
    derive = agents.verifier_sujet(
        "mer Mediterranee", "Merci pour tout",
        ["Merci merci merci, on parle d'autre chose."])
    assert not derive["ok"]
    # Un seul mot-clé dans le titre ne verrouille pas le sujet.
    derive2 = agents.verifier_sujet(
        "Marie Curie radioactivite", "Marie",
        ["Marie Curie et la radioactivite a Paris."])
    assert derive2["derive_titre"] is True
    ok = agents.verifier_sujet(
        "Marie Curie radioactivite", "La vie de Marie Curie",
        ["Marie Curie etudie la radioactivite a Paris."])
    assert ok["ok"]


def test_pertinence_visuel_hors_sujet_sans_bonus():
    score = moteur_video.score_pertinence(
        {"titre": "chat mignon", "type": "video", "source": "Pexels"},
        "Marie Curie radioactivite")
    assert score == 0
    verif = agents.verifier_sujet(
        "Marie Curie radioactivite", "Marie Curie",
        ["Marie Curie radioactivite."],
        visuels=[{"titre": "chat mignon", "type": "video",
                  "source": "Pexels"}])
    assert verif["visuels_en_derive"] == 1


# ——— Montage / sous-titres / cadrage / loudnorm ———

def test_ass_horodatage_valide_et_blocs_proportionnels():
    ass = agents._ass_sous_titres(
        [{"texte": "a b c d e f g h"}], [8.0])
    dialogues = [l for l in ass.splitlines()
                 if l.startswith("Dialogue")]
    assert "0:00:07.00" in dialogues[0]  # 7 mots sur 8 s
    assert "0:00:08.00" in dialogues[1]
    ass2 = documentaire._ass_documentaire(
        [{"texte": "un deux trois"}], [59.997], 1080, 1920)
    assert "60.00" not in ass2.replace("0:01:00.00", "")
    assert "0:01:00.00" in ass2


def test_cadrage_repli_minimal_sans_boxblur():
    media = {"type": "image", "titre": "diplome Nobel",
             "largeur": 1600, "hauteur": 900}
    caps_min = {"eq": False, "vignette": False, "fade": False,
                "zoompan": False, "boxblur": False}
    graphe = cadrage.graphe_cadrage(media, 1080, 1920, 5, 0, caps_min)
    assert "boxblur" not in graphe and "eq=" not in graphe
    assert "overlay=(W-w)/2:(H-h)/2" in graphe
    caps = dict(caps_min, boxblur=True, eq=True, fade=True)
    graphe2 = cadrage.graphe_cadrage(media, 1080, 1920, 5, 0, caps)
    assert "boxblur" in graphe2
    # Un seul fondu entrée/sortie dans le graphe de scène.
    assert graphe2.count("fade=t=in") == 1
    assert graphe2.count("fade=t=out") == 1


def test_loudnorm_absent_dit_et_repli():
    filtre, note = agents.filtre_normalisation({"loudnorm": True})
    assert "loudnorm=I=-16" in filtre and note == ""
    filtre, note = agents.filtre_normalisation(
        {"loudnorm": False, "dynaudnorm": True})
    assert "dynaudnorm" in filtre and "loudnorm absent" in note
    filtre, note = agents.filtre_normalisation({})
    assert filtre == "aresample=44100" and "non normalisé" in note


@pytest.mark.skipif(not FFMPEG, reason="ffmpeg absent")
def test_montage_segment_reel_fondu_sous_titres_loudnorm(tmp_path):
    # Preuve ffmpeg réelle : graphe cadrage document + sous-titres
    # ASS + loudnorm, QC inspecter_video conforme.
    from PIL import Image
    img = tmp_path / "diplome.jpg"
    Image.new("RGB", (1600, 900), (235, 230, 215)).save(img)
    media = {"type": "image", "titre": "diplome Nobel Marie Curie",
             "chemin_local": str(img), "largeur": 1600, "hauteur": 900}
    caps = agents.capacites_ffmpeg(FFMPEG, forcer=True)
    assert caps["boxblur"] and caps["loudnorm"]
    graphe = cadrage.graphe_cadrage(media, 540, 960, 3.0, 0, caps)
    ass = tmp_path / "st.ass"
    ass.write_text(agents._ass_sous_titres(
        [{"texte": "Marie Curie recoit le prix Nobel a Paris"}],
        [3.0], 540, 960), encoding="utf-8")
    graphe_st = graphe[:-3] + ",subtitles='%s'[v]" % str(ass)
    voix_wav = _wav(tmp_path / "voix.wav", duree=2.7)
    film = tmp_path / "seg.mp4"
    proc = subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-loop", "1", "-i", str(img),
         "-i", str(voix_wav), "-filter_complex",
         graphe_st + ";[1:a]aresample=44100,apad=whole_dur=3.0,"
         + agents.FILTRE_LOUDNORM + "[a]",
         "-map", "[v]", "-map", "[a]", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", *agents.params_audio_final(),
         "-t", "3.0", str(film)],
        capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr[-500:]
    controle = agents.inspecter_video(
        FFMPEG, film, 540, 960, duree_cible_secondes=3)
    assert controle["ok"], controle["problemes"]
    assert controle["audio_audible"]


# ——— QC bloquant ———

def test_composition_qc_vide_et_type_inconnu_refuses():
    assert agents.composition_qc([])["ok"] is False
    assert agents.composition_qc([{"type": None}])["ok"] is False
    assert agents.composition_qc(
        [{"type": "video"}] * 8 + [{"type": "image"}] * 2)["ok"]
    assert not agents.composition_qc(
        [{"type": "video"}] * 7 + [{"type": "image"}] * 3)["ok"]


def test_qc_ok_exige_voix_publiable_et_duree():
    base = {"ok": True, "piste_video": True, "image_visible": True,
            "visuels_reels": 5, "audio_audible": True,
            "voix_ok": True, "voix_publiable": True,
            "duree_conforme": True,
            "composition_visuels": {"part_photos": 0.1}}
    item = {"video": {"chemin": "/tmp/x.mp4", "qc": dict(base)}}
    assert agents.qc_ok(item)
    for cle, valeur in (("voix_ok", False), ("voix_publiable", False),
                        ("audio_audible", False),
                        ("duree_conforme", False)):
        qc = dict(base, **{cle: valeur})
        assert not agents.qc_ok(
            {"video": {"chemin": "/tmp/x.mp4", "qc": qc}}), cle
    qc = dict(base, composition_visuels={"part_photos": 0.5})
    assert not agents.qc_ok({"video": {"chemin": "/tmp/x.mp4", "qc": qc}})


def test_documentaire_qc_photos_non_contourne(tmp_path, monkeypatch):
    # Le refus qc_vraie_video de _visuels_pour_scenes ne doit plus
    # être avalé par le repli pool d'archives du documentaire.
    sources = [{"titre": "Frères Lumière",
                "url": "https://fr.wikipedia.org/wiki/Frères_Lumière",
                "langue": "fr",
                "extrait": (
                    "Les frères Lumière présentent le Cinématographe "
                    "à Paris en 1895 devant un public ébahi par les "
                    "images animées projetées sur un écran de toile. "
                    "Auguste Lumière et Louis Lumière déposent le "
                    "brevet du Cinématographe en février 1895, un "
                    "appareil qui filme, développe et projette les "
                    "images animées devant les spectateurs parisiens. "
                    "Le catalogue Lumière compte finalement plus de "
                    "mille quatre cents films courts tournés dans des "
                    "dizaines de pays différents par leurs opérateurs."),
                "moteur": "Wikipédia FR"}]
    script = documentaire.construire_script(
        "les frères Lumière", sources, duree_secondes=30)
    etat = agents.charger()
    projet = {"id": "docu-test", "idee": "les frères Lumière",
              "format": "vertical", "plateforme": "youtube",
              "sujet_verrouille": "les frères Lumière",
              "duree_cible_secondes": 30, "script": script,
              "photos": [], "statut": "script_pret"}
    etat["documentaires"] = [projet]
    agents.sauver(etat)

    async def refus_photos(*a, **k):
        raise agents.ErreurStudio(
            "trop de photos animées", statut="qc_vraie_video",
            http_status=422)

    monkeypatch.setattr(agents, "_visuels_pour_scenes", refus_photos)
    with pytest.raises(agents.ErreurStudio) as exc:
        asyncio.run(documentaire.produire_documentaire("docu-test"))
    assert exc.value.statut == "qc_vraie_video"


# ——— Anti-cache ———

def test_anti_cache_api_et_medias():
    from fastapi.testclient import TestClient
    from server.app import app
    client = TestClient(app)
    for chemin in ("/api/voix", "/api/documentaires", "/api/etat",
                   "/api/miniature/introuvable"):
        r = client.get(chemin)
        assert "no-store" in r.headers.get("cache-control", ""), chemin
        assert r.headers.get("x-studio-version") == agents.STUDIO_VERSION


def test_cache_stock_nombre_et_empreinte_cle(monkeypatch):
    for var in ("http_proxy", "https_proxy", "HTTP_PROXY",
                "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    moteur_video._CACHE_STOCK_SCENE.clear()
    appels = []

    async def faux_pexels(client, requete, cle, orientation, nombre,
                          notes=None):
        appels.append((requete, cle, nombre))
        return [{"url": "https://exemple.fr/%d.mp4" % i,
                 "type": "video", "titre": "Marie Curie",
                 "source": "Pexels", "largeur": 720, "hauteur": 1280}
                for i in range(nombre)]

    async def vide(*a, **k):
        return []

    monkeypatch.setattr(moteur_video, "_visuels_pexels", faux_pexels)
    monkeypatch.setattr(moteur_video, "_visuels_pixabay", vide)
    monkeypatch.setattr(moteur_video, "_visuels_coverr", vide)
    # transport=None pour exercer le cache ; les fonctions réseau
    # sont remplacées, aucun appel réel.
    r1 = asyncio.run(moteur_video.rechercher_stock_scene(
        ["Marie Curie"], {"pexels": "cle-1"}, nombre=2,
        sujet="Marie Curie"))
    assert len(r1) == 2 and len(appels) == 1
    # Même demande : cache, aucun nouvel appel.
    r2 = asyncio.run(moteur_video.rechercher_stock_scene(
        ["Marie Curie"], {"pexels": "cle-1"}, nombre=2,
        sujet="Marie Curie"))
    assert len(r2) == 2 and len(appels) == 1
    # Nombre plus grand : le cache de 2 ne plafonne pas.
    r3 = asyncio.run(moteur_video.rechercher_stock_scene(
        ["Marie Curie"], {"pexels": "cle-1"}, nombre=6,
        sujet="Marie Curie"))
    assert len(r3) == 6 and len(appels) == 2
    # Clé changée : cache invalidé.
    asyncio.run(moteur_video.rechercher_stock_scene(
        ["Marie Curie"], {"pexels": "cle-2"}, nombre=2,
        sujet="Marie Curie"))
    assert len(appels) == 3
    moteur_video._CACHE_STOCK_SCENE.clear()
