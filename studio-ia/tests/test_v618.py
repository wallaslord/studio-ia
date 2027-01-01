"""STUDIO-IA v6.18 — coffre increvable, connexions préservées.

Plainte Wallas 30/12/2026 23:17 : après installation v6.17, TikTok
doc2choc25 connecté en v6.11 plus reconnu, clé Agnes mise.
Fausses clés uniquement, aucune publication, aucun réseau.
"""
import json
import os
import pathlib
import stat
import sys
import threading

import pytest
from fastapi.testclient import TestClient

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")

from server import agents  # noqa: E402
from server.app import app  # noqa: E402


@pytest.fixture(autouse=True)
def dossier_tmp(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path))
    monkeypatch.delenv("STUDIO_IA_ANCIENS_COFFRES", raising=False)
    yield tmp_path


def _installeur():
    return (ROOT.parent / "INSTALLER_STUDIO_IA.command").read_text(
        encoding="utf-8")


def test_version_618_partout():
    assert agents.STUDIO_VERSION == "6.19"
    html = (ROOT / "web/index.html").read_text(encoding="utf-8")
    assert "v6.19" in html and "?v=6.19" in html
    lanceur = (ROOT / "LANCER_STUDIO_IA.command").read_text(encoding="utf-8")
    assert "STUDIO-IA v6.19 démarre" in lanceur
    for marqueur in ("studio-ia-v619.tar.gz", "tests/test_v619.py",
                     'STUDIO_VERSION = "6.19"',
                     'd.get("version") == "6.19"',
                     "STUDIO-IA v6.19 EN LIGNE",
                     "STUDIO-IA-DONNEES", "sauvegarde-",
                     "coffre\\.json", "CLES_AVANT", "aide_coffre"):
        assert marqueur in _installeur(), marqueur


def test_ajouter_agnes_ne_perd_ni_tiktok_ni_youtube(dossier_tmp):
    agents.enregistrer_jeton("tiktok_sandbox", "FAUX-TIKTOK")
    agents.enregistrer_jeton("tiktok_sandbox_refresh", "FAUX-REFRESH")
    agents.enregistrer_jeton("youtube", "FAUX-YOUTUBE")
    agents.enregistrer_cle_api("agnes", "FAUSSE-AGNES")
    sante = agents.coffre_sante()
    assert sante["tiktok_sandbox_connecte"] is True
    assert sante["youtube_connecte"] is True
    assert sante["agnes_cle_presente"] is True
    assert "FAUX" not in json.dumps(sante)  # jamais de valeur affichée
    # Permissions : dossier 0700, coffre 0600.
    assert stat.S_IMODE(dossier_tmp.stat().st_mode) == 0o700
    coffre = dossier_tmp / "coffre.json"
    assert stat.S_IMODE(coffre.stat().st_mode) == 0o600
    # Sauvegardes horodatées + coffre.bak présents.
    assert list((dossier_tmp / "sauvegardes").glob("coffre-*.json"))
    assert (dossier_tmp / "coffre.bak").exists()


def test_coffre_corrompu_restaure_au_lieu_detre_ecrase(dossier_tmp):
    agents.enregistrer_jeton("tiktok_sandbox", "FAUX-TIKTOK")
    agents.enregistrer_jeton("youtube", "FAUX-YOUTUBE")
    (dossier_tmp / "coffre.json").write_text("{corrompu", encoding="utf-8")
    # Scénario Wallas : on ajoute Agnes après la corruption.
    agents.enregistrer_cle_api("agnes", "FAUSSE-AGNES")
    sante = agents.coffre_sante()
    assert sante["tiktok_sandbox_connecte"] is True
    assert sante["youtube_connecte"] is True
    assert sante["agnes_cle_presente"] is True
    assert list(dossier_tmp.glob("coffre-corrompu-*.json"))


def test_coffre_corrompu_sans_sauvegarde_refus_explicite(dossier_tmp):
    (dossier_tmp / "coffre.json").write_text("{corrompu", encoding="utf-8")
    with pytest.raises(agents.ErreurStudio, match="refuse de l'ecraser"):
        agents.enregistrer_jeton("agnes", "FAUSSE-AGNES")
    # Le fichier d'origine n'a pas été écrasé.
    assert (dossier_tmp / "coffre.json").read_text(
        encoding="utf-8") == "{corrompu"


def test_ecritures_concurrentes_aucune_cle_perdue(dossier_tmp):
    cles = [c for c in agents.CONNECTEURS_CLES if c != "wordpress"][:16]
    fils = [threading.Thread(
        target=agents.enregistrer_jeton, args=(c, f"FAUX-{c}"))
        for c in cles]
    for f in fils:
        f.start()
    for f in fils:
        f.join()
    assert set(agents.coffre_sante()["cles"]) == set(cles)


def test_environnement_tiktok_deduit_du_coffre(dossier_tmp):
    agents.enregistrer_jeton("tiktok_sandbox", "FAUX-TIKTOK")
    # etat.json absent/perdu : plus de retombée silencieuse production.
    assert agents.tiktok_environnement() == "sandbox"
    etat = agents.etat_connexion_tiktok()
    assert etat["connecte"] is True and etat["environnement"] == "sandbox"
    carte = next(c for c in agents.cles_api_etat()
                 if c["service"] == "tiktok")
    assert carte["oauth_present"] is True and carte["configuree"] is True


def test_migration_ancien_coffre(dossier_tmp, tmp_path, monkeypatch):
    ancien = tmp_path / "ancien" / "coffre.json"
    ancien.parent.mkdir()
    ancien.write_text(json.dumps(
        {"tiktok_sandbox": "FAUX-TIKTOK", "youtube": "FAUX-YT",
         "inconnue": "x"}), encoding="utf-8")
    monkeypatch.setenv("STUDIO_IA_ANCIENS_COFFRES", str(ancien))
    sante = agents.coffre_sante()
    assert sante["tiktok_sandbox_connecte"] is True
    assert sante["youtube_connecte"] is True
    assert "inconnue" not in sante["cles"]


def test_suppression_volontaire_pas_de_resurrection(dossier_tmp):
    agents.enregistrer_jeton("tiktok_pkce_verifier", "FAUX-VERIFIER")
    agents._supprimer_jeton("tiktok_pkce_verifier")
    assert agents._jeton("tiktok_pkce_verifier") == ""
    assert agents.coffre_sante()["nombre_cles"] == 0


def test_etat_corrompu_restaure_depuis_bak(dossier_tmp):
    etat = agents.charger()
    etat["reglages"]["tiktok_environnement"] = "sandbox"
    agents.sauver(etat)
    agents.sauver(agents.charger())  # etat.bak = version sandbox
    (dossier_tmp / "etat.json").write_text("{corrompu", encoding="utf-8")
    assert agents.charger()["reglages"]["tiktok_environnement"] == "sandbox"
    assert list(dossier_tmp.glob("etat-corrompu-*.json"))


def test_api_version_prouve_les_connexions(dossier_tmp):
    agents.enregistrer_jeton("tiktok_sandbox", "FAUX-TIKTOK")
    agents.enregistrer_cle_api("agnes", "FAUSSE-AGNES")
    with TestClient(app) as client:
        r = client.get("/api/version").json()
    assert r["version"] == "6.19"
    assert r["coffre"]["tiktok_sandbox_connecte"] is True
    assert r["coffre"]["agnes_cle_presente"] is True
    assert "FAUX" not in json.dumps(r)
