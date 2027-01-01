"""STUDIO-IA v6.1 — cadrage intelligent, voix réaliste, Pexels prioritaire."""
import asyncio
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
os.environ.setdefault("STUDIO_IA_DIR", "/tmp/studio-ia-test-v61")

from server import agents, cadrage, moteur_video, voix  # noqa: E402

CAPS = {"zoompan": True, "eq": True, "vignette": True, "fade": True,
        "subtitles": True}


def _image(tmp, nom, taille, couleur=(240, 235, 220)):
    from PIL import Image
    chemin = pathlib.Path(tmp) / nom
    Image.new("RGB", taille, couleur).save(chemin)
    return chemin


def test_document_horizontal_en_vertical_fond_flou_contenu(tmp_path):
    # Le cas Wallas : diplôme Nobel horizontal dans un vertical.
    chemin = _image(tmp_path, "diplome.jpg", (1600, 1100))
    media = {"type": "image", "titre": "Nobel Pierre et Marie Curie diplôme",
             "chemin_local": str(chemin), "largeur": 1600, "hauteur": 1100}
    analyse = cadrage.analyser_visuel(media, 1080, 1920)
    assert analyse["nature"] == "document"
    assert analyse["mode"] == "fond_flou_contenu"
    graphe = cadrage.graphe_cadrage(media, 1080, 1920, 8, 0, CAPS, analyse)
    assert "boxblur" in graphe and "overlay=(W-w)/2:(H-h)/2" in graphe
    assert "force_original_aspect_ratio=decrease" in graphe
    assert cadrage.qc_cadrage([{"scene": 1, **analyse}])["ok"]


def test_qc_cadrage_refuse_crop_aveugle_document():
    qc = cadrage.qc_cadrage([{"scene": 1, "nature": "document",
                              "mode": "plein_ecran", "perte_crop": 0.61}])
    assert not qc["ok"] and qc["problemes"]


def test_portrait_centre_sujet_et_paysage_plein_ecran(tmp_path):
    portrait = {"type": "image", "titre": "Portrait de Marie Curie",
                "largeur": 900, "hauteur": 1200}
    a = cadrage.analyser_visuel(portrait, 1080, 1920)
    assert a["mode"] in ("portrait_sujet", "plein_ecran")
    graphe = cadrage.graphe_cadrage(portrait, 1080, 1920, 8, 0, CAPS, a)
    assert graphe.startswith("[0:v]") and graphe.endswith("[v]")
    paysage = {"type": "image", "titre": "Laboratoire des Curie",
               "largeur": 1200, "hauteur": 1000}
    a2 = cadrage.analyser_visuel(paysage, 1920, 1080)
    assert a2["mode"] == "plein_ecran"
    assert "zoompan" in cadrage.graphe_cadrage(
        paysage, 1920, 1080, 8, 0, CAPS, a2)


def test_paysage_tres_large_en_vertical_contenu(tmp_path):
    media = {"type": "image", "titre": "Groupe de scientifiques",
             "largeur": 2400, "hauteur": 800}
    a = cadrage.analyser_visuel(media, 1080, 1920)
    assert a["perte_crop"] > 0.55
    assert a["mode"] == "fond_flou_contenu"


def test_voix_catalogue_licences_publiables():
    ids = [v["id"] for v in voix.VOIX_CATALOGUE]
    assert ids[0] == "edge_denise"  # v6.15 : Edge premier choix
    assert {"piper_mls", "piper_gilles", "piper_siwis"} <= set(ids)
    for v in voix.VOIX_CATALOGUE:
        assert v["publiable"] and v["credit_description"]
        assert "NC" not in v["licence"] and "BY-SA" not in v["licence"]


def test_prosodie_annees_et_phrases():
    texte = voix.preparer_texte_voix(
        "Marie Curie est née en 1867 à Varsovie. Elle reçoit 2 prix Nobel !")
    assert "mille huit cent soixante-sept" in texte
    assert "deux prix Nobel" in texte
    assert len(voix.segments_prosodie(texte)) == 2
    assert voix._nombre_en_lettres(1934) == \
        "mille neuf cent trente-quatre"
    assert voix._nombre_en_lettres(71) == "soixante-onze"
    assert voix._nombre_en_lettres(97) == "quatre-vingt-dix-sept"


def test_etat_voix_sans_modele_honnete(tmp_path):
    etat = voix.etat_voix(tmp_path, "kokoro_ff_siwis")
    assert etat["choix"] == "kokoro_ff_siwis"
    assert len(etat["voix"]) == 7  # +3 Edge fr v6.15
    assert etat["guide"]


def test_pexels_guide_et_connecteur_prioritaire():
    connecteurs = {c["id"]: c for c in agents.connecteurs()}
    pexels = connecteurs["pexels"]
    assert "prioritaire" in pexels["nom"] or "prioritaires" in pexels["nom"]
    guide = " ".join(pexels["guide"])
    assert "pexels.com/api" in guide
    assert "Jamais la clé dans le chat" in guide
    assert "repli" in guide


def test_pexels_scene_sans_cle_repli_vide():
    assert asyncio.run(moteur_video.rechercher_pexels_scene(
        ["laboratory"], cle="", orientation="portrait")) == []


def test_interface_voix_et_pexels():
    racine = pathlib.Path(__file__).resolve().parents[1]
    html = (racine / "web/index.html").read_text(encoding="utf-8")
    js = (racine / "web/assets/studio.js").read_text(encoding="utf-8")
    assert "Voix réaliste" in html and "pexels.com/api" in html
    assert "/api/voix/apercu" in js and "data-voix-installer" in js
