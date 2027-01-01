"""STUDIO-IA v6 — centre de commande, essaim 12 agents, usine à
contenus, campagnes, monétisation, workflow complet.

Spec Wallas du 2026-12-30 : système réellement fonctionnel, pas une
maquette. Chaque fonction ici est reliée au backend existant (agents,
moteur vidéo v6, documentaire) et journalise son exécution. Rien n'est
simulé : publication/revenu/intégration inexistante = dit honnêtement.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import json
import re
import shutil
import uuid
from pathlib import Path

import httpx

from . import agents, documentaire, moteur_video

# ——— Essaim 12 agents : évolution des 7 rôles, sans perdre l'existant ———

AGENTS12 = [
    {"id": "directeur", "nom": "DIRECTEUR",
     "role": "Plan du jour, arbitrages, campagnes, journal de décisions.",
     "heritage": "cerveau"},
    {"id": "trend_hunter", "nom": "TREND HUNTER",
     "role": "Tendances publiques réelles, sujets qui montent.",
     "heritage": "veille"},
    {"id": "niche_hunter", "nom": "NICHE HUNTER",
     "role": "Niches, mots-clés, concurrents, potentiel commercial.",
     "heritage": "veille"},
    {"id": "stratege", "nom": "STRATÈGE",
     "role": "Angles, accroches notées, formats, durées, plateformes.",
     "heritage": "scenariste_tiktok"},
    {"id": "redacteur", "nom": "RÉDACTEUR",
     "role": "Scripts sourcés et articles SEO vérifiés.",
     "heritage": "scenariste_youtube"},
    {"id": "videaste", "nom": "VIDÉASTE",
     "role": "Visuels réels licenciés, montage, voix, sous-titres, QC.",
     "heritage": "producteur_tiktok"},
    {"id": "designer", "nom": "DESIGNER",
     "role": "Miniatures sur vraie image, habillage, identité visuelle.",
     "heritage": "producteur_youtube"},
    {"id": "seo", "nom": "SEO",
     "role": "Titres, descriptions, hashtags, mots-clés par plateforme.",
     "heritage": "scenariste_youtube"},
    {"id": "publisher", "nom": "PUBLISHER",
     "role": "Programmation et publication API officielles, quotas.",
     "heritage": "producteur_youtube"},
    {"id": "analyste", "nom": "ANALYSTE",
     "role": "Statistiques réelles, apprentissage, optimisation.",
     "heritage": "analyste"},
    {"id": "monetisation", "nom": "MONÉTISATION",
     "role": "Revenus/dépenses réels, seuils, affiliation, ROI.",
     "heritage": "analyste"},
    {"id": "verificateur", "nom": "VÉRIFICATEUR",
     "role": "Droits, licences, sources, QC bloquant, cohérence.",
     "heritage": "cerveau"},
]


def _journaliser_execution(etat, agent_id, action, resultat, ok=True,
                           detail=""):
    entree = {"id": uuid.uuid4().hex[:12], "date": agents._now().isoformat(),
              "agent": agent_id, "action": action, "ok": bool(ok),
              "resultat": str(resultat)[:500], "detail": str(detail)[:500]}
    etat.setdefault("executions_agents", []).append(entree)
    etat["executions_agents"] = etat["executions_agents"][-500:]
    agents._activite(etat, agent_id, action, str(resultat)[:200])
    return entree


def agents12() -> list:
    etat = agents.charger()
    executions = etat.get("executions_agents") or []
    out = []
    for agent in AGENTS12:
        act = etat["activite"].get(agent["id"]) or \
            etat["activite"].get(agent["heritage"]) or {}
        dernieres = [e for e in executions if e["agent"] == agent["id"]][-3:]
        out.append({**agent, "etape": act.get("etape", "en attente"),
                    "detail": act.get("detail", ""),
                    "depuis": act.get("depuis"),
                    "executions": list(reversed(dernieres)),
                    "executions_total": sum(
                        1 for e in executions if e["agent"] == agent["id"])})
    return out


# ——— Recherche automatique : tendances, niches, potentiel commercial ———

def _potentiel_commercial(note: dict) -> dict:
    """Score documenté, jamais une promesse de revenu : potentiel du
    sujet, adéquation niche, apprentissage réel, concurrence proxy."""
    score = max(0.0, min(100.0, 45 + note["score_total"] * 1.6))
    niveau = ("fort" if score >= 70 else "moyen" if score >= 50
              else "faible")
    return {"score": round(score, 1), "niveau": niveau,
            "base": note["pourquoi"],
            "note": "Potentiel estimé pour prioriser, pas un revenu promis."}


async def recherche_automatique(signaux=None, transport=None) -> dict:
    etat = agents.charger()
    if signaux is None:
        try:
            signaux = await agents.veille_signaux()
        except Exception as exc:
            signaux = []
            _journaliser_execution(
                etat, "trend_hunter", "veille", "échec veille", ok=False,
                detail=agents._masquer(str(exc))[:300])
    historique = [i.get("sujet", "") for i in etat["file"]]
    app = etat.get("apprentissage") or {}
    candidats = []
    for signal in signaux or []:
        titre = str(signal.get("titre") or "")
        if not titre or agents.sujet_exclu(titre):
            continue
        nettoyage = moteur_video.nettoyer_titre(titre, signal.get("moteur", ""))
        note = agents.noter_sujet(
            {"titre": nettoyage["sujet"]}, historique, app)
        mots_cles = moteur_video.requetes_visuelles(nettoyage["sujet"])
        candidats.append({
            "sujet": nettoyage["sujet"],
            "titre_original": nettoyage["titre_original"],
            "source": nettoyage["source_detectee"] or signal.get("moteur", ""),
            "source_url": signal.get("url", ""),
            "niche": note["niche"], "score": note["score_total"],
            "pourquoi": note["pourquoi"],
            "mots_cles": mots_cles,
            "potentiel_commercial": _potentiel_commercial(note)})
    candidats.sort(key=lambda c: -c["score"])
    niches = {}
    for c in candidats:
        niches.setdefault(c["niche"], []).append(c)
    recherche = {
        "id": uuid.uuid4().hex[:12], "date": agents._now().isoformat(),
        "candidats": candidats[:20],
        "niches": [{"niche": n, "sujets": len(v),
                    "meilleur_score": max(x["score"] for x in v)}
                   for n, v in sorted(niches.items(),
                                      key=lambda kv: -len(kv[1]))],
        "idees_du_jour": [c["sujet"] for c in candidats[:5]],
        "concurrents": ("Analyse concurrents via Agent YouTube outliers "
                        "(API officielle, clé gratuite requise) : aucun "
                        "scraping, aucune donnée inventée."),
        "note": ("Signaux publics réels (Google News/Trends RSS). Aucune "
                 "API gratuite ne donne les tendances internes TikTok/"
                 "YouTube : c'est dit, pas simulé.")}
    etat = agents.charger()
    etat.setdefault("recherches", []).append(recherche)
    etat["recherches"] = etat["recherches"][-60:]
    _journaliser_execution(
        etat, "trend_hunter", "recherche tendances",
        f"{len(candidats)} candidats notés")
    _journaliser_execution(
        etat, "niche_hunter", "analyse niches",
        f"{len(niches)} niches, idées du jour préparées")
    agents._journal(etat, "recherche_automatique",
                    f"{len(candidats)} candidats, meilleur : "
                    + (candidats[0]["sujet"] if candidats else "aucun"))
    agents.sauver(etat)
    return recherche


# ——— Usine à articles : recherche, SEO, images libres, sources ———

async def generer_article(sujet: str, transport=None) -> dict:
    nettoyage = moteur_video.nettoyer_titre(sujet)
    sujet_propre = nettoyage["sujet"]
    if agents.sujet_exclu(sujet_propre):
        raise agents.ErreurStudio("Sujet exclu par tes règles.")
    recherche = await agents.rechercher_faits(sujet_propre,
                                              transport=transport)
    phrases = recherche.get("phrases") or []
    sources = recherche.get("sources") or []
    if len(phrases) < 4:
        raise agents.ErreurStudio(
            "Pas assez de matière sourcée pour un article honnête sur "
            f"« {sujet_propre} » : je n'inventerai pas le contenu.",
            statut="sources_insuffisantes", http_status=422)
    cles = {nom: agents._jeton(nom) for nom in ("pexels", "pixabay", "coverr")}
    # Images seulement : la passe stock vidéo remplissait le pool et
    # l'article finissait sans aucune image.
    visuels = await moteur_video.rechercher_visuels_reels(
        moteur_video.requetes_visuelles(sujet_propre), nombre=6,
        orientation="landscape", cles=cles, transport=transport,
        sujet=sujet_propre, images_seulement=True)
    images = [v for v in visuels["visuels"] if v["type"] == "image"][:3]
    titre_seo = (f"{sujet_propre} : ce que les archives racontent"
                 if len(sujet_propre) < 60 else sujet_propre)[:110]
    intro = (f"{phrases[0]['texte']} "
             "Voici les faits vérifiés, les dates et les sources, sans "
             "rumeur ni raccourci.")
    sections = []
    titres_sections = ["Le contexte", "Les faits marquants",
                       "Pourquoi ça compte encore", "Ce qu'il faut retenir"]
    par_section = max(2, len(phrases) // 4)
    for i, titre_section in enumerate(titres_sections):
        bloc = phrases[i * par_section:(i + 1) * par_section] \
            if i < 3 else phrases[3 * par_section:]
        if not bloc:
            continue
        sections.append({
            "titre": titre_section,
            "paragraphes": [p["texte"] for p in bloc],
            "sources": sorted({p["source_url"] for p in bloc})})
    mots_cles = moteur_video.requetes_visuelles(sujet_propre)
    article = {
        "id": uuid.uuid4().hex[:12], "sujet": sujet_propre,
        "titre": titre_seo, "intro": intro, "sections": sections,
        "images": images, "sources": sources,
        "mots_cles_seo": mots_cles,
        "meta_description": intro[:155],
        "verification": {
            "faits_sources": len(phrases),
            "sources_citees": len(sources),
            "images_licenciees": len(images),
            "statut": "sources vérifiées, licences journalisées"},
        "statut": "pret_a_publier_site",
        "cree_le": agents._now().isoformat(),
        "publication": None}
    # Export local prêt à mettre en ligne (HTML + Markdown).
    dossier_articles = agents.dossier() / "articles" / article["id"]
    dossier_articles.mkdir(parents=True, exist_ok=True)
    md = [f"# {titre_seo}", "", intro, ""]
    for section in sections:
        md += [f"## {section['titre']}", ""]
        md += [p + "\n" for p in section["paragraphes"]]
    if images:
        md += ["## Crédits images", ""]
        md += [f"- {im['attribution']} · {im['licence']} · {im['page']}"
               for im in images]
    md += ["", "## Sources", ""]
    md += [f"- {s['titre']} : {s['url']}" for s in sources]
    md += ["", "Article généré avec IA par STUDIO-IA, faits sourcés."]
    (dossier_articles / "article.md").write_text("\n".join(md),
                                                 encoding="utf-8")
    corps_html = "".join(
        f"<h2>{html.escape(s['titre'])}</h2>" + "".join(
            f"<p>{html.escape(p)}</p>" for p in s["paragraphes"])
        for s in sections)
    credits_html = "".join(
        f"<li>{html.escape(im['attribution'])} · {html.escape(im['licence'])}</li>"
        for im in images)
    sources_html = "".join(
        f"<li><a href=\"{html.escape(s['url'])}\">{html.escape(s['titre'])}</a></li>"
        for s in sources)
    (dossier_articles / "article.html").write_text(
        f"<!doctype html><html lang=\"fr\"><head><meta charset=\"utf-8\">"
        f"<title>{html.escape(titre_seo)}</title>"
        f"<meta name=\"description\" content=\"{html.escape(article['meta_description'])}\">"
        f"</head><body><h1>{html.escape(titre_seo)}</h1>"
        f"<p>{html.escape(intro)}</p>{corps_html}"
        f"<h2>Crédits images</h2><ul>{credits_html}</ul>"
        f"<h2>Sources</h2><ul>{sources_html}</ul>"
        "<p>Article généré avec IA par STUDIO-IA, faits sourcés.</p>"
        "</body></html>", encoding="utf-8")
    article["export"] = {"markdown": str(dossier_articles / "article.md"),
                         "html": str(dossier_articles / "article.html")}
    etat = agents.charger()
    etat.setdefault("articles", []).append(article)
    etat["articles"] = etat["articles"][-200:]
    _journaliser_execution(etat, "redacteur", "article SEO",
                           f"{titre_seo} · {len(phrases)} faits sourcés")
    _journaliser_execution(etat, "verificateur", "vérification article",
                           f"{len(sources)} sources, {len(images)} images "
                           "licenciées")
    agents._journal(etat, "article_genere", titre_seo, "", article["id"])
    agents.sauver(etat)
    return article


async def publier_article(article_id: str, site_url: str = "",
                          transport=None) -> dict:
    """Publication site via WordPress REST si Wallas a connecté son site
    (URL + mot de passe d'application au coffre). Sinon export local
    prêt à mettre en ligne, dit honnêtement."""
    etat = agents.charger()
    article = next((a for a in etat.get("articles", [])
                    if a["id"] == article_id), None)
    if article is None:
        raise agents.ErreurStudio("Article introuvable.", http_status=404)
    jeton = agents._jeton("wordpress")
    site_url = str(site_url or "").strip().rstrip("/")
    if not site_url or not jeton:
        article["publication"] = {
            "statut": "export_local",
            "note": "Article exporté en HTML/Markdown, prêt à mettre en "
                    "ligne. Pour publier automatiquement : connecte ton "
                    "site WordPress dans le mode avancé de Comptes (mot de passe "
                    "d'application, jamais ton mot de passe principal).",
            "export": article.get("export")}
        _journaliser_execution(etat, "publisher", "article exporté",
                               article["titre"])
        agents.sauver(etat)
        return article
    if not site_url.startswith("https://"):
        raise agents.ErreurStudio("URL du site en https requise.")
    contenu = Path(article["export"]["html"]).read_text(encoding="utf-8")
    corps = re.search(r"<body>(.*)</body>", contenu, re.S)
    async with httpx.AsyncClient(timeout=60, transport=transport) as c:
        # WordPress : mot de passe d'application = Basic auth
        # « utilisateur:mot-de-passe-application » (pas Bearer).
        if ":" in jeton:
            auth = "Basic " + base64.b64encode(
                jeton.encode()).decode()
        else:
            auth = f"Bearer {jeton}"
        r = await c.post(
            f"{site_url}/wp-json/wp/v2/posts",
            headers={"Authorization": auth},
            json={"title": article["titre"],
                  "content": corps.group(1) if corps else contenu,
                  "status": "draft",
                  "excerpt": article["meta_description"]})
    if r.status_code >= 400:
        raise agents.ErreurStudio(
            f"WordPress HTTP {r.status_code} : "
            f"{agents._masquer(r.text[:300])}")
    data = r.json()
    article["publication"] = {"statut": "brouillon_wordpress",
                              "id": data.get("id"),
                              "lien": data.get("link"),
                              "note": "Brouillon créé sur ton site : "
                                      "relis et publie depuis WordPress."}
    article["statut"] = "brouillon_site"
    _journaliser_execution(etat, "publisher", "article WordPress",
                           article["titre"])
    agents.sauver(etat)
    return article


# ——— Campagnes quotidiennes / hebdomadaires / mensuelles ———

def creer_campagne(nom: str, cadence: str, plateformes: list,
                   duree_secondes=None, format_video="vertical",
                   sujets: list = None, preset_duree=None,
                   style_cinema=None, mode_film=False) -> dict:
    style = agents.valider_style(style_cinema, mode_film)
    if cadence not in ("quotidienne", "hebdomadaire", "mensuelle"):
        raise agents.ErreurStudio(
            "Cadence : quotidienne, hebdomadaire ou mensuelle.")
    plateformes = [p for p in (plateformes or [])
                   if p in ("tiktok", "youtube", "instagram", "facebook")]
    if not plateformes:
        raise agents.ErreurStudio("Choisis au moins une plateforme.")
    etat = agents.charger()
    campagne = {"id": uuid.uuid4().hex[:12],
                "nom": str(nom or "Campagne").strip()[:120],
                "cadence": cadence, "plateformes": plateformes,
                "duree_secondes": duree_secondes,
                "preset_duree": preset_duree,
                "format_video": format_video, **style,
                "sujets": [str(s)[:200] for s in (sujets or [])][:30],
                "statut": "active", "cree_le": agents._now().isoformat(),
                "executions": []}
    etat.setdefault("campagnes", []).append(campagne)
    etat["campagnes"] = etat["campagnes"][-100:]
    _journaliser_execution(etat, "directeur", "campagne créée",
                           f"{campagne['nom']} · {cadence}")
    agents.sauver(etat)
    return campagne


async def lancer_campagne(campagne_id: str, produire: bool = True) -> dict:
    etat = agents.charger()
    campagne = next((c for c in etat.get("campagnes", [])
                     if c["id"] == campagne_id), None)
    if campagne is None:
        raise agents.ErreurStudio("Campagne introuvable.", http_status=404)
    if campagne["statut"] != "active":
        raise agents.ErreurStudio("Campagne en pause.")
    resultats = []
    sujets = campagne.get("sujets") or []
    for i, plateforme in enumerate(campagne["plateformes"]):
        if plateforme in ("instagram", "facebook"):
            resultats.append({
                "plateforme": plateforme, "statut": "validation_humaine_meta",
                "note": "Publication Instagram/Facebook disponible via "
                        "API officielle Meta depuis la vidéo validée "
                        "(Mes clés API + bouton sur la carte vidéo). "
                        "Instagram exige l’URL publique HTTPS de la vidéo."})
            continue
        sujet = sujets[i % len(sujets)] if sujets else None
        resultat = await agents.cycle(
            plateforme, produire=produire,
            duree_secondes=campagne.get("duree_secondes"),
            preset_duree=campagne.get("preset_duree"),
            format_video=campagne.get("format_video"),
            sujet_force=sujet,
            style_cinema=campagne.get("style_cinema"),
            mode_film=bool(campagne.get("mode_film")))
        resultats.append({"plateforme": plateforme,
                          "statut": resultat.get("statut"),
                          "item_id": (resultat.get("item") or {}).get("id")})
    etat = agents.charger()
    campagne = next(c for c in etat["campagnes"] if c["id"] == campagne_id)
    campagne["executions"].append(
        {"date": agents._now().isoformat(), "resultats": resultats})
    campagne["executions"] = campagne["executions"][-100:]
    _journaliser_execution(etat, "directeur", "campagne lancée",
                           f"{campagne['nom']} · {len(resultats)} plateformes")
    agents.sauver(etat)
    return {"campagne": campagne, "resultats": resultats}


# ——— Monétisation : finances réelles, jamais d'estimation encaissée ———

SOURCES_REVENUS = ("publicite", "affiliation", "produit_numerique",
                   "formation", "abonnement", "sponsoring", "prestation",
                   "site_media", "autre")


def enregistrer_transaction(type_transaction: str, montant: float,
                            source: str = "autre", plateforme: str = "",
                            niche: str = "", contenu: str = "",
                            note: str = "") -> dict:
    if type_transaction not in ("revenu", "depense"):
        raise agents.ErreurStudio("Type : revenu ou depense.")
    try:
        montant = float(montant)
    except (TypeError, ValueError):
        raise agents.ErreurStudio("Montant invalide.")
    if montant <= 0 or montant > 10_000_000:
        raise agents.ErreurStudio("Montant invalide.")
    if source not in SOURCES_REVENUS:
        source = "autre"
    etat = agents.charger()
    transaction = {"id": uuid.uuid4().hex[:12], "type": type_transaction,
                   "montant": round(montant, 2), "source": source,
                   "plateforme": str(plateforme or "")[:40],
                   "niche": str(niche or "")[:80],
                   "contenu": str(contenu or "")[:160],
                   "note": str(note or "")[:300],
                   "date": agents._now().isoformat(),
                   "origine": "saisie réelle de Wallas"}
    etat.setdefault("finances", []).append(transaction)
    etat["finances"] = etat["finances"][-2000:]
    _journaliser_execution(
        etat, "monetisation", type_transaction,
        f"{montant:.2f} € · {source} · {plateforme or '—'}")
    agents.sauver(etat)
    return transaction


def tableau_financier(etat=None) -> dict:
    etat = etat or agents.charger()
    transactions = etat.get("finances") or []
    revenus = sum(t["montant"] for t in transactions if t["type"] == "revenu")
    depenses = sum(t["montant"] for t in transactions if t["type"] == "depense")
    benefice = revenus - depenses
    def regrouper(cle):
        out = {}
        for t in transactions:
            nom = t.get(cle) or "non précisé"
            ligne = out.setdefault(nom, {"revenus": 0.0, "depenses": 0.0})
            ligne["revenus" if t["type"] == "revenu" else "depenses"] += t["montant"]
        for ligne in out.values():
            ligne["revenus"] = round(ligne["revenus"], 2)
            ligne["depenses"] = round(ligne["depenses"], 2)
            ligne["benefice"] = round(ligne["revenus"] - ligne["depenses"], 2)
        return out
    vues = sum(int(i.get("vues") or 0) for i in etat["file"]
               if i.get("statut") == "publie")
    return {
        "chiffre_affaires": round(revenus, 2),
        "depenses": round(depenses, 2),
        "benefice_net": round(benefice, 2),
        "roi_pct": round(100 * benefice / depenses, 1) if depenses else None,
        "revenu_pour_1000_vues": round(1000 * revenus / vues, 2)
                                 if vues else None,
        "vues_publiees": vues,
        "par_source": regrouper("source"),
        "par_plateforme": regrouper("plateforme"),
        "par_niche": regrouper("niche"),
        "par_contenu": regrouper("contenu"),
        "transactions": list(reversed(transactions[-50:])),
        "note": ("Montants réels saisis/encaissés uniquement. Aucune "
                 "estimation n'est présentée comme encaissée. "
                 "Conversion et ROI calculés sur ces montants réels."),
    }


# ——— Workflow complet, validation humaine par défaut ———

async def workflow_complet(sujet: str = "", plateforme: str = "tiktok",
                           duree_secondes=None, format_video="vertical",
                           produire: bool = True,
                           preset_duree=None, style_cinema=None,
                           mode_film=False) -> dict:
    """Tendances → sélection → recherche → script → médias → montage →
    descriptions → droits/qualité → validation humaine. Publication
    seulement après validation ou pilote automatique de Wallas."""
    etapes = []
    def etape(agent, nom, resultat, ok=True):
        etapes.append({"agent": agent, "etape": nom, "ok": ok,
                       "resultat": str(resultat)[:400]})
    if not sujet:
        recherche = await recherche_automatique()
        if not recherche["candidats"]:
            return {"ok": False, "etapes": etapes,
                    "message": "Aucun sujet tendance exploitable : rien "
                               "d'inventé."}
        sujet = recherche["candidats"][0]["sujet"]
        etape("trend_hunter", "tendances", sujet)
        etape("niche_hunter", "potentiel commercial",
              recherche["candidats"][0]["potentiel_commercial"])
    else:
        etape("directeur", "sujet de Wallas", sujet)
    resultat = await agents.cycle(
        plateforme, produire=produire, duree_secondes=duree_secondes,
        preset_duree=preset_duree,
        format_video=format_video, sujet_force=sujet,
        style_cinema=style_cinema, mode_film=mode_film)
    item = resultat.get("item") or {}
    etape("redacteur", "script sourcé",
          (item.get("script") or {}).get("origine", ""))
    etape("videaste", "montage visuels réels",
          f"{(item.get('video') or {}).get('qc', {}).get('visuels_reels', 0)} "
          "visuels réels licenciés" if item.get("video") else
          item.get("erreur_production", {}).get("message", "non produit"),
          ok=bool(item.get("video")))
    etape("verificateur", "droits et qualité",
          "QC passé, licences journalisées" if agents.qc_ok(item)
          else "QC non passé : publication bloquée",
          ok=agents.qc_ok(item))
    descriptions = agents.descriptions_plateformes(item) if item else {}
    etape("seo", "descriptions par plateforme",
          ", ".join(descriptions.keys()))
    etape("publisher", "validation humaine",
          "en attente de ton feu vert dans la file"
          if item.get("statut") == "en_validation" else item.get("statut"))
    etat = agents.charger()
    for e in etapes:
        _journaliser_execution(etat, e["agent"], e["etape"], e["resultat"],
                               ok=e["ok"])
    agents.sauver(etat)
    return {"ok": bool(item), "etapes": etapes, "item": item,
            "descriptions": descriptions}


# ——— Réutilisation STAR-IA locale, sans y toucher ———

async def sante_outils_locaux(transport=None) -> dict:
    """Présence réelle des outils déjà sur le Mac : MoneyPrinterTurbo,
    FreeLLMAPI, Ollama, whisper.cpp. Lecture seule, aucun appel payant."""
    outils = {}
    outils["moneyprinterturbo"] = await moteur_video.etat_moneyprinter(
        transport=transport)
    for nom, url in (("freellmapi", "http://127.0.0.1:31415/"),
                     ("ollama", "http://127.0.0.1:11434/api/tags")):
        try:
            async with httpx.AsyncClient(timeout=3,
                                         transport=transport) as c:
                r = await c.get(url)
            outils[nom] = {"present": r.status_code < 500,
                           "http": r.status_code, "url": url}
        except Exception:
            outils[nom] = {"present": False, "http": None, "url": url}
    chemins_whisper = [Path.home() / "STAR-IA-VOICE/whisper.cpp/build/bin/whisper-cli",
                       Path.home() / "whisper.cpp/build/bin/whisper-cli"]
    whisper = next((str(p) for p in chemins_whisper if p.exists()),
                   shutil.which("whisper-cli") or "")
    outils["whisper_cpp"] = {"present": bool(whisper), "chemin": whisper}
    outils["ffmpeg"] = {"present": bool(agents.trouver_ffmpeg()),
                        "chemin": agents.trouver_ffmpeg() or ""}
    outils["note"] = ("Outils locaux réutilisés en lecture seule ; "
                      "STAR-IA/JARVIS n'est ni modifié ni dépendant.")
    return outils


# ——— Centre de commande ———

def centre_commande() -> dict:
    etat = agents.charger()
    file = etat["file"]
    alertes = []
    for item in file:
        if item.get("statut") == "echec":
            alertes.append({"type": "production_echec",
                            "message": f"« {item['script']['titre']} » : "
                                       + (item.get("erreur_production") or {})
                                       .get("message", "échec"),
                            "item_id": item["id"]})
        if item.get("video") and not agents.qc_ok(item) \
                and item.get("statut") != "publie":
            alertes.append({"type": "qc_bloque",
                            "message": f"« {item['script']['titre']} » "
                                       "bloquée par le QC (pas de visuel "
                                       "réel ou image absente).",
                            "item_id": item["id"]})
    if etat["reglages"].get("pause_urgence"):
        alertes.append({"type": "pause", "message": "Pause d'urgence active."})
    for plateforme in ("tiktok", "youtube", "instagram", "facebook"):
        if not agents.comptes_connectes().get(plateforme, {}).get("configured"):
            alertes.append({"type": "compte_non_connecte",
                            "message": f"Compte {plateforme} non connecté : "
                                       "publication API en attente de ton "
                                       "autorisation officielle."})
    programmees = [{"plateforme": p,
                    "prochaine_execution": agents.prochaine_execution(p),
                    "heure": etat["reglages"].get("heures", {}).get(p)}
                   for p in ("tiktok", "youtube")]
    return {
        "agents12": agents12(),
        "projets_en_cours": {
            "videos_en_validation": sum(1 for i in file
                                        if i["statut"] == "en_validation"),
            "videos_pretes": sum(1 for i in file
                                 if i["statut"] == "pret_a_publier"
                                 and agents.qc_ok(i)),
            "videos_publiees": sum(1 for i in file
                                   if i["statut"] == "publie"),
            "videos_echec": sum(1 for i in file if i["statut"] == "echec"),
            "documentaires": len(etat.get("documentaires") or []),
            "articles": len(etat.get("articles") or []),
            "campagnes_actives": sum(1 for c in etat.get("campagnes") or []
                                     if c["statut"] == "active")},
        "publications_programmees": programmees,
        "contenus_generes": {
            "videos": len(file),
            "articles": len(etat.get("articles") or []),
            "documentaires": len(etat.get("documentaires") or [])},
        "statistiques": {
            "vues_publiees": sum(int(i.get("vues") or 0) for i in file
                                 if i["statut"] == "publie"),
            "apprentissage": agents.resume_apprentissage(etat)},
        "finances": tableau_financier(etat),
        "monetisation": agents.progression_monetisation(),
        "alertes": alertes[:30],
        "historique": list(reversed(etat["journal"][-50:])),
        "executions_agents": list(reversed(
            (etat.get("executions_agents") or [])[-50:])),
        "campagnes": list(reversed(etat.get("campagnes") or [])),
        "articles": list(reversed((etat.get("articles") or [])[-20:])),
        "recherches": list(reversed((etat.get("recherches") or [])[-5:])),
        "bibliotheque_medias": list(reversed(
            (etat.get("bibliotheque_medias") or [])[-60:])),
        "reglages": etat["reglages"],
        "note": ("Centre de commande relié au backend : chaque chiffre "
                 "vient de l'état réel, aucune statistique simulée."),
    }
