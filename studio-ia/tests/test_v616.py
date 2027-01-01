"""STUDIO-IA v6.16 — intégration finale des 3 audits parallèles.

Cohérence version code/UI/installeur/lanceur, schéma Agnes officiel
exact (cause du 400 systématique), QC vraie vidéo non contournable,
installeur qui valide avant de tuer quoi que ce soit.
Aucune publication, aucune vraie clé, aucun réseau.
"""
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")

from server import agents, agnes  # noqa: E402


def test_version_616_partout():
    assert agents.STUDIO_VERSION == "6.19"
    html = (ROOT / "web/index.html").read_text(encoding="utf-8")
    assert "v6.19" in html and "?v=6.19" in html
    assert "v6.15" not in html
    lanceur = (ROOT / "LANCER_STUDIO_IA.command").read_text(
        encoding="utf-8")
    assert "STUDIO-IA v6.19 démarre" in lanceur
    installeur = (ROOT.parent / "INSTALLER_STUDIO_IA.command").read_text(
        encoding="utf-8")
    for marqueur in ("studio-ia-v619.tar.gz", "tests/test_v619.py",
                     'STUDIO_VERSION = "6.19"',
                     'd.get("version") == "6.19"',
                     "STUDIO-IA v6.19 EN LIGNE"):
        assert marqueur in installeur, marqueur
    assert "v615" not in installeur and "6.15" not in installeur


def test_schema_agnes_officiel_exact_sans_champs_inventes():
    corps = agnes.corps_requete("un plan", 8, "portrait", seed=42)
    assert corps == {"model": "agnes-video-2.5-flash",
                     "prompt": "un plan", "seconds": "8",
                     "size": "720P", "n": 1, "aspect_ratio": "9:16",
                     "mode": "text", "seed": 42}
    # Les champs inventés qui causaient le HTTP 400 systématique.
    for interdit in ("duration", "resolution", "image_url", "width",
                     "height", "fps"):
        assert interdit not in corps


def test_qc_photos_et_vide_refuses():
    photos = [{"type": "image"}] * 2
    assert agents.composition_qc(photos)["ok"] is False
    assert agents.composition_qc([])["ok"] is False
    assert agents.composition_qc([{"type": "video"}] * 5)["ok"] is True
    item = {"statut": "en_validation",
            "video": {"chemin": "/tmp/x.mp4",
                      "qc": {"ok": True, "piste_video": True,
                             "image_visible": True, "visuels_reels": 2,
                             "audio_audible": True, "voix_ok": True,
                             "voix_publiable": False,
                             "duree_conforme": True,
                             "composition_visuels": {
                                 "part_photos": 0.0}}}}
    assert agents.qc_ok(item) is False  # voix non publiable = jamais prêt


def test_installeur_valide_avant_de_tuer_et_ne_tue_que_le_studio():
    installeur = (ROOT.parent / "INSTALLER_STUDIO_IA.command").read_text(
        encoding="utf-8")
    # Archive corrompue/mauvaise version : arrêt avant tout kill.
    assert installeur.index("archive illisible ou corrompue") < \
        installeur.index("kill ${ANCIEN}")
    assert installeur.index('STUDIO_VERSION = "6.19"') < \
        installeur.index("kill ${ANCIEN}")
    # Sauvegarde de l'existant + refus de tuer un programme étranger.
    assert "SAUVEGARDE=" in installeur and "cp -a" in installeur
    assert "verifier_pid_studio" in installeur
    assert "Je ne le tue pas" in installeur
    assert "Rien n'a été modifié" in installeur
