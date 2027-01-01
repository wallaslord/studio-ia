"""v6.4 : aucun clic Enregistrer sans retour visible."""
import asyncio
import json
import os
import pathlib
import re
import sys

import httpx
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")
os.environ.setdefault("STUDIO_IA_AUTO_VOIX", "0")

from server import agents, voix  # noqa: E402


@pytest.fixture(autouse=True)
def stockage(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path / "contenu"))
    monkeypatch.setenv("STUDIO_IA_AUTO_VOIX", "0")
    voix._ETAT_INSTALLATION.update({
        "en_cours": False, "voix": None, "message": "", "termine": False,
        "erreur": "", "etape": "", "progression": 0, "detail_technique": "",
        "repli": False, "voix_installee": None, "date": None})
    yield


SERVICES = [
    ("pexels", ""), ("youtube", ""), ("tiktok", ""),
    ("instagram", "17841400000000000"), ("facebook", "123456789012345"),
    ("pixabay", ""), ("jamendo", ""), ("openverse", ""), ("coverr", ""),
]


def test_parcours_enregistrer_etat_tester_chaque_cle_mockee():
    for service, identifiant in SERVICES:
        secret = f"SECRET-{service.upper()}-NE-DOIT-PAS-SORTIR"
        cartes = agents.enregistrer_cle_api(service, secret, identifiant)
        carte = next(c for c in cartes if c["service"] == service)
        # État immédiat après Enregistrer : configurée, pas encore connectée.
        assert carte["configuree"] is True, service
        assert carte["connectee"] is False, service
        assert secret not in json.dumps(cartes)

        appels = []

        def handler(request, service=service):
            appels.append(str(request.url))
            return httpx.Response(200, json={"ok": True})

        resultat = asyncio.run(agents.tester_cle_api(
            service, transport=httpx.MockTransport(handler)))
        assert resultat["ok"] is True, (service, resultat)
        assert appels, service
        assert secret not in json.dumps(resultat)
        carte = next(c for c in agents.cles_api_etat()
                     if c["service"] == service)
        assert carte["connectee"] is True, service


def test_route_enregistrer_repond_message_visible_sans_secret():
    from fastapi.testclient import TestClient
    from server.app import app

    with TestClient(app) as client:
        for service, identifiant in SERVICES:
            secret = f"SECRET-ROUTE-{service}"
            r = client.post("/api/cles", json={
                "service": service, "cle": secret,
                "identifiant": identifiant})
            assert r.status_code == 200, (service, r.text)
            data = r.json()
            assert data["ok"] is True
            assert data["service"] == service
            assert data["configuree"] is True
            assert "enregistrée ✓" in data["message"]
            assert "Tester la clé" in data["message"]
            assert secret not in r.text
            carte = next(c for c in data["cles_api"]
                         if c["service"] == service)
            assert carte["configuree"] is True
            assert carte["connectee"] is False

        # Champ vide : erreur exacte en français, jamais un silence.
        r = client.post("/api/cles", json={
            "service": "pixabay", "cle": "", "identifiant": ""})
        assert r.status_code >= 400
        assert "Colle d'abord ta clé" in r.json()["erreur"]


def test_ui_retour_dans_carte_toast_et_formulaires():
    html = (ROOT / "web/index.html").read_text(encoding="utf-8")
    js = (ROOT / "web/assets/studio.js").read_text(encoding="utf-8")
    css = (ROOT / "web/assets/studio.css").read_text(encoding="utf-8")

    # Toast toujours visible, même quand le message global est hors écran.
    assert 'id="toast"' in html
    assert ".toast{position:fixed" in css
    assert ".toast.visible" in css
    assert "function message(texte, type)" in js

    # Retour directement dans la carte cliquée, avant/pendant/après l'appel.
    for texte in (
            "data-cle-retour", "function retourCle",
            "Enregistrement de la clé dans le coffre local",
            "Clé enregistrée ✓ dans le coffre local",
            "Enregistrée, à tester",
            "btn-tester-pret",
            "Colle d’abord ta clé",
            "Aucune clé à tester",
            "Test de la clé auprès du service officiel",
            "b.textContent = 'Enregistrement…'",
            "b.textContent = 'Test en cours…'"):
        assert texte in js, texte
    assert ".cle-retour.succes" in css
    assert ".cle-retour.erreur" in css
    assert ".etat-connexion.enregistree" in css

    # Tous les formulaires statiques ont un gestionnaire et un retour local.
    assert "document.addEventListener('submit'" in js
    assert "retourFormulaire" in js
    assert ".form-retour" in css
    form_ids = re.findall(r'<form id="([^"]+)"', html)
    assert form_ids
    for form_id in form_ids:
        assert form_id in js, form_id

    # Les erreurs de validation FastAPI ne deviennent plus [object Object].
    assert "Array.isArray(detail)" in js
    assert "Le serveur a répondu HTTP" in js
