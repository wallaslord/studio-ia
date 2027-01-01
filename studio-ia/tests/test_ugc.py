"""Mode UGC (2026-12-30) : plan, étiquetage, garde-fous, API.

Aucun appel réseau, aucune génération, aucune clé : le mode UGC
prépare des prompts et un montage honnête, il ne dépense rien.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server import ugc  # noqa: E402

SCRIPT = ("Tu connais l'histoire de l'ours soldat ? Voici ce que les "
          "archives racontent vraiment. Il a porté des obus à Monte "
          "Cassino, et son nom est resté dans les registres de "
          "l'armée polonaise. Abonne-toi pour la suite.")


def test_plan_agnes_decoupe_12s_max():
    plan = ugc.plan_ugc(SCRIPT, produit="L'Histoire Cachée",
                        fournisseur="agnes")
    assert plan["ok"] and plan["format"] == "9:16"
    assert plan["nb_prises"] >= 2
    assert all(s["duree_clip_s"] <= 12 for s in plan["segments"])
    assert "lip-sync non garanti" in plan["note_fournisseur"]


def test_plan_muse_cout_affiche_avant():
    plan = ugc.plan_ugc(SCRIPT, fournisseur="muse")
    secondes = sum(s["duree_clip_s"] for s in plan["segments"])
    assert plan["cout_muse_estime_usd"] == round(secondes * 0.08, 2)
    assert "PAYANT" in plan["note_fournisseur"]
    # Dialogue exact dans le prompt Muse, voix générée par le modèle.
    assert "exact words" in plan["segments"][0]["prompt"]


def test_etiquette_ia_et_pub_brulees_dans_ass():
    plan = ugc.plan_ugc(SCRIPT, fournisseur="agnes",
                        sponsorise=True, marque="MarqueTest")
    ass = plan["sous_titres_ass"]
    assert "Présentateur généré par IA" in ass
    assert "Publicité — partenariat avec MarqueTest" in ass
    assert "PlayResX: 720" in ass and "PlayResY: 1280" in ass
    assert "#publicité" in plan["legende"]
    assert any("commercial" in x
               for x in plan["checklist_publication"]["tiktok"])
    assert any("Promotion payante" in x
               for x in plan["checklist_publication"]["youtube"])
    assert any("Partenariat rémunéré" in x
               for x in plan["checklist_publication"]["meta"])


def test_sans_sponsor_pas_de_mention_pub():
    plan = ugc.plan_ugc(SCRIPT, fournisseur="local")
    assert "Publicité" not in plan["etiquette_ecran"]
    assert "Présentateur généré par IA" in plan["sous_titres_ass"]


def test_faux_temoignage_bloquant():
    plan = ugc.plan_ugc(
        "Je l'ai acheté la semaine dernière et ça a changé ma vie, "
        "je vous le recommande à fond.", fournisseur="muse")
    assert plan["ok"] is False
    assert plan["alertes"][0]["niveau"] == "bloquant"


def test_sponsorise_sans_marque_bloquant():
    plan = ugc.plan_ugc(SCRIPT, sponsorise=True, marque="")
    assert plan["ok"] is False


def test_pack_prompts_pret_a_coller():
    plan = ugc.plan_ugc(SCRIPT, fournisseur="muse")
    pack = plan["pack_prompts"]
    assert "Prise 1" in pack and "9:16" in pack
    assert "importer chaque MP4" in pack


def test_verifier_clip_importe():
    bon = ugc.verifier_clip_importe(
        {"largeur": 720, "hauteur": 1280, "duree_s": 10,
         "audio": True})
    assert bon["ok"]
    mauvais = ugc.verifier_clip_importe(
        {"largeur": 1280, "hauteur": 720, "duree_s": 10,
         "audio": False})
    assert not mauvais["ok"] and len(mauvais["problemes"]) == 2


def test_commande_ffmpeg_sans_shell():
    args = ugc.commande_ffmpeg(["a.mp4", "b.mp4"], "st.ass",
                               "sortie.mp4")
    assert args[0] == "ffmpeg" and "concat=n=2" in " ".join(args)
    assert "ass='st.ass'" in " ".join(args)


def test_srt_et_duree():
    segments = ugc.decouper_script(SCRIPT, 30)
    srt = ugc.sous_titres_srt(segments)
    assert "-->" in srt and "ours soldat" in srt
    assert ugc.estimer_duree_s("un deux trois quatre cinq") == 2.0


def test_api_ugc_plan_sans_generation():
    from fastapi.testclient import TestClient
    from server.app import app
    client = TestClient(app, raise_server_exceptions=False)
    infos = client.get("/api/ugc")
    assert infos.status_code == 200
    assert "muse" in infos.json()["fournisseurs"]
    r = client.post("/api/ugc/plan", json={
        "script": SCRIPT, "fournisseur": "muse",
        "produit": "L'Histoire Cachée"})
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] and data["cout_muse_estime_usd"] > 0
    assert "pack_prompts" in data
    vide = client.post("/api/ugc/plan", json={"script": "  "})
    assert vide.status_code == 400


def test_interface_ugc_presente():
    racine = Path(__file__).resolve().parent.parent
    html = (racine / "web" / "index.html").read_text(encoding="utf-8")
    js = (racine / "web" / "assets" / "studio.js").read_text(
        encoding="utf-8")
    assert 'id="ugc-section"' in html and 'id="form-ugc"' in html
    assert "/api/ugc/plan" in js
