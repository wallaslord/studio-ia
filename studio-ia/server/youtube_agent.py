"""STUDIO-IA v5 — capacités « YouTube Agent » en code original.

Inspiré des idées du pack youtube-agent-skill (MIT, audité) : accroches
notées, style appris depuis 3 vidéos de Wallas, titres notés + miniature
complémentaire, planification selon le temps disponible, détecteur
d'outliers de niche via l'API YouTube officielle gratuite.
Aucun code, texte ni asset copié. Aucun scraping : API officielle,
quota respecté et journalisé, données publiques uniquement.
"""
from __future__ import annotations

import math
import re
import statistics
from collections import Counter
from datetime import datetime, timedelta, timezone

import httpx

from . import agents

_API = "https://www.googleapis.com/youtube/v3"
_UA = {"User-Agent": "STUDIO-IA/1.0 (local creator tool)"}

# ——— 1) Accroches notées (formules originales, score expliqué) ———

_FORMULES = [
    ("question", "Tu savais que {sujet} ?"),
    ("choc", "Personne ne te dit ça sur {sujet}."),
    ("promesse", "En 60 secondes, je t'explique {sujet}."),
    ("erreur", "L'erreur que tout le monde fait avec {sujet}."),
    ("histoire", "Cette histoire commence par {sujet}… et finit très mal."),
    ("chiffre", "3 faits vérifiés sur {sujet}, le dernier change tout."),
    ("mythe", "On t'a menti sur {sujet}. Voici les faits."),
    ("contraste", "Avant / après : ce que {sujet} a vraiment changé."),
]


def noter_accroche(texte: str) -> dict:
    """Score 0-100 expliqué : brièveté, tension, concret, promesse claire.
    Guide de choix, pas une prédiction de vues."""
    t = str(texte or "").strip()
    mots = t.split()
    score, raisons = 40, []
    if 4 <= len(mots) <= 12:
        score += 18; raisons.append("court et direct")
    elif len(mots) > 18:
        score -= 12; raisons.append("trop long pour 3 secondes")
    if "?" in t:
        score += 10; raisons.append("question ouverte")
    if re.search(r"\d", t):
        score += 10; raisons.append("chiffre concret")
    if any(m in agents._sans_accents(t) for m in
           ("personne", "jamais", "secret", "erreur", "menti", "vrai")):
        score += 12; raisons.append("tension / curiosité")
    if any(m in agents._sans_accents(t) for m in
           ("bonjour", "salut", "bienvenue", "aujourd'hui on va")):
        score -= 25; raisons.append("salutation = fuite d'audience")
    if t.endswith("…") or t.endswith("..."):
        score += 6; raisons.append("boucle ouverte")
    return {"texte": t, "score": max(0, min(100, score)),
            "raisons": raisons or ["accroche neutre"],
            "note": "score guide, pas une prédiction de vues"}


def accroches_notees(sujet: str, nombre: int = 5) -> list:
    sujet = str(sujet or "").strip()[:160]
    if not sujet or agents.sujet_exclu(sujet):
        raise agents.ErreurStudio("Sujet requis et conforme à tes règles.")
    profil = profil_style()
    candidates = []
    for type_formule, modele in _FORMULES:
        texte = modele.format(sujet=sujet[0].lower() + sujet[1:])
        if profil.get("expressions"):
            texte = profil["expressions"][0].capitalize() + ", " + \
                texte[0].lower() + texte[1:]
        note = noter_accroche(texte)
        candidates.append({"type": type_formule, **note})
    candidates.sort(key=lambda c: -c["score"])
    return candidates[:max(1, min(8, nombre))]


# ——— 2) Apprentissage de style depuis 3 vidéos/transcriptions ———

def analyser_style(transcriptions: list) -> dict:
    """Profil de style local : longueur de phrases, vocabulaire, expressions
    récurrentes, ton (tu/vous), ponctuation. Stocké chez Wallas uniquement."""
    textes = [str(t or "").strip() for t in (transcriptions or [])
              if len(str(t or "").strip()) >= 200]
    if len(textes) < 1:
        raise agents.ErreurStudio(
            "Colle au moins une transcription de tes vidéos "
            "(3 recommandées, 200 caractères minimum chacune).")
    tout = " ".join(textes)
    phrases = [p for p in re.split(r"[.!?…]+", tout) if len(p.split()) >= 2]
    mots = re.findall(r"[a-zà-ÿ']+", agents._sans_accents(tout))
    longueurs = [len(p.split()) for p in phrases] or [0]
    mots_bruts = re.findall(r"[A-Za-zÀ-ÿ']+", tout.lower())
    expressions = []
    for n in (3, 2):
        compteur = Counter(" ".join(mots_bruts[i:i + n])
                           for i in range(len(mots_bruts) - n + 1))
        for expr, occurrences in compteur.most_common(12):
            if occurrences >= 3 and expr not in expressions:
                expressions.append(expr)
    profil = {
        "videos_analysees": len(textes),
        "mots_par_phrase_moyen": round(statistics.mean(longueurs), 1),
        "phrases_courtes_pct": round(
            100 * sum(1 for x in longueurs if x <= 10) / len(longueurs)),
        "tutoiement": tout.lower().count(" tu ") + tout.lower().count("t'"),
        "vouvoiement": tout.lower().count(" vous "),
        "questions_pct": round(100 * tout.count("?")
                               / max(1, len(phrases))),
        "expressions": expressions[:6],
        "mots_frequents": [m for m, _ in Counter(mots).most_common(40)
                           if len(m) > 4][:12],
        "maj_le": agents._now().isoformat(),
        "note": "analyse locale de tes textes, rien ne sort de ton Mac",
    }
    etat = agents.charger()
    etat["style_wallas"] = profil
    agents._journal(etat, "style_appris",
                    f"{len(textes)} vidéo(s) analysée(s), "
                    f"{profil['mots_par_phrase_moyen']} mots/phrase")
    agents.sauver(etat)
    return profil


def profil_style() -> dict:
    return agents.charger().get("style_wallas") or {}


def appliquer_style(texte: str) -> str:
    """Réécriture légère dans le style appris : phrases découpées à sa
    longueur habituelle, expression signature en ouverture si connue."""
    profil = profil_style()
    if not profil:
        return texte
    cible = max(6, int(profil.get("mots_par_phrase_moyen") or 12))
    phrases = [p.strip() for p in re.split(r"(?<=[.!?…])\s+", str(texte))
               if p.strip()]
    sortie = []
    for phrase in phrases:
        mots = phrase.split()
        while len(mots) > cible + 6:
            coupe = cible
            sortie.append(" ".join(mots[:coupe]).rstrip(",;:") + ".")
            mots = mots[coupe:]
        if mots:
            sortie.append(" ".join(mots))
    resultat = " ".join(sortie)
    if profil.get("expressions"):
        expr = profil["expressions"][0].capitalize()
        if not resultat.lower().startswith(expr.lower()):
            resultat = expr + ". " + resultat
    return resultat


# ——— 3) Titres notés + miniature complémentaire ———

def noter_titre(titre: str) -> dict:
    t = str(titre or "").strip()
    score, raisons = 45, []
    if 30 <= len(t) <= 55:
        score += 18; raisons.append("lisible sur mobile sans coupure")
    elif len(t) > 65:
        score -= 15; raisons.append("coupé sur mobile (> 65 caractères)")
    if re.search(r"\d", t):
        score += 10; raisons.append("chiffre concret")
    if "?" in t:
        score += 8; raisons.append("question")
    if any(m in agents._sans_accents(t) for m in
           ("secret", "jamais", "erreur", "vrai", "personne", "interdit")):
        score += 12; raisons.append("tension")
    if t.isupper() and len(t) > 8:
        score -= 12; raisons.append("tout en majuscules = spam")
    if any(m in agents._sans_accents(t) for m in
           ("incroyable", "choquant", "vous ne croirez")):
        score -= 8; raisons.append("clickbait usé, risque de déception")
    return {"titre": t, "score": max(0, min(100, score)),
            "raisons": raisons or ["titre neutre"]}


def titres_et_miniature(sujet: str) -> dict:
    sujet = str(sujet or "").strip()[:120]
    if not sujet or agents.sujet_exclu(sujet):
        raise agents.ErreurStudio("Sujet requis et conforme à tes règles.")
    base = sujet[0].upper() + sujet[1:]
    modeles = [
        base, f"{base} : ce que personne ne dit",
        f"Pourquoi {sujet[0].lower() + sujet[1:]}",
        f"3 faits vérifiés sur {sujet}",
        f"L'erreur que tout le monde fait avec {sujet}",
        f"{base} en 60 secondes",
        f"On t'a menti sur {sujet}",
        f"La vraie histoire de {sujet}",
        f"{base} : les archives parlent",
        f"Ce que {sujet} a vraiment changé",
    ]
    titres = sorted((noter_titre(t) for t in modeles),
                    key=lambda x: -x["score"])
    meilleurs = titres[:3]
    # Miniature complémentaire : 3 mots max, jamais les mots du titre.
    mots_titre = set(re.findall(r"[a-zà-ÿ]+",
                                agents._sans_accents(meilleurs[0]["titre"])))
    candidats = [m for m in ("ARCHIVES", "1895", "VRAI ?", "ENFIN",
                             "REGARDE", "PREUVE", "SECRET")
                 if agents._sans_accents(m) not in mots_titre]
    texte_miniature = " ".join(candidats[:2]) if candidats else "REGARDE"
    return {
        "titres": titres, "meilleurs": meilleurs,
        "miniature": {
            "texte": texte_miniature,
            "concept": "Un seul sujet énorme à gauche, fond sombre "
                       "contrasté, texte de 2-3 mots qui complète le titre "
                       "sans le répéter, visage ou objet en gros plan, "
                       "lisible en taille vignette mobile.",
            "regle": "titre et miniature racontent deux moitiés de la "
                     "même promesse, jamais la même phrase deux fois"},
    }


# ——— 4) Planification selon le temps disponible ———

def planifier_semaine(heures_disponibles: float, sujets: list = None) -> dict:
    heures = float(heures_disponibles or 0)
    if heures <= 0:
        raise agents.ErreurStudio("Indique tes heures disponibles cette semaine.")
    sujets = [s for s in (sujets or []) if s and not agents.sujet_exclu(s)]
    # Coûts honnêtes en heures de Wallas (les agents font le reste).
    if heures < 2:
        plan = [("short", 0.5), ("short", 0.5), ("documentaire_court", 1.0)]
    elif heures < 5:
        plan = [("documentaire", 2.0), ("short", 0.5), ("short", 0.5),
                ("short", 0.5)]
    else:
        plan = [("documentaire_long", 3.0), ("documentaire", 2.0),
                ("short", 0.5), ("short", 0.5), ("short", 0.5)]
    jours = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi",
             "dimanche"]
    aujourd_hui = datetime.now().astimezone().date()
    entrees, total = [], 0.0
    for i, (type_contenu, cout) in enumerate(plan):
        if total + cout > heures:
            break
        total += cout
        date = aujourd_hui + timedelta(days=i + 1)
        entrees.append({
            "date": date.isoformat(), "jour": jours[date.weekday()],
            "type": type_contenu, "heures_wallas": cout,
            "sujet": sujets[i] if i < len(sujets) else
                     "à choisir par la veille / les outliers",
            "agents": "veille → script → production → file de validation"})
    return {"heures_disponibles": heures, "heures_planifiees": total,
            "plan": entrees,
            "note": "plan réaliste : mieux vaut publier régulièrement "
                    "que viser trop gros et abandonner"}


# ——— 5) Détecteur d'outliers de niche (API YouTube officielle) ———

def _cle_youtube() -> str:
    return agents._jeton("youtube_api_key")


async def _api_youtube(chemin: str, params: dict, transport=None) -> dict:
    cle = _cle_youtube()
    if not cle:
        raise agents.ErreurStudio(
            "Clé YouTube Data API gratuite requise pour les outliers : "
            "console.cloud.google.com → activer YouTube Data API v3 → "
            "créer une clé API → colle-la dans 🔑 Mes clés API (coffre local).",
            statut="not_configured", http_status=503)
    async with httpx.AsyncClient(timeout=25, transport=transport) as client:
        r = await client.get(_API + chemin, params=params,
                             headers={**_UA, "X-Goog-Api-Key": cle})
    if r.status_code != 200:
        raise agents.ErreurStudio(
            f"YouTube API HTTP {r.status_code} : "
            + agents._masquer(r.text)[:220], statut="api", http_status=502)
    return r.json()


def analyser_outliers(videos: list) -> dict:
    """Points communs des titres outliers + idées adaptées originales."""
    if not videos:
        return {"points_communs": [], "idees_adaptees": []}
    titres = [v["titre"] for v in videos]
    avec_chiffre = sum(1 for t in titres if re.search(r"\d", t))
    avec_question = sum(1 for t in titres if "?" in t)
    longueurs = [len(t) for t in titres]
    mots = Counter(m for t in titres
                   for m in re.findall(r"[a-zà-ÿ]{4,}",
                                       agents._sans_accents(t)))
    points = []
    if avec_chiffre >= max(1, len(titres) // 3):
        points.append(f"{avec_chiffre}/{len(titres)} titres contiennent "
                      "un chiffre concret")
    if avec_question:
        points.append(f"{avec_question}/{len(titres)} titres posent une question")
    points.append(f"longueur moyenne des titres : "
                  f"{round(statistics.mean(longueurs))} caractères")
    frequents = [m for m, n in mots.most_common(6) if n >= 2]
    if frequents:
        points.append("mots qui reviennent : " + ", ".join(frequents))
    idees = []
    for v in videos[:5]:
        idees.append({
            "inspire_de": v["titre"], "multiple": v.get("multiple"),
            "idee_adaptee": "Même promesse, ton angle à toi : reprends le "
                            "format qui a marché, change le sujet, les "
                            "preuves et les exemples. Jamais de copie du "
                            "titre ni de la vidéo.",
            "accroches": [a["texte"] for a in
                          accroches_notees(v["titre"][:80], 3)]})
    return {"points_communs": points, "idees_adaptees": idees}


async def detecter_outliers(niche: str, nombre: int = 25,
                            transport=None) -> dict:
    """Vidéos de la niche qui dépassent largement la médiane de leur chaîne.
    search.list (100 unités) + videos.list/channels.list (1 unité par lot),
    playlist uploads pour la médiane. Quota journalisé, aucun scraping."""
    niche = str(niche or "").strip()[:100]
    if not niche or agents.sujet_exclu(niche):
        raise agents.ErreurStudio("Niche requise et conforme à tes règles.")
    nombre = max(5, min(50, int(nombre or 25)))
    recherche = await _api_youtube("/search", {
        "part": "snippet", "q": niche, "type": "video",
        "order": "viewCount", "maxResults": nombre,
        "relevanceLanguage": "fr"}, transport=transport)
    ids = [x["id"]["videoId"] for x in recherche.get("items", [])
           if (x.get("id") or {}).get("videoId")]
    if not ids:
        return {"niche": niche, "outliers": [], "quota_unites": 100,
                "note": "aucune vidéo publique trouvée pour cette niche"}
    details = await _api_youtube("/videos", {
        "part": "snippet,statistics", "id": ",".join(ids)},
        transport=transport)
    videos = []
    chaines = {}
    for x in details.get("items", []):
        stats = x.get("statistics") or {}
        videos.append({
            "id": x["id"], "titre": (x.get("snippet") or {}).get("title", ""),
            "chaine_id": (x.get("snippet") or {}).get("channelId", ""),
            "chaine": (x.get("snippet") or {}).get("channelTitle", ""),
            "vues": int(stats.get("viewCount") or 0),
            "publie_le": (x.get("snippet") or {}).get("publishedAt", ""),
            "url": "https://www.youtube.com/watch?v=" + x["id"]})
    ids_chaines = sorted({v["chaine_id"] for v in videos if v["chaine_id"]})
    quota = 101
    if ids_chaines:
        reponse = await _api_youtube("/channels", {
            "part": "statistics,contentDetails",
            "id": ",".join(ids_chaines[:50])}, transport=transport)
        quota += 1
        for c in reponse.get("items", []):
            chaines[c["id"]] = {
                "abonnes": int((c.get("statistics") or {})
                               .get("subscriberCount") or 0),
                "uploads": ((c.get("contentDetails") or {})
                            .get("relatedPlaylists") or {}).get("uploads", "")}
    # Médiane des dernières vidéos de chaque chaîne (playlist uploads).
    for chaine_id, info in list(chaines.items())[:12]:
        if not info.get("uploads"):
            continue
        try:
            playlist = await _api_youtube("/playlistItems", {
                "part": "contentDetails", "playlistId": info["uploads"],
                "maxResults": 15}, transport=transport)
            quota += 1
            recents = [x["contentDetails"]["videoId"]
                       for x in playlist.get("items", [])
                       if (x.get("contentDetails") or {}).get("videoId")]
            if recents:
                stats = await _api_youtube("/videos", {
                    "part": "statistics", "id": ",".join(recents)},
                    transport=transport)
                quota += 1
                vues = [int((x.get("statistics") or {}).get("viewCount") or 0)
                        for x in stats.get("items", [])]
                if vues:
                    info["mediane_vues"] = int(statistics.median(vues))
        except agents.ErreurStudio:
            continue
    outliers = []
    for v in videos:
        info = chaines.get(v["chaine_id"], {})
        mediane = info.get("mediane_vues") or 0
        abonnes = info.get("abonnes") or 0
        multiple = round(v["vues"] / mediane, 2) if mediane else None
        ratio_abonnes = round(v["vues"] / abonnes, 2) if abonnes else None
        score = round(0.6 * (multiple or 0) + 0.4 * (ratio_abonnes or 0), 2)
        if (multiple and multiple >= 1.5) or (ratio_abonnes
                                              and ratio_abonnes >= 3):
            outliers.append({**v, "abonnes": abonnes,
                             "mediane_chaine": mediane or None,
                             "multiple": multiple,
                             "vues_par_abonne": ratio_abonnes,
                             "score_outlier": score})
    outliers.sort(key=lambda v: -(v["score_outlier"] or 0))
    etat = agents.charger()
    agents._enregistrer_quota(etat, "youtube", "unites", quota)
    agents._journal(etat, "outliers_detectes",
                    f"niche « {niche} » : {len(outliers)} outlier(s), "
                    f"{quota} unités API", "youtube")
    agents.sauver(etat)
    return {"niche": niche, "videos_analysees": len(videos),
            "outliers": outliers[:15], "quota_unites": quota,
            "analyse": analyser_outliers(outliers[:10]),
            "note": "données publiques API officielle, multiple = vues / "
                    "médiane des dernières vidéos de la chaîne"}
