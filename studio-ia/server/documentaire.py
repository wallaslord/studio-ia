"""STUDIO-IA v6.13 — moteur DOCUMENTAIRE CINÉMATOGRAPHIQUE.

Une idée + une durée -> recherche sourcée (Wikipédia), script en scènes
horodatées, photos d'archives libres uniquement (licences journalisées),
animation Ken Burns fluide, habillage synchronisé (cartes, tampons,
chiffres au moment où la voix les mentionne), voix off fr-FR locale,
musique et effets sonores synthétisés localement (originaux, aucun droit),
sous-titres brûlés + SRT, miniature, crédits/attributions.

Idées reprises en code original du « Cinematic Skill »
(Moh4696/cinematic-skill, MIT) et d'équivalents open source audités :
aucun code, texte ni asset copié. Règles : faits sourcés uniquement,
aucune image sans licence claire, aucun payant silencieux, validation
avant publication par défaut.
"""
from __future__ import annotations

import asyncio
import hashlib
import html
import json
import math
import re
import shutil
import subprocess
import uuid
from pathlib import Path

import httpx

from . import cadrage, agents, moteur_video

DUREES_MIN = (1, 3, 5, 10)  # suggestions UI, durée libre en v6
FORMATS = {"vertical": (1080, 1920), "horizontal": (1920, 1080)}
TONS = ("documentaire", "mystere", "histoire", "science", "true_crime")
# Débit par défaut documenté ; le débit réel calibré de la voix
# choisie (agents.debit_voix) prime toujours au dimensionnement.
MOTS_PAR_MINUTE = 145
_UA = {"User-Agent": "STUDIO-IA/1.0 (local creator tool; documentary)"}

# Licences acceptées pour une vidéo monétisée : domaine public, CC0,
# CC BY, CC BY-SA (attribution journalisée). NC et ND refusées.
_LICENCES_OK = ("PUBLIC DOMAIN", "CC0", "CC BY", "PD-", "PD ")
_LICENCES_REFUSEES = ("NC", "ND", "NON-COMMERCIAL", "NO DERIVATIVES",
                      "FAIR USE", "ALL RIGHTS")


def licence_autorisee(licence: str) -> bool:
    """V6 : domaine public, CC0, CC BY, licences stock. CC BY-SA refusée
    (partage à l'identique imposerait sa licence au film entier)."""
    return moteur_video.licence_autorisee(licence)


def _nettoyer(texte: str) -> str:
    texte = re.sub(r"<[^>]+>", " ", str(texte or ""))
    return re.sub(r"\s+", " ", html.unescape(texte)).strip()


# ——— Recherche sourcée (Wikipédia FR puis EN, jamais de fait inventé) ———

async def rechercher_sources(idee: str, transport=None) -> list:
    """Extraits Wikipédia réels avec URL. Liste vide si rien de sourcé."""
    idee = str(idee or "").strip()[:160]
    if not idee:
        raise agents.ErreurStudio("Idée de documentaire requise.")
    if agents.sujet_exclu(idee):
        raise agents.ErreurStudio(
            "Sujet exclu par tes règles (pas de foot/pronostics/paris, "
            "pas de promesses de gains).")
    sources = []
    async with httpx.AsyncClient(timeout=25, follow_redirects=True,
                                 transport=transport) as client:
        for langue in ("fr", "en"):
            try:
                r = await client.get(
                    f"https://{langue}.wikipedia.org/w/api.php",
                    params={"action": "query", "generator": "search",
                            "gsrsearch": idee, "gsrlimit": 8,
                            "prop": "extracts", "explaintext": 1,
                            "exchars": 40000, "format": "json",
                            "formatversion": 2}, headers=_UA)
                if r.status_code != 200:
                    continue
                for page in (r.json().get("query", {}).get("pages", [])):
                    extrait = _nettoyer(page.get("extract") or "")
                    if len(extrait) < 240:
                        continue
                    sources.append({
                        "titre": page.get("title") or idee,
                        "url": (f"https://{langue}.wikipedia.org/wiki/"
                                + str(page.get("title") or "").replace(" ", "_")),
                        "langue": langue, "extrait": extrait[:40000],
                        "moteur": f"Wikipédia {langue.upper()}"})
            except Exception:
                continue
            if sources and sum(len(x["extrait"].split())
                               for x in sources) > 4000:
                break
    # Pertinence sujet verrouillé : écarter les articles voisins
    # dont ni le titre ni le début ne parlent du sujet imposé.
    cles = moteur_video.mots_cles_sujet(idee)
    if cles:
        pertinentes = [x for x in sources
                       if any(c in agents._sans_accents(
                           x["titre"] + " " + x["extrait"][:600])
                           for c in cles)]
        if pertinentes:
            sources = pertinentes
    return sources[:8]


async def rechercher_photos_archive(requete: str, nombre: int = 12,
                                    transport=None) -> list:
    """Photos libres uniquement : Wikimedia Commons (licence par fichier),
    Openverse CC0/BY, Pixabay/Pexels si clé gratuite au coffre."""
    requete = str(requete or "").strip()[:120]
    photos, vues = [], set()
    async with httpx.AsyncClient(timeout=25, follow_redirects=True,
                                 transport=transport) as client:
        try:
            r = await client.get(
                "https://commons.wikimedia.org/w/api.php",
                params={"action": "query", "generator": "search",
                        "gsrsearch": requete + " filetype:bitmap",
                        "gsrnamespace": 6, "gsrlimit": 24,
                        "prop": "imageinfo",
                        "iiprop": "url|extmetadata|size",
                        "iiurlwidth": 1600, "format": "json",
                        "formatversion": 2}, headers=_UA)
            if r.status_code == 200:
                for page in (r.json().get("query", {}).get("pages", [])):
                    info = (page.get("imageinfo") or [{}])[0]
                    meta = info.get("extmetadata") or {}
                    licence = _nettoyer(
                        (meta.get("LicenseShortName") or {}).get("value") or "")
                    url = info.get("thumburl") or info.get("url")
                    if not url or url in vues or not licence_autorisee(licence):
                        continue
                    if int(info.get("width") or 0) < 640:
                        continue
                    vues.add(url)
                    photos.append({
                        "source": "Wikimedia Commons",
                        "titre": _nettoyer(page.get("title") or ""),
                        "url": url, "page": info.get("descriptionurl") or "",
                        "licence": licence,
                        "licence_url": _nettoyer(
                            (meta.get("LicenseUrl") or {}).get("value") or ""),
                        "auteur": _nettoyer(
                            (meta.get("Artist") or {}).get("value") or "")[:200],
                        "attribution": ""})
        except Exception:
            pass
        if len(photos) < nombre:
            try:
                r = await client.get(
                    "https://api.openverse.org/v1/images/",
                    params={"q": requete, "license": "cc0,by",
                            "license_type": "commercial",
                            "page_size": 12}, headers=_UA)
                if r.status_code == 200:
                    for x in r.json().get("results", []):
                        licence = str(x.get("license") or "").upper()
                        url = x.get("url")
                        if not url or url in vues:
                            continue
                        if licence not in ("CC0", "BY", "PDM"):
                            continue
                        vues.add(url)
                        photos.append({
                            "source": "Openverse",
                            "titre": _nettoyer(x.get("title") or ""),
                            "url": url,
                            "page": x.get("foreign_landing_url") or "",
                            "licence": "CC0" if licence in ("CC0", "PDM")
                                       else "CC BY",
                            "licence_url": x.get("license_url") or "",
                            "auteur": _nettoyer(x.get("creator") or "")[:200],
                            "attribution": _nettoyer(x.get("attribution") or "")})
            except Exception:
                pass
        if len(photos) < nombre and agents._jeton("pixabay"):
            try:
                r = await client.get(
                    "https://pixabay.com/api/",
                    params={"key": agents._jeton("pixabay"), "q": requete,
                            "per_page": 12, "safesearch": "true",
                            "image_type": "photo"}, headers=_UA)
                if r.status_code == 200:
                    for x in r.json().get("hits", []):
                        url = x.get("largeImageURL")
                        if url and url not in vues:
                            vues.add(url)
                            photos.append({
                                "source": "Pixabay",
                                "titre": _nettoyer(x.get("tags") or ""),
                                "url": url, "page": x.get("pageURL") or "",
                                "licence": "Pixabay Content License",
                                "licence_url": "https://pixabay.com/service/license-summary/",
                                "auteur": _nettoyer(x.get("user") or ""),
                                "attribution": "Source : Pixabay"})
            except Exception:
                pass
        if len(photos) < nombre and agents._jeton("pexels"):
            try:
                r = await client.get(
                    "https://api.pexels.com/v1/search",
                    params={"query": requete, "per_page": 12},
                    headers={**_UA,
                             "Authorization": agents._jeton("pexels")})
                if r.status_code == 200:
                    for x in r.json().get("photos", []):
                        url = (x.get("src") or {}).get("large2x") \
                            or (x.get("src") or {}).get("large")
                        if url and url not in vues:
                            vues.add(url)
                            photos.append({
                                "source": "Pexels",
                                "titre": _nettoyer(x.get("alt") or ""),
                                "url": url, "page": x.get("url") or "",
                                "licence": "Pexels License",
                                "licence_url": "https://www.pexels.com/license/",
                                "auteur": _nettoyer(x.get("photographer") or ""),
                                "attribution": "Photo via Pexels"})
            except Exception:
                pass
    for p in photos:
        if not p["attribution"]:
            p["attribution"] = (f"{p['titre']} — {p['auteur'] or 'auteur inconnu'}"
                                f" ({p['licence']}) via {p['source']}")
    if not photos and transport is None:
        # Commons peut répondre « search too busy » : nouvel essai simplifié.
        mots = [m for m in requete.split() if len(m) > 3]
        if len(mots) > 2:
            return await rechercher_photos_archive(
                " ".join(mots[-2:]), nombre, transport=None)
    return photos[:nombre]


# ——— Script documentaire : scènes horodatées, habillage synchronisé ———

def _phrases(texte: str) -> list:
    texte = _nettoyer(texte)
    morceaux = re.split(r"(?<=[.!?…])\s+(?=[A-ZÀ-Þ0-9«])", texte)
    return [m.strip() for m in morceaux
            if 40 <= len(m.strip()) <= 420
            and not m.strip().lower().startswith(("voir aussi", "références"))]


def _habillage(texte: str) -> list:
    """Chiffres, dates et noms à faire apparaître quand la voix les dit.
    Position = fraction du texte où le mot apparaît (alignement voix)."""
    overlays, vus = [], set()
    for m in re.finditer(r"\b(1[0-9]{3}|20[0-9]{2})\b", texte):
        overlays.append({"texte": m.group(1), "type": "tampon_date",
                         "fraction": round(m.start() / max(1, len(texte)), 3)})
        vus.add(m.group(1))
    for m in re.finditer(r"\b\d[\d\s]*(?:,\d+)?\s?(?:millions?|milliards?|"
                         r"mètres?|km|ans|jours?|heures?|%|euros?|francs?)\b",
                         texte, flags=re.I):
        valeur = re.sub(r"\s+", " ", m.group(0)).strip()
        if valeur not in vus and len(overlays) < 4:
            overlays.append({"texte": valeur, "type": "chiffre",
                             "fraction": round(m.start() / max(1, len(texte)), 3)})
            vus.add(valeur)
    for m in re.finditer(r"\b(?:[A-ZÀ-Þ][a-zà-ÿ]+ ){1,2}[A-ZÀ-Þ][a-zà-ÿ]+\b",
                         texte):
        nom = m.group(0).strip()
        if nom not in vus and len(overlays) < 5 and m.start() > 0:
            overlays.append({"texte": nom, "type": "nom",
                             "fraction": round(m.start() / max(1, len(texte)), 3)})
            vus.add(nom)
    return sorted(overlays, key=lambda o: o["fraction"])[:4]


def construire_script(idee: str, sources: list, duree_min: float = 3,
                      ton: str = "documentaire", duree_secondes=None,
                      preset: str = None) -> dict:
    # Script 100 % sourcé dimensionné v6.13 : mots = durée cible x
    # débit mesuré de la voix, chapitres sourcés puis d'analyse
    # ancrés en boucle (plafonnés), sujet verrouillé vérifié.
    # Si la matière ne tient pas la durée, le script le dit avec
    # des chiffres et la production refuse (QC ±10 %) : jamais un
    # film court livré à la place de la durée demandée.
    cible = agents.resoudre_duree_cible(
        "youtube",
        duree_secondes if duree_secondes is not None
        else (round(float(duree_min or 3) * 60) if duree_min else None),
        preset)
    duree_cible_s = cible["secondes"]
    duree_min = duree_cible_s / 60
    if ton not in TONS:
        raise agents.ErreurStudio("Ton inconnu.")
    debit = agents.debit_voix()
    mots_cible = agents.voix_module.mots_pour_duree(
        duree_cible_s, debit["mots_min"])
    phrases = []
    for source in sources or []:
        for phrase in _phrases(source.get("extrait") or ""):
            phrases.append({"texte": phrase, "source_url": source["url"],
                            "source_titre": source["titre"]})
    if len(phrases) < 3:
        raise agents.ErreurStudio(
            "Pas assez de matière sourcée pour un documentaire honnête sur "
            f"« {idee} ». Essaie un angle plus documenté (personnage, "
            "événement, lieu, invention) : je n'inventerai pas les faits.",
            statut="sources_insuffisantes", http_status=422)
    cles = moteur_video.mots_cles_sujet(idee)
    pertinentes = [ph for ph in phrases
                   if any(c in agents._sans_accents(ph["texte"])
                          for c in cles)]
    if pertinentes and sum(agents.mots_narration(ph["texte"])
                           for ph in pertinentes) >= mots_cible * 0.6:
        phrases = pertinentes
    accroches = {
        "documentaire": f"Voici l'histoire vraie de {idee}.",
        "mystere": f"Ce que l'on sait de {idee} ne tient pas debout. "
                   "Reprenons les faits, un par un.",
        "histoire": f"Retour en arrière : {idee}, raconté par les archives.",
        "science": f"Comment expliquer {idee} ? Les faits, rien que les faits.",
        "true_crime": f"Affaire {idee} : voici ce que les archives "
                      "permettent d'affirmer, et seulement cela.",
    }
    conclusion = (" Les sources complètes sont dans la description. "
                  "Abonne-toi pour le prochain documentaire.")
    reserve_cadre = agents.mots_narration(accroches[ton]) + \
        agents.mots_narration(conclusion)
    choisies, mots_faits = [], 0
    for ph in phrases:
        if mots_faits >= mots_cible - reserve_cadre:
            break
        choisies.append(ph)
        mots_faits += agents.mots_narration(ph["texte"])
    phrases_reserve = [ph["texte"] for ph in phrases
                       if ph not in choisies][:40]
    # Complément en boucle : analyse ancrée, plafonnée à 45 %.
    textes_complement, mots_complement = [], 0
    deficit = mots_cible - reserve_cadre - mots_faits
    if deficit > mots_cible * 0.03:
        chapitres = agents.chapitres_complement(
            idee, [ph["texte"] for ph in choisies],
            min(deficit, int(mots_cible * 0.45)))
        textes_complement = [c["texte"] for c in chapitres]
        mots_complement = sum(agents.mots_narration(t)
                              for t in textes_complement)
    mots_script = reserve_cadre + mots_faits + mots_complement
    # Borne haute aussi : avant, conforme ne testait que le plancher
    # et un script trop long était annoncé conforme. Retirer
    # l'analyse puis les faits de fin (réserve), découper le dernier.
    while mots_script > mots_cible * 1.04 and textes_complement:
        retiree = textes_complement.pop()
        mots_complement -= agents.mots_narration(retiree)
        mots_script -= agents.mots_narration(retiree)
    while mots_script > mots_cible * 1.04 and len(choisies) > 1:
        retiree = choisies.pop()
        phrases_reserve.insert(0, retiree["texte"])
        mots_faits -= agents.mots_narration(retiree["texte"])
        mots_script -= agents.mots_narration(retiree["texte"])
    if mots_script > mots_cible * 1.04 and choisies:
        budget = max(0, int(mots_cible * 1.02) - reserve_cadre
                     - mots_complement)
        gardees, mots_gardes = [], 0
        for unite in agents.decouper_complement(choisies[0]["texte"]):
            if mots_gardes + agents.mots_narration(unite) > budget:
                phrases_reserve.insert(0, unite)
                continue
            gardees.append({**choisies[0], "texte": unite})
            mots_gardes += agents.mots_narration(unite)
        if not gardees and budget >= 10:
            mots_bloc = choisies[0]["texte"].split()
            gardees = [{**choisies[0],
                        "texte": " ".join(mots_bloc[:budget])}]
            mots_gardes = agents.mots_narration(gardees[0]["texte"])
            phrases_reserve.insert(0, " ".join(mots_bloc[budget:]))
        choisies = gardees
        mots_faits = mots_gardes
        mots_script = reserve_cadre + mots_faits + mots_complement
    # Ajustement fin après retrait : unités courtes de la réserve
    # sourcée jusqu'à 97 % de la cible sans la dépasser (retirer une
    # phrase entière peut faire passer sous le plancher -10 %).
    if mots_script < mots_cible * 0.97 and phrases_reserve:
        for phrase in list(phrases_reserve):
            for unite in agents.decouper_complement(phrase):
                if mots_script >= mots_cible * 0.97:
                    break
                if mots_script + agents.mots_narration(unite) \
                        > mots_cible * 1.04:
                    continue
                choisies.append({
                    "texte": unite,
                    "source_url": sources[0]["url"] if sources else "",
                    "source_titre": sources[0]["titre"] if sources else ""})
                mots_faits += agents.mots_narration(unite)
                mots_script += agents.mots_narration(unite)
            if mots_script >= mots_cible * 0.97:
                break
    conforme = (mots_cible * (1 - agents.TOLERANCE_DUREE)
                <= mots_script
                <= mots_cible * (1 + agents.TOLERANCE_DUREE))
    # Groupes de ~30 mots : scènes de 12-14 s, chapitres de ~50 s.
    urls_sources = [x["url"] for x in sources]
    unites = ([{"texte": accroches[ton], "sources": urls_sources}]
              + [{"texte": ph["texte"], "sources": [ph["source_url"]]}
                 for ph in choisies]
              + [{"texte": t, "sources": urls_sources, "analyse": True}
                 for t in textes_complement]
              + [{"texte": conclusion.strip(),
                  "sources": urls_sources}])
    groupes, courant, compte = [], [], 0
    for unite in unites:
        courant.append(unite)
        compte += agents.mots_narration(unite["texte"])
        if compte >= 30:
            groupes.append(courant)
            courant, compte = [], 0
    if courant:
        groupes.append(courant)
    scenes = []
    for i, groupe in enumerate(groupes):
        texte = " ".join(u["texte"] for u in groupe)
        duree = round(agents.mots_narration(texte)
                      / debit["mots_min"] * 60, 1)
        chapitre = i // 4 + 1
        scenes.append({
            "numero": i + 1,
            "titre": ("Ouverture" if i == 0 else
                      "Conclusion" if i == len(groupes) - 1 else
                      f"Chapitre {chapitre}"),
            "chapitre": chapitre, "titre_chapitre": f"Chapitre {chapitre}",
            "texte": texte, "duree": max(2.5, duree),
            "mots": agents.mots_narration(texte),
            "requete_photo": idee,
            "requetes_visuelles": moteur_video.requetes_visuelles(
                idee, texte),
            "habillage": _habillage(texte),
            "carte": i in (0, len(groupes) // 2) and len(groupes) > 3,
            "sources": sorted({url for u in groupe
                               for url in u["sources"]})})
    duree_estimee = round(mots_script / debit["mots_min"] * 60, 1)
    verification = agents.verifier_sujet(
        idee, idee[:80].capitalize(),
        [sc["texte"] for sc in scenes])
    return {
        "titre": (idee[:80].capitalize()), "idee": idee,
        "sujet_verrouille": idee, "ton": ton,
        "duree_demandee_min": duree_min,
        "duree_cible_secondes": duree_cible_s,
        "preset_duree": cible["preset"],
        "duree_estimee_secondes": duree_estimee,
        "duree_conforme": conforme,
        "mots_cible": mots_cible, "mots_script": mots_script,
        "mots_faits": mots_faits,
        "mots_complement_analyse": mots_complement,
        "debit_voix_mots_min": debit["mots_min"],
        "debit_voix_source": debit["source"],
        "chapitres": max((sc["chapitre"] for sc in scenes), default=1),
        "verification_sujet": verification,
        "phrases_reserve": phrases_reserve,
        "note_duree": (
            f"Cible {duree_cible_s} s : script de {mots_script} mots "
            f"au débit mesuré ({debit['mots_min']:.0f} mots/min), "
            f"durée estimée {duree_estimee:.0f} s, QC ±10 % bloquant."
            if conforme else
            f"MATIÈRE INSUFFISANTE pour {duree_cible_s} s : "
            f"{mots_faits} mots de faits + {mots_complement} mots "
            f"d'analyse = environ {duree_estimee:.0f} s honnêtes. "
            "La production refusera plutôt que livrer un film court : "
            "réduis la durée ou choisis un sujet plus documenté."),
        "scenes": scenes,
        "sources": [{"titre": x["titre"], "url": x["url"],
                     "moteur": x.get("moteur", "source")}
                    for x in sources],
        "origine": "script sourcé Wikipédia dimensionné sur la durée "
                   "cible (faits repris, analyse ancrée étiquetée, "
                   "aucun fait inventé)",
    }


# ——— Projets documentaires (état persistant, file de validation) ———

def _projets(etat: dict) -> list:
    return etat.setdefault("documentaires", [])


def _trouver_projet(etat: dict, projet_id: str) -> dict:
    for p in _projets(etat):
        if p.get("id") == projet_id:
            return p
    raise agents.ErreurStudio("Documentaire introuvable.", http_status=404)


async def creer_projet(idee: str, duree_min: float = 3, format_video: str = "vertical",
                       ton: str = "documentaire", plateforme: str = "youtube",
                       transport=None, duree_secondes=None,
                       preset=None, style_cinema=None,
                       mode_film=False) -> dict:
    style = agents.valider_style(style_cinema, mode_film)
    if format_video not in FORMATS:
        raise agents.ErreurStudio("Format : vertical ou horizontal.")
    if plateforme not in ("tiktok", "youtube"):
        raise agents.ErreurStudio("Plateforme inconnue.")
    idee = moteur_video.nettoyer_titre(idee)["sujet"]
    sources = await rechercher_sources(idee, transport=transport)
    script = construire_script(idee, sources, duree_min, ton,
                               duree_secondes=duree_secondes,
                               preset=preset)
    script.update(style)
    cles = {nom: agents._jeton(nom) for nom in ("pexels", "pixabay", "coverr")}
    recherche = await moteur_video.rechercher_visuels_reels(
        moteur_video.requetes_visuelles(idee),
        nombre=max(12, len(script["scenes"]) + 4),
        orientation="landscape" if format_video == "horizontal" else "portrait",
        cles=cles, transport=transport, sujet=idee)
    photos = recherche["visuels"]
    etat = agents.charger()
    projet = {
        "id": uuid.uuid4().hex[:12], "idee": str(idee)[:160],
        "sujet_verrouille": idee,
        "duree_cible_secondes": script["duree_cible_secondes"],
        "preset_duree": script["preset_duree"],
        "duree_min": script["duree_demandee_min"],
        "format": format_video, "ton": ton, **style,
        "plateforme": plateforme, "script": script, "photos": photos,
        "statut": "script_pret", "cree_le": agents._now().isoformat(),
        "video": None, "item_id": None, "voix_grave": False,
        "modifications": [],
        "note_photos": (f"{len(photos)} visuel(s) réel(s) licencié(s) "
                        "trouvé(s), licences journalisées." if photos else
                        "Aucun visuel réel licencié trouvé : la production "
                        "refusera les diapos texte. Ajoute une clé stock "
                        "gratuite ou change d'angle."),
        "notes_visuels": recherche["notes"],
    }
    _projets(etat).append(projet)
    etat["documentaires"] = _projets(etat)[-50:]
    agents._activite(etat, "cerveau", "documentaire préparé", projet["idee"])
    agents._journal(etat, "documentaire_cree",
                    f"{projet['idee']} · {duree_min} min · {format_video} · "
                    f"{len(script['scenes'])} scènes · {len(photos)} photos libres",
                    plateforme, projet["id"])
    agents.sauver(etat)
    return projet


def lister_projets() -> list:
    return list(reversed(_projets(agents.charger())[-20:]))


# ——— Modification en langage naturel (scènes concernées uniquement) ———

def modifier_projet(projet_id: str, demande: str) -> dict:
    demande = str(demande or "").strip()[:300]
    if not demande:
        raise agents.ErreurStudio("Dis-moi quoi changer.")
    etat = agents.charger()
    projet = _trouver_projet(etat, projet_id)
    texte = agents._sans_accents(demande)
    scenes = projet["script"]["scenes"]
    touchees, actions = [], []
    m = re.search(r"scene\s*(\d+)", texte)
    if "photo" in texte and m:
        n = int(m.group(1))
        if 1 <= n <= len(scenes):
            scenes[n - 1]["photo_a_remplacer"] = True
            scenes[n - 1]["requete_photo"] = projet["idee"] + " archive"
            touchees.append(n)
            actions.append(f"photo de la scène {n} à remplacer par une "
                           "autre archive libre au prochain rendu")
    if "intro" in texte and any(x in texte for x in
                                ("raccourci", "plus court", "coupe")):
        phrases = _phrases(scenes[0]["texte"])
        if len(phrases) > 1:
            scenes[0]["texte"] = " ".join(phrases[:max(1, len(phrases) - 1)])
            scenes[0]["duree"] = max(5.0, round(
                len(scenes[0]["texte"].split()) / MOTS_PAR_MINUTE * 60, 1))
            scenes[0]["habillage"] = _habillage(scenes[0]["texte"])
        touchees.append(1)
        actions.append("intro raccourcie")
    if "voix" in texte and ("grave" in texte or "basse" in texte):
        projet["voix_grave"] = True
        touchees = [s["numero"] for s in scenes]
        actions.append("voix plus grave au rendu (traitement local)")
    if "voix" in texte and ("aigue" in texte or "claire" in texte):
        projet["voix_grave"] = False
        touchees = [s["numero"] for s in scenes]
        actions.append("voix naturelle au rendu")
    if any(x in texte for x in ("plus court", "raccourci le film",
                                "raccourcis le film")) and "intro" not in texte:
        if len(scenes) > 3:
            retiree = scenes.pop(-2)
            touchees.append(retiree["numero"])
            actions.append("avant-dernière scène retirée, film raccourci")
    if not actions:
        actions.append("demande notée, aucune modification automatique "
                       "sûre reconnue : précise par exemple « raccourcis "
                       "l'intro », « change la photo de la scène 3 » ou "
                       "« voix plus grave »")
    projet["statut"] = "a_reproduire" if touchees else projet["statut"]
    projet["modifications"].append({
        "date": agents._now().isoformat(), "demande": demande,
        "actions": actions, "scenes_touchees": sorted(set(touchees))})
    agents._journal(etat, "documentaire_modifie",
                    "; ".join(actions), projet["plateforme"], projet_id)
    agents.sauver(etat)
    return {"projet": projet, "actions": actions,
            "scenes_touchees": sorted(set(touchees))}


# ——— Rendu cinématographique local (ffmpeg + PIL, aucun asset copié) ———

def _planche_locale(chemin: Path, titre: str, largeur: int, hauteur: int,
                    graine: int) -> None:
    """Planche dessinée localement quand aucune archive libre n'existe.
    Étiquetée reconstitution : jamais présentée comme une vraie archive."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception:
        # Pillow absent (ancien .venv) : planche ffmpeg lumineuse + texte.
        ffmpeg = agents.trouver_ffmpeg()
        if not ffmpeg:
            raise agents.ErreurStudio(
                "Ni Pillow ni ffmpeg pour dessiner l'image de la scène.")
        police = agents._police()
        filtre = "format=yuv420p"
        if police:
            texte_fichier = chemin.with_suffix(".txt")
            texte_fichier.write_text(
                titre[:90] + "\n\nReconstitution — pas une archive",
                encoding="utf-8")
            chemin_texte = str(texte_fichier).replace("\\", "/") \
                .replace(":", "\\:")
            filtre = (f"drawtext=fontfile='{police}':"
                      f"textfile='{chemin_texte}':fontcolor=white:"
                      "fontsize=54:line_spacing=16:x=(w-text_w)/2:"
                      "y=(h-text_h)/2:box=1:boxcolor=black@0.45:"
                      "boxborderw=28," + filtre)
        subprocess.run(
            [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
             "-f", "lavfi", "-i",
             f"color=c=0x4c1d95:s={largeur}x{hauteur}:r=1",
             "-frames:v", "1", "-vf", filtre, "-q:v", "3", str(chemin)],
            capture_output=True, timeout=60)
        if not chemin.exists() or chemin.stat().st_size < 1024:
            raise agents.ErreurStudio(
                "Impossible de générer l'image de repli de la scène.")
        return
    img = Image.new("RGB", (largeur, hauteur), (52, 28, 96))
    d = ImageDraw.Draw(img, "RGBA")
    for i in range(28):
        x = (graine * 137 + i * 211) % largeur
        y = (graine * 89 + i * 157) % hauteur
        r = 40 + (i * 37) % 220
        d.ellipse([x - r, y - r, x + r, y + r],
                  fill=(150 + i % 80, 70, 220, 42))
    for gx in range(0, largeur, 120):
        d.line([(gx, 0), (gx, hauteur)], fill=(120, 90, 220, 28))
    for gy in range(0, hauteur, 120):
        d.line([(0, gy), (largeur, gy)], fill=(120, 90, 220, 28))
    try:
        police = ImageFont.truetype(agents._police() or "", 54)
        petite = ImageFont.truetype(agents._police() or "", 34)
    except Exception:
        police = petite = ImageFont.load_default()
    mots, lignes, ligne = titre.split(), [], ""
    for mot in mots:
        if len(ligne + " " + mot) > 26:
            lignes.append(ligne); ligne = mot
        else:
            ligne = (ligne + " " + mot).strip()
    if ligne:
        lignes.append(ligne)
    y = hauteur // 2 - 40 * len(lignes)
    for ligne in lignes[:4]:
        d.text((largeur // 2, y), ligne, font=police, fill=(245, 240, 255),
               anchor="mm")
        y += 72
    d.text((largeur // 2, hauteur - 90),
           "Reconstitution dessinée localement — pas une archive",
           font=petite, fill=(200, 180, 255), anchor="mm")
    img.save(chemin, quality=90)


def _overlay_png(chemin: Path, texte: str, type_overlay: str,
                 largeur: int, hauteur: int) -> None:
    """Carte / tampon / chiffre / nom en PNG transparent original."""
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGBA", (largeur, hauteur), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    try:
        police = ImageFont.truetype(agents._police() or "",
                                    64 if type_overlay != "nom" else 46)
    except Exception:
        police = ImageFont.load_default()
    boite = d.textbbox((0, 0), texte, font=police)
    tw, th = boite[2] - boite[0], boite[3] - boite[1]
    if type_overlay == "tampon_date":
        x, y = largeur - tw - 110, 90
        d.rounded_rectangle([x - 34, y - 22, x + tw + 34, y + th + 30],
                            radius=14, outline=(255, 84, 112, 235), width=6)
        d.text((x, y), texte, font=police, fill=(255, 150, 170, 245))
    elif type_overlay == "chiffre":
        x, y = 80, int(hauteur * 0.16)
        d.rounded_rectangle([x - 30, y - 20, x + tw + 30, y + th + 28],
                            radius=18, fill=(8, 4, 24, 205),
                            outline=(25, 242, 230, 220), width=4)
        d.text((x, y), texte, font=police, fill=(160, 255, 248, 255))
    else:  # nom, lower-third documentaire
        x, y = 80, int(hauteur * 0.78)
        d.rectangle([x - 26, y - 16, x + tw + 26, y + th + 24],
                    fill=(8, 4, 24, 200))
        d.rectangle([x - 26, y - 16, x - 14, y + th + 24],
                    fill=(139, 92, 246, 255))
        d.text((x, y), texte, font=police, fill=(248, 246, 255, 255))
    img.save(chemin)


def _carte_png(chemin: Path, titre: str, largeur: int, hauteur: int) -> None:
    """Carte stylisée originale : grille, route, points — pas une vraie
    carte géographique, étiquetée comme illustration."""
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGBA", (largeur, hauteur), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    cw, ch = int(largeur * 0.52), int(hauteur * 0.34)
    x0, y0 = largeur - cw - 70, int(hauteur * 0.12)
    d.rounded_rectangle([x0, y0, x0 + cw, y0 + ch], radius=22,
                        fill=(10, 8, 28, 218), outline=(139, 92, 246, 230),
                        width=4)
    for gx in range(x0 + 40, x0 + cw, 56):
        d.line([(gx, y0 + 14), (gx, y0 + ch - 14)], fill=(110, 90, 200, 70))
    for gy in range(y0 + 40, y0 + ch, 56):
        d.line([(x0 + 14, gy), (x0 + cw - 14, gy)], fill=(110, 90, 200, 70))
    points = [(x0 + 50, y0 + ch - 60), (x0 + cw // 3, y0 + ch // 2),
              (x0 + cw // 2, y0 + ch - 90), (x0 + cw - 70, y0 + 70)]
    d.line(points, fill=(25, 242, 230, 255), width=6)
    for px, py in points:
        d.ellipse([px - 13, py - 13, px + 13, py + 13],
                  fill=(255, 46, 99, 255), outline=(255, 255, 255, 255),
                  width=3)
    try:
        police = ImageFont.truetype(agents._police() or "", 34)
    except Exception:
        police = ImageFont.load_default()
    d.text((x0 + 26, y0 + 18), "Carte illustrée · " + titre[:34],
           font=police, fill=(240, 236, 255, 255))
    img.save(chemin)


def _ass_documentaire(scenes: list, durees: list, largeur: int,
                      hauteur: int) -> str:
    taille = 52 if hauteur > largeur else 44
    lignes = ["[Script Info]", "ScriptType: v4.00+",
              f"PlayResX: {largeur}", f"PlayResY: {hauteur}", "",
              "[V4+ Styles]",
              "Format: Name, Fontname, Fontsize, PrimaryColour, "
              "OutlineColour, BackColour, Bold, Alignment, MarginL, "
              "MarginR, MarginV, Outline, Shadow",
              f"Style: Docu,Arial,{taille},&H00FFFFFF,&H00000000,"
              "&H99000000,-1,2,80,80,110,4,1", "", "[Events]",
              "Format: Layer, Start, End, Style, Text"]
    # Même synchro proportionnelle que la production classique.
    lignes.extend(agents._evenements_ass(scenes, durees, "Docu"))
    return "\n".join(lignes) + "\n"


async def _telecharger_photo(url: str, destination: Path,
                             transport=None) -> bool:
    """Télécharge, décode, convertit en vrai JPEG RGB et vérifie que
    l'image n'est ni minuscule ni quasi noire. Tout échec -> False, et
    l'appelant utilise la planche locale étiquetée (jamais un trou)."""
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=True,
                                     transport=transport) as client:
            r = await client.get(url, headers=_UA)
            if r.status_code != 200 or len(r.content) < 8000:
                return False
            brut = destination.with_suffix(".brut")
            brut.write_bytes(r.content)
        from PIL import Image
        with Image.open(brut) as img:
            img.load()
            if img.width < 320 or img.height < 320:
                return False
            rgb = img.convert("RGB")
            apercu = rgb.resize((64, 64)).convert("L")
            stats = agents._stats_pixels(apercu.tobytes())
            if not (stats["moyenne"] >= 22 or stats["ecart_type"] >= 18
                    or stats["part_claire"] >= 0.02):
                return False
            rgb.save(destination, "JPEG", quality=92)
        brut.unlink(missing_ok=True)
        return destination.exists() and destination.stat().st_size > 8000
    except Exception:
        return False


async def _executer(args: list) -> tuple:
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    _, err = await proc.communicate()
    return proc.returncode, err.decode(errors="ignore")


async def _produire_documentaire_interne(projet_id: str, largeur: int = None,
                                hauteur: int = None,
                                transport=None) -> dict:
    etat = agents.charger()
    projet = _trouver_projet(etat, projet_id)
    ffmpeg = agents.trouver_ffmpeg()
    if not ffmpeg:
        raise agents.ErreurStudio(
            "ffmpeg introuvable : installe-le gratuitement "
            "(python3 -m pip install --user imageio-ffmpeg).",
            statut="not_configured", http_status=503)
    caps = agents.capacites_ffmpeg(ffmpeg)
    codec = caps.get("codec_retenu") or "mpeg4"
    L, H = FORMATS[projet["format"]]
    L, H = largeur or L, hauteur or H
    sortie = agents.dossier() / "documentaires" / projet_id
    sortie.mkdir(parents=True, exist_ok=True)
    scenes = projet["script"]["scenes"]
    photos = list(projet.get("photos") or [])
    agents._activite(etat, "cerveau", "rendu documentaire", projet["idee"])
    projet.pop("erreur_production", None)
    agents.sauver(etat)
    replis = []
    # Sujet verrouillé + durée cible v6.13, avant montage.
    sujet_verrouille = projet.get("sujet_verrouille") or projet["idee"]
    duree_cible_s = projet.get("duree_cible_secondes") or \
        projet["script"].get("duree_cible_secondes")
    verification = agents.verifier_sujet(
        sujet_verrouille, projet["script"].get("titre", ""),
        [sc["texte"] for sc in scenes])
    if not verification["ok"]:
        raise agents.ErreurStudio(
            "Production refusée, dérive du sujet imposé : "
            + verification["message"],
            statut="derive_sujet", http_status=422)
    if duree_cible_s:
        debit = agents.debit_voix()["mots_min"]
        reserve = list(projet["script"].get("phrases_reserve") or [])

        def estimee():
            return sum(agents.mots_narration(sc["texte"])
                       for sc in scenes) / debit * 60
        if duree_cible_s - estimee() > duree_cible_s * 0.45 \
                and not reserve:
            raise agents.ErreurStudio(
                f"Production refusée avant montage : script d'environ "
                f"{estimee():.0f} s pour {int(duree_cible_s)} s "
                "demandées, sans matière de complément. "
                + projet["script"].get("note_duree", ""),
                statut="duree_hors_tolerance", http_status=422)
        garde = 0
        unites_reserve = []
        while estimee() < duree_cible_s * 0.95 and garde < 120:
            garde += 1
            if not unites_reserve:
                if reserve:
                    unites_reserve = agents.decouper_complement(
                        reserve.pop(0))
                else:
                    unites_reserve = agents.decouper_complement(
                        agents.chapitres_complement(
                            sujet_verrouille,
                            [sc["texte"] for sc in scenes],
                            90, depart=garde)[0]["texte"])
            texte = unites_reserve.pop(0)
            nouvelle = agents._scenes_depuis_textes(
                [texte], duree_cible_s, sujet_verrouille)[0]
            nouvelle.update({
                "numero": len(scenes), "titre": "Complément durée",
                "requete_photo": sujet_verrouille,
                "habillage": _habillage(texte), "carte": False,
                "sources": []})
            scenes.insert(max(0, len(scenes) - 1), nouvelle)
            replis.append(
                "complément automatique durée ajouté (prévision "
                f"{estimee():.0f} s / {int(duree_cible_s)} s)")
        while estimee() > duree_cible_s * 1.08 and len(scenes) > 2:
            scenes.pop(len(scenes) - 2)
            replis.append("scène retirée automatiquement (trop longue "
                          f"pour la cible {int(duree_cible_s)} s)")
        for i, sc in enumerate(scenes):
            sc["numero"] = i + 1
        projet["script"]["scenes"] = scenes
    # Plans mixtes par scène : Agnes forts + stock Pixabay/Pexels +
    # archives en secours, pertinence sujet (même moteur que le
    # cycle classique). Repli pool photos si le moteur échoue.
    assignes, composition_visuels = None, {}
    try:
        pseudo = {"id": projet_id, "sujet": sujet_verrouille,
                  "script": {**projet["script"],
                             "sujet_verrouille": sujet_verrouille,
                             "sujet_propre": sujet_verrouille},
                  "style_cinema": projet.get("style_cinema"),
                  "mode_film": projet.get("mode_film")}
        visuels = await agents._visuels_pour_scenes(
            pseudo, scenes,
            "landscape" if projet["format"] == "horizontal"
            else "portrait", transport=transport)
        assignes = visuels["assignes"]
        composition_visuels = visuels.get("composition") or {}
        replis.extend(visuels["notes"])
    except Exception as exc:
        # Le refus QC vraie vidéo (>20 % de photos) est bloquant :
        # avant, il était avalé ici et le pool d'archives photo
        # produisait quand même un film 100 % photos « prêt ».
        if getattr(exc, "statut", "") == "qc_vraie_video":
            raise
        replis.append("plans mixtes indisponibles, pool d'archives "
                      f"utilisé : {exc}")

    segments, voix_liste, durees, credits = [], [], [], []
    cadrages = []
    for i, scene in enumerate(scenes):
        voix = sortie / f"voix_{i:03d}.wav"
        info_voix = await agents._synthese_vocale(scene["texte"], voix)
        # Même garde que la production classique : WAV TTS silencieux
        # refusé avant montage, raison exacte (pas de film muet prêt).
        if info_voix["ok"]:
            validation = agents.valider_wav_voix(voix)
            info_voix = {**info_voix, "validation": validation}
            if not validation["ok"]:
                raise agents.ErreurStudio(
                    f"Voix de la scène {i + 1} refusée avant montage : "
                    f"{validation['raison']} (moteur : "
                    f"{info_voix.get('moteur', '?')}). Clique "
                    "« Tester l'audio » dans 🎙 Voix pour le diagnostic, "
                    "puis réessaie la production.",
                    statut="voix_inaudible", http_status=422)
        elif not any("voix absente" in r for r in replis):
            replis.append(
                "voix absente/inaudible sur ce Mac : musique seule "
                "normalisée, narration à réparer dans 🎙 Voix "
                f"({info_voix.get('moteur', '')})")
        duree_voix = agents._duree_audio(ffmpeg, voix) if info_voix["ok"] else 0
        duree = max(2.5, duree_voix + 0.3) if duree_voix else \
            max(2.5, float(scene["duree"]))
        durees.append(round(duree, 2))
        voix_liste.append((voix if info_voix["ok"] else None, duree,
                           info_voix))
        # Visuel RÉEL licencié obligatoire : vidéo stock en lecture ou
        # photo d'archive en Ken Burns. Aucune planche texte en visuel
        # principal ; sans visuel réel, échec honnête.
        media = None
        chemin_visuel = None
        if assignes and assignes[i] is not None:
            media = assignes[i]
            chemin_visuel = Path(media["chemin_local"])
            if not chemin_visuel.exists():
                media, chemin_visuel = None, None
        candidats = []
        if scene.get("visuel_local"):
            candidats.append({**(scene.get("visuel") or {}),
                              "type": (scene.get("visuel") or {}).get("type", "image"),
                              "chemin_local": scene["visuel_local"],
                              "source": (scene.get("visuel") or {}).get(
                                  "source", "bibliothèque locale"),
                              "licence": (scene.get("visuel") or {}).get(
                                  "licence", "à vérifier"),
                              "attribution": (scene.get("visuel") or {}).get(
                                  "attribution", "Visuel local fourni")})
        if photos and media is None:
            candidats.append(photos[i % len(photos)])
            candidats.extend(photos)
        vus_candidats = set()
        for candidat in candidats:
            cle_c = candidat.get("chemin_local") or candidat.get("url")
            if not cle_c or cle_c in vus_candidats:
                continue
            vus_candidats.add(cle_c)
            if candidat.get("chemin_local") and Path(candidat["chemin_local"]).exists():
                media, chemin_visuel = candidat, Path(candidat["chemin_local"])
                break
            if candidat.get("url"):
                ext = ".mp4" if candidat.get("type") == "video" else ".jpg"
                destination = sortie / f"visuel_{i:03d}{ext}"
                resultat = await moteur_video.telecharger_visuel(
                    candidat, destination, transport=transport)
                if resultat["ok"]:
                    media, chemin_visuel = candidat, destination
                    break
                replis.append(f"scène {i + 1} : visuel refusé "
                              f"({candidat.get('source')}) {resultat['erreur']}")
        if media is None or chemin_visuel is None:
            raise agents.ErreurStudio(
                f"Aucun visuel réel licencié pour la scène {i + 1} : je "
                "refuse les diapos texte. Ajoute une clé stock gratuite "
                "(Pexels/Pixabay/Coverr) ou un sujet mieux documenté.",
                statut="visuels_introuvables", http_status=422,
                detail_technique="\n".join(replis))
        credits.append({**media, "scene": scene["numero"]})
        scene["photo_utilisee"] = {k: media.get(k) for k in
                                   ("source", "type", "titre", "licence",
                                    "auteur", "page", "attribution")}
        scene.pop("photo_a_remplacer", None)
        # Habillage synchronisé : overlays PNG temporisés sur la voix.
        entrees_overlay, filtres_overlay = [], []
        for j, ov in enumerate(scene.get("habillage") or []):
            png = sortie / f"overlay_{i:03d}_{j}.png"
            try:
                _overlay_png(png, ov["texte"], ov["type"], L, H)
            except Exception:
                replis.append(f"scène {i + 1} : habillage ignoré "
                              "(Pillow absent), visuel conservé")
                continue
            debut = round(duree * float(ov.get("fraction") or 0), 2)
            fin = round(min(duree, debut + 3.2), 2)
            entrees_overlay.append(png)
            filtres_overlay.append((len(entrees_overlay), debut, fin))
        if scene.get("carte"):
            png = sortie / f"carte_{i:03d}.png"
            try:
                _carte_png(png, projet["idee"], L, H)
                entrees_overlay.append(png)
                filtres_overlay.append((len(entrees_overlay), 0.6,
                                        round(min(duree, 5.5), 2)))
            except Exception:
                replis.append(f"scène {i + 1} : carte ignorée "
                              "(Pillow absent), visuel conservé")
        analyse_cadrage = cadrage.analyser_visuel(
            {**media, "chemin_local": str(chemin_visuel)}, L, H)
        cadrages.append({"scene": i + 1, **analyse_cadrage})
        base = agents._filtre_visuel_reel(
            {**media, "chemin_local": str(chemin_visuel)},
            L, H, duree, i, caps, analyse_cadrage)
        entrees_visuel = (["-stream_loop", "-1", "-i", str(chemin_visuel)]
                          if media.get("type") == "video"
                          else ["-loop", "1", "-i", str(chemin_visuel)])
        args = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                *entrees_visuel]
        for png in entrees_overlay:
            args += ["-loop", "1", "-i", str(png)]
        if filtres_overlay:
            chaine = base[:-3] + "[v0]"  # graphe cadrage [0:v]…[v]
            courant = "v0"
            for k, (idx, debut, fin) in enumerate(filtres_overlay):
                suivant = f"v{k + 1}"
                chaine += (f";[{courant}][{idx}:v]overlay=0:0:"
                           f"enable='between(t,{debut},{fin})'[{suivant}]")
                courant = suivant
            args += ["-filter_complex", chaine, "-map", f"[{courant}]"]
        else:
            args += ["-filter_complex", base, "-map", "[v]"]
        seg = sortie / f"seg_{i:03d}.mp4"
        args += ["-an", *agents._params_codec(codec), "-pix_fmt", "yuv420p",
                 "-t", str(duree), str(seg)]
        tentatives = [("visuel réel + mouvement + habillage", args),
                      ("visuel réel cadré fixe (repli)",
                       [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                        *entrees_visuel,
                        "-filter_complex",
                        cadrage.graphe_cadrage(
                            {**media, "chemin_local": str(chemin_visuel)},
                            L, H, duree, i, {k: False for k in caps},
                            analyse_cadrage),
                        "-map", "[v]",
                        "-an", *agents._params_codec(codec),
                        "-pix_fmt", "yuv420p",
                        "-t", str(duree), str(seg)])]
        erreurs = []
        for nom_tentative, args_tentative in tentatives:
            code, err = await _executer(args_tentative)
            if code != 0 or not seg.exists():
                erreurs.append(f"{nom_tentative} : " + err[-800:])
                continue
            controle = agents.inspecter_video(
                ffmpeg, seg, L, H, exiger_audio=False)
            if controle["ok"]:
                if "repli" in nom_tentative:
                    replis.append(f"scène {i + 1} : {nom_tentative}")
                break
            erreurs.append(f"{nom_tentative} : QC refusé ("
                           + " ; ".join(controle["problemes"]) + ")")
        else:
            raise agents.ErreurStudio(
                f"La scène {i + 1} du documentaire n'a pas pu être "
                "montée avec son visuel réel. Envoie le détail technique "
                "ci-dessous.",
                detail_technique="\n\n".join(erreurs))
        segments.append(seg)

    # Vidéo muette assemblée, puis voix + musique + SFX synthétisés.
    liste = sortie / "liste.txt"
    liste.write_text("".join(f"file '{s.name}'\n" for s in segments),
                     encoding="utf-8")
    muet = sortie / "muet.mp4"
    code, err = await _executer(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
         "-f", "concat", "-safe", "0", "-i", str(liste),
         "-c", "copy", str(muet)])
    if code != 0:
        raise agents.ErreurStudio("Assemblage échoué : " + err[:300])
    duree_totale = round(sum(durees), 2)
    # Piste voix : concat avec silences d'appoint, grave si demandé.
    voix_args, voix_filtres, voix_labels = [], [], []
    for i, (voix, duree, _info) in enumerate(voix_liste):
        if voix:
            voix_args += ["-i", str(voix)]
            # aresample d'abord : asetrate suppose 44,1 kHz en entrée,
            # or Kokoro écrit du 24 kHz (durée/hauteur faussées sinon).
            grave = ("aresample=44100,asetrate=44100*0.92,"
                     "aresample=44100,atempo=1.087,"
                     if projet.get("voix_grave") else "")
            grave += "highpass=f=70" + (
                ",deesser=i=0.4" if caps.get("deesser") else "") + ","
            voix_filtres.append(
                f"[{len(voix_labels)+1}:a]{grave}apad=whole_dur={duree},"
                f"atrim=0:{duree},aresample=44100[a{i}]")
        else:
            voix_args += ["-f", "lavfi", "-t", str(duree), "-i",
                          "anullsrc=channel_layout=stereo:sample_rate=44100"]
            voix_filtres.append(f"[{len(voix_labels)+1}:a]aresample=44100[a{i}]")
        voix_labels.append(f"[a{i}]")
    # Musique originale synthétisée (nappe d'accords lente) + whoosh SFX
    # aux transitions : aucun échantillon, aucun droit à payer.
    transitions, cumul = [], 0.0
    for d in durees[:-1]:
        cumul += d
        transitions.append(round(cumul, 2))
    film = sortie / "documentaire.mp4"
    ass = sortie / "documentaire.ass"
    ass.write_text(_ass_documentaire(scenes, durees, L, H), encoding="utf-8")
    chemin_ass = str(ass).replace("\\", "/").replace(":", "\\:")
    sfx_filtres, sfx_labels = [], []
    for k, instant in enumerate(transitions):
        sfx_filtres.append(
            f"[{len(voix_labels)+2}:a]atrim=0:0.7,asetpts=PTS-STARTPTS,"
            f"highpass=f=400,lowpass=f=3800,volume=0.10,"
            f"afade=t=in:st=0:d=0.25,afade=t=out:st=0.4:d=0.3,"
            f"adelay={int(instant*1000)}|{int(instant*1000)}[sfx{k}]")
        sfx_labels.append(f"[sfx{k}]")
    # Normalisation du mix final entier (-16 LUFS), comme la
    # production classique : avant, le documentaire n'avait aucun
    # loudnorm (voix brute souvent très faible, musique à ~-38 dB).
    normalisation, note_norm = agents.filtre_normalisation(caps)
    if note_norm:
        replis.append(note_norm)
    if caps.get("sidechaincompress"):
        filtre_audio = ";".join(voix_filtres) + ";" + \
            "".join(voix_labels) + \
            f"concat=n={len(voix_labels)}:v=0:a=1[voix];" \
            f"[{len(voix_labels)+1}:a]volume=0.16[nappe];" \
            "[voix]asplit=2[voix_sc][voix_mix];" \
            "[nappe][voix_sc]sidechaincompress=threshold=0.02:ratio=8:" \
            "attack=80:release=600[duck];" + \
            (";".join(sfx_filtres) + ";" if sfx_filtres else "") + \
            "[duck][voix_mix]" + "".join(sfx_labels) + \
            f"amix=inputs={2+len(sfx_labels)}:duration=first:" \
            f"normalize=0[amixout];[amixout]{normalisation}[aout]"
    else:
        filtre_audio = ";".join(voix_filtres) + ";" + \
            "".join(voix_labels) + \
            f"concat=n={len(voix_labels)}:v=0:a=1[voix];" \
            f"[{len(voix_labels)+1}:a]volume=0.08[nappe];" + \
            (";".join(sfx_filtres) + ";" if sfx_filtres else "") + \
            "[voix][nappe]" + "".join(sfx_labels) + \
            f"amix=inputs={2+len(sfx_labels)}:duration=first:" \
            f"normalize=0[amixout];[amixout]{normalisation}[aout]"
    args = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(muet)] + voix_args + \
           ["-f", "lavfi", "-i",
            f"aevalsrc='0.10*sin(2*PI*110*t)+0.07*sin(2*PI*164.81*t)+"
            f"0.05*sin(2*PI*220*t)':s=44100:d={duree_totale}",
            "-f", "lavfi", "-i",
            f"anoisesrc=color=pink:sample_rate=44100:duration={duree_totale}",
            "-filter_complex",
            f"[0:v]subtitles='{chemin_ass}',format=yuv420p[v];" + filtre_audio,
            "-map", "[v]", "-map", "[aout]",
            *agents._params_codec(codec), *agents.params_audio_final(),
            "-t", str(duree_totale),
            "-movflags", "+faststart", str(film)]
    sous_titres_brules = True
    if not caps.get("subtitles"):
        args[args.index("-filter_complex") + 1] = \
            "[0:v]format=yuv420p[v];" + filtre_audio
        sous_titres_brules = False
        replis.append("filtre subtitles absent de ce ffmpeg : image "
                      "conservée, fichier SRT fourni")
    code, err = await _executer(args)
    if code != 0 or not film.exists():
        # Repli sans sous-titres brûlés si le filtre subtitles est absent
        # ou sans police : l'image du film reste, le SRT est fourni.
        sous_titres_brules = False
        replis.append("sous-titres brûlés indisponibles sur ce ffmpeg : "
                      "image conservée, fichier SRT fourni")
        args[args.index("-filter_complex") + 1] = \
            "[0:v]format=yuv420p[v];" + filtre_audio
        code, err = await _executer(args)
    if code != 0 or not film.exists():
        # Repli audio simplifié : voix seule, image du film conservée.
        replis.append("mixage musique/SFX simplifié : voix + image")
        filtre_simple = ";".join(voix_filtres) + ";" + \
            "".join(voix_labels) + \
            f"concat=n={len(voix_labels)}:v=0:a=1[voixseule];" \
            f"[voixseule]{normalisation}[aout]"
        args[args.index("-filter_complex") + 1] = \
            "[0:v]format=yuv420p[v];" + filtre_simple
        code, err = await _executer(args)
        if code != 0 or not film.exists():
            raise agents.ErreurStudio(
                "Mixage final échoué, aucune vidéo présentée comme "
                "prête. Envoie le détail technique ci-dessous.",
                detail_technique=err[-2000:])
    # SRT, crédits, miniature documentaire.
    srt, t = [], 0.0
    for i, scene in enumerate(scenes):
        debut, fin = t, t + durees[i]
        def horloge(s):
            return (f"{int(s // 3600):02d}:{int(s % 3600 // 60):02d}:"
                    f"{int(s % 60):02d},{int((s % 1) * 1000):03d}")
        srt.append(f"{i + 1}\n{horloge(debut)} --> {horloge(fin)}\n"
                   f"{scene['texte']}\n")
        t = fin
    (sortie / "documentaire.srt").write_text("\n".join(srt), encoding="utf-8")
    credits_texte = ["Crédits et licences — " + projet["script"]["titre"], ""]
    for c in credits:
        credits_texte.append(
            f"Scène {c.get('scene')} : {c.get('attribution') or c.get('titre')}"
            f" · licence {c.get('licence')} · {c.get('page') or c.get('source')}")
    credits_texte += ["", "Sources des faits :"] + [
        f"- {s['titre']} : {s['url']}"
        for s in projet["script"].get("sources", [])]
    credits_texte.append("Musique et effets : synthétisés localement, "
                         "originaux. Contenu généré avec IA.")
    (sortie / "credits.md").write_text("\n".join(credits_texte),
                                       encoding="utf-8")
    miniature = sortie / "miniature.jpg"
    await _executer([ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                     "-ss", "1.5", "-i", str(film), "-frames:v", "1",
                     "-q:v", "3", str(miniature)])
    if not miniature.exists():
        await _executer([ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                         "-ss", "0.5", "-i", str(film), "-frames:v", "1",
                         "-q:v", "3", str(miniature)])
    # QC FINAL BLOQUANT : piste vidéo, dimensions, image visible,
    # audio audible ET durée à ±10 % de la cible demandée.
    agents.calibrer_debit_voix([v[2] for v in voix_liste])
    controle = agents.inspecter_video(
        ffmpeg, film, L, H, duree_cible_secondes=duree_cible_s)
    if not controle["ok"]:
        raise agents.ErreurStudio(
            "Contrôle qualité refusé, le documentaire n'est pas "
            "présenté comme prêt : "
            + " ; ".join(controle["problemes"])
            + ". Réessaie la production : le débit de la voix vient "
              "d'être calibré sur cette mesure.",
            statut="qc_refuse", http_status=422)
    voix_ok = bool(voix_liste and all(v[2]["ok"] for v in voix_liste))
    voix_publiable = bool(voix_liste and all(
        v[2].get("publiable") for v in voix_liste))
    if not composition_visuels:
        composition_visuels = agents.composition_qc(credits)
    qc = {"fichier_present": film.exists(),
          "taille_octets": film.stat().st_size if film.exists() else 0,
          "format": f"{L}x{H}", "duree_secondes": duree_totale,
          "scenes": len(scenes), "ken_burns": True,
          "visuels_reels": len(credits),
          "types_visuels": sorted({c.get("type") for c in credits}),
          "sources_visuels": sorted({c.get("source") for c in credits}),
          "habillage_synchronise": any(s.get("habillage") for s in scenes),
          "piste_video": controle["piste_video"],
          "piste_audio": controle["piste_audio"],
          "audio_audible": controle.get("audio_audible", False),
          "volume_moyen_db": controle.get("volume_moyen_db"),
          "volume_max_db": controle.get("volume_max_db"),
          "codec_audio": controle.get("codec_audio"),
          "frequence_audio": controle.get("frequence_audio"),
          "canaux_audio": controle.get("canaux_audio"),
          "image_visible": controle["image_visible"],
          "echantillons_pixels": controle["echantillons"],
          "duree_reelle": controle["duree_reelle"],
          "duree_cible_secondes": controle.get("duree_cible_secondes"),
          "duree_ecart_pct": controle.get("duree_ecart_pct"),
          "duree_conforme": controle.get("duree_conforme"),
          "composition_visuels": composition_visuels,
          "verification_sujet": verification,
          "replis": replis,
          "sous_titres_brules": sous_titres_brules,
          "sous_titres_srt": True,
          "miniature": miniature.exists(), "voix_ok": voix_ok,
          "voix_publiable": voix_publiable,
          "audio": ("voix fr-FR locale + musique synthétisée duckée"
                    if voix_ok else
                    "voix locale absente : installe Kokoro dans le menu 🎙 Voix"),
          "licences_journalisees": len(credits),
          "cadrages": cadrages,
          "qc_cadrage": cadrage.qc_cadrage(cadrages),
          "voix_moteur": (voix_liste[0][2].get("moteur")
                          if voix_liste else ""),
          "ok": bool(controle["ok"] and miniature.exists()
                     and len(credits) >= 1
                     and voix_ok and voix_publiable
                     and agents.composition_qc(credits)["ok"]
                     and cadrage.qc_cadrage(cadrages)["ok"])}
    if not qc["ok"]:
        raisons = list(controle.get("problemes") or [])
        if not voix_ok:
            raisons.append("narration absente ou inaudible")
        elif not voix_publiable:
            raisons.append("voix non publiable (licence)")
        comp = agents.composition_qc(credits)
        if not comp["ok"]:
            raisons.append(comp["probleme"])
        if not miniature.exists():
            raisons.append("miniature absente")
        raisons.extend(cadrage.qc_cadrage(cadrages)["problemes"])
        raise agents.ErreurStudio(
            "Contrôle qualité refusé, le documentaire n'est pas "
            "présenté comme prêt : " + " ; ".join(raisons),
            statut="qc_refuse", http_status=422)
    # Entrée dans la file de validation existante (jamais publié d'office).
    description = (
        projet["script"]["titre"] + "\n\nDocumentaire original généré par "
        "les agents STUDIO-IA de Wallas. Contenu IA étiqueté selon les "
        "règles de la plateforme.\n\n" + "\n".join(credits_texte))
    script_file = {
        "titre": projet["script"]["titre"],
        "accroche": scenes[0]["texte"][:200] if scenes else "",
        "description": description[:4500],
        "hashtags": ["#documentaire", "#histoire", "#archives"]
                    + (["#shorts"] if projet["plateforme"] == "youtube"
                       else ["#pourtoi"]),
        "duree_secondes": int(duree_totale),
        "duree_cible_secondes": duree_cible_s,
        "sujet_verrouille": sujet_verrouille,
        "plateforme": projet["plateforme"],
        "origine": "documentaire cinématographique STUDIO-IA v6.13",
        "scenes": [{"titre": s["titre"], "texte": s["texte"],
                    "duree": durees[i]} for i, s in enumerate(scenes)],
        "etiquette_ia": "Contenu généré avec IA — à étiqueter selon les "
                        "règles TikTok/YouTube.",
    }
    item = agents.ajouter(script_file, projet["idee"], projet["plateforme"],
                          source={"documentaire_id": projet_id})
    etat = agents.charger()
    projet = _trouver_projet(etat, projet_id)
    projet.pop("erreur_production", None)
    projet["statut"] = "en_validation"
    projet["item_id"] = item["id"]
    projet["video"] = {"chemin": str(film), "qc": qc,
                       "srt": str(sortie / "documentaire.srt"),
                       "credits": str(sortie / "credits.md"),
                       "miniature": str(miniature) if miniature.exists()
                                    else None,
                       "produit_le": agents._now().isoformat()}
    for item_file in etat["file"]:
        if item_file.get("id") == item["id"]:
            item_file["video"] = {"chemin": str(film), "qc": qc,
                                  "srt": str(sortie / "documentaire.srt"),
                                  "miniature": str(miniature)
                                               if miniature.exists() else None,
                                  "produit_le": projet["video"]["produit_le"]}
    agents._activite(etat, "cerveau", "documentaire prêt à valider",
                     projet["idee"])
    agents._journal(etat, "documentaire_produit",
                    f"{projet['idee']} · {duree_totale:.0f} s · {L}x{H} · "
                    f"{len(credits)} licences journalisées",
                    projet["plateforme"], projet_id)
    agents.sauver(etat)
    return projet


async def produire_documentaire(projet_id: str, largeur: int = None,
                                hauteur: int = None,
                                transport=None) -> dict:
    """Erreur persistée et lisible dans la page, bouton réessayer :
    jamais un film sans image présenté comme prêt."""
    try:
        return await _produire_documentaire_interne(
            projet_id, largeur, hauteur, transport=transport)
    except Exception as exc:
        message = agents._masquer(str(exc))[:500] or \
            "Production du documentaire échouée."
        try:
            etat = agents.charger()
            projet = _trouver_projet(etat, projet_id)
            projet["statut"] = "echec"
            projet["video"] = None
            projet["erreur_production"] = {
                "message": message,
                "date": agents._now().isoformat(),
                "detail_technique": agents._masquer(
                    getattr(exc, "detail_technique", ""))[:4000]}
            agents._journal(etat, "documentaire_echec", message,
                            projet.get("plateforme", ""), projet_id)
            agents.sauver(etat)
        except Exception:
            pass
        if isinstance(exc, agents.ErreurStudio):
            raise
        raise agents.ErreurStudio(
            "Production du documentaire échouée : " + message)


async def programmer_documentaire(idee: str = "", duree_min: float = 3,
                                  format_video: str = "vertical",
                                  ton: str = "documentaire",
                                  plateforme: str = "youtube",
                                  produire: bool = True,
                                  transport=None, duree_secondes=None,
                                  preset=None, style_cinema=None,
                                  mode_film=False) -> dict:
    """Le Cerveau programme un documentaire : idée de Wallas, ou sujet
    choisi dans les signaux réels de la veille si aucune idée n'est donnée."""
    if not str(idee or "").strip():
        signaux = await agents.veille_signaux()
        choix = agents.choisir_sujet(signaux)
        if not choix:
            raise agents.ErreurStudio(
                "Aucun sujet documentable dans les signaux du moment : "
                "donne-moi une idée, je n'inventerai pas le sujet.",
                statut="sources_insuffisantes", http_status=422)
        idee = choix["sujet"]
    projet = await creer_projet(idee, duree_min, format_video, ton,
                                plateforme, transport=transport,
                                duree_secondes=duree_secondes,
                                preset=preset,
                                style_cinema=style_cinema,
                                mode_film=mode_film)
    if produire:
        projet = await produire_documentaire(projet["id"],
                                             transport=transport)
    return projet
