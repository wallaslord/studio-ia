"""STUDIO-IA v6.18 — plans vidéo générés Agnes AI (gratuits promo).

Recherche 2026-12-30 : ``agnes-video-2.5-flash`` sur
``https://apihub.agnes-ai.com/v1`` (compatible OpenAI), clips 4-12 s
720p, 0 $ en « Angel User Trial Price » — gratuité PROMOTIONNELLE à
durée limitée (prix de liste 0,025 $/s), limite ~1 requête/minute,
file partagée parfois saturée. Règles dures :

- seul le modèle flash gratuit est appelé, jamais un modèle payant,
  jamais de bascule payante silencieuse : si la promo s'arrête
  (HTTP 402/403 quota), repli stock licencié et message honnête ;
- clé collée par Wallas dans 🔑 Mes clés API (coffre local 0600),
  jamais dans le chat, jamais affichée ;
- plans FORTS seulement (ouverture, reconstitutions impossibles à
  filmer) : une vidéo de 500 s ne peut pas être 100 % générée
  (42-125 clips, file d'au moins 42 min) — le reste vient du stock
  réel licencié Pixabay/Pexels et des archives libres ;
- file + cache + reprise : chaque plan est journalisé sur disque
  (hash du prompt), un plan déjà généré n'est jamais redemandé,
  une tâche en cours est reprise par polling au lieu d'être
  recréée, et les créations sont espacées d'au moins 65 s
  (~1 req/min) avec l'attente affichée ;
- sans clé : aucun appel, repli stock, note honnête dans le QC.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx

MODELE = "agnes-video-2.5-flash"  # gratuit promo, jamais un autre
BASE = "https://apihub.agnes-ai.com/v1"
URL_SUIVI = "https://apihub.agnes-ai.com/agnesapi"
DUREE_CLIP_MIN, DUREE_CLIP_MAX = 4, 12
INTERVALLE_CREATION_S = 65  # ~1 requête/minute, marge comprise
MAX_PLANS_DEFAUT = 12
NOTE_PROMO = (
    "Agnes Video 2.5 Flash : gratuit en promotion limitée "
    "(prix de liste 0,025 $/s), ~1 requête/minute, clips 4-12 s "
    "720p. Si la promo s'arrête, le studio bascule sur le stock "
    "licencié seul : aucun payant silencieux, jamais.")
_UA = {"User-Agent": "STUDIO-IA/6.18 (local creator tool)"}


def _fichier_etat(dossier_donnees: Path) -> Path:
    return Path(dossier_donnees) / "agnes_file.json"


def _charger_etat(dossier_donnees: Path) -> dict:
    try:
        data = json.loads(_fichier_etat(dossier_donnees).read_text(
            encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("plans", {})
            data.setdefault("derniere_creation", 0)
            return data
    except (OSError, ValueError):
        pass
    return {"plans": {}, "derniere_creation": 0}


def _sauver_etat(dossier_donnees: Path, etat: dict) -> None:
    # Fusion avec le disque : deux productions simultanées ne doivent
    # pas s'effacer leurs plans (reprise) ni reculer la file 1/min.
    chemin = _fichier_etat(dossier_donnees)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    disque = _charger_etat(dossier_donnees)
    plans = {**(disque.get("plans") or {}), **(etat.get("plans") or {})}
    for cle, plan in list(plans.items()):
        if plan is None:  # suppression explicite (échec terminal)
            plans.pop(cle, None)
    fusion = {"plans": plans,
              "derniere_creation": max(
                  float(disque.get("derniere_creation") or 0),
                  float(etat.get("derniere_creation") or 0))}
    etat.clear(); etat.update(fusion)
    temporaire = chemin.with_suffix(f".tmp{hashlib.sha256(str(time.time_ns()).encode()).hexdigest()[:8]}")
    temporaire.write_text(json.dumps(fusion, ensure_ascii=False, indent=2),
                          encoding="utf-8")
    temporaire.replace(chemin)


def cle_plan(prompt: str, duree_s: int, orientation: str, seed=None,
             image_depart_url: str = "", last_frame_url: str = "",
             images=None) -> str:
    # Seed et images font partie de l'identité du plan : même prompt
    # avec une autre première image ne doit jamais servir le cache.
    brut = "|".join([MODELE, str(orientation), str(duree_s),
                     " ".join(str(prompt or "").split()).lower(),
                     "" if seed is None else str(int(seed)),
                     str(image_depart_url or ""), str(last_frame_url or ""),
                     ",".join(images or [])])
    return hashlib.sha256(brut.encode()).hexdigest()[:24]


def nettoyer_cle(cle_api: str) -> str:
    """Clé collée avec « Bearer », guillemets ou espaces : normalisée
    au lieu d'envoyer « Bearer Bearer … » (401 incompréhensible)."""
    cle = str(cle_api or "").strip().strip("\"'")
    cle = re.sub(r"(?i)^bearer\s+", "", cle).strip().strip("\"'")
    return re.sub(r"\s+", "", cle)


def _detail_erreur(r, cle_api: str = "") -> str:
    detail = ""
    try:
        data = r.json()
    except ValueError:
        data = {}
    if isinstance(data, dict):
        erreur = data.get("error")
        if isinstance(erreur, dict):
            detail = str(erreur.get("message") or erreur.get("code") or "")
        elif erreur:
            detail = str(erreur)
        detail = detail or str(data.get("detail") or data.get("message") or "")
    if not detail:
        detail = (r.text or "")[:200]
    if cle_api:
        detail = detail.replace(cle_api, "[clé masquée]")
    return " ".join(detail.split())[:220]


def message_erreur_http(statut: int, detail: str = "",
                        phase: str = "création") -> dict:
    """Message exact + action, par code. bloquant = inutile de
    retenter les autres scènes dans cette production."""
    suffixe = f" Détail Agnes : {detail}" if detail else ""
    table = {
        400: ("requête refusée par Agnes (HTTP 400), aucun plan créé, "
              "rien facturé. Action : corriger la demande (mode, "
              "seconds, size=720P, image publique) — ne pas relancer "
              "à l'identique.", True),
        401: ("clé Agnes refusée (HTTP 401). Action : recopier la clé "
              "complète depuis apihub.agnes-ai.com dans 🔑 Mes clés "
              "API (sans « Bearer », sans espace), enregistrer, tester. "
              "Repli stock, aucun payant engagé.", True),
        402: ("Agnes demande un paiement (HTTP 402) : promo gratuite "
              "terminée ou solde épuisé. Action : ne rien payer sans "
              "décider ; repli stock licencié, aucun payant engagé.", True),
        403: ("accès Agnes refusé (HTTP 403) : modèle flash non "
              "autorisé pour ce compte ou promo terminée. Action : "
              "vérifier le compte sur apihub.agnes-ai.com ; repli "
              "stock, aucun payant engagé.", True),
        404: ("tâche Agnes introuvable (HTTP 404) : identifiant "
              "expiré ou inconnu, tâche oubliée pour repartir propre. "
              "Repli stock pour cette production.", True),
        429: ("file Agnes saturée / limite ~1 requête par minute "
              "(HTTP 429). Action : attendre quelques minutes puis "
              "relancer la production (reprise automatique) ; repli "
              "stock pour celle-ci, aucun payant engagé.", True),
    }
    if statut in table:
        texte, bloquant = table[statut]
    elif statut >= 500:
        texte = (f"Agnes en panne temporaire (HTTP {statut}, {phase}). "
                 "Action : relancer plus tard, la tâche éventuelle est "
                 "conservée pour reprise ; repli stock pour celle-ci.")
        bloquant = True
    else:
        texte = (f"Agnes HTTP {statut} ({phase}). Action : vérifier la "
                 "clé et le compte, puis relancer ; repli stock.")
        bloquant = statut < 500
    return {"ok": False, "chemin_local": None, "cache": False,
            "erreur": texte + suffixe, "code_http": statut,
            "bloquant": bloquant, "reessayable": not bloquant or statut in (404, 429) or statut >= 500}


def fichier_mp4_valide(chemin) -> bool:
    """Vrai MP4 (boîte ftyp) et taille minimale : une page HTML
    d'erreur >10 ko ne doit jamais être montée ni servie du cache."""
    try:
        chemin = Path(chemin)
        if chemin.stat().st_size <= 10000:
            return False
        with chemin.open("rb") as f:
            entete = f.read(16)
        return len(entete) >= 8 and entete[4:8] == b"ftyp"
    except OSError:
        return False


def prompt_plan(sujet: str, texte_scene: str, orientation: str) -> str:
    """Prompt de reconstitution verrouillé sur le sujet imposé :
    le sujet est nommé en tête, aucun autre personnage/lieu inventé
    comme sujet principal, style documentaire, aucun texte à l'écran."""
    cadrage = ("vertical 9:16 composition" if orientation == "portrait"
               else "horizontal 16:9 composition")
    extrait = " ".join(str(texte_scene or "").split())[:220]
    return (f"Cinematic documentary reconstitution about {sujet}. "
            f"Scene: {extrait} "
            f"Photorealistic, natural light, slow camera movement, "
            f"{cadrage}, 720p, no text, no watermark, no subtitles, "
            f"historically plausible details only.")


def _extraire_id(data) -> str:
    if not isinstance(data, dict):
        return ""
    for cle in ("video_id", "id", "task_id"):
        if data.get(cle):
            return str(data[cle])
    for bloc in ("data", "result", "video"):
        if isinstance(data.get(bloc), dict):
            trouve = _extraire_id(data[bloc])
            if trouve:
                return trouve
    return ""


def _extraire_url(data) -> str:
    if not isinstance(data, dict):
        return ""
    for cle in ("video_url", "url", "output_url", "download_url"):
        valeur = data.get(cle)
        if isinstance(valeur, str) and valeur.startswith(("http", "/")):
            return valeur
    for bloc in ("data", "result", "video", "output"):
        valeur = data.get(bloc)
        if isinstance(valeur, dict):
            trouve = _extraire_url(valeur)
            if trouve:
                return trouve
        if isinstance(valeur, list):
            for item in valeur:
                if isinstance(item, str) and item.startswith(("http", "/")):
                    return item
                if isinstance(item, dict):
                    trouve = _extraire_url(item)
                    if trouve:
                        return trouve
    return ""


def _statut(data) -> str:
    if not isinstance(data, dict):
        return ""
    for cle in ("status", "state", "task_status"):
        if data.get(cle):
            return str(data[cle]).lower()
    for bloc in ("data", "result"):
        if isinstance(data.get(bloc), dict):
            trouve = _statut(data[bloc])
            if trouve:
                return trouve
    return ""


async def generer_plan(prompt: str, duree_s: int, orientation: str,
                       cle_api: str, dossier_donnees: Path,
                       transport=None, delai_max_s: int = 900,
                       intervalle_s: int = INTERVALLE_CREATION_S,
                       horloge=time.time, dormir=asyncio.sleep,
                       image_depart_url='', seed=None,
                       last_frame_url='', images=None) -> dict:
    """Un plan Agnes, avec cache + reprise + file 1 req/min.

    Retourne {ok, chemin_local|None, erreur, cache, code_http?,
    bloquant?}. Aucune exception pour un échec Agnes : le repli
    stock décide, et ``bloquant`` dit d'arrêter Agnes pour cette
    production (401/402/403/429/5xx : retenter 12 scènes ne sert
    qu'à attendre)."""
    duree_s = max(DUREE_CLIP_MIN, min(DUREE_CLIP_MAX, int(duree_s or 8)))
    cle_api = nettoyer_cle(cle_api)
    if not cle_api:
        return {"ok": False, "chemin_local": None, "cache": False,
                "bloquant": True,
                "erreur": "clé Agnes absente : colle ta clé dans "
                          "🔑 Mes clés API, ou repli stock licencié"}
    if not str(prompt or "").strip():
        return {"ok": False, "chemin_local": None, "cache": False,
                "bloquant": True, "erreur": "prompt Agnes vide : repli stock"}
    try:
        corps = corps_requete(prompt, duree_s, orientation,
                              image_depart_url, seed,
                              last_frame_url=last_frame_url, images=images)
    except ValueError as exc:
        return {"ok": False, "chemin_local": None, "cache": False,
                "bloquant": True, "erreur": f"{exc} Repli stock licencié."}
    dossier = Path(dossier_donnees) / "agnes"
    dossier.mkdir(parents=True, exist_ok=True)
    cle = cle_plan(prompt, duree_s, orientation, seed, image_depart_url,
                   last_frame_url, images)
    destination = dossier / f"plan_{cle}.mp4"
    etat = _charger_etat(dossier_donnees)
    plan = etat["plans"].get(cle) or {}
    if destination.exists():
        if fichier_mp4_valide(destination):
            return {"ok": True, "chemin_local": str(destination),
                    "cache": True, "erreur": "",
                    "video_id": plan.get("video_id", "")}
        destination.unlink(missing_ok=True)  # cache corrompu : jamais monté
    headers = {**_UA, "Authorization": f"Bearer {cle_api}",
               "Content-Type": "application/json"}
    attente_file = 0.0
    async with httpx.AsyncClient(timeout=60, follow_redirects=True,
                                 transport=transport) as client:
        video_id = plan.get("video_id") or ""
        if not video_id:
            # File ~1/min : attente bornée (horloge Mac décalée dans
            # le futur = attente d'au plus un intervalle, jamais 1 jour).
            derniere = float(etat.get("derniere_creation") or 0)
            ecoule = horloge() - derniere
            if derniere and ecoule < intervalle_s:
                attente_file = min(float(intervalle_s),
                                   max(0.0, intervalle_s - ecoule))
                if attente_file:
                    await dormir(attente_file)
                etat = _charger_etat(dossier_donnees)
            # Réserver le créneau AVANT l'appel : un crash ou une
            # production parallèle ne crée pas deux tâches la même minute.
            etat["derniere_creation"] = horloge()
            _sauver_etat(dossier_donnees, etat)
            try:
                r = await client.post(f"{BASE}/videos", json=corps,
                                      headers=headers)
            except Exception as exc:
                # POST non idempotent : pas de retry aveugle (la tâche
                # a pu être créée côté Agnes).
                return {"ok": False, "chemin_local": None, "cache": False,
                        "bloquant": True, "reessayable": True,
                        "erreur": "Agnes injoignable à la création "
                                  f"({type(exc).__name__}) : vérifie ta "
                                  "connexion puis relance ; repli stock "
                                  "pour cette production."}
            if r.status_code >= 400:
                if r.status_code in (400, 401, 402, 403):
                    # Validation/auth avant file : libérer le créneau.
                    etat["derniere_creation"] = derniere
                    _sauver_etat(dossier_donnees, etat)
                return message_erreur_http(
                    r.status_code, _detail_erreur(r, cle_api), "création")
            try:
                data = r.json()
            except ValueError:
                data = {}
            video_id = _extraire_id(data)
            etat["plans"][cle] = {"video_id": video_id, "prompt": prompt,
                                  "duree_s": duree_s, "mode": corps["mode"],
                                  "statut": _statut(data) or "cree",
                                  "cree_le": horloge()}
            _sauver_etat(dossier_donnees, etat)
            if _statut(data) in ("completed", "succeeded", "success", "done") \
                    and _extraire_url(data):
                return await _telecharger(client, _extraire_url(data),
                                          destination, cle, video_id, etat,
                                          dossier_donnees, attente_file)
            if not video_id:
                return {"ok": False, "chemin_local": None, "cache": False,
                        "bloquant": True,
                        "erreur": "Agnes n'a pas renvoyé de video_id : "
                                  "impossible de suivre la tâche, repli "
                                  "stock. Action : relancer plus tard."}
        # Polling / reprise : jamais recréer une tâche existante.
        debut = horloge()
        erreurs_consecutives = 0
        delai_poll = 2  # doc Agnes : poller toutes les 1-2 s
        while horloge() - debut < delai_max_s:
            try:
                r = await client.get(
                    URL_SUIVI,
                    params={"video_id": video_id, "model_name": MODELE},
                    headers=headers)
            except Exception:
                erreurs_consecutives += 1
                if erreurs_consecutives >= 6:
                    return {"ok": False, "chemin_local": None,
                            "cache": False, "bloquant": True,
                            "reessayable": True,
                            "erreur": "suivi Agnes injoignable (6 échecs) : "
                                      "tâche conservée, reprise à la "
                                      "prochaine production, repli stock."}
                await dormir(delai_poll)
                continue
            if r.status_code in (400, 401, 402, 403, 404):
                if r.status_code == 404:
                    etat["plans"][cle] = None
                    _sauver_etat(dossier_donnees, etat)
                return message_erreur_http(
                    r.status_code, _detail_erreur(r, cle_api), "suivi")
            if r.status_code == 429 or r.status_code >= 500:
                erreurs_consecutives += 1
                if erreurs_consecutives >= 6:
                    return message_erreur_http(
                        r.status_code, _detail_erreur(r, cle_api), "suivi")
                attente = delai_poll
                try:
                    attente = min(60, max(delai_poll,
                                          int(r.headers.get("retry-after") or 0)))
                except ValueError:
                    pass
                await dormir(attente)
                continue
            if r.status_code >= 400:
                return message_erreur_http(
                    r.status_code, _detail_erreur(r, cle_api), "suivi")
            try:
                data = r.json()
            except ValueError:
                data = {}
            if not isinstance(data, dict) or not _statut(data):
                # 200 illisible (page HTML, proxy) : ne pas boucler 900 s.
                erreurs_consecutives += 1
                if erreurs_consecutives >= 6:
                    return {"ok": False, "chemin_local": None,
                            "cache": False, "bloquant": True,
                            "reessayable": True,
                            "erreur": "suivi Agnes illisible (réponse sans "
                                      "statut) : tâche conservée, reprise "
                                      "à la prochaine production, repli "
                                      "stock."}
                await dormir(delai_poll)
                continue
            erreurs_consecutives = 0
            statut = _statut(data)
            url = _extraire_url(data)
            etat["plans"][cle] = {**etat["plans"].get(cle, {}),
                                  "video_id": video_id,
                                  "statut": statut or "en_cours"}
            _sauver_etat(dossier_donnees, etat)
            if statut in ("failed", "error", "cancelled", "canceled"):
                etat["plans"][cle] = None
                _sauver_etat(dossier_donnees, etat)
                detail = _detail_erreur(r, cle_api) if isinstance(data, dict) else ""
                return {"ok": False, "chemin_local": None, "cache": False,
                        "bloquant": False,
                        "erreur": f"génération Agnes échouée ({statut})"
                                  + (f" : {detail}" if detail else "")
                                  + " : repli stock licencié, nouvel essai "
                                    "possible à la prochaine production."}
            if statut in ("completed", "succeeded", "success", "done"):
                if url:
                    return await _telecharger(client, url, destination, cle,
                                              video_id, etat, dossier_donnees,
                                              attente_file)
                erreurs_consecutives += 1
                if erreurs_consecutives >= 6:
                    return {"ok": False, "chemin_local": None, "cache": False,
                            "bloquant": True,
                            "erreur": "Agnes dit « completed » sans URL de "
                                      "clip : tâche conservée, repli stock."}
            # queued/processing : une URL éventuelle est un aperçu,
            # jamais le clip final — on attend le statut terminal.
            await dormir(delai_poll)
            delai_poll = min(10, delai_poll + 3)
    return {"ok": False, "chemin_local": None, "cache": False,
            "bloquant": True, "reessayable": True,
            "erreur": "Agnes toujours en file après "
                      f"{delai_max_s} s : tâche conservée, reprise "
                      "automatique à la prochaine production, repli "
                      "stock pour celle-ci."}


async def _telecharger(client, url, destination, cle, video_id, etat,
                       dossier_donnees, attente_file) -> dict:
    url = urljoin(BASE + "/", str(url or ""))
    partiel = destination.with_suffix(".part")
    total = 0
    try:
        async with client.stream("GET", url, headers=_UA) as r:
            if r.status_code != 200:
                return {"ok": False, "chemin_local": None, "cache": False,
                        "code_http": r.status_code, "bloquant": True,
                        "erreur": f"téléchargement du clip Agnes refusé "
                                  f"(HTTP {r.status_code}) : lien expiré "
                                  "possible, relance la production pour "
                                  "reprendre la tâche ; repli stock."}
            type_contenu = str(r.headers.get("content-type") or "").lower()
            if "text/html" in type_contenu or "application/json" in type_contenu:
                return {"ok": False, "chemin_local": None, "cache": False,
                        "bloquant": True,
                        "erreur": "Agnes a renvoyé une page au lieu du clip "
                                  f"({type_contenu}) : repli stock."}
            with partiel.open("wb") as f:
                async for bloc in r.aiter_bytes(262144):
                    total += len(bloc)
                    if total > 80_000_000:
                        partiel.unlink(missing_ok=True)
                        return {"ok": False, "chemin_local": None,
                                "cache": False, "bloquant": True,
                                "erreur": "clip Agnes trop gros (>80 Mo), "
                                          "refusé : repli stock"}
                    f.write(bloc)
    except Exception as exc:
        partiel.unlink(missing_ok=True)
        return {"ok": False, "chemin_local": None, "cache": False,
                "bloquant": True, "reessayable": True,
                "erreur": "téléchargement Agnes interrompu "
                          f"({type(exc).__name__}) : tâche conservée, "
                          "reprise à la prochaine production, repli stock."}
    if not fichier_mp4_valide(partiel):
        partiel.unlink(missing_ok=True)
        return {"ok": False, "chemin_local": None, "cache": False,
                "bloquant": True,
                "erreur": "clip Agnes illisible (pas un MP4 valide), "
                          "refusé : repli stock licencié."}
    partiel.replace(destination)
    etat["plans"][cle] = {**etat["plans"].get(cle, {}),
                          "video_id": video_id, "statut": "pret",
                          "chemin_local": str(destination)}
    _sauver_etat(dossier_donnees, etat)
    return {"ok": True, "chemin_local": str(destination), "cache": False,
            "erreur": "", "video_id": video_id,
            "attente_file_s": round(attente_file, 1)}


def media_plan(resultat: dict, sujet: str, duree_s: int,
               orientation: str = "portrait") -> dict:
    """Média au format du moteur vidéo, licence/origine honnêtes :
    plan généré par IA, étiqueté reconstitution, jamais une archive."""
    return {"source": "Agnes AI (généré)", "type": "video",
            "titre": f"Reconstitution générée — {sujet}"[:200],
            "url": "", "page": "https://apihub.agnes-ai.com",
            "licence": "Plan généré par IA (Agnes Video 2.5 Flash, "
                       "promo gratuite) — reconstitution, pas une archive",
            "licence_url": "", "auteur": "Agnes AI",
            "attribution": "Plan de reconstitution généré par Agnes AI "
                           "(contenu IA étiqueté)",
            "largeur": 720 if orientation == "portrait" else 1280,
            "hauteur": 1280 if orientation == "portrait" else 704,
            "duree": duree_s,
            "chemin_local": resultat["chemin_local"],
            "visuel_reel": True, "genere_ia": True}


def etat_agnes(cle_presente: bool, dossier_donnees: Path) -> dict:
    etat = _charger_etat(dossier_donnees)
    plans = etat.get("plans") or {}
    return {"modele": MODELE, "base": BASE, "cle_presente": cle_presente,
            "note_promo": NOTE_PROMO,
            "plans_en_cache": sum(
                1 for p in plans.values()
                if p.get("chemin_local")
                and Path(p["chemin_local"]).exists()),
            "plans_en_file": sum(
                1 for p in plans.values()
                if p.get("statut") not in ("pret", None, "")),
            "duree_clip": f"{DUREE_CLIP_MIN}-{DUREE_CLIP_MAX} s, 720p",
            "limite": "~1 requête/minute, file + cache + reprise",
            "styles_cinema": sorted(STYLES_CINEMA),
            "mouvements_camera": list(MOUVEMENTS_CAMERA)}

# --- v6.15 : idées film maker (analyse dépôts Laurent voanh, code original)
# Aucune licence dans ses dépôts : idées reprises, zéro code copié.
STYLES_CINEMA = {
    "documentaire": "photorealistic documentary, natural light, slow dolly",
    "cinema_noir": "film noir, chiaroscuro, rain, deep shadows, 35mm grain",
    "epique": "epic cinematic scale, golden hour, sweeping crane shot",
    "archives": "aged archival footage look, subtle grain, muted colours",
    "mystere": "dark mystery mood, fog, single light source, slow push-in",
    "anime": "anime film style, clean lines, vibrant colour",
    "cyberpunk": "cyberpunk neon city, rain reflections, teal and magenta",
    "manga": "manga-inspired monochrome with screentone shading",
}
MOUVEMENTS_CAMERA = ("slow push-in", "tracking shot", "pan left to right",
                     "crane up reveal", "handheld documentary",
                     "static locked shot", "orbit around subject")

def prompt_style(sujet, texte_scene, orientation, style="documentaire",
                 camera="slow push-in", continuite=""):
    base = prompt_plan(sujet, texte_scene, orientation)
    desc = STYLES_CINEMA.get(style, STYLES_CINEMA["documentaire"])
    cam = camera if camera in MOUVEMENTS_CAMERA else MOUVEMENTS_CAMERA[0]
    suite = (f" Continuity: same characters, costumes, location and "
             f"lighting as previous shot: {continuite[:160]}."
             if continuite else "")
    return f"{base} Visual style: {desc}. Camera: {cam}.{suite}"

def plan_film(scenes, style="documentaire", graine_base=42):
    """Mode film : enchaînement cohérent de clips. Même graine de base,
    continuité décrite d'une scène à l'autre, caméra variée. La
    continuité par image exige une URL PUBLIQUE de la dernière image
    du clip précédent (first_frame, mode keyframe) : un fichier local
    du Mac n'est pas joignable par Agnes, on ne le prétend pas."""
    plans, precedente = [], ""
    for i, scene in enumerate(scenes):
        texte = scene.get("texte", "") if isinstance(scene, dict) else str(scene)
        plans.append({
            "index": i, "texte": texte, "style": style,
            "camera": MOUVEMENTS_CAMERA[i % len(MOUVEMENTS_CAMERA)],
            "seed": graine_base, "continuite": precedente,
            "mode": "keyframe" if i else "text",
            "first_frame_url": None,
            "first_frame_requis": bool(i),
            "note_continuite": ("fournir l'URL publique de la dernière "
                                "image du clip précédent, sinon continuité "
                                "par le texte + la graine seulement"
                                if i else ""),
            "duree_s": max(DUREE_CLIP_MIN, min(DUREE_CLIP_MAX,
                           int(scene.get("duree_s", 8)) if isinstance(scene, dict) else 8))})
        precedente = " ".join(texte.split())[:160]
    return plans


def _url_publique(url: str, champ: str) -> str:
    url = str(url or "").strip()
    parsed = urlparse(url)
    hote = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not hote \
            or hote in ("localhost",) or hote.startswith(("127.", "10.", "192.168.", "172.16.", "172.17.", "172.18.", "172.19.", "172.2", "172.30.", "172.31.")) \
            or hote.endswith(".local"):
        raise ValueError(
            f"{champ} doit être une URL publique http(s) joignable par "
            f"Agnes (reçu : {url[:80] or 'vide'}) : un fichier local du "
            "Mac ne marche pas.")
    return url


def corps_requete(prompt, duree_s, orientation, image_depart_url="",
                  seed=None, last_frame_url="", images=None):
    """Corps EXACT de l'API officielle agnes-video-2.5-flash
    (doc Agnes 2026-12) : mode obligatoire, seconds en CHAÎNE
    "4"-"12", size="720P" (seule valeur flash), aspect_ratio,
    first_frame/last_frame en mode keyframe, images (≤5) en mode
    reference. Les anciens champs duration/resolution/image_url
    faisaient refuser chaque création en HTTP 400."""
    duree = max(DUREE_CLIP_MIN, min(DUREE_CLIP_MAX, int(duree_s or 8)))
    corps = {"model": MODELE, "prompt": str(prompt or "").strip(),
             "seconds": str(duree), "size": "720P", "n": 1,
             "aspect_ratio": "9:16" if orientation == "portrait" else "16:9"}
    images = [str(u).strip() for u in (images or []) if str(u or "").strip()]
    if image_depart_url or last_frame_url:
        if images:
            raise ValueError("first_frame/last_frame (keyframe) et images "
                             "(reference) sont incompatibles dans une "
                             "même requête Agnes.")
        corps["mode"] = "keyframe"
        if image_depart_url:
            corps["first_frame"] = _url_publique(image_depart_url, "first_frame")
        if last_frame_url:
            corps["last_frame"] = _url_publique(last_frame_url, "last_frame")
    elif images:
        if len(images) > 5:
            raise ValueError("images : 5 références maximum pour "
                             "agnes-video-2.5-flash.")
        corps["mode"] = "reference"
        corps["images"] = [_url_publique(u, "images") for u in images]
    else:
        corps["mode"] = "text"
    if seed is not None:
        corps["seed"] = int(seed)
    return corps
