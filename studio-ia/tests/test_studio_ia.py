"""STUDIO-IA : fabrique de contenu autonome TikTok + YouTube.

Aucune publication réelle, aucun réseau : publication mockée, stockage
temporaire, vidéo locale réelle produite si ffmpeg est présent.
"""
import asyncio
import os
import pathlib
import math
import shutil
import struct
import subprocess
import sys
import wave

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")

from server import agents as contenu  # noqa: E402


@pytest.fixture(autouse=True)
def stockage_temporaire(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path / "contenu"))
    yield


SIGNAUX = [
    {"titre": "Pourquoi ton cerveau oublie 90 % de ce que tu lis",
     "url": "https://example.org/a", "moteur": "test"},
    {"titre": "Pronostic football : la cote à ne pas rater",
     "url": "https://example.org/b", "moteur": "test"},
    {"titre": "Météo du jour", "url": "https://example.org/c", "moteur": "test"},
]


def test_sept_agents_cerveau_inclus():
    ids = [a["id"] for a in contenu.AGENTS]
    assert ids == ["cerveau", "veille", "scenariste_tiktok",
                   "producteur_tiktok", "scenariste_youtube",
                   "producteur_youtube", "analyste"]


def test_choix_sujet_exclut_foot_et_pronostics():
    choix = contenu.choisir_sujet(SIGNAUX, [])
    assert choix is not None
    assert "cerveau" in choix["sujet"]
    assert contenu.sujet_exclu("Pronostic football du soir")
    assert contenu.choisir_sujet([], []) is None  # rien d'inventé


def test_script_accroche_duree_hashtags():
    script = contenu.script_local(
        "Pourquoi ton cerveau oublie tout", "tiktok")
    assert script["accroche"] and script["accroche"] != script["titre"]
    assert script["duree_secondes"] >= 65  # seuil TikTok > 1 minute
    assert script["hashtags"] and all(t.startswith("#")
                                      for t in script["hashtags"])
    assert "local" in script["origine"]  # repli étiqueté honnêtement
    with pytest.raises(contenu.ErreurStudio):
        contenu.script_local("Pronostic football", "tiktok")


def test_file_validation_par_defaut_et_anti_double():
    script = contenu.script_local("Histoire étonnante du temps",
                                          "tiktok")
    item = contenu.ajouter(script, "Histoire étonnante du temps",
                                     "tiktok")
    assert item["statut"] == "en_validation"  # jamais publié d'office
    doublon = contenu.ajouter(script, "Histoire étonnante du temps",
                                        "tiktok")
    assert doublon.get("doublon_evite") is True
    assert len(contenu.charger()["file"]) == 1


def test_pilote_automatique_confirmation_requise():
    with pytest.raises(contenu.ErreurStudio):
        contenu.regler_pilote(True, False)
    reglages = contenu.regler_pilote(True, True)
    assert reglages["pilote_automatique"] is True
    script = contenu.script_local("Motivation et habitudes", "youtube")
    item = contenu.ajouter(script, "Motivation et habitudes",
                                     "youtube")
    # v6 : jamais prêt avant production + QC visuels réels, même en pilote.
    assert item["statut"] == "en_validation"


def test_pause_urgence_bloque_publication():
    script = contenu.script_local("Fait étonnant sur le sommeil",
                                          "tiktok")
    item = contenu.ajouter(script, "Fait étonnant sur le sommeil",
                                     "tiktok")
    contenu.valider(item["id"])
    contenu.pause_urgence(True)
    with pytest.raises(contenu.ErreurStudio) as exc:
        asyncio.run(contenu.publier(item["id"]))
    assert exc.value.statut == "pause"


def test_publication_sans_compte_connecte_honnete(tmp_path):
    script = contenu.script_local("Psychologie des habitudes",
                                          "youtube")
    item = contenu.ajouter(script, "Psychologie des habitudes",
                                     "youtube")
    etat = contenu.charger()
    faux = tmp_path / "video.mp4"
    faux.write_bytes(b"\x00" * 4096)
    etat["file"][0]["video"] = {"chemin": str(faux), "qc": {"ok": True, "piste_video": True, "image_visible": True, "visuels_reels": 3, "audio_audible": True, "voix_ok": True, "voix_publiable": True, "duree_conforme": True, "composition_visuels": {"part_photos": 0.0}}}
    contenu.sauver(etat)
    contenu.valider(item["id"])
    with pytest.raises(contenu.ErreurStudio) as exc:
        asyncio.run(contenu.publier(item["id"]))
    assert exc.value.statut == "not_configured"


def test_publication_mockee_et_anti_double(tmp_path, monkeypatch):
    script = contenu.script_local("Histoire du premier ordinateur",
                                          "youtube")
    item = contenu.ajouter(script, "Histoire du premier ordinateur",
                                     "youtube")
    etat = contenu.charger()
    faux = tmp_path / "video.mp4"
    faux.write_bytes(b"\x00" * 4096)
    etat["file"][0]["video"] = {"chemin": str(faux), "qc": {"ok": True, "piste_video": True, "image_visible": True, "visuels_reels": 3, "audio_audible": True, "voix_ok": True, "voix_publiable": True, "duree_conforme": True, "composition_visuels": {"part_photos": 0.0}}}
    contenu.sauver(etat)
    contenu.valider(item["id"])
    monkeypatch.setattr(contenu, "comptes_connectes", lambda: {
        "tiktok": {"configured": False, "statut": "not_configured"},
        "youtube": {"configured": True, "statut": "configured"}})
    appels = []

    async def faux_publier(video, title, description, miniature=None, srt=None, publier_le=None):
        appels.append((title, description, True))
        return {"ok": True, "platform": "youtube", "video_id": "abc123",
                "status": "uploaded",
                "url": "https://www.youtube.com/watch?v=abc123"}

    monkeypatch.setattr(contenu, "_publier_youtube", faux_publier)
    publie = asyncio.run(contenu.publier(item["id"]))
    assert publie["statut"] == "publie"
    assert appels and appels[0][2] is True
    with pytest.raises(contenu.ErreurStudio):
        asyncio.run(contenu.publier(item["id"]))  # anti-double
    assert len(appels) == 1


def test_seuils_monetisation_dates_et_progression():
    assert contenu.SEUILS["tiktok"]["abonnes"] == 10000
    assert contenu.SEUILS["tiktok"]["vues_30_jours"] == 100000
    assert contenu.SEUILS["youtube"]["abonnes"] == 1000
    assert contenu.SEUILS["youtube"]["vues_shorts_90_jours"] == 10000000
    assert contenu.SEUILS["verifie_le"] == "2026-12-30"
    contenu.enregistrer_metriques("tiktok", 2000, 45000)
    prog = contenu.progression_monetisation()["plateformes"]["tiktok"]
    assert prog["barres"]["abonnes"]["pourcent"] == 20.0
    assert prog["barres"]["abonnes"]["manquant"] == 8000
    assert prog["revenus"] is None
    assert "attente du seuil" in prog["revenus_note"]
    assert "manuelle" in prog["source_metriques"]


def test_cycle_sans_signal_n_invente_rien():
    resultat = asyncio.run(contenu.cycle("tiktok", signaux=[]))
    assert resultat["ok"] is False
    assert resultat["statut"] == "aucun_signal"
    assert contenu.charger()["file"] == []


def test_cycle_complet_validation_sans_publication(monkeypatch):
    async def faux_script(sujet, plateforme="tiktok", **kwargs):
        return contenu.script_local(sujet, plateforme)

    monkeypatch.setattr(contenu, "script_ia", faux_script)
    resultat = asyncio.run(contenu.cycle(
        "tiktok", signaux=SIGNAUX, produire=False))
    assert resultat["ok"] is True
    assert resultat["item"]["statut"] == "en_validation"
    assert "cerveau" in resultat["sujet"]["sujet"]


@pytest.mark.skipif(shutil.which("ffmpeg") is None,
                    reason="ffmpeg absent de cet environnement")
def test_production_video_locale_reelle(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    script = contenu.script_local("Histoire étonnante des cartes",
                                          "tiktok")
    # v6.16 : fixture honnête — 3 scènes, cible déclarée = durée de
    # la voix simulée, vrai plan vidéo par scène (avant : scènes de
    # 1 s, 100 % photos, cible 90 s : refusé par les QC durée/photos).
    script["scenes"] = script["scenes"][:3]
    mots = sum(contenu.mots_narration(s["texte"])
               for s in script["scenes"])
    script["duree_cible_secondes"] = round(mots / 2.2 + 0.9)
    script["duree_demandee_secondes"] = script["duree_cible_secondes"]
    plan = tmp_path / "archive.mp4"
    subprocess.run(
        [shutil.which("ffmpeg"), "-y", "-v", "error", "-f", "lavfi",
         "-i", "testsrc2=size=720x1280:rate=15:duration=6",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(plan)],
        check=True)

    async def voix_publiable(texte, sortie):
        duree = max(1.2, contenu.mots_narration(texte) / 2.2)
        with wave.open(str(sortie), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000)
            w.writeframes(b"".join(
                struct.pack("<h", int(12000 * math.sin(
                    2 * math.pi * 220 * i / 24000)))
                for i in range(int(24000 * duree))))
        return {"ok": True, "publiable": True, "moteur": "voix de test",
                "voix_id": "test", "credit_description": "",
                "debit_mesure_mots_min": 132.0}

    monkeypatch.setattr(contenu, "_synthese_vocale", voix_publiable)
    for scene in script["scenes"]:
        scene["visuel_local"] = str(plan)
        scene["visuel"] = {"type": "video", "source": "Wikimedia Commons",
                           "licence": "Public domain", "largeur": 720,
                           "hauteur": 1280,
                           "attribution": "Archive libre de test"}
    item = contenu.ajouter(script, "Histoire étonnante des cartes",
                                     "tiktok")
    produit = asyncio.run(contenu.produire_video(item["id"]))
    chemin = pathlib.Path(produit["video"]["chemin"])
    assert chemin.exists() and chemin.stat().st_size > 1024
    assert produit["video"]["qc"]["format"] == "1080x1920"
    assert produit["video"]["qc"]["ok"] is True
    assert produit["video"]["qc"]["voix_publiable"] is True
    assert produit["video"]["qc"]["composition_visuels"][
        "part_photos"] == 0.0


def test_page_direct_et_anti_cassure():
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "web" / "assets" / "studio.js").read_text(encoding="utf-8")
    css = (ROOT / "web" / "assets" / "studio.css").read_text(encoding="utf-8")
    assert "Pilote automatique" in html and "Pause d'urgence" in html
    assert "EventSource('/api/events')" in js
    assert "setInterval" in js
    assert "courbe-vues" in html and "kpi" in html
    assert "min-width:280px" in css
    assert "word-break:break-all" not in css
    assert "http://" not in js and "https://" not in js


def test_routes_dans_app():
    app = (ROOT / "server" / "app.py").read_text(encoding="utf-8")
    for route in ('"/"', '"/api/etat"', '"/api/cycle/{plateforme}"',
                  '"/api/pilote-automatique"', '"/api/pause"',
                  '"/api/rafraichir-vues"', '"/api/jeton"'):
        assert route in app, route
    assert "agents.demarrer_planificateur()" in app



def test_design_v2_mix_deux_photos():
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    css = (ROOT / "web" / "assets" / "studio.css").read_text(encoding="utf-8")
    js = (ROOT / "web" / "assets" / "studio.js").read_text(encoding="utf-8")
    for marqueur in ("dashboard-frame", "topbar", "direct-grid",
                     "activite-barres", "revenus-ring", "compteur-routine",
                     "bottom-nav", "connecteurs-section", "form-medias",
                     "form-heures", "form-affiliation"):
        assert marqueur in html, marqueur
    # Mix photo 1 (violet néon) + photo 2 (turquoise / rouge revenus).
    for couleur in ("#030208", "#a855f7", "#e879f9", "#19f2e6", "#ff2e63"):
        assert couleur in css, couleur
    assert "#19f2e6" in js and "#ff2e63" in js  # courbes turquoise/rouge
    assert "conic-gradient" in js  # anneau revenus
    assert "break-all" not in css
    assert "min-width:300px" in css or "minmax(300px" in css
    assert "prefers-reduced-motion" in css
    assert "white-space:nowrap" in css


def test_connecteurs_registre_complet_sans_secret():
    connecteurs = contenu.connecteurs()
    ids = {c["id"] for c in connecteurs}
    for attendu in ("tiktok_login", "tiktok_posting", "tiktok_display",
                    "tiktok_research", "youtube_data", "youtube_analytics",
                    "google_trends_rss", "google_trends_api",
                    "tiktok_creative_center", "google_news_rss", "wikimedia",
                    "openverse", "pixabay", "pexels", "jamendo",
                    "voix_locale", "whisper", "ffmpeg", "ollama", "affiliation"):
        assert attendu in ids, attendu
    assert all(c["apport"] and c["cout"] and c["licence"] for c in connecteurs)
    contenu.enregistrer_jeton("pixabay", "cle-test-123456")
    assert contenu.comptes_connectes()["pixabay"]["configured"] is True
    assert "cle-test-123456" not in str(contenu.connecteurs())
    assert "cle-test-123456" not in str(contenu.tableau_de_bord())


def test_calendrier_heures_et_affiliation_divulgation():
    contenu.regler_heures("19:15", "17:45")
    calendrier = contenu.calendrier_publication(7)
    assert len(calendrier) == 14
    assert {c["heure"] for c in calendrier} == {"19:15", "17:45"}
    with pytest.raises(contenu.ErreurStudio):
        contenu.regler_heures("25:00", "18:00")
    contenu.ajouter_lien_affiliation("Mon outil", "https://example.org/produit")
    texte = contenu.texte_affiliation()
    assert "commission" in texte and "https://example.org/produit" in texte
    with pytest.raises(contenu.ErreurStudio):
        contenu.ajouter_lien_affiliation("X", "http://pas-https.example")


def test_sous_titres_ass_et_voix_locale_selection():
    ass = contenu._ass_sous_titres(
        [{"texte": "Bonjour le monde", "duree": 5}], [5.0])
    assert "Dialogue: 0,0:00:00.00,0:00:05.00" in ass
    assert "PlayResX: 1080" in ass
    # Sans say/Piper/espeak, l'absence est dite honnêtement (pas de faux OK).
    import shutil as _shutil
    import importlib.util as _ilu
    _voix_dispo = any(_shutil.which(x) for x in
                      ("say", "piper", "espeak-ng", "espeak")) or \
        _ilu.find_spec("edge_tts") or _ilu.find_spec("kokoro_onnx")
    if not _voix_dispo:
        resultat = asyncio.run(contenu._synthese_vocale(
            "Bonjour", pathlib.Path("/tmp/voix-test-studio.wav")))
        assert resultat["ok"] is False


def test_v3_cerveau_scoring_decision_explicable():
    plan = contenu.planifier_journee(SIGNAUX)
    assert plan["choix"]
    for choix in plan["choix"].values():
        assert choix["pourquoi"] and choix["score_total"] is not None
        assert choix["niche"]
    assert contenu.charger()["decisions"]


def test_v3_apprentissage_performance_et_bonus():
    script = contenu.script_local("Pourquoi ton cerveau oublie tout", "tiktok")
    assert len(script["variantes_accroche"]) == 3
    assert script["hashtags_paliers"]["large"]
    assert script["etiquette_ia"]
    item = contenu.ajouter(script, "Pourquoi ton cerveau oublie tout", "tiktok")
    res = contenu.enregistrer_performance(item["id"], 50000, 62.0)
    assert res["score"] > 50 and res["niche"] == "psychologie"
    assert res["apprentissage"]["observations"] == 1
    note = contenu.noter_sujet(SIGNAUX[0], [], contenu.charger()["apprentissage"])
    assert "bonus_apprentissage" in note


def test_v3_sante_connecteurs_et_guides_sans_secret():
    sante = contenu.sante_connecteurs()
    assert len(sante) >= 20
    assert all(c["guide"] and c["sante"] for c in sante)
    contenu.enregistrer_jeton("youtube", "jeton-secret-xyz")
    assert "jeton-secret-xyz" not in str(sante)
    assert "jeton-secret-xyz" not in str(contenu.tableau_de_bord())


def test_v3_reprise_echecs():
    script = contenu.script_local("Histoire étonnante du sommeil", "youtube")
    item = contenu.ajouter(script, "Histoire étonnante du sommeil", "youtube")
    etat = contenu.charger()
    etat["file"][0]["statut"] = "publication_en_cours"
    etat["file"][0]["video"] = {"chemin": "/tmp/v.mp4", "qc": {
        "ok": True, "piste_video": True, "image_visible": True,
        "visuels_reels": 4, "audio_audible": True, "voix_ok": True,
        "voix_publiable": True, "duree_conforme": True,
        "composition_visuels": {"part_photos": 0.0}}}
    contenu.sauver(etat)
    assert item["id"] in contenu.reprendre_echecs()["repris"]
    assert contenu.charger()["file"][0]["statut"] == "pret_a_publier"


def test_v3_journee_complete_simulee(monkeypatch):
    async def faux_script(sujet, plateforme="tiktok", **kwargs):
        return contenu.script_local(sujet, plateforme)
    monkeypatch.setattr(contenu, "script_ia", faux_script)
    plan = contenu.planifier_journee(SIGNAUX)
    assert plan["choix"]
    resultat = asyncio.run(contenu.cycle("tiktok", signaux=SIGNAUX, produire=False))
    assert resultat["ok"] and resultat["item"]["statut"] == "en_validation"
    item = resultat["item"]
    contenu.valider(item["id"])
    perf = contenu.enregistrer_performance(item["id"], 12000, 55.0)
    assert perf["apprentissage"]["observations"] >= 1
    assert "Apprentissage" in contenu.rapport_quotidien()["texte"]


def test_v3_ass_karaoke_mot_a_mot():
    ass = contenu._ass_sous_titres([{"texte": "Bonjour le monde entier", "duree": 4}], [4.0])
    assert "\\k" in ass


def test_v4_outils_github_decisions():
    outils = contenu.outils_github()
    assert len(outils) >= 15
    decisions = {o["decision"] for o in outils}
    assert "integre" in decisions
    assert any(d.startswith("ecarte") for d in decisions)
    assert all(o["licence"] and o["cout"] for o in outils)


def test_v4_quotas_et_mode_brouillon(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path))
    q = contenu.quotas_etat()
    assert q["tiktok"]["mode"] == "brouillon"
    assert q["tiktok"]["brouillons_restants_estimes"] == 5
    assert q["youtube"]["uploads_restants_estimes"] == 100
    assert q["youtube"]["unites_restantes_estimees"] == 10000
    with pytest.raises(contenu.ErreurStudio):
        contenu.regler_mode_publication(tiktok_mode="direct")
    r = contenu.regler_mode_publication(tiktok_mode="direct",
                                       tiktok_audit_ok=True)
    assert r["reglages"]["tiktok_mode"] == "direct"
    r = contenu.regler_mode_publication(tiktok_audit_ok=False)
    assert r["reglages"]["tiktok_mode"] == "brouillon"


def test_v4_quota_bloque_sans_contournement(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path))
    etat = contenu.charger()
    for _ in range(5):
        contenu._enregistrer_quota(etat, "tiktok", "brouillon")
    contenu.sauver(etat)
    assert contenu.quotas_etat()["tiktok"]["brouillons_restants_estimes"] == 0
    with pytest.raises(contenu.ErreurStudio):
        contenu._verifier_quota(contenu.charger(), "tiktok")
