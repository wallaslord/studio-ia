"""STUDIO-IA v6.19 — recherche approfondie multi-sources.

Plainte Wallas 30/12/2026 23:46 : « Politique 2027 » 400 s refusé,
230 mots de faits. Causes : aucune expansion de requête (article
« 2027 »), extraits Wikipédia vidés par le budget exchars partagé,
aucune actualité. Ces tests verrouillent : angles complémentaires,
extraits article par article, actualité datée/attribuée, neutralité
(éditos écartés), suggestions en un clic au lieu d'un refus sec.
Aucun réseau réel : transport mocké, aucune publication.
"""
import asyncio
import json
import os
import pathlib
import sys

import httpx
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")
os.environ.setdefault("STUDIO_IA_AUTO_VOIX", "0")

from server import agents  # noqa: E402


@pytest.fixture(autouse=True)
def stockage(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path / "contenu"))
    yield


def test_expansion_politique_2027():
    requetes = agents.requetes_recherche("Politique 2027")
    joint = " ".join(requetes).lower()
    assert "présidentielle" in joint
    assert "candidatures" in joint
    assert "sondages" in joint
    assert "calendrier" in joint
    assert len(requetes) >= 5


def _transport_mock():
    extrait = " ".join(
        f"L'élection présidentielle française de 2027, étape {i}, "
        f"aura lieu les 11 et 25 avril 2027 afin d'élire le président "
        f"de la République pour un quinquennat, selon le calendrier "
        f"officiel publié par les autorités compétentes du pays."
        for i in range(40))
    rss = """<?xml version="1.0"?><rss><channel>
    <item><title>Présidentielle 2027 : le calendrier du scrutin est
    connu - Le Monde.fr</title><link>https://exemple.fr/a</link>
    <pubDate>Wed, 30 Dec 2026 04:30:10 GMT</pubDate>
    <source>Le Monde.fr</source>
    <description>Les dates des deux tours ont été fixées par le
    gouvernement après consultation des partis politiques.</description>
    </item>
    <item><title>Édito. Présidentielle 2027, il faut changer de cap
    - Journal</title><link>https://exemple.fr/b</link>
    <pubDate>Wed, 30 Dec 2026 05:00:00 GMT</pubDate>
    <source>Journal</source><description>Opinion.</description></item>
    </channel></rss>"""

    def handler(request):
        url = str(request.url)
        if "news.google.com" in url:
            return httpx.Response(200, text=rss)
        params = dict(request.url.params)
        if params.get("generator") == "search":
            return httpx.Response(200, json={"query": {"pages": [
                {"title": "2027"},
                {"title": "Élection présidentielle française de 2027"},
                {"title": "Candidatures à l'élection présidentielle "
                          "française de 2027"}]}})
        titre = params.get("titles", "")
        return httpx.Response(200, json={"query": {"pages": [
            {"title": titre, "extract": extrait}]}})

    return httpx.MockTransport(handler)


def test_recherche_multi_sources_neutralite():
    r = asyncio.run(agents.rechercher_faits(
        "Politique 2027", transport=_transport_mock(), mots_cible=947))
    titres = [s["titre"] for s in r["sources"]]
    assert "2027" not in titres  # article-année rejeté
    assert any("présidentielle" in t.lower() for t in titres)
    textes = " ".join(p["texte"] for p in r["phrases"])
    assert "Selon Le Monde.fr, le 30 décembre 2026" in textes
    assert "Édito" not in textes  # opinion écartée, neutralité
    assert r["mots_sources"] > 400


def test_script_politique_2027_400s(monkeypatch):
    vraie = agents.rechercher_faits

    async def fausse_recherche(sujet, mots_cible=None):
        return await vraie(
            sujet, transport=_transport_mock(), mots_cible=mots_cible)
    monkeypatch.setattr(agents, "rechercher_faits", fausse_recherche)
    script = asyncio.run(agents.script_ia("Politique 2027",
                                          "youtube", 400))
    assert 360 <= script["duree_estimee_secondes"] <= 440
    assert script["mots_faits"] > 400


def test_suggestions_un_clic_pas_refus_sec():
    suggestions = agents.suggestions_matiere("Politique 2027", 324, 400)
    assert suggestions[0]["duree_secondes"] == 324
    assert any("présidentielle" in s["sujet"].lower()
               for s in suggestions)
    with pytest.raises(agents.ErreurStudio) as exc:
        agents.script_local("Sujet introuvable xyz", "youtube", 400,
                            faits=[], sources=[])
    assert exc.value.suggestions


def test_version_619():
    assert agents.STUDIO_VERSION == "6.19"
