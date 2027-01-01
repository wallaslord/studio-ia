import asyncio
import json
import os
import pathlib
import sys

import httpx
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("STUDIO_IA_AUTO_VOIX", "0")

from server import agents, moteur_video  # noqa: E402

SUJET = ("COMBAT MULTIVERSE ENTRE COMBATTANT OBITO VS MADARA VS SASUKE "
         "VS PAIN VS BROLY EN ULTRA HD QUE VIDEO PAS PHOTO ET ARENE "
         "REMPLIE HEROS MANGA")


@pytest.fixture(autouse=True)
def stockage_temporaire(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_IA_DIR", str(tmp_path / "contenu"))
    monkeypatch.setenv("STUDIO_IA_AUTO_VOIX", "0")
    yield


def _texte_combat():
    return (
        "Obito ouvre le combat contre Madara dans une arène remplie de héros manga. "
        "Madara répond avec une technique puissante, Sasuke entre dans la bataille, "
        "Pain avance tandis que Broly charge l'adversaire. Les cinq combattants "
        "s'affrontent dans le multiverse, chaque attaque modifie le terrain et pousse "
        "les personnages à dépasser leurs limites. Obito tente une contre-attaque, "
        "Madara bloque le coup, Sasuke utilise son épée, Pain invoque une technique "
        "défensive et Broly renvoie la pression sur tout le champ de bataille. "
        "L'arène vibre sous les impacts, les héros se retournent pour choisir leur "
        "prochaine stratégie, et le multiverse retient son souffle avant le prochain "
        "affrontement. Obito recule puis revient avec une technique plus rapide, "
        "tandis que Madara transforme l'arène en champ de bataille et que Sasuke "
        "attaque depuis les ombres. Pain invoque ses alliés pour protéger son camp, "
        "Broly fonce au milieu des héros, et chaque personnage doit choisir entre "
        "la défense, la vitesse ou la puissance. Le combat avance de vague en vague, "
        "avec des impacts, des esquives et des contre-attaques, jusqu'au moment où "
        "un vainqueur pourra enfin apparaître."
    )


def test_requetes_visuelles_combat_majuscules():
    requetes = moteur_video.requetes_visuelles(SUJET)
    assert requetes[0].lower() == "obito"
    assert any("madara" in r.lower() for r in requetes)
    assert not requetes[0].lower().startswith("multiverse")


def test_detection_fiction_et_videos_uniquement():
    assert agents._est_demande_fiction(SUJET)
    assert agents._demande_videos_sans_photos(SUJET)
    assert agents._demande_videos_sans_photos("COMBAT EN VIDEOS UNIQUEMENT")


def test_verifier_sujet_fiction_refuse_texte_genérique():
    textes = [
        "Pour comprendre COMBAT MULTIVERSE ENTRE COMBATTANT OBITO, il faut "
        "replacer les pièces dans leur contexte.",
        "Gardons donc le fil complet, sans sauter d'étape, et regardons maintenant "
        "la chronologie de COMBAT MULTIVERSE.",
    ]
    resultat = agents.verifier_sujet(
        SUJET, SUJET, textes, exiger_contenu_specifique=True)
    assert not resultat["ok"]
    assert resultat["derive_contenu"]


def test_script_fiction_ollama_sans_sources(monkeypatch):
    async def recherche_interdite(*args, **kwargs):
        raise AssertionError("la recherche documentaire ne doit pas être appelée")

    monkeypatch.setattr(agents, "rechercher_faits", recherche_interdite)
    debit = agents.debit_voix()["mots_min"]
    mots_cible = agents.voix_module.mots_pour_duree(75, debit)
    texte = _texte_combat()
    while agents.mots_narration(texte) < mots_cible:
        texte += " " + _texte_combat()
    texte = " ".join(texte.split()[:mots_cible])

    def handler(request):
        corps = json.loads(request.content)
        assert "FICTION" in corps["prompt"]
        return httpx.Response(200, json={
            "response": json.dumps({"texte": texte}, ensure_ascii=False)})

    script = asyncio.run(agents.script_ia(
        SUJET, "tiktok", 75,
        transport=httpx.MockTransport(handler)))
    assert script["mode_fiction"] is True
    assert script["exiger_videos_uniquement"] is True
    assert script["mots_faits"] == 0
    assert script["sources"] == []
    assert "Ollama" in script["origine"]
    assert script["verification_sujet"]["ok"]
    assert script["phrases_reserve"] == []
    assert any("Obito" in scene["texte"] for scene in script["scenes"])
    assert any("Madara" in scene["texte"] for scene in script["scenes"])
    assert not any("Pour comprendre" in scene["texte"]
                   for scene in script["scenes"])
    assert "#manga" in script["hashtags"]
    assert "#combat" in script["hashtags"]


def test_script_fiction_ollama_indisponible_refuse_honnetement():
    def handler(request):
        return httpx.Response(503, text="indisponible")

    with pytest.raises(agents.ErreurStudio) as exc:
        asyncio.run(agents.script_ia(
            SUJET, "tiktok", 75,
            transport=httpx.MockTransport(handler)))
    assert exc.value.statut == "ollama_indisponible"
    assert "Ollama" in str(exc.value)


def test_composition_qc_videos_uniquement():
    assert agents.composition_qc(
        [{"type": "video"}, {"type": "image"}],
        exiger_videos_uniquement=True)["ok"] is False
    assert agents.composition_qc(
        [{"type": "video"}, {"type": "video"}],
        exiger_videos_uniquement=True)["ok"] is True


def _item_avec_qc(tmp_path, types_visuels, part_photos, sujet=SUJET):
    script = agents.script_local("Histoire du temps", "tiktok", 30)
    script["sujet_verrouille"] = sujet
    script["sujet_propre"] = sujet
    item = agents.ajouter(script, sujet, "tiktok")
    faux = tmp_path / "video.mp4"
    faux.write_bytes(b"video")
    item["video"] = {"chemin": str(faux), "qc": {
        "ok": True, "piste_video": True, "image_visible": True,
        "audio_audible": True, "voix_ok": True, "voix_publiable": True,
        "duree_conforme": True, "visuels_reels": len(types_visuels),
        "types_visuels": types_visuels,
        "composition_visuels": {"part_photos": part_photos}}}
    return item


def test_qc_ok_bloque_photos_meme_si_ancien_qc_est_valide(tmp_path):
    item = _item_avec_qc(tmp_path, ["video", "image"], 0.5)
    assert not agents.qc_ok(item)
    item["script"]["exiger_videos_uniquement"] = True
    item["video"]["qc"]["composition_visuels"]["part_photos"] = 0.0
    item["video"]["qc"]["types_visuels"] = ["video"]
    assert agents.qc_ok(item)


def test_ajouter_deduit_videos_uniquement_du_sujet():
    script = agents.script_local("Histoire du temps", "tiktok", 30)
    item = agents.ajouter(script, "Histoire en videos uniquement", "tiktok")
    assert item["script"]["exiger_videos_uniquement"] is True


def test_script_fiction_long_ne_passe_pas_par_repli_documentaire(monkeypatch):
    def repli_interdit(*args, **kwargs):
        raise AssertionError("script_local ne doit pas être appelé pour la fiction")

    monkeypatch.setattr(agents, "script_local", repli_interdit)
    debit = agents.debit_voix()["mots_min"]
    mots_cible = agents.voix_module.mots_pour_duree(300, debit)
    texte = _texte_combat()
    while agents.mots_narration(texte) < mots_cible:
        texte += " " + _texte_combat()
    texte = " ".join(texte.split()[:mots_cible])

    def handler(request):
        return httpx.Response(200, json={
            "response": json.dumps({"texte": texte}, ensure_ascii=False)})

    script = asyncio.run(agents.script_ia(
        SUJET, "youtube", 300,
        transport=httpx.MockTransport(handler)))
    assert script["mode_fiction"] is True
    assert script["duree_cible_secondes"] == 300
    assert script["mots_complement_analyse"] == 0
    assert script["phrases_reserve"] == []


def test_production_fiction_ne_ajoute_pas_chapitre_documentaire(monkeypatch):
    monkeypatch.setattr(agents, "trouver_ffmpeg", lambda: "/bin/true")
    monkeypatch.setattr(agents, "capacites_ffmpeg", lambda ffmpeg: {})

    async def voix_courte(texte, sortie):
        return {"ok": True, "publiable": True, "moteur": "test",
                "voix_id": "test", "debit_mesure_mots_min": 139.1}

    monkeypatch.setattr(agents, "_synthese_vocale", voix_courte)
    monkeypatch.setattr(agents, "valider_wav_voix", lambda chemin: {"ok": True})
    monkeypatch.setattr(agents, "_duree_audio", lambda ffmpeg, chemin: 1.0)

    script = agents.script_local("Histoire du temps", "tiktok", 75)
    script.update({
        "titre": SUJET[:100], "sujet_propre": SUJET,
        "sujet_verrouille": SUJET, "mode_fiction": True,
        "phrases_reserve": [],
        "scenes": [{"texte": _texte_combat(), "duree": 2.5}]})

    def complement_interdit(*args, **kwargs):
        raise AssertionError("aucun chapitre documentaire pour une fiction")

    monkeypatch.setattr(agents, "chapitres_complement", complement_interdit)
    item = agents.ajouter(script, SUJET, "tiktok")
    with pytest.raises(agents.ErreurStudio) as exc:
        asyncio.run(agents.produire_video(item["id"]))
    assert exc.value.statut in ("visuels_introuvables", "duree_hors_tolerance",
                                "qc_refuse")


def test_production_voix_absente_refusee_avant_montage(monkeypatch):
    monkeypatch.setattr(agents, "trouver_ffmpeg", lambda: "/bin/true")
    monkeypatch.setattr(agents, "capacites_ffmpeg", lambda ffmpeg: {})

    async def voix_absente(texte, sortie):
        return {"ok": False, "publiable": False, "moteur": "voix absente"}

    monkeypatch.setattr(agents, "_synthese_vocale", voix_absente)
    script = agents.script_local("Histoire du temps", "tiktok", 30)
    item = agents.ajouter(script, "Histoire du temps", "tiktok")
    with pytest.raises(agents.ErreurStudio) as exc:
        asyncio.run(agents.produire_video(item["id"]))
    assert exc.value.statut == "voix_absente"
    assert "scène" in str(exc.value)


def test_cycle_propage_statut_echec(monkeypatch):
    async def faux_script(sujet, plateforme="tiktok", **kwargs):
        return agents.script_local(sujet, plateforme)

    async def production_en_echec(item_id, transport=None):
        raise agents.ErreurStudio("production en échec", statut="qc_refuse")

    monkeypatch.setattr(agents, "script_ia", faux_script)
    monkeypatch.setattr(agents, "_produire_video_interne", production_en_echec)
    resultat = asyncio.run(agents.cycle(
        "tiktok", signaux=[], produire=True, sujet_force="Histoire du temps"))
    assert resultat["item"]["statut"] == "echec"
    etat = agents.charger()
    assert etat["file"][0]["statut"] == "echec"
    assert etat["file"][0]["erreur_production"]
