"""STUDIO-IA v5 — capacités Agent YouTube (code original).

API YouTube mockée : aucun réseau, aucune clé réelle, aucun scraping.
"""
import asyncio
import os
import pathlib
import sys

import httpx
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")

from server import agents, youtube_agent as yt  # noqa: E402


@pytest.fixture(autouse=True)
def stockage_temporaire(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path / "contenu"))
    yield


def test_accroches_notees_cinq_et_salutation_penalisee():
    accroches = yt.accroches_notees("l'histoire du premier cinéma", 5)
    assert len(accroches) == 5
    assert accroches[0]["score"] >= accroches[-1]["score"]
    assert all(a["raisons"] for a in accroches)
    faible = yt.noter_accroche("Bonjour à tous, bienvenue sur ma chaîne")
    forte = yt.noter_accroche("3 faits vérifiés, le dernier change tout ?")
    assert forte["score"] > faible["score"]


def test_style_appris_depuis_trois_videos():
    texte = ("Écoute bien. Écoute bien, parce que cette histoire est vraie. "
             "Tu vas comprendre vite. Écoute bien, je te montre les preuves. "
             "C'est simple. C'est concret. Et ça change tout pour toi. ") * 3
    profil = yt.analyser_style([texte, texte, texte])
    assert profil["videos_analysees"] == 3
    assert profil["mots_par_phrase_moyen"] < 12
    assert any("écoute bien" in e for e in profil["expressions"])
    assert yt.profil_style()["videos_analysees"] == 3
    reecrit = yt.appliquer_style(
        "Voici une phrase beaucoup trop longue qui continue encore et "
        "encore sans jamais s'arrêter pour respirer un instant.")
    assert "Écoute bien" in reecrit
    with pytest.raises(agents.ErreurStudio):
        yt.analyser_style(["trop court"])


def test_titres_dix_meilleurs_trois_miniature_complementaire():
    resultat = yt.titres_et_miniature("l'histoire du premier cinéma")
    assert len(resultat["titres"]) == 10
    assert len(resultat["meilleurs"]) == 3
    assert resultat["meilleurs"][0]["score"] >= \
        resultat["meilleurs"][-1]["score"]
    miniature = resultat["miniature"]["texte"]
    assert len(miniature.split()) <= 3
    assert agents._sans_accents(miniature) not in \
        agents._sans_accents(resultat["meilleurs"][0]["titre"])


def test_planification_selon_temps_disponible():
    petit = yt.planifier_semaine(1.5)
    assert petit["heures_planifiees"] <= 1.5 and petit["plan"]
    grand = yt.planifier_semaine(8, ["Sujet A", "Sujet B"])
    assert grand["plan"][0]["sujet"] == "Sujet A"
    assert grand["heures_planifiees"] <= 8
    with pytest.raises(agents.ErreurStudio):
        yt.planifier_semaine(0)


def _transport_youtube():
    def handler(request):
        chemin = request.url.path
        if chemin.endswith("/search"):
            return httpx.Response(200, json={"items": [
                {"id": {"videoId": "v1"}}, {"id": {"videoId": "v2"}}]})
        if chemin.endswith("/videos"):
            ids = request.url.params.get("id", "")
            if "v1" in ids:
                return httpx.Response(200, json={"items": [
                    {"id": "v1", "snippet": {
                        "title": "3 archives interdites de 1895",
                        "channelId": "c1", "channelTitle": "Petite Chaîne",
                        "publishedAt": "2026-12-01T00:00:00Z"},
                     "statistics": {"viewCount": "120000"}},
                    {"id": "v2", "snippet": {
                        "title": "Une vidéo normale",
                        "channelId": "c1", "channelTitle": "Petite Chaîne",
                        "publishedAt": "2026-12-02T00:00:00Z"},
                     "statistics": {"viewCount": "2000"}}]})
            return httpx.Response(200, json={"items": [
                {"id": f"r{i}", "statistics": {"viewCount": str(v)}}
                for i, v in enumerate([1800, 2000, 2200, 1900, 2100])]})
        if chemin.endswith("/channels"):
            return httpx.Response(200, json={"items": [
                {"id": "c1", "statistics": {"subscriberCount": "4000"},
                 "contentDetails": {"relatedPlaylists":
                                    {"uploads": "UUc1"}}}]})
        if chemin.endswith("/playlistItems"):
            return httpx.Response(200, json={"items": [
                {"contentDetails": {"videoId": f"r{i}"}}
                for i in range(5)]})
        return httpx.Response(404, json={})
    return httpx.MockTransport(handler)


def test_outliers_api_officielle_mockee(monkeypatch):
    monkeypatch.setattr(yt, "_cle_youtube", lambda: "cle-test")
    resultat = asyncio.run(yt.detecter_outliers(
        "histoire documentaire", 25, transport=_transport_youtube()))
    assert resultat["videos_analysees"] == 2
    assert len(resultat["outliers"]) == 1
    outlier = resultat["outliers"][0]
    assert outlier["multiple"] == 60.0  # 120000 / médiane 2000
    assert outlier["vues_par_abonne"] == 30.0
    assert resultat["quota_unites"] >= 102
    assert resultat["analyse"]["points_communs"]
    assert resultat["analyse"]["idees_adaptees"][0]["accroches"]
    # Quota journalisé en unités, pas en uploads.
    quotas = agents.quotas_etat()["youtube"]
    assert quotas["unites_jour"] == resultat["quota_unites"]
    assert quotas["uploads_jour"] == 0


def test_outliers_sans_cle_honnete(monkeypatch):
    monkeypatch.setattr(yt, "_cle_youtube", lambda: "")
    with pytest.raises(agents.ErreurStudio) as exc:
        asyncio.run(yt.detecter_outliers("histoire"))
    assert exc.value.statut == "not_configured"
