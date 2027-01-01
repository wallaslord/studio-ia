"""STUDIO-IA v6 : qualité vidéo réelle + spec complète Wallas."""
import asyncio
import json
import math
import os
import struct
import wave
import subprocess
import sys
import tempfile
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("STUDIO_IA_DIR", tempfile.mkdtemp())

from server import agents, documentaire, moteur_video, usine  # noqa: E402


@pytest.fixture(autouse=True)
def dossier_temporaire(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path))
    yield


def _image_reelle(chemin, couleur=(40, 90, 160)):
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (900, 1400), couleur)
    d = ImageDraw.Draw(img)
    for i in range(0, 1400, 80):
        d.rectangle([0, i, 900, i + 40], fill=(couleur[0] + i // 20,
                                               couleur[1], couleur[2]))
    d.ellipse([250, 300, 650, 700], fill=(240, 210, 120))
    img.save(chemin, quality=90)
    return chemin


def test_titre_rss_nettoye_sans_source():
    n = moteur_video.nettoyer_titre(
        "Quiz: saurez-vous répondre à ces questions sur la vie "
        "incroyable de Marie Curie? - Caminteresse")
    assert n["titre_propre"] == "La vie incroyable de Marie Curie"
    assert n["source_detectee"] == "Caminteresse"
    assert "Caminteresse" not in n["titre_propre"]


def test_script_non_repetitif_source_hors_ecran():
    script = agents.script_local(
        "Quiz: saurez-vous répondre à ces questions sur la vie "
        "incroyable de Marie Curie? - Caminteresse", "tiktok",
        duree_secondes=90)
    assert script["titre"] == "La vie incroyable de Marie Curie"
    assert "Caminteresse" not in script["accroche"]
    assert all("Caminteresse" not in s["texte"] for s in script["scenes"])
    assert script["accroche"] != script["titre"]
    assert "Caminteresse" in script["description"]  # source en description
    assert script["duree_secondes"] >= 60


def test_duree_libre_aucun_plafond():
    assert agents.duree_cible("youtube", 900) == 900
    assert agents.duree_cible("tiktok", 180) == 180
    faits = [{"texte": f"Fait sourcé numéro {i} avec assez de mots pour "
                       "remplir une scène entière de narration claire.",
              "source_url": "https://fr.wikipedia.org/wiki/Test"}
             for i in range(120)]
    script = agents.script_local("Sujet documenté", "youtube",
                                 duree_secondes=600, faits=faits,
                                 sources=[{"titre": "Test", "url": "x"}])
    assert script["duree_secondes"] >= 480
    assert len(script["scenes"]) >= 30


def test_licences_refusees_et_acceptees():
    assert moteur_video.licence_autorisee("Public domain")
    assert moteur_video.licence_autorisee("CC0")
    assert moteur_video.licence_autorisee("CC BY 4.0")
    assert moteur_video.licence_autorisee("Pexels License")
    assert not moteur_video.licence_autorisee("CC BY-NC 4.0")
    assert not moteur_video.licence_autorisee("CC BY-ND 4.0")
    assert not moteur_video.licence_autorisee("CC BY-SA 4.0")
    assert not moteur_video.licence_autorisee("Fair use")
    assert not moteur_video.licence_autorisee("")


def test_requetes_visuelles_propres():
    q = moteur_video.requetes_visuelles("La vie incroyable de Marie Curie")
    assert q[0] == "Marie Curie"


def test_production_visuel_reel_par_scene(tmp_path, monkeypatch):
    if not agents.trouver_ffmpeg():
        pytest.skip("ffmpeg absent")
    # v6.16 : vrais plans vidéo en mouvement + voix publiable
    # simulée au débit dimensionnant la cible 30 s (avant : 100 %
    # photos + voix réelle non garantie, refusé par le QC).
    plans = []
    for i in range(3):
        plan = tmp_path / f"plan{i}.mp4"
        subprocess.run(
            [agents.trouver_ffmpeg(), "-y", "-v", "error", "-f", "lavfi",
             "-i", f"testsrc2=size=720x1280:rate=15:duration=6",
             "-vf", f"hue=h={i * 40}", "-c:v", "libx264",
             "-pix_fmt", "yuv420p", str(plan)], check=True)
        plans.append(plan)

    async def voix_publiable(texte, sortie):
        duree = max(1.2, agents.mots_narration(texte) / 2.2)
        with wave.open(str(sortie), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000)
            w.writeframes(b"".join(
                struct.pack("<h", int(12000 * math.sin(
                    2 * math.pi * 220 * i / 24000)))
                for i in range(int(24000 * duree))))
        return {"ok": True, "publiable": True, "moteur": "voix de test",
                "voix_id": "test", "credit_description": "",
                "debit_mesure_mots_min": 132.0}

    monkeypatch.setattr(agents, "_synthese_vocale", voix_publiable)
    script = agents.script_local("Marie Curie et la radioactivité",
                                 "tiktok", duree_secondes=30)
    for i, scene in enumerate(script["scenes"]):
        scene["visuel_local"] = str(plans[i % len(plans)])
        scene["visuel"] = {"type": "video", "source": "Wikimedia Commons",
                           "licence": "Public domain", "largeur": 720,
                           "hauteur": 1280,
                           "attribution": "Archive libre de test",
                           "page": "https://commons.wikimedia.org/"}
    item = agents.ajouter(script, "Marie Curie et la radioactivité",
                          "tiktok")
    produit = asyncio.run(agents.produire_video(item["id"]))
    assert produit["statut"] == "en_validation"
    assert agents.qc_ok(produit)
    # v6.15 : l'ajustement durée peut retirer/raccourcir des scènes,
    # chaque scène finale garde un visuel réel.
    assert produit["video"]["qc"]["visuels_reels"] >= len(
        produit["script"]["scenes"])
    assert produit["credits_medias"]
    assert Path(produit["video"]["chemin"]).exists()
    assert produit["video"]["qc"]["voix_publiable"] is True
    assert produit["video"]["qc"]["composition_visuels"][
        "part_photos"] == 0.0


def test_production_sans_visuel_refusee(tmp_path, monkeypatch):
    async def aucun(*args, **kwargs):
        return {"visuels": [], "notes": ["aucun visuel"]}
    monkeypatch.setattr(moteur_video, "rechercher_visuels_reels", aucun)
    script = agents.script_local("Sujet sans archive", "tiktok",
                                 duree_secondes=30)
    item = agents.ajouter(script, "Sujet sans archive", "tiktok")
    with pytest.raises(agents.ErreurStudio):
        asyncio.run(agents.produire_video(item["id"]))
    relu = agents._trouver(agents.charger(), item["id"])
    assert relu["statut"] == "echec"
    assert not agents.qc_ok(relu)


def test_qc_exige_visuel_reel():
    item = {"statut": "en_validation",
            "video": {"chemin": "/tmp/x.mp4", "qc": {"ok": True, "piste_video": True,
                             "image_visible": True, "visuels_reels": 0,
                             "audio_audible": True, "voix_ok": True,
                             "voix_publiable": True,
                             "duree_conforme": True}}}
    assert not agents.qc_ok(item)
    item["video"]["qc"]["visuels_reels"] = 5
    assert agents.qc_ok(item)


def test_12_agents_et_centre():
    agents12 = usine.agents12()
    assert len(agents12) == 12
    noms = {a["nom"] for a in agents12}
    assert {"DIRECTEUR", "TREND HUNTER", "NICHE HUNTER", "STRATÈGE",
            "RÉDACTEUR", "VIDÉASTE", "DESIGNER", "SEO", "PUBLISHER",
            "ANALYSTE", "MONÉTISATION", "VÉRIFICATEUR"} <= noms
    centre = usine.centre_commande()
    for cle in ("agents12", "projets_en_cours", "publications_programmees",
                "contenus_generes", "statistiques", "finances", "alertes",
                "historique", "bibliotheque_medias", "campagnes"):
        assert cle in centre


def test_finances_calculs_reels():
    usine.enregistrer_transaction("revenu", 100, source="publicite",
                                  plateforme="youtube", niche="science",
                                  contenu="Marie Curie")
    usine.enregistrer_transaction("revenu", 50, source="affiliation",
                                  plateforme="tiktok", niche="science",
                                  contenu="Marie Curie")
    usine.enregistrer_transaction("depense", 30, source="autre",
                                  plateforme="youtube", niche="science")
    tableau = usine.tableau_financier()
    assert tableau["chiffre_affaires"] == 150
    assert tableau["depenses"] == 30
    assert tableau["benefice_net"] == 120
    assert tableau["roi_pct"] == 400.0
    assert tableau["par_plateforme"]["youtube"]["benefice"] == 70
    assert tableau["par_source"]["affiliation"]["revenus"] == 50


def test_recherche_automatique_notee():
    signaux = [{"titre": "Une découverte scientifique étonnante - Futura",
                "url": "https://example.org", "moteur": "Futura"},
               {"titre": "Pronostic football du soir", "url": "",
                "moteur": "test"}]
    r = asyncio.run(usine.recherche_automatique(signaux=signaux))
    assert r["candidats"]
    assert all("football" not in c["sujet"].lower()
               for c in r["candidats"])
    assert r["candidats"][0]["potentiel_commercial"]["score"] > 0
    assert "Futura" not in r["candidats"][0]["sujet"]


def test_article_sourcé_exporte(tmp_path, monkeypatch):
    async def faux_faits(sujet, transport=None):
        return {"phrases": [
                    {"texte": f"Fait vérifié {i} sur {sujet} avec contexte.",
                     "source_url": "https://fr.wikipedia.org/wiki/Test"}
                    for i in range(12)],
                "sources": [{"titre": "Test",
                             "url": "https://fr.wikipedia.org/wiki/Test"}]}
    async def faux_visuels(*args, **kwargs):
        return {"visuels": [{"type": "image", "source": "Wikimedia Commons",
                             "titre": "Photo", "url": "https://x/y.jpg",
                             "page": "https://commons.wikimedia.org/",
                             "licence": "Public domain", "auteur": "Archive",
                             "attribution": "Archive libre",
                             "visuel_reel": True}], "notes": []}
    monkeypatch.setattr(agents, "rechercher_faits", faux_faits)
    monkeypatch.setattr(moteur_video, "rechercher_visuels_reels",
                        faux_visuels)
    article = asyncio.run(usine.generer_article("Marie Curie"))
    assert article["verification"]["faits_sources"] == 12
    assert Path(article["export"]["html"]).exists()
    publie = asyncio.run(usine.publier_article(article["id"]))
    assert publie["publication"]["statut"] == "export_local"


def test_campagne_creation():
    campagne = usine.creer_campagne(
        "Test", "hebdomadaire", ["tiktok", "instagram"],
        duree_secondes=120, sujets=["Marie Curie"])
    assert campagne["cadence"] == "hebdomadaire"
    assert campagne["plateformes"] == ["tiktok", "instagram"]


def test_descriptions_plateformes():
    script = agents.script_local("Marie Curie", "tiktok",
                                 duree_secondes=60)
    item = {"script": script, "credits_medias": [
        {"attribution": "Archive libre", "licence": "Public domain"}]}
    d = agents.descriptions_plateformes(item)
    assert set(d) == {"tiktok", "instagram", "facebook", "youtube"}
    assert all("IA" in texte for texte in d.values())


def test_documentaire_duree_libre():
    sources = [{"titre": "Test", "url": "https://fr.wikipedia.org/wiki/Test",
                "extrait": " ".join(
                    f"Phrase sourcée {i} assez longue pour nourrir une "
                    "scène documentaire complète et claire."
                    for i in range(80))}]
    script = documentaire.construire_script("Sujet", sources,
                                            duree_secondes=7 * 60)
    assert script["duree_demandee_min"] == 7


def test_interface_v6_reliee():
    html = (Path(__file__).parent.parent / "web/index.html").read_text(
        encoding="utf-8")
    js = (Path(__file__).parent.parent /
          "web/assets/studio.js").read_text(encoding="utf-8")
    for marqueur in ("centre-section", "usine-section", "finances-section",
                     "agents12", "bibliotheque-medias", "form-article",
                     "form-campagne", "form-transaction", "cycle-duree"):
        assert marqueur in html
    for route in ("/api/centre-commande", "/api/recherche-automatique",
                  "/api/article", "/api/campagnes", "/api/finances",
                  "/api/produire-versions/", "/api/moteur-video",
                  "/api/outils-locaux"):
        assert route in js
    assert "visuels_reels" in js
