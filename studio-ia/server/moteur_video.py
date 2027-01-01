"""STUDIO-IA v6.18 — moteur vraie vidéo : visuels réels licenciés.

Refonte après la preuve Mac du 2026-12-30 (diapos de texte, titre RSS
brut avec nom de source, aucune vraie image). Principes :

- chaque scène reçoit un visuel RÉEL (vidéo stock en lecture ou photo
  d'archive libre animée en Ken Burns), jamais une diapo texte comme
  visuel principal ;
- licences vérifiées par média et journalisées (auteur, licence, URL,
  attribution) ; NC/ND/fair-use/sans licence refusés ;
- sources gratuites : Pexels/Pixabay/Coverr si clés gratuites au coffre,
  sinon Wikimedia Commons + images des articles Wikipédia (licence par
  fichier), Openverse CC0/BY, Library of Congress (droits par item),
  Internet Archive (domaine public / CC BY uniquement, licence déclarée
  par l'uploader traitée comme un filtre, pas une preuve) ;
- MoneyPrinterTurbo local (déjà sur le Mac de Wallas, API 8080) intégré
  comme moteur de rendu stock OPTIONNEL : désactivé par défaut car sa
  configuration peut appeler des fournisseurs payants et sa musique
  fournie peut poser problème de droits ; le moteur interne reste la
  voie par défaut, gratuite et contrôlée.

Idées reprises en code original de projets audités (MoneyPrinterTurbo
MIT, ShortGPT MIT dormant, pipelines faceless) ; aucun code tiers copié.
Remotion écarté : licence source-available, pas open source, lourde pour
un Mac Intel 8 Go alors que ffmpeg fait le travail.
"""
from __future__ import annotations

import hashlib
import html
import re
import time
import unicodedata
from pathlib import Path
from urllib.parse import quote

import httpx

_UA = {"User-Agent": "STUDIO-IA/1.0 (local creator tool; video engine)"}

# ——— Nettoyage des titres RSS : jamais de nom de source à l'écran ———

_SOURCES_CONNUES = (
    "caminteresse", "science et vie", "futura", "geo", "le figaro",
    "le monde", "liberation", "france info", "franceinfo", "bfm",
    "20 minutes", "ouest-france", "le parisien", "l'equipe", "rtl",
    "europe 1", "rfi", "afp", "reuters", "the conversation",
    "pourquoi docteur", "topsante", "top sante", "gentside", "ohmymag",
    "demotivateur", "konbini", "brut", "huffpost", "slate", "numerama",
    "clubic", "01net", "frandroid", "les numeriques", "capital",
    "challenges", "le point", "l'express", "marianne", "valeurs actuelles",
    "sud ouest", "la depeche", "le progres", "dna", "l'est republicain",
    "google news", "yahoo", "msn", "aol", "orange", "free", "sfr",
)


def _sans_accents(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", str(t or ""))
                   if not unicodedata.combining(c)).lower()


def _nettoyer_texte(t: str) -> str:
    t = re.sub(r"<[^>]+>", " ", html.unescape(str(t or "")))
    return re.sub(r"\s+", " ", t).strip(" \t\n\r-–—|:·")


def nettoyer_titre(titre: str, source: str = "") -> dict:
    """Transforme un titre RSS brut en vrai titre propre.

    « Quiz : saurez-vous répondre à ces questions sur la vie incroyable
    de Marie Curie ? - Caminteresse » devient « La vie incroyable de
    Marie Curie ». La source détectée est rendue à part : elle ira en
    description, jamais dans l'image, le titre ou les sous-titres.
    """
    brut = _nettoyer_texte(titre)
    source_detectee = _nettoyer_texte(source)
    propre = brut
    # Suffixe « - Source » / « | Source » / « : Source » en fin de titre.
    for _ in range(3):
        m = re.search(r"\s[-–—|:·]\s([^-–—|:·]{2,60})$", propre)
        if not m:
            break
        candidat = m.group(1).strip()
        cle = _sans_accents(candidat)
        if cle in _SOURCES_CONNUES or (source_detectee and
                                       cle == _sans_accents(source_detectee)) \
                or len(candidat.split()) <= 3 and candidat[:1].isupper() \
                and not any(c.isdigit() for c in candidat):
            if not source_detectee:
                source_detectee = candidat
            propre = propre[:m.start()].strip(" -–—|:·")
        else:
            break
    # Préfixes d'accroche RSS qui n'apportent rien à l'écran.
    motifs = [
        r"^quiz\s*:\s*saurez[- ]vous repondre a ces questions sur\s+",
        r"^saurez[- ]vous repondre a ces questions sur\s+",
        r"^quiz\s*:\s*",
        r"^insolite\s*:\s*", r"^video\s*:\s*", r"^en images\s*:\s*",
        r"^découverte\s*:\s*", r"^decouverte\s*:\s*",
        r"^arrête de scroller\s*:\s*", r"^arrete de scroller\s*:\s*",
    ]
    plat = _sans_accents(propre)
    for motif in motifs:
        m = re.match(motif, plat)
        if m:
            propre = propre[m.end():].strip(" :")
            plat = _sans_accents(propre)
            break
    propre = propre.rstrip(" ?").strip()
    if propre:
        propre = propre[0].upper() + propre[1:]
    if len(propre) < 8:
        propre = brut.rstrip(" ?")[:90] or "Histoire étonnante"
    return {"titre_original": brut, "titre_propre": propre[:110],
            "source_detectee": source_detectee,
            "sujet": propre[:160]}


# ——— Requêtes visuelles : du français vers les banques d'images ———

_TRADUCTIONS = {
    "cerveau": "brain", "histoire": "history archive", "science": "science laboratory",
    "laboratoire": "laboratory", "découverte": "discovery", "decouverte": "discovery",
    "navire": "ship sea", "mer": "sea ocean", "espace": "space stars",
    "planète": "planet earth", "planete": "planet earth", "animal": "wildlife animal",
    "animaux": "wildlife animals", "ville": "city street", "paris": "Paris street",
    "montagne": "mountain landscape", "forêt": "forest", "foret": "forest",
    "argent": "money finance", "travail": "office work", "santé": "health medical",
    "sante": "health medical", "sommeil": "sleep night", "nourriture": "food cooking",
    "sport": "sport athlete", "musique": "music concert", "cinéma": "cinema film",
    "cinema": "cinema film", "guerre": "war archive", "roi": "king castle",
    "château": "castle", "chateau": "castle", "rivière": "river", "riviere": "river",
    "désert": "desert", "desert": "desert", "neige": "snow winter",
    "feu": "fire flames", "eau": "water", "électricité": "electricity",
    "electricite": "electricity", "radioactivité": "radioactivity laboratory",
    "radioactivite": "radioactivity laboratory", "atome": "atom science",
    "invention": "invention workshop", "ordinateur": "computer technology",
    "intelligence artificielle": "artificial intelligence technology",
    "robot": "robot technology", "avion": "airplane sky", "train": "train railway",
    "voiture": "car road", "maison": "house home", "école": "school classroom",
    "ecole": "school classroom", "enfant": "child", "femme": "woman portrait",
    "homme": "man portrait", "mort": "cemetery", "secret": "mystery",
    "mystère": "mystery fog", "mystere": "mystery fog", "ancien": "ancient ruins",
    "antique": "ancient ruins", "égypte": "egypt pyramids", "egypte": "egypt pyramids",
    "rome": "rome colosseum", "moyen âge": "medieval castle",
    "moyen age": "medieval castle", "révolution": "revolution crowd",
    "revolution": "revolution crowd", "bataille": "battlefield",
    "océan": "ocean waves", "ocean": "ocean waves", "île": "island beach",
    "ile": "island beach", "volcan": "volcano eruption", "tempête": "storm clouds",
    "tempete": "storm clouds", "lune": "moon night", "soleil": "sun sky",
    "étoile": "stars night sky", "etoile": "stars night sky",
}
_MOTS_VIDES = set("le la les de des du un une et en à au aux sur dans par pour "
                  "avec sans qui que quoi dont où est sont ce cette ces il elle "
                  "ils elles nous vous on ne pas plus très tout toute tous "
                  "incroyable étonnant étonnante histoire vraie voici pourquoi "
                  "comment quand jamais premier première grand grande petit "
                  "petite nouveau nouvelle autre autres même aussi alors "
                  "the a an of in on and or to".split())


_MOTS_GENERIQUES_VISUELS = set(
    "combat combats combattant combattants multiverse entre vs ultra hd "
    "video videos photo photos arene arène remplie heros héros manga anime "
    "animation fiction scene scène film".split())


def noms_propres_sujet(sujet: str, accepter_premier: bool = False) -> list:
    mots = _nettoyer_texte(sujet).split()
    noms, courant = [], []
    for i, mot in enumerate(mots):
        propre = mot.strip(",:;!?()«»\"'")
        cle = _sans_accents(propre)
        est_propre = (len(propre) > 2 and propre[:1].isupper()
                      and cle not in _MOTS_VIDES
                      and cle not in _MOTS_GENERIQUES_VISUELS)
        if i == 0 and not accepter_premier:
            suivant = (mots[i + 1].strip(",:;!?()«»\"'")
                       if i + 1 < len(mots) else "")
            if not (suivant[:1].isupper()
                    or _sans_accents(suivant) == "vs"):
                est_propre = False
        if est_propre:
            courant.append(propre)
        else:
            if courant:
                noms.append(" ".join(courant))
                courant = []
    if courant:
        noms.append(" ".join(courant))
    return list(dict.fromkeys(noms))


def requetes_visuelles(sujet: str, texte_scene: str = "") -> list:
    """Requêtes de recherche d'images/vidéos, de la plus précise à la
    plus générale. Les noms propres passent en premier (Marie Curie,
    frères Lumière…) : ce sont eux qui donnent les vraies archives."""
    sujet = _nettoyer_texte(sujet)
    requetes = []
    noms = (noms_propres_sujet(texte_scene, accepter_premier=True)
            + noms_propres_sujet(sujet))
    noms = list(dict.fromkeys(noms))
    for nom in noms[:5]:
        requetes.append(nom)
    if len(noms) >= 2:
        requetes.append(f"{noms[0]} vs {noms[1]}")
    plat = _sans_accents(sujet + " " + texte_scene)
    for fr, en in _TRADUCTIONS.items():
        if _sans_accents(fr) in plat and en not in requetes:
            requetes.append(en)
    if not noms:
        cles = [m.strip(",:;!?()«»\"'").lower() for m in sujet.split()]
        cles = [m for m in cles if len(m) > 3
                and _sans_accents(m) not in _MOTS_VIDES
                and _sans_accents(m) not in _MOTS_GENERIQUES_VISUELS]
        if cles:
            requetes.append(" ".join(cles[:4]))
        if sujet and sujet not in requetes:
            requetes.append(sujet[:80])
    vues, out = set(), []
    for r in requetes:
        cle = _sans_accents(r)
        if cle and cle not in vues:
            vues.add(cle)
            out.append(r)
    return out[:6] or ["history archive"]


# ——— Sujet verrouillé : mots-clés et pertinence des visuels ———

def mots_cles_sujet(sujet: str) -> list:
    # Mots significatifs du sujet imposé (sans accents, hors mots
    # vides), noms propres en tête : c'est contre eux qu'on vérifie
    # titre, script et visuels (dérive = rejet ou signalement).
    sujet = _nettoyer_texte(sujet)
    cles, vues = [], set()
    for mot in sujet.split():
        propre = mot.strip(",:;!?()«»\"'")
        cle = _sans_accents(propre)
        if len(cle) >= 3 and cle not in _MOTS_VIDES and cle not in vues:
            vues.add(cle)
            cles.append(cle)
    return cles


def score_pertinence(media: dict, sujet: str, texte_scene: str = "") -> int:
    # Titre/tags du visuel contre mots-clés du sujet + traductions EN
    # des termes de la scène (les stock sont tagués en anglais).
    titre = _sans_accents(str(media.get("titre") or "") + " " +
                          str(media.get("attribution") or ""))
    # Mots entiers (ou préfixe long) : « art » ne doit pas matcher
    # « partie », « mer » ne doit pas matcher « merci ».
    mots_titre = set(re.findall(r"[a-z0-9]+", titre))
    def present(mot):
        return mot in mots_titre or (len(mot) >= 5 and any(
            m.startswith(mot) for m in mots_titre))
    score = 0
    for cle in mots_cles_sujet(sujet):
        if present(cle):
            score += 3
    plat = _sans_accents(sujet + " " + texte_scene)
    for fr, en in _TRADUCTIONS.items():
        if _sans_accents(fr) in plat:
            for mot_en in en.split():
                if len(mot_en) >= 4 and present(mot_en):
                    score += 1
    # Aucun bonus type/source dans la pertinence : avant, une vidéo
    # stock totalement hors sujet marquait 3 (2 vidéo + 1 source)
    # et échappait au signalement de dérive. Le vrai mouvement reste
    # prioritaire au tri (trier_pertinence), pas dans le score sujet.
    return score


def trier_pertinence(medias: list, sujet: str,
                     texte_scene: str = "") -> list:
    for m in medias:
        m["pertinence"] = score_pertinence(m, sujet, texte_scene)
    return sorted(medias, key=lambda m: (-m["pertinence"],
                                         0 if m["type"] == "video" else 1,
                                         -int(m.get("largeur") or 0)))


# ——— Licences : ce qui peut entrer dans une vidéo monétisée ———

_LICENCES_OK = ("PUBLIC DOMAIN", "CC0", "CC BY", "PD-", "PD ",
                "PIXABAY CONTENT LICENSE", "PEXELS LICENSE",
                "COVERR LICENSE", "NO KNOWN COPYRIGHT",
                "NO KNOWN RESTRICTIONS", "RIGHTS-FREE", "FREE TO USE")
_LICENCES_REFUSEES = ("NC", "ND", "NON-COMMERCIAL", "NONCOMMERCIAL",
                      "NO DERIVATIVES", "FAIR USE", "ALL RIGHTS",
                      "BY-SA", "SHARE ALIKE", "SHAREALIKE")


def licence_autorisee(licence: str) -> bool:
    """CC BY-SA refusée en v6 : le partage à l'identique imposerait sa
    licence à la vidéo entière de Wallas. Domaine public, CC0, CC BY et
    licences stock commerciales uniquement."""
    texte = " " + str(licence or "").upper().strip() + " "
    if not texte.strip():
        return False
    if any(m in texte for m in _LICENCES_REFUSEES):
        return False
    return any(m in texte for m in _LICENCES_OK)


def _media(source, type_media, titre, url, page, licence, auteur="",
           attribution="", licence_url="", largeur=None, hauteur=None,
           duree=None):
    if not attribution:
        attribution = (f"{titre or 'Média'} — {auteur or 'auteur inconnu'} "
                       f"({licence}) via {source}")
    return {"source": source, "type": type_media,
            "titre": _nettoyer_texte(titre)[:200], "url": url, "page": page or "",
            "licence": licence, "licence_url": licence_url or "",
            "auteur": _nettoyer_texte(auteur)[:200],
            "attribution": attribution[:400],
            "largeur": largeur, "hauteur": hauteur, "duree": duree,
            "visuel_reel": True}


def message_erreur_stock(source: str, statut) -> str:
    """Erreur stock exacte + action : avant, 401/429/400 étaient
    avalés et ressemblaient à « aucun résultat »."""
    if statut in (401, 403):
        return (f"{source} HTTP {statut} : clé refusée. Action : recopier "
                f"la clé complète dans 🔑 Mes clés API, enregistrer, "
                "tester ; les autres sources prennent le relais.")
    if statut == 429:
        return (f"{source} HTTP 429 : quota gratuit atteint. Action : "
                "attendre (Pexels 200/h, Pixabay 100/min, Coverr démo "
                "50/h) ; les autres sources prennent le relais.")
    if statut == 400:
        return (f"{source} HTTP 400 : requête refusée (paramètres). "
                "Les autres sources prennent le relais.")
    if isinstance(statut, int) and statut >= 500:
        return (f"{source} HTTP {statut} : panne temporaire du service. "
                "Les autres sources prennent le relais.")
    return f"{source} indisponible ({statut}) : autres sources utilisées."


async def _get_json_detail(client, url, params=None, headers=None,
                           source="", notes=None):
    try:
        r = await client.get(url, params=params,
                             headers={**_UA, **(headers or {})})
        if r.status_code == 200:
            return r.json()
        if notes is not None and source:
            note = message_erreur_stock(source, r.status_code)
            if note not in notes:
                notes.append(note)
    except Exception as exc:
        if notes is not None and source:
            note = message_erreur_stock(source, type(exc).__name__)
            if note not in notes:
                notes.append(note)
    return None


async def _get_json(client, url, params=None, headers=None):
    return await _get_json_detail(client, url, params, headers)


async def _visuels_pexels(client, requete, cle, orientation, nombre,
                          notes=None):
    if not cle:
        return []
    orientation = orientation if orientation in (
        "portrait", "landscape", "square") else "portrait"
    data = await _get_json_detail(
        client, "https://api.pexels.com/videos/search",
        {"query": str(requete)[:200],
         "per_page": max(1, min(80, max(int(nombre or 6), 15))),
         "orientation": orientation, "size": "medium"},
        {"Authorization": cle}, source="Pexels", notes=notes)
    out = []
    for v in (data or {}).get("videos", []):
        fichiers = [f for f in v.get("video_files", [])
                    if f.get("link") and (f.get("width") or 0) >= 640
                    and str(f.get("file_type") or "video/mp4") == "video/mp4"]
        if not fichiers:
            continue
        cible_l, cible_h = (1080, 1920) if orientation == "portrait" \
            else (1920, 1080)
        fichiers.sort(key=lambda f: abs((f.get("width") or 0) - cible_l)
                      + abs((f.get("height") or 0) - cible_h))
        f = fichiers[0]
        page = str(v.get("url") or "")
        slug = page.rstrip("/").rsplit("/", 1)[-1]
        titre = re.sub(r"-\d+$", "", slug).replace("-", " ")
        out.append(_media(
            "Pexels", "video", titre, f["link"], page, "Pexels License",
            auteur=(v.get("user") or {}).get("name", ""),
            attribution=("Vidéo par "
                         + ((v.get("user") or {}).get("name") or "Pexels")
                         + " via Pexels (licence Pexels)"),
            licence_url="https://www.pexels.com/license/",
            largeur=f.get("width"), hauteur=f.get("height"),
            duree=v.get("duration")))
    out.sort(key=lambda m: (0 if (m.get("duree") or 0) >= 8 else 1,
                            -int(m.get("hauteur") or 0)))
    return out[:nombre]


async def _visuels_pixabay(client, requete, cle, nombre,
                           orientation="portrait", notes=None):
    if not cle:
        return []
    # per_page Pixabay : 3-200 (1 ou 2 = HTTP 400), q : 100 caractères
    # max. On demande plus large pour filtrer l'orientation côté
    # client (l'API vidéo Pixabay n'a pas de filtre d'orientation).
    demande = max(15, min(50, int(nombre or 6) * 3))
    data = await _get_json_detail(
        client, "https://pixabay.com/api/videos/",
        {"key": cle, "q": str(requete)[:100], "per_page": demande,
         "safesearch": "true", "video_type": "film", "order": "popular"},
        source="Pixabay", notes=notes)
    out = []
    for x in (data or {}).get("hits", []):
        videos = x.get("videos") or {}
        # « large » peut être du 4K énorme pour un Mac Intel : medium
        # d'abord si large dépasse 1920 px ou ~60 Mo.
        large, medium = videos.get("large") or {}, videos.get("medium") or {}
        choix = large
        if medium.get("url") and ((large.get("width") or 0) > 1920
                                  or (large.get("size") or 0) > 60_000_000
                                  or not large.get("url")):
            choix = medium
        if not choix.get("url"):
            choix = next((v for v in videos.values()
                          if isinstance(v, dict) and v.get("url")), {})
        if not choix.get("url"):
            continue
        out.append(_media(
            "Pixabay", "video", x.get("tags"), choix["url"], x.get("pageURL"),
            "Pixabay Content License", auteur=x.get("user", ""),
            attribution="Vidéo via Pixabay (licence Pixabay)",
            licence_url="https://pixabay.com/service/license-summary/",
            largeur=choix.get("width"), hauteur=choix.get("height"),
            duree=x.get("duration")))
    def _sens(m):
        l, h = m.get("largeur") or 0, m.get("hauteur") or 0
        if not l or not h:
            return 1
        vertical = h > l
        return 0 if vertical == (orientation == "portrait") else 2
    out.sort(key=lambda m: (_sens(m),
                            0 if (m.get("duree") or 0) >= 8 else 1))
    return out[:nombre]


async def _visuels_coverr(client, requete, cle, orientation, nombre,
                          notes=None):
    if not cle:
        return []
    params = {"query": str(requete)[:200],
              "page_size": max(10, min(100, int(nombre or 6) * 3)),
              "urls": "true", "sort": "popular"}
    if orientation == "portrait":
        params["filter"] = "is_vertical:true"
    data = await _get_json_detail(client, "https://api.coverr.co/videos",
                                  params, {"x-api-key": cle},
                                  source="Coverr", notes=notes)
    out = []
    for x in (data or {}).get("hits", []):
        # Clé démo gratuite : les vidéos premium et les renditions
        # « original » sont servies AVEC filigrane. Les monter dans
        # une vidéo monétisée serait une faute : on les écarte, ainsi
        # que les clips générés par IA (promesse « stock réel »).
        if x.get("is_premium") or x.get("premium") \
                or x.get("is_ai_generated"):
            continue
        urls = x.get("urls") or {}
        url = urls.get("mp4") or urls.get("mp4_download")
        if not url:
            continue
        largeur = x.get("width") or (urls.get("mp4_width"))
        hauteur = x.get("height") or (urls.get("mp4_height"))
        if not largeur and x.get("aspect_ratio"):
            try:
                a, b = str(x["aspect_ratio"]).split(":")
                hauteur = 1080
                largeur = int(1080 * float(a) / float(b))
            except (ValueError, ZeroDivisionError):
                pass
        out.append(_media(
            "Coverr", "video", x.get("title"), url,
            x.get("page_url") or "https://coverr.co", "Coverr License",
            auteur=str(x.get("author") or x.get("creator") or ""),
            attribution="Vidéo via Coverr (licence Coverr, "
                        "attribution palier démo)",
            licence_url="https://coverr.co/license",
            largeur=largeur, hauteur=hauteur, duree=x.get("duration")))
    return out[:nombre]


async def _visuels_stock_photos(client, requete, cles, orientation,
                                nombre, notes=None):
    """Photos stock Pexels/Pixabay (articles) : avant, l'usine ne
    recevait que des vidéos et finissait sans image."""
    out = []
    if cles.get("pexels"):
        data = await _get_json_detail(
            client, "https://api.pexels.com/v1/search",
            {"query": str(requete)[:200], "per_page": max(1, min(80, nombre)),
             "orientation": orientation if orientation in (
                 "portrait", "landscape", "square") else "landscape"},
            {"Authorization": cles["pexels"]}, source="Pexels", notes=notes)
        for x in (data or {}).get("photos", []):
            src = x.get("src") or {}
            url = src.get("large2x") or src.get("large") or src.get("original")
            if url:
                out.append(_media(
                    "Pexels", "image", x.get("alt"), url, x.get("url"),
                    "Pexels License", auteur=x.get("photographer", ""),
                    attribution=f"Photo par {x.get('photographer') or 'Pexels'} via Pexels",
                    licence_url="https://www.pexels.com/license/",
                    largeur=x.get("width"), hauteur=x.get("height")))
    if cles.get("pixabay"):
        data = await _get_json_detail(
            client, "https://pixabay.com/api/",
            {"key": cles["pixabay"], "q": str(requete)[:100],
             "per_page": max(3, min(200, nombre)), "safesearch": "true",
             "image_type": "photo",
             "orientation": "vertical" if orientation == "portrait"
             else "horizontal"},
            source="Pixabay", notes=notes)
        for x in (data or {}).get("hits", []):
            url = x.get("largeImageURL") or x.get("webformatURL")
            if url:
                out.append(_media(
                    "Pixabay", "image", x.get("tags"), url, x.get("pageURL"),
                    "Pixabay Content License", auteur=x.get("user", ""),
                    attribution="Photo via Pixabay (licence Pixabay)",
                    licence_url="https://pixabay.com/service/license-summary/",
                    largeur=x.get("imageWidth"), hauteur=x.get("imageHeight")))
    return out[:nombre]


async def _infos_fichiers_commons(client, titres):
    """Licence + URL par fichier Commons, par lots de 40."""
    out = []
    titres = [t for t in titres if t][:80]
    for debut in range(0, len(titres), 40):
        lot = titres[debut:debut + 40]
        data = await _get_json(
            client, "https://commons.wikimedia.org/w/api.php",
            {"action": "query", "titles": "|".join(lot), "prop": "imageinfo",
             "iiprop": "url|extmetadata|size|mime", "iiurlwidth": 1600,
             "format": "json", "formatversion": 2})
        for page in ((data or {}).get("query", {}).get("pages", [])):
            info = (page.get("imageinfo") or [{}])[0]
            meta = info.get("extmetadata") or {}
            licence = _nettoyer_texte(
                (meta.get("LicenseShortName") or {}).get("value") or "")
            mime = str(info.get("mime") or "")
            url = info.get("thumburl") or info.get("url")
            if not url or not licence_autorisee(licence):
                continue
            if mime.startswith("image/") and mime not in (
                    "image/jpeg", "image/png", "image/webp"):
                continue
            if mime.startswith("video/") and "webm" not in mime \
                    and "mp4" not in mime and "ogg" not in mime:
                continue
            if not (mime.startswith("image/") or mime.startswith("video/")):
                continue
            if int(info.get("width") or 0) < 640:
                continue
            out.append(_media(
                "Wikimedia Commons",
                "video" if mime.startswith("video/") else "image",
                str(page.get("title") or "").removeprefix("File:")
                .removeprefix("Fichier:").rsplit(".", 1)[0].replace("_", " "),
                url, info.get("descriptionurl") or "", licence,
                auteur=_nettoyer_texte(
                    (meta.get("Artist") or {}).get("value") or ""),
                licence_url=_nettoyer_texte(
                    (meta.get("LicenseUrl") or {}).get("value") or ""),
                largeur=info.get("width"), hauteur=info.get("height")))
    return out


async def _visuels_commons_recherche(client, requete, nombre):
    data = await _get_json(
        client, "https://commons.wikimedia.org/w/api.php",
        {"action": "query", "generator": "search",
         "gsrsearch": requete, "gsrnamespace": 6, "gsrlimit": 30,
         "prop": "imageinfo", "iiprop": "url|extmetadata|size|mime",
         "iiurlwidth": 1600, "format": "json", "formatversion": 2})
    if not data or data.get("error"):
        return []  # « search too busy » fréquent : les autres voies prennent le relais
    titres = [p.get("title") for p in data.get("query", {}).get("pages", [])]
    return (await _infos_fichiers_commons(client, titres))[:nombre]


async def _visuels_wikipedia(client, requete, nombre):
    """Images des articles Wikipédia du sujet : la voie sans clé qui
    marche même quand la recherche Commons est saturée. Licence de
    chaque fichier vérifiée sur Commons avant tout usage."""
    titres_fichiers = []
    for langue in ("fr", "en"):
        data = await _get_json(
            client, f"https://{langue}.wikipedia.org/w/api.php",
            {"action": "query", "generator": "search",
             "gsrsearch": requete, "gsrlimit": 3, "prop": "images",
             "imlimit": 50, "format": "json", "formatversion": 2})
        for page in ((data or {}).get("query", {}).get("pages", [])):
            for im in page.get("images", []):
                titre = str(im.get("title") or "")
                bas = titre.lower()
                if bas.endswith((".jpg", ".jpeg", ".png", ".webp", ".webm")) \
                        and not any(x in bas for x in
                                    ("logo", "icon", "flag", "drapeau",
                                     "signature", "commons-", "wikidata",
                                     "edit-", "oojs", "symbol")):
                    titres_fichiers.append(
                        "File:" + titre.split(":", 1)[-1])
        if titres_fichiers:
            break
    if not titres_fichiers:
        # Titre d'article direct (nom propre exact).
        for langue in ("fr", "en"):
            data = await _get_json(
                client, f"https://{langue}.wikipedia.org/w/api.php",
                {"action": "query", "titles": requete, "prop": "images",
                 "imlimit": 50, "format": "json", "formatversion": 2})
            for page in ((data or {}).get("query", {}).get("pages", [])):
                for im in page.get("images", []):
                    titre = str(im.get("title") or "")
                    if titre.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                        titres_fichiers.append("File:" + titre.split(":", 1)[-1])
            if titres_fichiers:
                break
    vus, uniques = set(), []
    for t in titres_fichiers:
        if t not in vus:
            vus.add(t); uniques.append(t)
    return (await _infos_fichiers_commons(client, uniques))[:nombre]


async def _visuels_openverse(client, requete, nombre):
    data = await _get_json(
        client, "https://api.openverse.org/v1/images/",
        {"q": requete, "license": "cc0,by", "license_type": "commercial",
         "page_size": nombre})
    out = []
    for x in (data or {}).get("results", []):
        licence = str(x.get("license") or "").upper()
        if licence not in ("CC0", "BY", "PDM") or not x.get("url"):
            continue
        out.append(_media(
            "Openverse", "image", x.get("title"), x["url"],
            x.get("foreign_landing_url") or "",
            "CC0" if licence in ("CC0", "PDM") else "CC BY",
            auteur=x.get("creator") or "",
            attribution=_nettoyer_texte(x.get("attribution") or ""),
            licence_url=x.get("license_url") or "",
            largeur=x.get("width"), hauteur=x.get("height")))
    return out


async def _visuels_loc(client, requete, nombre):
    """Library of Congress, sans clé. Droits vérifiés item par item :
    seuls « public domain / no known restrictions / rights-free » passent."""
    data = await _get_json(
        client, "https://www.loc.gov/photos/",
        {"q": requete, "fo": "json", "c": nombre, "at": "results"})
    out = []
    for x in (data or {}).get("results", []):
        droits = _nettoyer_texte(
            x.get("rights") or x.get("rights_advisory") or "")
        if not licence_autorisee(droits):
            continue
        image = x.get("image_url") or ""
        if isinstance(image, list):
            image = image[-1] if image else ""
        if not image:
            continue
        out.append(_media(
            "Library of Congress", "image", x.get("title"), image,
            x.get("url") or x.get("id") or "", droits,
            auteur=", ".join(x.get("contributors") or [])[:200]))
    return out


async def _visuels_archive_org(client, requete, nombre):
    """Internet Archive : vidéos domaine public / CC BY uniquement.
    La licence est déclarée par l'uploader : filtre, pas preuve ; les
    films commerciaux évidents sont écartés par la requête ciblée."""
    q = (f"({requete}) AND mediatype:movies AND "
         "(licenseurl:*publicdomain* OR licenseurl:*cc0* "
         "OR licenseurl:*licenses/by/*)")
    data = await _get_json(
        client, "https://archive.org/advancedsearch.php",
        {"q": q, "fl[]": ["identifier", "title", "licenseurl", "creator"],
         "rows": nombre, "output": "json"})
    out = []
    for doc in ((data or {}).get("response", {}).get("docs", [])):
        ident = doc.get("identifier")
        licence_url = str(doc.get("licenseurl") or "")
        if not ident or "by-nc" in licence_url or "by-nd" in licence_url \
                or "by-sa" in licence_url:
            continue
        meta = await _get_json(client, f"https://archive.org/metadata/{ident}")
        fichiers = [f for f in (meta or {}).get("files", [])
                    if str(f.get("name", "")).lower().endswith(".mp4")
                    and int(f.get("size") or 0) < 120_000_000]
        if not fichiers:
            continue
        fichiers.sort(key=lambda f: abs(int(f.get("height") or 0) - 720))
        f = fichiers[0]
        licence = ("Public domain" if "publicdomain" in licence_url
                   or "cc0" in licence_url else "CC BY")
        out.append(_media(
            "Internet Archive", "video", doc.get("title"),
            f"https://archive.org/download/{ident}/{quote(str(f['name']))}",
            f"https://archive.org/details/{ident}", licence,
            auteur=str(doc.get("creator") or ""),
            licence_url=licence_url,
            hauteur=int(f.get("height") or 0) or None,
            duree=float(f.get("length") or 0) or None))
    return out


async def rechercher_visuels_reels(requetes, nombre=12, orientation="portrait",
                                   cles=None, transport=None, sujet="",
                                   texte_scene="", images_seulement=False) -> dict:
    # Visuels réels licenciés, ordre v6.13 strict :
    # 1) vidéos stock Pixabay/Pexels/Coverr (si clé) sur TOUTES les
    #    requêtes, 2) archives libres sans clé, 3) tri pertinence
    #    sujet/scène, vidéo avant photo. Avant : les archives de la
    #    première requête remplissaient le pool avant le stock des
    #    suivantes, d'où des photos animées malgré une clé Pixabay.
    cles = cles or {}
    if isinstance(requetes, str):
        requetes = [requetes]
    requetes = [r for r in requetes if str(r or "").strip()][:6]
    trouves, notes, urls = [], [], set()

    def ajouter(liste):
        for media in liste:
            if media["url"] not in urls:
                urls.add(media["url"])
                trouves.append(media)

    try:
        return await _rechercher_visuels_interne(
            requetes, nombre, orientation, cles, transport, sujet,
            texte_scene, trouves, notes, ajouter, images_seulement)
    except Exception as exc:
        notes.append(f"recherche de visuels interrompue ({exc}) : "
                     "visuels déjà trouvés conservés")
        sujet_tri = sujet or (requetes[0] if requetes else "")
        trouves = trier_pertinence(trouves, sujet_tri, texte_scene)
        return {"visuels": trouves[:nombre], "notes": notes,
                "requetes": requetes, "videos_stock": 0}


async def _rechercher_visuels_interne(requetes, nombre, orientation,
                                      cles, transport, sujet,
                                      texte_scene, trouves, notes,
                                      ajouter, images_seulement=False) -> dict:
    async with httpx.AsyncClient(timeout=30, follow_redirects=True,
                                 transport=transport) as client:
        if images_seulement:
            for requete in requetes:
                ajouter(await _visuels_stock_photos(
                    client, requete, cles, orientation, nombre, notes))
                if len(trouves) >= nombre:
                    break
        # Passe 1 : stock vidéo en mouvement, toutes requêtes.
        for requete in ([] if images_seulement else requetes):
            ajouter(await _visuels_pexels(client, requete,
                                          cles.get("pexels"),
                                          orientation, nombre, notes))
            ajouter(await _visuels_pixabay(client, requete,
                                           cles.get("pixabay"), nombre,
                                           orientation, notes))
            ajouter(await _visuels_coverr(client, requete,
                                          cles.get("coverr"),
                                          orientation, nombre, notes))
        videos_stock = sum(1 for x in trouves if x["type"] == "video")
        # Passe 2 : archives libres, seulement pour compléter.
        if len(trouves) < nombre:
            for requete in requetes:
                if len(trouves) >= nombre * 2:
                    break
                ajouter(await _visuels_wikipedia(client, requete, nombre))
                if len(trouves) < nombre:
                    ajouter(await _visuels_commons_recherche(
                        client, requete, nombre))
                if len(trouves) < nombre:
                    ajouter(await _visuels_openverse(
                        client, requete, nombre))
                if len(trouves) < nombre:
                    ajouter(await _visuels_loc(client, requete, nombre))
                if len(trouves) < nombre:
                    ajouter(await _visuels_archive_org(
                        client, requete, nombre))
    if not cles.get("pexels") and not cles.get("pixabay") \
            and not cles.get("coverr"):
        notes.append("Aucune clé stock vidéo (Pexels/Pixabay/Coverr, "
                     "gratuites) : archives libres sans clé utilisées, "
                     "photos animées en secours. Une clé gratuite donne "
                     "de vraies vidéos stock en lecture à chaque scène.")
    elif videos_stock:
        notes.append(f"Stock vidéo prioritaire : {videos_stock} "
                     "vidéo(s) Pixabay/Pexels/Coverr trouvée(s), "
                     "photos animées seulement en secours.")
    if not trouves:
        notes.append("Aucun visuel réel licencié trouvé pour ce sujet : "
                     "la production refusera de fabriquer des diapos "
                     "texte à la place.")
    sujet_tri = sujet or (requetes[0] if requetes else "")
    trouves = trier_pertinence(trouves, sujet_tri, texte_scene)
    return {"visuels": trouves[:nombre], "notes": notes,
            "requetes": requetes,
            "videos_stock": sum(1 for x in trouves[:nombre]
                                if x["type"] == "video")}


def fichier_video_valide(chemin) -> bool:
    """En-tête conteneur réel (MP4 ftyp, WebM/Matroska EBML, Ogg) :
    une page HTML/JSON d'erreur n'est jamais montée comme vidéo."""
    try:
        chemin = Path(chemin)
        if chemin.stat().st_size < 8000:
            return False
        with chemin.open("rb") as f:
            entete = f.read(16)
    except OSError:
        return False
    return (len(entete) >= 8 and entete[4:8] == b"ftyp") \
        or entete[:4] == b"\x1a\x45\xdf\xa3" or entete[:4] == b"OggS"


async def telecharger_visuel(media: dict, destination: Path,
                             transport=None) -> dict:
    """Télécharge et valide un visuel : taille, type, décodage image ou
    en-tête vidéo. Écriture atomique (.part puis remplacement) : un
    téléchargement interrompu ne laisse jamais un fichier corrompu
    réutilisé ensuite. Un fichier invalide est refusé, jamais monté."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    partiel = destination.with_suffix(destination.suffix + ".part")
    total = 0
    type_contenu = ""
    try:
        async with httpx.AsyncClient(timeout=90, follow_redirects=True,
                                     transport=transport) as client:
            async with client.stream("GET", media["url"], headers=_UA) as r:
                if r.status_code != 200:
                    return {"ok": False,
                            "erreur": message_erreur_stock(
                                str(media.get("source") or "téléchargement"),
                                r.status_code)}
                type_contenu = str(r.headers.get("content-type") or "")
                if "text/html" in type_contenu or "application/json" in type_contenu:
                    return {"ok": False,
                            "erreur": f"page reçue au lieu du média "
                                      f"({type_contenu}) : lien expiré ou "
                                      "refusé, visuel écarté"}
                with partiel.open("wb") as f:
                    async for bloc in r.aiter_bytes(262144):
                        total += len(bloc)
                        if total > 150_000_000:
                            partiel.unlink(missing_ok=True)
                            return {"ok": False, "erreur": "fichier trop gros (>150 Mo), visuel écarté"}
                        f.write(bloc)
    except Exception as exc:
        partiel.unlink(missing_ok=True)
        return {"ok": False,
                "erreur": f"téléchargement interrompu ({type(exc).__name__}) : visuel écarté"}
    if total < 8000:
        partiel.unlink(missing_ok=True)
        return {"ok": False, "erreur": "fichier trop petit, probablement une erreur"}
    if media.get("type") == "image":
        try:
            from PIL import Image
            with Image.open(partiel) as img:
                img.verify()
            with Image.open(partiel) as img:
                largeur, hauteur = img.size
                petit = img.convert("L").resize((64, 64))
                pixels = list(petit.getdata())
            moyenne = sum(pixels) / len(pixels)
            variance = sum((px - moyenne) ** 2 for px in pixels) / len(pixels)
            if largeur < 480 or hauteur < 320:
                partiel.unlink(missing_ok=True)
                return {"ok": False, "erreur": f"image trop petite {largeur}x{hauteur}"}
            if moyenne < 8 and variance < 25:
                partiel.unlink(missing_ok=True)
                return {"ok": False, "erreur": "image quasi noire"}
            partiel.replace(destination)
            return {"ok": True, "taille": total, "largeur": largeur,
                    "hauteur": hauteur, "type_contenu": type_contenu}
        except Exception as exc:
            partiel.unlink(missing_ok=True)
            return {"ok": False, "erreur": f"image illisible : {exc}"}
    if not fichier_video_valide(partiel):
        partiel.unlink(missing_ok=True)
        return {"ok": False,
                "erreur": "fichier vidéo illisible (pas un conteneur "
                          "MP4/WebM valide) : visuel écarté"}
    partiel.replace(destination)
    return {"ok": True, "taille": total, "type_contenu": type_contenu}


# ——— MoneyPrinterTurbo local : moteur stock optionnel, jamais imposé ———

MONEYPRINTER_URL = "http://127.0.0.1:8080"


async def etat_moneyprinter(transport=None) -> dict:
    """Présence réelle de MoneyPrinterTurbo sur le Mac (API 8080).
    Aucun appel payant : simple lecture de la liste des tâches."""
    try:
        async with httpx.AsyncClient(timeout=3, transport=transport) as c:
            r = await c.get(f"{MONEYPRINTER_URL}/api/v1/tasks",
                            params={"page": 1, "page_size": 1})
        return {"present": r.status_code < 500,
                "http": r.status_code,
                "url": MONEYPRINTER_URL,
                "note": ("MoneyPrinterTurbo répond sur ton Mac. Moteur "
                         "optionnel : vérifie sa configuration (LLM, voix, "
                         "musique fournie) avant de l'activer, certains "
                         "fournisseurs sont payants."
                         if r.status_code < 500 else
                         "MoneyPrinterTurbo ne répond pas sur le port 8080.")}
    except Exception:
        return {"present": False, "http": None, "url": MONEYPRINTER_URL,
                "note": "MoneyPrinterTurbo absent ou arrêté (port 8080). "
                        "Le moteur interne STUDIO-IA reste la voie par défaut."}


async def produire_via_moneyprinter(sujet: str, script: str, termes: list,
                                    aspect: str = "9:16",
                                    transport=None, delai_s: int = 1800) -> dict:
    """Délègue le rendu stock à MoneyPrinterTurbo local SI Wallas l'a
    activé. Script fourni par STUDIO-IA (pas de LLM payant appelé par
    nous), musique désactivée par défaut (droits de la musique fournie
    incertains), sous-titres activés. Le résultat repasse par le QC
    STUDIO-IA avant toute validation."""
    import asyncio
    corps = {"video_subject": sujet[:200], "video_script": script[:8000],
             "video_terms": ", ".join(termes[:8]), "video_aspect": aspect,
             "video_source": "pexels", "bgm_type": "",
             "subtitle_enabled": True, "voice_name": "fr-FR-HenriNeural-Male"}
    async with httpx.AsyncClient(timeout=60, transport=transport) as c:
        r = await c.post(f"{MONEYPRINTER_URL}/api/v1/videos", json=corps)
        if r.status_code >= 400:
            return {"ok": False, "erreur": f"MoneyPrinterTurbo HTTP "
                                           f"{r.status_code} : {r.text[:300]}"}
        data = r.json().get("data") or {}
        tache = data.get("task_id") or data.get("id")
        if not tache:
            return {"ok": False, "erreur": "MoneyPrinterTurbo n'a pas "
                                           "renvoyé d'identifiant de tâche."}
        boucle = asyncio.get_event_loop()
        debut = boucle.time()
        while boucle.time() - debut < delai_s:
            await asyncio.sleep(5)
            r = await c.get(f"{MONEYPRINTER_URL}/api/v1/tasks/{tache}")
            if r.status_code >= 400:
                return {"ok": False, "erreur": f"Suivi tâche HTTP {r.status_code}"}
            data = r.json().get("data") or {}
            etat = data.get("state")
            if etat == 1:
                videos = data.get("videos") or data.get("combined_videos") or []
                return {"ok": bool(videos), "tache": tache,
                        "videos": videos,
                        "erreur": "" if videos else "tâche terminée sans vidéo"}
            if etat == -1:
                return {"ok": False, "tache": tache,
                        "erreur": "MoneyPrinterTurbo a échoué : "
                                  + str(data.get("error") or "cause inconnue")[:300]}
    return {"ok": False, "erreur": "MoneyPrinterTurbo : délai dépassé, "
                                   "tâche toujours en cours."}


_CACHE_STOCK_SCENE = {}


_CACHE_STOCK_TTL_S = 3600       # URLs Coverr signées / cache Pixabay 24 h
_CACHE_STOCK_VIDE_TTL_S = 600   # ne pas brûler le quota scène après scène


async def rechercher_stock_scene(requetes, cles, orientation="portrait",
                                 nombre=6, transport=None, sujet="",
                                 texte_scene="", notes=None) -> list:
    # Vidéos stock PAR SCÈNE, Pixabay + Pexels en priorité (v6.13 :
    # avant, seul Pexels avait droit au par-scène, la clé Pixabay de
    # Wallas ne servait qu'au pool générique). Vidéo seulement,
    # triée par pertinence sujet/scène. Erreur/quota = liste vide,
    # le repli archives prend le relais, jamais un faux succès.
    cles = cles or {}
    if not cles.get("pexels") and not cles.get("pixabay") \
            and not cles.get("coverr"):
        return []
    if isinstance(requetes, str):
        requetes = [requetes]
    # Cache par requêtes : une vidéo longue a 50+ scènes qui
    # partagent les mêmes requêtes sujet, les quotas gratuits
    # (Pixabay 100/min, Pexels 200/h) ne doivent pas brûler.
    # Empreinte des clés (jamais la clé en clair) : changer/révoquer
    # une clé invalide le cache au lieu de resservir ses URLs.
    empreinte = hashlib.sha256("|".join(
        str(cles.get(nom) or "") for nom in
        ("pexels", "pixabay", "coverr")).encode()).hexdigest()[:12]
    cle_cache = (tuple(requetes[:3]), orientation, empreinte)
    if transport is None and cle_cache in _CACHE_STOCK_SCENE:
        horodatage, medias_cache, nombre_cache = \
            _CACHE_STOCK_SCENE[cle_cache]
        ttl = _CACHE_STOCK_TTL_S if medias_cache else _CACHE_STOCK_VIDE_TTL_S
        # Un cache rempli pour nombre=2 ne doit pas plafonner une
        # demande ultérieure de 12 visuels.
        if time.time() - horodatage < ttl and nombre_cache >= nombre:
            return trier_pertinence(
                [dict(m) for m in medias_cache],
                sujet or requetes[0] if requetes else "",
                texte_scene)[:nombre]
        _CACHE_STOCK_SCENE.pop(cle_cache, None)
    trouves, urls = [], set()
    async with httpx.AsyncClient(timeout=30, follow_redirects=True,
                                 transport=transport) as client:
        for requete in requetes[:3]:
            for medias in (
                    await _visuels_pexels(client, requete,
                                          cles.get("pexels"),
                                          orientation, nombre, notes),
                    await _visuels_pixabay(client, requete,
                                           cles.get("pixabay"), nombre,
                                           orientation, notes),
                    await _visuels_coverr(client, requete,
                                          cles.get("coverr"),
                                          orientation, nombre, notes)):
                for media in medias:
                    if media["url"] not in urls:
                        urls.add(media["url"])
                        trouves.append(media)
            if len(trouves) >= nombre:
                break
    if transport is None:
        _CACHE_STOCK_SCENE[cle_cache] = (time.time(),
                                         [dict(m) for m in trouves],
                                         nombre)
    tries = trier_pertinence(trouves, sujet or requetes[0] if requetes
                             else "", texte_scene)
    def _sens(m):
        l, h = m.get("largeur") or 0, m.get("hauteur") or 0
        if not l or not h:
            return 1
        return 0 if (h > l) == (orientation == "portrait") else 2
    # À pertinence égale, le bon sens d'abord (Pixabay n'a pas de
    # filtre d'orientation côté API).
    tries.sort(key=lambda m: (-m.get("pertinence", 0), _sens(m)))
    return tries[:nombre]


async def rechercher_pexels_scene(requetes, cle, orientation="portrait",
                                  nombre=6, transport=None) -> list:
    # Compatibilité v6.1 : délègue au stock par scène v6.13.
    return await rechercher_stock_scene(
        requetes, {"pexels": cle}, orientation, nombre,
        transport=transport)
