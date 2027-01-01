"""STUDIO-IA v6.15 — durée cible tenue, sujet verrouillé, voix
Edge/Kokoro A/B, plans mixtes stock + Agnes.

Bug d'origine (Wallas, 2026-12-30) : vidéo de plus de 500 s
demandée, 90 s reçues, voix pourrie, sujet à l'ouest. Cause
racine : la route /api/cycle ignorait le corps envoyé par
l'interface (sujet + durée jetés, défaut 90 s, sujet de veille).
Ces tests verrouillent le contrat : presets, mots = durée x débit
mesuré, chapitres en boucle, complément auto, QC durée ±10 %
bloquant, sujet vérifié, Agnes promo honnête avec file+cache.
Aucune publication, aucune vraie clé, aucun payant.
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

import httpx
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")
os.environ.setdefault("STUDIO_IA_AUTO_VOIX", "0")

from server import agents, agnes, documentaire, moteur_video  # noqa: E402
from server import voix as voix_module  # noqa: E402

FFMPEG = shutil.which("ffmpeg")
besoin_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg absent")


@pytest.fixture(autouse=True)
def stockage_temporaire(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path / "contenu"))
    monkeypatch.setenv("STUDIO_IA_AUTO_VOIX", "0")
    yield


def _faits(nombre=90, sujet="Marie Curie"):
    return [{"texte": f"{sujet} poursuit ses recherches sur la "
                       f"radioactivité à Paris, épisode {i}, avec des "
                       "résultats mesurés et publiés dans les revues "
                       "scientifiques de l'époque.",
             "source_url": "https://fr.wikipedia.org/wiki/Marie_Curie"}
            for i in range(nombre)]


# ——— Cause racine : la route cycle transmet sujet + durée ———

def test_route_cycle_transmet_sujet_duree_preset(monkeypatch):
    from fastapi.testclient import TestClient
    from server.app import app
    capture = {}

    async def faux_cycle(plateforme, **kwargs):
        capture.update({"plateforme": plateforme, **kwargs})
        return {"ok": True, "statut": "test"}

    monkeypatch.setattr(agents, "cycle", faux_cycle)
    client = TestClient(app)
    r = client.post("/api/cycle/youtube", json={
        "sujet": "Marie Curie et la radioactivité",
        "duree_secondes": 500, "preset_duree": "personnalisee",
        "format_video": "horizontal"})
    assert r.status_code == 200
    assert capture["sujet_force"] == "Marie Curie et la radioactivité"
    assert capture["duree_secondes"] == 500
    assert capture["preset_duree"] == "personnalisee"
    assert capture["format_video"] == "horizontal"


def test_presets_duree():
    assert agents.resoudre_duree_cible("tiktok", None, "short")[
        "secondes"] == 75
    assert agents.resoudre_duree_cible("youtube", None, "longue")[
        "secondes"] == 600
    # Secondes explicites : elles gagnent toujours, jamais 90 par défaut.
    assert agents.resoudre_duree_cible("youtube", 500, "short")[
        "secondes"] == 500
    assert agents.PRESETS_DUREE["short"]["min"] == 60
    assert agents.PRESETS_DUREE["longue"]["max"] == 720


def test_verifier_duree_tolerance_10():
    assert not agents.verifier_duree(90, 500)["ok"]   # le bug d'origine
    assert agents.verifier_duree(450, 500)["ok"]
    assert agents.verifier_duree(550, 500)["ok"]
    assert not agents.verifier_duree(449, 500)["ok"]
    assert agents.verifier_duree(90, 500)["ecart_pct"] == -82.0


# ——— Script dimensionné : mots = durée x débit mesuré ———

def test_script_500_secondes_dimensionne():
    script = agents.script_local(
        "Marie Curie et la radioactivité", "youtube",
        duree_secondes=500, faits=_faits(),
        sources=[{"titre": "Marie Curie", "url": "https://x"}])
    assert script["duree_cible_secondes"] == 500
    assert abs(script["duree_estimee_secondes"] - 500) <= 50
    assert script["mots_script"] >= script["mots_cible"] * 0.9
    assert script["chapitres"] >= 8
    assert script["verification_sujet"]["ok"]
    assert script["sujet_verrouille"] == \
        "Marie Curie et la radioactivité"


def test_script_presets_short_et_longue():
    court = agents.script_local("Marie Curie", "tiktok",
                                preset="short", faits=_faits())
    assert court["duree_cible_secondes"] == 75
    assert abs(court["duree_estimee_secondes"] - 75) <= 7.5
    long = agents.script_local("Marie Curie", "youtube",
                               preset="longue", faits=_faits(140))
    assert long["duree_cible_secondes"] == 600
    assert abs(long["duree_estimee_secondes"] - 600) <= 60


def test_script_refus_honnete_matiere_insuffisante():
    with pytest.raises(agents.ErreurStudio) as exc:
        agents.script_local("Marie Curie", "youtube",
                            duree_secondes=500, faits=_faits(3))
    assert "insuffisante" in str(exc.value)
    assert "500" in str(exc.value)
    with pytest.raises(agents.ErreurStudio):
        agents.script_local("Sujet obscur sans source", "youtube",
                            duree_secondes=500)


def test_complement_chapitres_en_boucle():
    # Faits partiels : le complément d'analyse ancré boucle jusqu'à
    # la cible, majorité sourcée conservée.
    script = agents.script_local("Marie Curie", "youtube",
                                 duree_secondes=300, faits=_faits(18))
    assert abs(script["duree_estimee_secondes"] - 300) <= 30
    assert script["mots_complement_analyse"] > 0
    assert script["mots_faits"] > script["mots_complement_analyse"]


# ——— Sujet verrouillé ———

def test_verification_sujet_derive():
    ok = agents.verifier_sujet(
        "Marie Curie radioactivité", "La vie de Marie Curie",
        ["Marie Curie étudie la radioactivité à Paris."])
    assert ok["ok"] and ok["couverture_script"] == 1.0
    derive = agents.verifier_sujet(
        "Marie Curie radioactivité", "Le match de dimanche",
        ["Un but incroyable à la dernière minute."])
    assert not derive["ok"] and derive["derive_titre"]
    visuels = agents.verifier_sujet(
        "pyramides Égypte", "Les pyramides d'Égypte",
        ["Les pyramides d'Égypte dominent le désert."],
        visuels=[{"titre": "egypt pyramids", "type": "video",
                  "source": "Pixabay"},
                 {"titre": "chat mignon", "type": "image",
                  "source": "Openverse"}])
    assert visuels["visuels_en_derive"] == 1


# ——— Documentaire même contrat ———

def _sources_docu(nombre=90):
    extrait = " ".join(
        f"Les frères Lumière présentent le Cinématographe à Paris, "
        f"étape {i}, devant un public ébahi par les images animées "
        "projetées sur un écran de toile blanche."
        for i in range(nombre))
    return [{"titre": "Frères Lumière",
             "url": "https://fr.wikipedia.org/wiki/Frères_Lumière",
             "langue": "fr", "extrait": extrait, "moteur": "Wikipédia FR"}]


def test_documentaire_500_secondes_conforme():
    script = documentaire.construire_script(
        "les frères Lumière", _sources_docu(), duree_secondes=500)
    assert script["duree_cible_secondes"] == 500
    assert script["duree_conforme"]
    assert abs(script["duree_estimee_secondes"] - 500) <= 50
    assert script["verification_sujet"]["ok"]


def test_documentaire_insuffisant_signale():
    script = documentaire.construire_script(
        "les frères Lumière", _sources_docu(3), duree_secondes=500)
    assert not script["duree_conforme"]
    assert "INSUFFISANTE" in script["note_duree"]


# ——— Voix : débit, pauses, Edge premier choix ———

def test_voix_debit_mesure_calibration():
    assert voix_module.mesurer_debit(214, 91.71) == 140.0
    assert voix_module.mots_pour_duree(500, 142) == 1183
    assert voix_module.calibrer_debit(142, 152) == 145.5
    assert voix_module.mesurer_debit(10, 600) is None


def test_voix_catalogue_edge_premier_choix():
    ids = [v["id"] for v in voix_module.VOIX_CATALOGUE]
    assert ids[0] == "edge_denise"
    assert voix_module.VOIX_DEFAUT == "edge_denise"
    assert "kokoro_ff_siwis" in ids
    comparaison = {c["id"]: c
                   for c in voix_module.COMPARAISON_VOIX_FR}
    assert comparaison["edge_denise"]["recommandee"]
    assert "Microsoft" in comparaison["edge_denise"]["licence"]


def test_voix_prosodie_pauses_et_abreviations():
    segments = voix_module.segments_prosodie_detail(
        "M. Curie découvre 2 éléments en 1898. Pourquoi ? "
        "La radioactivité… elle change tout.")
    assert segments[0][0].startswith("Monsieur Curie")
    pauses = [p for _t, p in segments]
    assert max(pauses) == voix_module.REGLAGES_KOKORO[
        "pause_suspension_s"]
    assert voix_module.REGLAGES_KOKORO["vitesse"] == 0.94
    assert voix_module.REGLAGES_EDGE["rate"] == "-6%"


# ——— Agnes : file, cache, reprise, promo honnête ———

def _transport_agnes(compteur):
    def handler(request):
        url = str(request.url)
        if url.endswith("/v1/videos") and request.method == "POST":
            compteur["creations"] += 1
            import json as _json
            corps = _json.loads(request.content)
            assert corps["model"] == "agnes-video-2.5-flash"
            assert corps["mode"] == "text" and corps["size"] == "720P"
            assert 4 <= int(corps["seconds"]) <= 12
            return httpx.Response(200, json={"video_id": "vid123",
                                             "status": "queued"})
        if "agnesapi" in url:
            compteur["suivis"] += 1
            return httpx.Response(200, json={
                "status": "completed",
                "video_url": "https://cdn.example/plan.mp4"})
        if "cdn.example" in url:
            return httpx.Response(200, content=b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 50000)
        return httpx.Response(404, json={})
    return httpx.MockTransport(handler)


def test_agnes_plan_cache_et_file(tmp_path):
    compteur = {"creations": 0, "suivis": 0}
    prompt = agnes.prompt_plan("Marie Curie", "Elle travaille la nuit.",
                               "portrait")
    assert "Marie Curie" in prompt
    r1 = asyncio.run(agnes.generer_plan(
        prompt, 8, "portrait", "cle-test", tmp_path,
        transport=_transport_agnes(compteur), intervalle_s=0))
    assert r1["ok"] and pathlib.Path(r1["chemin_local"]).exists()
    assert compteur["creations"] == 1
    # Cache : deuxième demande identique, aucune nouvelle requête.
    r2 = asyncio.run(agnes.generer_plan(
        prompt, 8, "portrait", "cle-test", tmp_path,
        transport=_transport_agnes(compteur), intervalle_s=0))
    assert r2["ok"] and r2["cache"]
    assert compteur["creations"] == 1
    assert "promotion" in agnes.NOTE_PROMO
    assert "aucun payant silencieux" in agnes.NOTE_PROMO


def test_agnes_sans_cle_et_promo_terminee(tmp_path):
    r = asyncio.run(agnes.generer_plan(
        "prompt", 8, "portrait", "", tmp_path))
    assert not r["ok"] and "repli stock" in r["erreur"]

    def handler402(request):
        return httpx.Response(402, json={"error": "payment required"})
    r2 = asyncio.run(agnes.generer_plan(
        "autre prompt", 8, "portrait", "cle-test", tmp_path,
        transport=httpx.MockTransport(handler402), intervalle_s=0))
    assert not r2["ok"]
    assert "aucun payant engagé" in r2["erreur"]


def test_agnes_file_une_requete_par_minute(tmp_path):
    compteur = {"creations": 0, "suivis": 0}
    attentes = []

    async def faux_dormir(secondes):
        attentes.append(secondes)

    # Dernière création il y a 10 s : attente ~55 s avant la suivante.
    etat = {"plans": {}, "derniere_creation": 1000.0}
    agnes._sauver_etat(tmp_path, etat)
    r = asyncio.run(agnes.generer_plan(
        "prompt file", 8, "portrait", "cle-test", tmp_path,
        transport=_transport_agnes(compteur), intervalle_s=65,
        horloge=lambda: 1010.0, dormir=faux_dormir))
    assert r["ok"]
    assert attentes and abs(attentes[0] - 55) < 1


# ——— Stock par scène Pixabay + Pexels, pertinence ———

def test_stock_scene_pixabay_pexels_pertinence():
    def handler(request):
        url = str(request.url)
        if "pixabay.com/api/videos" in url:
            return httpx.Response(200, json={"hits": [
                {"tags": "egypt, pyramids, desert", "duration": 12,
                 "pageURL": "https://pixabay.com/videos/1",
                 "user": "test",
                 "videos": {"large": {"url": "https://cdn/p.mp4",
                                     "width": 1920, "height": 1080}}},
                {"tags": "cat, cute", "duration": 9,
                 "pageURL": "https://pixabay.com/videos/2",
                 "user": "test",
                 "videos": {"large": {"url": "https://cdn/c.mp4",
                                     "width": 1920, "height": 1080}}}]})
        if "api.pexels.com" in url:
            return httpx.Response(200, json={"videos": []})
        return httpx.Response(404, json={})
    medias = asyncio.run(moteur_video.rechercher_stock_scene(
        ["egypt pyramids"], {"pixabay": "cle", "pexels": "cle"},
        transport=httpx.MockTransport(handler),
        sujet="pyramides Égypte",
        texte_scene="les pyramides dans le désert"))
    assert medias and medias[0]["source"] == "Pixabay"
    assert "pyramids" in medias[0]["titre"]
    assert medias[0]["pertinence"] > medias[1]["pertinence"]


# ——— QC durée réel sur fichier ———

@besoin_ffmpeg
def test_qc_duree_refuse_90_pour_500(tmp_path):
    film = tmp_path / "court.mp4"
    subprocess.run(
        [FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-t", "2", "-i", "color=c=0x8b5cf6:s=360x640:r=10",
         "-f", "lavfi", "-t", "2", "-i",
         "sine=frequency=440:sample_rate=44100",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(film)],
        check=True)
    refuse = agents.inspecter_video(FFMPEG, film, 360, 640,
                                    duree_cible_secondes=500)
    assert not refuse["ok"] and not refuse["duree_conforme"]
    assert any("durée hors tolérance" in p for p in refuse["problemes"])
    accepte = agents.inspecter_video(FFMPEG, film, 360, 640,
                                     duree_cible_secondes=2)
    assert accepte["duree_conforme"]


# ——— Production : complément automatique jusqu'à la cible ———

@besoin_ffmpeg
def test_production_complement_auto_duree(tmp_path, monkeypatch):
    # Voix simulée au débit exact : durée = mots / 2,37 mots/s.
    async def fausse_voix(texte, sortie):
        mots = agents.mots_narration(texte)
        duree = max(1.0, mots / 2.37)
        with wave.open(str(sortie), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(b"".join(
                struct.pack("<h", int(9000 * math.sin(
                    2 * math.pi * 220 * i / 24000)))
                for i in range(int(24000 * duree))))
        return {"ok": True, "moteur": "voix de test", "voix_id": "test",
                "publiable": True, "credit_description": "",
                "mots": mots, "duree_voix_secondes": duree,
                "debit_mesure_mots_min": 142.0}
    monkeypatch.setattr(agents, "_synthese_vocale", fausse_voix)
    async def aucun_visuel(*a, **k):
        return {"visuels": [], "notes": ["test sans réseau"],
                "requetes": [], "videos_stock": 0}
    monkeypatch.setattr(moteur_video, "rechercher_visuels_reels",
                        aucun_visuel)
    # v6.15 vraie vidéo : fixture = vrai plan en mouvement, pas photo
    image = tmp_path / "archive.mp4"
    subprocess.run(["ffmpeg","-y","-hide_banner","-loglevel","error",
        "-f","lavfi","-i","testsrc2=size=720x1280:rate=25:duration=6",
        "-c:v","libx264","-pix_fmt","yuv420p",str(image)], check=True)
    script = agents.script_local(
        "Marie Curie et la radioactivité", "youtube",
        duree_secondes=30, faits=_faits(30))
    # Amputer le script : la production doit compléter depuis la
    # réserve sourcée au lieu de livrer court.
    script["scenes"] = script["scenes"][:1] + script["scenes"][-1:]
    for scene in script["scenes"]:
        scene["visuel_local"] = str(image)
        scene["visuel"] = {"type": "video", "source": "Wikimedia Commons",
                           "licence": "Public domain",
                           "attribution": "Archive de test"}
    item = agents.ajouter(script, "Marie Curie et la radioactivité",
                          "youtube")
    produit = asyncio.run(agents.produire_video(item["id"]))
    qc = produit["video"]["qc"]
    assert qc["duree_cible_secondes"] == 30
    assert qc["duree_conforme"], qc
    assert abs(qc["duree_reelle"] - 30) <= 3
    assert any("complément automatique" in r for r in qc["replis"])


# ——— Interface v6.15 ———

def test_interface_presets_sujet_agnes():
    html = (ROOT / "web/index.html").read_text(encoding="utf-8")
    js = (ROOT / "web/assets/studio.js").read_text(encoding="utf-8")
    for marqueur in ("cycle-preset", "docu-preset", "Sujet imposé",
                     "Short — 60 à 90 s", "Longue — 8 à 12 min",
                     "Personnalisée", "agnes-note", "v6.19"):
        assert marqueur in html, marqueur
    for marqueur in ("preset_duree", "dureeChoisie", "resumeCible",
                     "duree_cible_secondes"):
        assert marqueur in js, marqueur
    assert agents.STUDIO_VERSION == "6.19"
