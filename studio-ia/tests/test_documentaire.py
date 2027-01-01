"""STUDIO-IA v5 — documentaire cinématographique.

Aucune publication réelle. Recherche sourcée mockée (transport httpx),
rendu documentaire réel court si ffmpeg est présent.
"""
import asyncio
import json
import os
import pathlib
import shutil
import sys

import httpx
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")

from server import agents, documentaire as docu  # noqa: E402


@pytest.fixture(autouse=True)
def stockage_temporaire(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path / "contenu"))
    yield


EXTRAIT = (
    "Les frères Lumière présentent le Cinématographe à Paris en 1895. "
    "La première projection publique payante a lieu le 28 décembre 1895 "
    "au Grand Café, boulevard des Capucines, devant 33 spectateurs. "
    "Le film La Sortie de l'usine Lumière dure environ 46 secondes et "
    "montre des ouvrières quittant l'usine familiale à Lyon. "
    "Auguste Lumière et Louis Lumière déposent le brevet du "
    "Cinématographe le 13 février 1895, un appareil qui filme, "
    "développe et projette. En 1896, leurs opérateurs parcourent le "
    "monde et rapportent plus de 1000 vues animées en quelques années. "
    "Le catalogue Lumière compte finalement plus de 1400 films courts, "
    "tournés dans des dizaines de pays différents. "
    "La société Lumière emploie alors des centaines de personnes dans "
    "ses usines de Lyon Monplaisir, au cœur de l'industrie photographique."
)
SOURCES = [{"titre": "Frères Lumière", "url": "https://fr.wikipedia.org/wiki/Fr%C3%A8res_Lumi%C3%A8re",
            "langue": "fr", "extrait": EXTRAIT, "moteur": "Wikipédia FR"}]


def test_licences_images_libres_uniquement():
    assert docu.licence_autorisee("Public domain")
    assert docu.licence_autorisee("CC0")
    assert docu.licence_autorisee("CC BY 4.0")
    assert not docu.licence_autorisee("CC BY-SA 3.0")  # v6: partage imposé refusé
    assert not docu.licence_autorisee("CC BY-NC 4.0")
    assert not docu.licence_autorisee("CC BY-ND 4.0")
    assert not docu.licence_autorisee("")
    assert not docu.licence_autorisee("Fair use")


def test_script_scenes_sourcees_habillage_synchronise():
    script = docu.construire_script("les frères Lumière", SOURCES, 1,
                                    "histoire")
    assert script["scenes"] and script["sources"][0]["url"].startswith("https://")
    assert all(s["sources"] for s in script["scenes"])
    assert "1895" in " ".join(s["texte"] for s in script["scenes"])
    overlays = [o for s in script["scenes"] for o in s["habillage"]]
    assert any(o["type"] == "tampon_date" and o["texte"] == "1895"
               for o in overlays)
    assert all(0 <= o["fraction"] <= 1 for o in overlays)
    assert script["duree_estimee_secondes"] > 20
    with pytest.raises(agents.ErreurStudio):
        docu.construire_script("sujet sans matière", [], 3)
    libre = docu.construire_script("x", SOURCES, 7)  # durée libre v6
    assert libre["duree_demandee_min"] == 7


def _transport_mock():
    def handler(request):
        url = str(request.url)
        if "wikipedia.org" in url:
            return httpx.Response(200, json={"query": {"pages": [
                {"title": "Frères Lumière", "extract": EXTRAIT}]}})
        if "commons.wikimedia.org" in url:
            def page(titre, licence, largeur=1600):
                return {"title": titre, "imageinfo": [{
                    "url": "https://upload.wikimedia.org/" + titre,
                    "thumburl": "https://upload.wikimedia.org/thumb/" + titre,
                    "descriptionurl": "https://commons.wikimedia.org/wiki/"
                                      + titre, "width": largeur,
                    "height": 1200, "mime": "image/jpeg",
                    "extmetadata": {
                        "LicenseShortName": {"value": licence},
                        "LicenseUrl": {"value": "https://creativecommons.org/"},
                        "Artist": {"value": "Auteur Archive"}}}]}
            return httpx.Response(200, json={"query": {"pages": [
                page("File:Lumiere1895.jpg", "Public domain"),
                page("File:Interdite.jpg", "CC BY-NC 4.0"),
                page("File:Petite.jpg", "CC BY 4.0", largeur=320),
                page("File:Cinematographe.jpg", "CC BY-SA 3.0"),
            ]}})
        if "openverse" in url:
            return httpx.Response(429, json={})
        return httpx.Response(404, json={})
    return httpx.MockTransport(handler)


def test_recherche_sourcee_et_photos_licences_mockees():
    sources = asyncio.run(docu.rechercher_sources(
        "frères Lumière", transport=_transport_mock()))
    assert sources and sources[0]["moteur"] == "Wikipédia FR"
    photos = asyncio.run(docu.rechercher_photos_archive(
        "frères Lumière", transport=_transport_mock()))
    titres = [p["titre"] for p in photos]
    assert any("Lumiere1895" in t for t in titres)
    assert not any("Interdite" in t for t in titres)   # NC refusée
    assert not any("Petite" in t for t in titres)      # trop petite
    assert all(p["licence"] and p["attribution"] for p in photos)


def test_creation_et_modification_ciblee():
    projet = asyncio.run(docu.creer_projet(
        "les frères Lumière", 1, "vertical", "histoire", "youtube",
        transport=_transport_mock()))
    assert projet["statut"] == "script_pret"
    assert projet["photos"] and projet["script"]["scenes"]
    avant = [s["texte"] for s in projet["script"]["scenes"]]
    r = docu.modifier_projet(projet["id"],
                             "change la photo de la scène 2, voix plus grave")
    assert 2 in r["scenes_touchees"]
    etat = agents.charger()
    p = docu._trouver_projet(etat, projet["id"])
    assert p["voix_grave"] is True
    assert p["script"]["scenes"][1].get("photo_a_remplacer") is True
    assert [s["texte"] for s in p["script"]["scenes"]] == avant
    r2 = docu.modifier_projet(projet["id"], "raccourcis l'intro")
    assert r2["scenes_touchees"] == [1]
    r3 = docu.modifier_projet(projet["id"], "fais quelque chose de bien")
    assert "aucune modification" in r3["actions"][0]


@pytest.mark.skipif(not shutil.which("ffmpeg"),
                    reason="ffmpeg absent sur cette machine")
def test_rendu_documentaire_reel_court(tmp_path, monkeypatch):
    projet = asyncio.run(docu.creer_projet(
        "les frères Lumière", 1, "vertical", "histoire", "youtube",
        transport=_transport_mock()))
    # Rendu court et léger pour le test : 2 scènes, petite résolution,
    # photos locales originales (le téléchargement est testé séparément).
    etat = agents.charger()
    p = docu._trouver_projet(etat, projet["id"])
    p["script"]["scenes"] = p["script"]["scenes"][:2]
    for scene in p["script"]["scenes"]:
        scene["duree"] = 2.0
        scene["texte"] = scene["texte"][:120]
    # v6.15 : vrais plans vidéo (QC photos > 20 % bloquant, y
    # compris documentaire) générés localement pour le test.
    import subprocess
    clip = tmp_path / "archive-test.mp4"
    subprocess.run(
        [shutil.which("ffmpeg"), "-y", "-v", "error", "-f", "lavfi",
         "-i", "testsrc2=size=720x1280:rate=15:duration=6",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip)],
        check=True)
    for scene in p["script"]["scenes"]:
        scene["visuel_local"] = str(clip)
        scene["visuel"] = {"type": "video", "source": "Wikimedia Commons",
                           "licence": "Public domain",
                           "attribution": "Archive libre de test",
                           "largeur": 720, "hauteur": 1280}
    p["photos"] = []
    # v6.13 : le rendu tronqué de test déclare sa vraie cible (4 s),
    # le QC durée ±10 % s'applique à cette cible déclarée.
    p["duree_cible_secondes"] = 5
    p["script"]["duree_cible_secondes"] = 5
    agents.sauver(etat)
    # Rendu déterministe : voix audible publiable simulée (WAV réel
    # mesuré par le QC ; la voix réelle est testée par l'A/B).
    # Avant, voix absente + 100 % photos passait « en validation ».
    import math
    import struct
    import wave

    async def voix_test(texte, chemin):
        with wave.open(str(chemin), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000)
            w.writeframes(b"".join(
                struct.pack("<h", int(12000 * math.sin(
                    2 * math.pi * 220 * i / 24000)))
                for i in range(int(24000 * 2.2))))
        return {"ok": True, "publiable": True,
                "moteur": "voix de test publiable", "voix_id": "test",
                "debit_mesure_mots_min": 140.0,
                "credit_description": ""}
    monkeypatch.setattr(agents, "_synthese_vocale", voix_test)
    produit = asyncio.run(docu.produire_documentaire(
        projet["id"], largeur=360, hauteur=640))
    film = pathlib.Path(produit["video"]["chemin"])
    assert film.exists() and film.stat().st_size > 1024
    assert produit["video"]["qc"]["ken_burns"] is True
    assert produit["video"]["qc"]["licences_journalisees"] == 2
    assert produit["statut"] == "en_validation"  # jamais publié d'office
    dossier = film.parent
    assert (dossier / "documentaire.srt").exists()
    credits = (dossier / "credits.md").read_text(encoding="utf-8")
    assert "Sources des faits" in credits
    assert "Public domain" in credits  # visuels réels licenciés v6
    duree = agents._duree_audio(shutil.which("ffmpeg"), film)
    assert 3.0 <= duree <= 8.0
    # L'item est dans la file de validation avec crédits en description.
    item = next(i for i in agents.charger()["file"]
                if i["id"] == produit["item_id"])
    assert item["statut"] == "en_validation"
    assert "Crédits et licences" in item["script"]["description"]
    assert item["video"]["chemin"] == str(film)


def test_interface_documentaire_sans_cassure():
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "web" / "assets" / "studio.js").read_text(encoding="utf-8")
    css = (ROOT / "web" / "assets" / "studio.css").read_text(encoding="utf-8")
    assert 'id="documentaire-section"' in html
    assert 'id="form-documentaire"' in html
    assert "rendreDocumentaires" in js
    assert "/api/documentaire" in js
    assert "word-break:break-all" not in css.replace(" ", "")
    assert "overflow-wrap:anywhere" not in css.replace(" ", "")
