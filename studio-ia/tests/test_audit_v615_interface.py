"""Audit v6.15 interface/serveur/installeur — régressions.

Bugs reproduits avant correctif : route moteur-video morte (422,
MoteurVideoIn indéfini), /openapi.json 500, descriptions 500,
styles/mode film non branchés, erreurs sans cause/action/journal,
test Agnes 402 trompeur, message TikTok parlant de Google,
prochaines exécutions sur tous les connecteurs.
Aucune publication, aucune vraie clé (mock transport uniquement).
"""
import asyncio
import os
import sys

sys.path.insert(0, '.')
os.environ.setdefault('STUDIO_IA_DIR', '/tmp/studio-audit-tests')

import httpx
from fastapi.testclient import TestClient

from server import agents, agnes
from server.app import app

client = TestClient(app, raise_server_exceptions=False)


def test_moteur_video_route_vivante():
    r = client.post('/api/moteur-video', json={'moteur': 'interne'})
    assert r.status_code == 200, r.text
    assert r.json()['moteur_video'] == 'interne'
    r = client.post('/api/moteur-video', json={'moteur': 'inconnu'})
    assert r.status_code == 400 and r.json()['action']


def test_openapi_et_descriptions_pas_500():
    assert client.get('/openapi.json').status_code == 200
    r = client.get('/api/descriptions/introuvable')
    assert r.status_code == 404
    assert r.json()['ok'] is False and r.json()['action']


def test_erreur_journalisee_cause_action():
    r = client.post('/api/valider/introuvable', json={})
    assert r.status_code == 404
    corps = r.json()
    assert 'introuvable' in corps['cause'].lower()
    assert corps['action']
    journal = agents.charger()['journal']
    erreurs = [j for j in journal if j.get('niveau') == 'erreur']
    assert erreurs and erreurs[-1]['cause'] and erreurs[-1]['action']


def test_version_affichee():
    r = client.get('/api/version')
    assert r.json()['version'] == '6.19'
    assert r.headers['x-studio-version'] == '6.19'
    html = client.get('/').text
    assert 'v6.19' in html and 'cycle-style' in html
    assert 'cycle-mode-film' in html and 'style_cinema' in html
    js = client.get('/assets/studio.js').text
    assert "'6.8'" not in js and 'style_cinema' in js
    assert 'journal-erreur' in js


def test_styles_exposes_et_valides():
    r = client.get('/api/presets-duree')
    assert 'cinema_noir' in r.json()['styles_cinema']
    r = client.get('/api/agnes')
    assert 'manga' in r.json()['styles_cinema']
    assert agents.valider_style('epique', True) == {
        'style_cinema': 'epique', 'mode_film': True}
    try:
        agents.valider_style('nimporte')
        raise AssertionError('style invalide accepté')
    except agents.ErreurStudio:
        pass
    r = client.post('/api/cycle/tiktok',
                    json={'sujet': 'x', 'style_cinema': 'nimporte'})
    assert r.status_code == 400 and 'Style' in r.json()['cause']


def test_style_mode_film_jusqu_aux_prompts_agnes(monkeypatch=None):
    # _visuels_pour_scenes avec Agnes mocké : le prompt doit porter
    # le style, la continuité et la graine du mode film.
    agents.enregistrer_cle_api('agnes', 'FAUSSE-CLE-AUDIT')
    appels = []

    async def faux_generer(prompt, duree, orientation, cle, dossier,
                           transport=None, seed=None, **kw):
        appels.append({'prompt': prompt, 'seed': seed})
        return {'ok': True, 'chemin_local': '/tmp/plan.mp4',
                'cache': True, 'erreur': ''}

    vrai = agnes.generer_plan
    agnes.generer_plan = faux_generer
    try:
        item = {'id': 'audit1', 'sujet': 'Voynich',
                'script': {'titre': 'Voynich',
                           'sujet_verrouille': 'Voynich',
                           'style_cinema': 'mystere', 'mode_film': True}}
        scenes = [{'texte': 'le manuscrit Voynich ouvert',
                   'duree': 8, 'chapitre': 1},
                  {'texte': 'les pages Voynich tournent',
                   'duree': 8, 'chapitre': 1}]
        res = asyncio.run(agents._visuels_pour_scenes(
            item, scenes, 'portrait'))
    finally:
        agnes.generer_plan = vrai
    assert appels, 'aucun plan Agnes demandé'
    assert 'mystery' in appels[0]['prompt']
    assert appels[0]['seed'] == 42
    assert any('mode film' in n for n in res['notes'])


def test_agnes_cle_coffre_et_test_mock():
    agents.enregistrer_cle_api('agnes', 'FAUSSE-CLE-AUDIT')
    mode = os.stat(agents._coffre_path()).st_mode & 0o777
    assert mode == 0o600
    carte = [c for c in agents.cles_api_etat()
             if c['service'] == 'agnes'][0]
    assert carte['configuree'] and 'FAUSSE' not in str(carte)

    def handler(requete):
        assert requete.headers['authorization'] == \
            'Bearer FAUSSE-CLE-AUDIT'
        assert str(requete.url).endswith('/v1/models')
        return httpx.Response(200, json={'data': []})

    r = asyncio.run(agents.tester_cle_api(
        'agnes', transport=httpx.MockTransport(handler)))
    assert r['ok'] is True
    r = asyncio.run(agents.tester_cle_api(
        'agnes', transport=httpx.MockTransport(
            lambda req: httpx.Response(402, text='promo ended'))))
    assert r['ok'] is False and '402' in r['message']
    assert 'aucun payant' in r['message']
    r = asyncio.run(agents.tester_cle_api(
        'agnes', transport=httpx.MockTransport(
            lambda req: httpx.Response(401, text='bad key'))))
    assert r['ok'] is False and 'bad key' in r['message']


def test_tiktok_identifiants_message_exact():
    r = client.post('/api/tiktok/identifiants', json={
        'environnement': 'sandbox', 'client_key': '',
        'client_secret': ''})
    assert r.status_code == 400
    assert 'Google' not in r.json()['cause']
    assert 'Client Key TikTok' in r.json()['cause']


def test_prochaines_executions_plateformes():
    etat = client.get('/api/etat').json()
    assert set(etat['prochaines_executions']) == {'tiktok', 'youtube'}


def test_campagne_style_persiste():
    r = client.post('/api/campagnes', json={
        'nom': 'Audit style', 'preset_duree': 'short',
        'duree_secondes': 75, 'style_cinema': 'epique',
        'mode_film': True})
    assert r.status_code == 200, r.text
    assert r.json()['style_cinema'] == 'epique'
    assert r.json()['mode_film'] is True
    assert r.json()['duree_secondes'] == 75
