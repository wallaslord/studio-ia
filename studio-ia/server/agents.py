"""STUDIO-IA (nom de travail) — fabrique de contenu autonome.

Projet neuf et séparé de STAR-IA/JARVIS, construit sur la même base
technique éprouvée : fournisseurs gratuits/locaux, coffre de jetons local
0600, routines quotidiennes, production vidéo locale ffmpeg.

7 agents : 1 Cerveau/Orchestrateur, 2 Veille Tendances, 3 Scénariste
TikTok, 4 Producteur TikTok, 5 Scénariste YouTube, 6 Producteur YouTube,
7 Analyste Monétisation & Apprentissage.

Règles absolues : contenu 100 % original, comptes officiels de Wallas
uniquement (OAuth, jamais de mot de passe), aucun faux compte, aucun
contournement CAPTCHA, aucun achat de vues, file de validation par défaut,
pilote automatique activé par Wallas lui-même, pause d'urgence réelle,
chiffres réels uniquement, aucun revenu promis ni inventé, aucun payant
silencieux.
"""
from __future__ import annotations

import asyncio
import contextlib
import base64
import hashlib
import json
import math
import os
import re
import secrets
from urllib.parse import urlencode
import shutil
import subprocess
import tempfile
import threading
try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None
import unicodedata
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from . import agnes, cadrage, moteur_video, voix as voix_module

# Version servie par CE processus. L'installateur et l'interface la
# comparent à la version attendue pour éliminer l'hypothèse « ancien
# serveur encore en marche sur le port 7895 » (diagnostic v6.7).
STUDIO_VERSION = "6.19"

SEUILS = {
    "verifie_le": "2026-12-30",
    "tiktok": {"programme": "TikTok Creator Rewards Program", "abonnes": 10000,
               "vues_30_jours": 100000, "duree_min_secondes": 60,
               "conditions": "18 ans+, compte personnel en règle, France "
                             "éligible, vidéos originales >= 1 minute, "
                             "1 000 vues qualifiées par vidéo.",
               "source": "https://www.tiktok.com/legal/page/global/tiktok-creator-rewards-program-eea/en"},
    "youtube": {"programme": "YouTube Partner Program", "abonnes": 1000,
                "heures_12_mois": 4000, "vues_shorts_90_jours": 10000000,
                "conditions": "1 000 abonnés + 4 000 h qualifiées/12 mois OU "
                              "10 M vues Shorts qualifiées/90 jours ; "
                              "validation + AdSense.",
                "source": "https://support.google.com/youtube/answer/72851"},
}

AGENTS = [
    {"id": "cerveau", "nom": "🧠 Cerveau · Orchestrateur",
     "role": "Décide du plan du jour, distribue le travail aux 6 agents, "
             "arbitre sujets et heures, tient le journal."},
    {"id": "veille", "nom": "📡 Veille Tendances",
     "role": "Lit les signaux publics qui montent (actualité, RSS), "
             "note les sujets, écarte les niches exclues."},
    {"id": "scenariste_tiktok", "nom": "✍️ Scénariste TikTok",
     "role": "Accroche 3 secondes, rétention, > 1 minute, hashtags."},
    {"id": "producteur_tiktok", "nom": "🎬 Producteur TikTok",
     "role": "Vidéo verticale 1080×1920, voix, sous-titres, QC, "
             "publication API officielle."},
    {"id": "scenariste_youtube", "nom": "✍️ Scénariste YouTube",
     "role": "Shorts et formats longs, titres pensés clic, description, tags."},
    {"id": "producteur_youtube", "nom": "🎬 Producteur YouTube",
     "role": "Production, QC, publication API officielle YouTube."},
    {"id": "analyste", "nom": "📊 Analyste Monétisation",
     "role": "Vues, abonnés, seuils, revenus réels, apprentissage, "
             "rapport quotidien."},
]

_EXCLUS = ("football", "pronostic", "pari sportif", "paris sportifs",
           "bookmaker", "casino", "revenu garanti", "crypto miracle",
           "gagner de l'argent facilement")


class ErreurStudio(ValueError):
    def __init__(self, message, statut="validation", http_status=400,
                 detail_technique="", suggestions=None):
        super().__init__(message)
        self.statut, self.http_status = statut, http_status
        # stderr ffmpeg exact, affichable/copiable dans la page (v5.2).
        self.detail_technique = str(detail_technique or "")[:4000]
        # v6.19 : alternatives en un clic (durée atteignable, sujets
        # voisins documentés) au lieu d'un refus sec.
        self.suggestions = list(suggestions or [])[:6]


# ——— Stockage local du projet (séparé de STAR-IA) ———

def dossier() -> Path:
    env = os.environ.get("STUDIO_IA_DIR", "").strip()
    return Path(env) if env else Path.home() / "STUDIO-IA-DONNEES"


def _etat_defaut() -> dict:
    return {"reglages": {"pilote_automatique": False, "pause_urgence": False,
                         "heures": {"tiktok": "18:30", "youtube": "18:00"},
                         "routines_actives": True,
                         "tiktok_mode": "brouillon", "tiktok_environnement": "",
                         "tiktok_audit_ok": False,
                         "youtube_programme": False,
                         "moteur_video": "interne",
                         "durees_videos": {"tiktok": 90, "youtube": 180},
                         "format_video": "vertical",
                         "voix": "edge_denise",
                         "debit_voix_par_voix": {},
                         "plans_agnes_max": 12, "mode_vraie_video": True,
                         "preset_duree": "personnalisee",
                         "cles_testees": {},
                         "youtube_client_type": "inconnu",
                         "test_production_ok_le": None},
            "file": [], "journal": [], "metriques": [],
            "dernieres_executions": {}, "activite": {}, "plan_du_jour": None,
            "liens_affiliation": [], "credits_medias": [],
            "apprentissage": {"niches": {}, "accroches": {}, "heures": {},
                              "durees": {}, "formats": {}, "observations": 0},
            "decisions": [], "performances": [], "quotas": [],
            "documentaires": [], "articles": [], "campagnes": [],
            "finances": [], "executions_agents": [], "recherches": [],
            "bibliotheque_medias": [], "alertes": []}


def _quarantaine(chemin: Path) -> None:
    """Copie horodatee/hash d'un fichier illisible, jamais ecrase."""
    try:
        brut = chemin.read_bytes()
    except OSError:
        return
    empreinte = hashlib.sha256(brut).hexdigest()[:12]
    cible = chemin.parent / f"{chemin.stem}-corrompu-{empreinte}.json"
    if not cible.exists():
        try:
            cible.write_bytes(brut)
            os.chmod(cible, 0o600)
        except OSError:
            pass


def charger() -> dict:
    # v6.18 : etat.json illisible != repartir de zero en silence (cela
    # perdait tiktok_environnement=sandbox et rendait le compte TikTok
    # connecte invisible). Quarantaine + restauration depuis etat.bak.
    chemin = dossier() / "etat.json"
    data = None
    try:
        lu = json.loads(chemin.read_text(encoding="utf-8"))
        data = lu if isinstance(lu, dict) else None
        if data is None and chemin.exists():
            _quarantaine(chemin)
    except (OSError, ValueError):
        if chemin.exists():
            _quarantaine(chemin)
    if data is None:
        try:
            lu = json.loads((dossier() / "etat.bak").read_text(
                encoding="utf-8"))
            data = lu if isinstance(lu, dict) else None
        except (OSError, ValueError):
            data = None
    if data is None:
        return _etat_defaut()
    base = _etat_defaut()
    for cle in base:
        if cle not in data or type(data[cle]) is not type(base[cle]):
            data[cle] = base[cle]
    base["reglages"].update(data["reglages"])
    data["reglages"] = base["reglages"]
    if data["reglages"].get("voix") == "kokoro_ff_siwis" \
            and not data["reglages"].get("voix_choisie_par_wallas") \
            and not data["reglages"].get("voix_migree_v613"):
        data["reglages"]["voix"] = "edge_denise"
        data["reglages"]["voix_migree_v613"] = True
    normaliser_coherence(data)
    return data


def qc_ok(entree) -> bool:
    """Une vidéo n'est publiable que si son QC prouve piste vidéo,
    image visible, voix audible ET publiable, durée conforme et
    part de photos <= 20 %. Avant, une vidéo musique-seule (voix
    absente) ou en voix macOS say (licence non commerciale)
    passait « prête » dès que la musique rendait l'audio audible."""
    video = (entree or {}).get("video") or {}
    qc = video.get("qc") or {}
    composition = qc.get("composition_visuels") or {}
    script = (entree or {}).get("script") or {}
    sujet_script = script.get("sujet_verrouille") or script.get("sujet_propre")
    sujet_item = (entree or {}).get("sujet") or ""
    exiger_videos = bool(
        script.get("exiger_videos_uniquement")
        or composition.get("exiger_videos_uniquement")
        or _demande_videos_sans_photos(sujet_script, sujet_item))
    part_photos = composition.get("part_photos")
    types_visuels = qc.get("types_visuels") or []
    videos_only_ok = (
        part_photos is not None and float(part_photos) == 0
        and bool(types_visuels)
        and all(t == "video" for t in types_visuels))
    return bool(video.get("chemin") and qc.get("ok")
                and qc.get("piste_video") and qc.get("image_visible")
                and qc.get("audio_audible")
                and qc.get("voix_ok") and qc.get("voix_publiable")
                and qc.get("duree_conforme") is not False
                and (part_photos is None
                     or float(part_photos) <= PART_PHOTOS_MAX)
                and (not exiger_videos or videos_only_ok)
                and int(qc.get("visuels_reels") or 0) >= 1)


def normaliser_coherence(etat: dict) -> dict:
    """Répare les états incohérents hérités (v5.2, preuve Mac du
    2026-12-30 : « piste vidéo non » mais « Prête à publier »).
    QC en échec => statut échec + erreur lisible, publication bloquée."""
    for item in etat.get("file", []):
        if item.get("statut") == "publie":
            continue
        if item.get("video") and not qc_ok(item):
            item["statut"] = "echec"
            item.setdefault("erreur_production", {
                "message": "Contrôle qualité en échec : la vidéo produite "
                           "n'a pas de piste vidéo, d'image visible ou de "
                           "visuel réel licencié (anciennes diapos texte "
                           "refusées). Elle ne sera pas publiée. Réessaie "
                           "la production v6.",
                "date": _now().isoformat()})
        elif item.get("statut") == "pret_a_publier" and not item.get("video"):
            # « Prête » sans vidéo = mensonge : retour en validation.
            item["statut"] = "en_validation"
    for projet in etat.get("documentaires", []) or []:
        if projet.get("video") and not qc_ok(projet) \
                and projet.get("statut") != "publie":
            projet["statut"] = "echec"
            projet.setdefault("erreur_production", {
                "message": "Contrôle qualité en échec : documentaire sans "
                           "piste vidéo, image visible ou visuel réel "
                           "licencié. Réessaie la production v6.",
                "date": _now().isoformat()})
    return etat


def sauver(etat: dict) -> None:
    d = dossier()
    d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    # Sauvegarde du dernier etat valide avant remplacement (v6.18).
    try:
        actuel = json.loads((d / "etat.json").read_text(encoding="utf-8"))
        if isinstance(actuel, dict):
            (d / "etat.bak").write_text(json.dumps(
                actuel, ensure_ascii=False, indent=2), encoding="utf-8")
            os.chmod(d / "etat.bak", 0o600)
    except (OSError, ValueError):
        pass
    fd, tmp = tempfile.mkstemp(dir=str(d), prefix=".etat-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(etat, ensure_ascii=False, indent=2))
            f.flush(); os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, d / "etat.json")
        os.chmod(d / "etat.json", 0o600)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _journal(etat, evenement, detail="", plateforme="", item_id=""):
    entree = {"id": uuid.uuid4().hex[:12], "date": _now().isoformat(),
              "evenement": evenement, "detail": str(detail)[:500],
              "plateforme": plateforme, "item_id": item_id}
    etat["journal"].append(entree)
    etat["journal"] = etat["journal"][-500:]
    return entree


def action_pour_erreur(message: str, statut: str = "") -> str:
    """Action concrète associée à une erreur, affichée dans le journal
    et renvoyée par l'API : cause exacte + quoi faire, jamais un
    simple « erreur » sans suite."""
    t = (str(message or "") + " " + str(statut or "")).lower()
    if "ffmpeg" in t:
        return ("Installe ffmpeg gratuitement (voir le message), puis "
                "clique « Réessayer la production ».")
    if "agnes" in t and ("402" in t or "promo" in t or "quota" in t):
        return ("Promo Agnes peut-être terminée : aucun payant engagé, "
                "repli stock licencié. Vérifie ton compte Agnes ou "
                "continue en stock seul.")
    if "clé" in t or "cle" in t or "jeton" in t or "autorisation" in t:
        return ("Ouvre 🔑 Mes clés API, vérifie la carte du service, "
                "enregistre puis clique « Tester la clé ».")
    if "introuvable" in t:
        return ("Rafraîchis la page : l'élément a peut-être été "
                "supprimé ou remplacé. Relance ensuite l'action.")
    if "durée" in t or "duree" in t or "tolerance" in t:
        return ("Réduis la durée cible ou choisis un sujet plus "
                "documenté, puis régénère.")
    if "visuel" in t or "photo" in t or "qc" in t or "qualité" in t:
        return ("Ajoute une clé gratuite Agnes/Pexels/Pixabay dans "
                "🔑 Mes clés API ou choisis un sujet mieux couvert, "
                "puis réessaie la production.")
    if "sujet" in t or "dérive" in t or "derive" in t:
        return "Régénère le script sur le sujet imposé verrouillé."
    if "pause" in t:
        return "Lève la pause d'urgence (bouton en bas du menu), puis relance."
    return ("Réessaie une fois ; si ça recommence, copie le détail "
            "technique du journal et envoie-le à Bulle.")


def journaliser_erreur(cause: str, statut: str = "erreur",
                       detail_technique: str = "") -> dict:
    """Journal d'erreurs visible : chaque erreur d'API est persistée
    avec cause exacte, action à faire et détail technique masqué."""
    cause = _masquer(str(cause or "Erreur inconnue"))[:500]
    entree = {"niveau": "erreur", "cause": cause,
              "action": action_pour_erreur(cause, statut),
              "statut": statut,
              "detail_technique": _masquer(detail_technique)[:2000]}
    try:
        etat = charger()
        e = _journal(etat, "erreur", cause)
        e.update(entree)
        sauver(etat)
    except Exception:
        pass
    return entree


def valider_style(style_cinema=None, mode_film=False) -> dict:
    style = str(style_cinema or "documentaire").strip().lower()
    if style not in agnes.STYLES_CINEMA:
        raise ErreurStudio(
            "Style cinéma inconnu : choisis parmi "
            + ", ".join(sorted(agnes.STYLES_CINEMA)) + ".")
    return {"style_cinema": style, "mode_film": bool(mode_film)}


def _activite(etat, agent, etape, detail=""):
    etat["activite"][agent] = {"agent": agent, "etape": etape,
                               "detail": str(detail)[:300],
                               "depuis": _now().isoformat()}


# ——— Coffre de jetons OAuth (0600, jamais affichés) ———

def _coffre_path() -> Path:
    return dossier() / "coffre.json"


CONNECTEURS_CLES = ("tiktok", "youtube", "pixabay", "pexels", "openverse",
                   "jamendo", "youtube_api_key", "coverr", "instagram",
                   "facebook", "wordpress",
                   # v6.2 : OAuth durable (échange de code + refresh auto)
                   "youtube_client_id", "youtube_client_secret",
                   "youtube_refresh", "youtube_expire",
                   "tiktok_client_key", "tiktok_client_secret",
                   "tiktok_refresh", "tiktok_expire",
                   # v6.9 : Sandbox TikTok, identifiants et jetons séparés
                   "tiktok_sandbox_client_key",
                   "tiktok_sandbox_client_secret", "tiktok_sandbox",
                   "tiktok_sandbox_refresh", "tiktok_sandbox_expire",
                   "tiktok_pkce_verifier",
                   # v6.13 : plans générés Agnes (promo gratuite)
                   "agnes",
                   # v6.3 : identifiants Meta nécessaires à la publication
                   "instagram_user_id", "facebook_page_id")


# v6.18 — coffre increvable (plainte Wallas 30/12 23:17 : TikTok
# connecte en v6.11 plus reconnu apres v6.18 + cle Agnes).
# Causes corrigees : (1) coffre illisible ecrase par {} + la seule
# nouvelle cle (ajouter Agnes pouvait effacer TikTok/YouTube) ;
# (2) lectures-ecritures concurrentes sans verrou (refresh auto contre
# enregistrement de cle) ; (3) aucune sauvegarde/restauration ;
# (4) environnement TikTok perdu -> jeton Sandbox invisible.
# Regles : verrou fichier, quarantaine au lieu d'ecrasement,
# sauvegarde horodatee avant chaque ecriture (20 gardees) + coffre.bak,
# restauration automatique, migration des anciens emplacements,
# dossier 0700 / coffre 0600, valeurs jamais affichees.
_VERROU_COFFRE = threading.RLock()


@contextlib.contextmanager
def _verrou_coffre():
    with _VERROU_COFFRE:
        d = dossier()
        d.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
        fd = os.open(d / ".coffre.lock", os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            try:
                if fcntl is not None:
                    fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)


def _lire_dict(chemin: Path):
    """(dict|None, existe) — None si illisible ou pas un objet JSON."""
    try:
        lu = json.loads(chemin.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, False
    except (OSError, ValueError):
        return None, True
    return (lu, True) if isinstance(lu, dict) else (None, True)


def _coffre_valide(brut) -> dict:
    return {k: v for k, v in (brut or {}).items()
            if k in CONNECTEURS_CLES and isinstance(v, str) and v}


def _anciens_coffres() -> list:
    """Anciens emplacements possibles (migration, cles manquantes seules)."""
    candidats = []
    for morceau in os.environ.get("STUDIO_IA_ANCIENS_COFFRES", "").split(":"):
        if morceau.strip():
            candidats.append(Path(morceau.strip()))
    if not os.environ.get("STUDIO_IA_DIR", "").strip():
        maison = Path.home()
        candidats += [
            maison / "Desktop/STUDIO-IA/coffre.json",
            maison / "Desktop/STUDIO-IA/data/coffre.json",
            maison / "Desktop/STUDIO-IA/STUDIO-IA-DONNEES/coffre.json",
            maison / "STUDIO-IA-DONNEES/coffre.json",
        ]
    actuel = _coffre_path()
    vus, out = set(), []
    for c in candidats:
        try:
            cle = str(c.resolve())
        except OSError:
            cle = str(c)
        if cle != str(actuel) and cle not in vus:
            vus.add(cle); out.append(c)
    return out


def _sauvegardes_coffre() -> list:
    d = dossier()
    fichiers = sorted((d / "sauvegardes").glob("coffre-*.json")) \
        if (d / "sauvegardes").is_dir() else []
    if (d / "coffre.bak").exists():
        fichiers.append(d / "coffre.bak")
    return fichiers


def _ecrire_coffre_locked(coffre: dict) -> None:
    """Ecriture atomique + sauvegarde horodatee de l'ancien contenu."""
    d = dossier()
    d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    ancien, existe = _lire_dict(_coffre_path())
    if existe and ancien is not None and _coffre_valide(ancien):
        dossier_sauv = d / "sauvegardes"
        dossier_sauv.mkdir(exist_ok=True)
        try:
            os.chmod(dossier_sauv, 0o700)
        except OSError:
            pass
        horodatage = datetime.now().strftime("%Y-%m-%d-%H%M%S-%f")
        cible = dossier_sauv / f"coffre-{horodatage}.json"
        cible.write_text(json.dumps(_coffre_valide(ancien)),
                         encoding="utf-8")
        os.chmod(cible, 0o600)
        for vieux in sorted(dossier_sauv.glob("coffre-*.json"))[:-20]:
            vieux.unlink(missing_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(d), prefix=".coffre-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(coffre))
            f.flush(); os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, _coffre_path())
        os.chmod(_coffre_path(), 0o600)
        (d / "coffre.bak").write_text(json.dumps(coffre), encoding="utf-8")
        os.chmod(d / "coffre.bak", 0o600)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _lire_coffre_locked(strict: bool = False) -> dict:
    """Lit le coffre ; restaure/migre automatiquement si besoin.

    strict=True (ecriture) : coffre illisible sans sauvegarde =
    refus explicite, jamais d'ecrasement silencieux.
    """
    brut, existe = _lire_dict(_coffre_path())
    if brut is not None:
        # Coffre valide (meme vide apres suppression volontaire) :
        # on le respecte, aucune resurrection depuis les sauvegardes.
        return _coffre_valide(brut)
    if existe and brut is None:
        _quarantaine(_coffre_path())
    # Restauration : sauvegarde la plus recente, puis anciens lieux.
    restaure = {}
    for source in reversed(_sauvegardes_coffre()):
        lu, _ = _lire_dict(source)
        if lu and _coffre_valide(lu):
            restaure = _coffre_valide(lu)
            break
    if not restaure:
        for source in _anciens_coffres():
            lu, _ = _lire_dict(source)
            if lu:
                for k, v in _coffre_valide(lu).items():
                    restaure.setdefault(k, v)
    if restaure:
        _ecrire_coffre_locked(restaure)
        return restaure
    if existe and brut is None and strict:
        raise ErreurStudio(
            "Coffre local illisible : je refuse de l'ecraser pour ne "
            "pas perdre tes connexions. Une copie de quarantaine est "
            f"dans {dossier()} (coffre-corrompu-*.json). Envoie ce "
            "message a Bulle, ne reconnecte rien avant.")
    return _coffre_valide(brut)


def enregistrer_jeton(plateforme: str, jeton: str) -> dict:
    if plateforme not in CONNECTEURS_CLES:
        raise ErreurStudio("Plateforme inconnue.")
    jeton = str(jeton or "").strip()
    if plateforme == "wordpress":
        jeton = jeton.replace(" ", "")
    if not jeton or len(jeton) > 10000 or any(c.isspace() for c in jeton):
        raise ErreurStudio("Jeton invalide.")
    with _verrou_coffre():
        coffre = _lire_coffre_locked(strict=True)
        coffre[plateforme] = jeton
        _ecrire_coffre_locked(coffre)
    return comptes_connectes()


def _jeton(plateforme: str) -> str:
    with _verrou_coffre():
        return str(_lire_coffre_locked().get(plateforme) or "")


def coffre_sante() -> dict:
    """Diagnostic sans secret : chemin, nombre de cles, connexions."""
    with _verrou_coffre():
        coffre = _lire_coffre_locked()
    return {"chemin": str(_coffre_path()), "nombre_cles": len(coffre),
            "cles": sorted(coffre),
            "tiktok_sandbox_connecte": bool(coffre.get("tiktok_sandbox")),
            "tiktok_production_connecte": bool(coffre.get("tiktok")),
            "youtube_connecte": bool(coffre.get("youtube")),
            "agnes_cle_presente": bool(coffre.get("agnes")),
            "pixabay_cle_presente": bool(coffre.get("pixabay")),
            "pexels_cle_presente": bool(coffre.get("pexels"))}


def comptes_connectes() -> dict:
    with _verrou_coffre():
        coffre = _lire_coffre_locked()
    return {p: {"configured": bool(coffre.get(p)),
                "statut": "configured" if coffre.get(p)
                else "not_configured"}
            for p in CONNECTEURS_CLES}


# ——— v6.3 : Mes clés API, impossibles à rater ———
# Une carte par service, dans l'ordre utile à Wallas. Les secrets ne
# ressortent jamais de cette fonction : seulement connecté / non connecté
# et le dernier résultat de test (sans la clé).

CLES_API_CATALOGUE = [
    {"service": "pexels", "nom": "Pexels", "priorite": 1,
     "sert_a": "De vraies vidéos en mouvement dans chaque scène.",
     "champ": "Ta clé API Pexels", "placeholder": "Colle ta clé Pexels ici",
     "obtenir_url": "https://www.pexels.com/api/",
     "obtenir_label": "Obtenir ma clé gratuite",
     "etapes": ["Clique « Obtenir ma clé gratuite » et connecte-toi à ton compte Pexels.",
                "Crée une clé API gratuite (nom de l'app : STUDIO-IA).",
                "Copie la clé, colle-la dans le champ ci-dessous, puis Enregistrer.",
                "Clique « Tester la clé » : tu dois voir « Clé Pexels OK »."]},
    {"service": "youtube", "nom": "YouTube", "priorite": 2,
     "sert_a": "Publier sur ta chaîne et analyser les vidéos de ta niche.",
     "champ": "Clé API YouTube (données publiques)",
     "placeholder": "Colle ta clé API YouTube ici",
     "obtenir_url": "https://console.cloud.google.com/apis/credentials",
     "obtenir_label": "Ouvrir Google Cloud (gratuit)",
     "etapes": ["1. Dans Google, clique « Télécharger au format JSON » (fichier client_secret…).",
                "2. Importe ce fichier ici, en un clic ou par glisser-déposer : aucun copier-coller.",
                "3. Clique « Autoriser ma chaîne », accepte sur l'écran Google officiel, puis reviens ici.",
                "La clé API ci-dessous reste optionnelle pour les données publiques et les outliers."]},
    {"service": "tiktok", "nom": "TikTok", "priorite": 3,
     "sert_a": "Envoyer tes vidéos en brouillon TikTok, puis publier en direct après audit.",
     "champ": "Jeton d'accès TikTok", "placeholder": "Colle ton jeton TikTok ici",
     "obtenir_url": "https://developers.tiktok.com/",
     "obtenir_label": "Ouvrir TikTok Developers",
     "etapes": ["Crée une app développeur avec Login Kit, Content Posting API et Display API.",
                "Scopes revue : user.info.basic, user.info.profile, user.info.stats, video.list, video.upload et video.publish (active-les dans l'app Sandbox ET Production, puis ré-autorise ton compte). Avant approbation, crée un Sandbox et ajoute ton compte en Target user.",
                "Autorise ton propre compte sur l'écran TikTok officiel ; ne donne jamais ton mot de passe ici.",
                "Dans la section TikTok Sandbox ci-dessous, colle la client key/secret Sandbox puis clique « Connecter TikTok »."]},
    {"service": "instagram", "nom": "Instagram Reels", "priorite": 4,
     "sert_a": "Publier tes Reels via l'API officielle Meta.",
     "champ": "Jeton Meta Instagram", "placeholder": "Colle ton jeton Meta ici",
     "identifiant_champ": "ID du compte Instagram professionnel",
     "identifiant_placeholder": "Ex. : 17841400000000000",
     "obtenir_url": "https://developers.facebook.com/apps/",
     "obtenir_label": "Ouvrir Meta Developers",
     "etapes": ["Passe ton compte Instagram en professionnel (Créateur ou Entreprise), c'est gratuit dans l'app.",
                "Crée une app Meta, ajoute Instagram API et demande instagram_business_basic + instagram_business_content_publish (ou les scopes Facebook Login équivalents).",
                "Autorise ton compte sur l'écran Meta officiel et récupère le jeton + l'ID du compte Instagram professionnel.",
                "Colle les deux ci-dessous, enregistre, puis teste. Meta exige ensuite une URL publique HTTPS de la vidéo pour créer le Reel."]},
    {"service": "facebook", "nom": "Facebook Page / Reels", "priorite": 5,
     "sert_a": "Publier des Reels et vidéos sur ta Page Facebook.",
     "champ": "Jeton d'accès de ta Page Facebook",
     "placeholder": "Colle le jeton de ta Page ici",
     "identifiant_champ": "ID de ta Page Facebook",
     "identifiant_placeholder": "Ex. : 123456789012345",
     "obtenir_url": "https://developers.facebook.com/apps/",
     "obtenir_label": "Ouvrir Meta Developers",
     "etapes": ["Crée une app Meta et demande pages_show_list, pages_read_engagement et pages_manage_posts.",
                "Autorise ton compte sur l'écran Meta officiel et choisis ta Page.",
                "Récupère le jeton d'accès de la Page et l'ID de la Page, colle-les ci-dessous.",
                "Enregistre puis teste. Les Reels locaux de 90 secondes maximum partent directement, sans hébergement public."]},
    {"service": "agnes", "nom": "Agnes AI — plans vidéo générés",
     "priorite": 6,
     "sert_a": "Plans forts et reconstitutions générés (agnes-video-"
               "2.5-flash, clips 4-12 s 720p) mélangés au stock réel. "
               "GRATUIT EN PROMOTION LIMITÉE (prix de liste "
               "0,025 $/s), ~1 requête/minute : si la promo s'arrête, "
               "repli stock seul, jamais de payant silencieux.",
     "champ": "Ta clé API Agnes AI (champ dédié)",
     "placeholder": "Colle ta clé Agnes ici (celle de STAR-IA)",
     "obtenir_url": "https://apihub.agnes-ai.com",
     "obtenir_label": "Ouvrir Agnes AI",
     "etapes": ["Utilise la même clé Agnes que dans STAR-IA, ou crée "
                "un compte gratuit sur apihub.agnes-ai.com.",
                "Colle la clé ci-dessous, enregistre, puis teste. "
                "Elle reste dans le coffre local, jamais affichée.",
                "Sans clé, les vidéos se font en stock licencié seul."]},
    {"service": "pixabay", "nom": "Pixabay", "priorite": 7,
     "sert_a": "Vidéos et photos libres de secours quand Pexels ne suffit pas.",
     "champ": "Ta clé API Pixabay", "placeholder": "Colle ta clé Pixabay ici",
     "obtenir_url": "https://pixabay.com/api/docs/",
     "obtenir_label": "Obtenir ma clé gratuite",
     "etapes": ["Connecte-toi à Pixabay et ouvre la page API.",
                "Copie ta clé gratuite, colle-la ci-dessous, enregistre puis teste."]},
    {"service": "jamendo", "nom": "Jamendo", "priorite": 8,
     "sert_a": "Musiques libres supplémentaires, licence vérifiée piste par piste.",
     "champ": "Client ID Jamendo", "placeholder": "Colle ton Client ID Jamendo ici",
     "obtenir_url": "https://devportal.jamendo.com/",
     "obtenir_label": "Obtenir mon Client ID gratuit",
     "etapes": ["Crée une app gratuite dans le portail Jamendo.",
                "Copie le Client ID, colle-le ci-dessous, enregistre puis teste."]},
    {"service": "openverse", "nom": "Openverse", "priorite": 9,
     "sert_a": "Plus d'images libres CC0/CC BY, avec un quota supérieur.",
     "champ": "Jeton Openverse (optionnel)",
     "placeholder": "Colle ton jeton Openverse ici",
     "obtenir_url": "https://api.openverse.org/v1/auth_tokens/register/",
     "obtenir_label": "Créer un accès gratuit",
     "etapes": ["Openverse marche déjà sans clé, mais avec un petit quota.",
                "Crée un accès gratuit si tu veux plus de recherches, puis colle le jeton ci-dessous."]},
    {"service": "coverr", "nom": "Coverr", "priorite": 10,
     "sert_a": "Vidéos stock supplémentaires, palier gratuit limité.",
     "champ": "Clé API Coverr", "placeholder": "Colle ta clé Coverr ici",
     "obtenir_url": "https://coverr.co/developers",
     "obtenir_label": "Obtenir ma clé gratuite",
     "etapes": ["Crée une app gratuite Coverr et copie la clé.",
                "Colle-la ci-dessous. N'active aucun palier payant sans décider toi-même."]},
]

_CLE_CATALOGUE_PAR_SERVICE = {c["service"]: c for c in CLES_API_CATALOGUE}
_CLE_COFFRE_PAR_SERVICE = {
    "pexels": "pexels", "youtube": "youtube_api_key", "tiktok": "tiktok",
    "instagram": "instagram", "facebook": "facebook",
    "pixabay": "pixabay", "jamendo": "jamendo",
    "openverse": "openverse", "coverr": "coverr", "agnes": "agnes",
}
_IDENTIFIANT_COFFRE_PAR_SERVICE = {
    "instagram": "instagram_user_id", "facebook": "facebook_page_id",
}


def cles_api_etat() -> list:
    """État des cartes clés API, sans jamais exposer un secret."""
    reglages = charger()["reglages"]
    tests = reglages.get("cles_testees") or {}
    youtube_client_type = str(
        reglages.get("youtube_client_type") or "inconnu")
    out = []
    for carte in CLES_API_CATALOGUE:
        service = carte["service"]
        cle_presente = bool(_jeton(_CLE_COFFRE_PAR_SERVICE[service]))
        identifiant_present = True
        if service in _IDENTIFIANT_COFFRE_PAR_SERVICE:
            identifiant_present = bool(
                _jeton(_IDENTIFIANT_COFFRE_PAR_SERVICE[service]))
        oauth_present = bool(_jeton(service)) if service in (
            "youtube", "tiktok") else False
        if service == "tiktok":
            # v6.18 : le jeton Sandbox est une vraie connexion.
            oauth_present = oauth_present or bool(_jeton("tiktok_sandbox"))
            cle_presente = cle_presente or bool(_jeton("tiktok_sandbox"))
        configuree = bool((cle_presente or oauth_present)
                          and identifiant_present)
        dernier_test = tests.get(service)
        # « Connecté » seulement après un test officiel réussi. Une clé
        # simplement collée est « configurée », jamais présentée comme OK.
        connecte = bool(configuree and dernier_test
                        and dernier_test.get("ok"))
        out.append({**carte, "connecte": connecte,
                    "connectee": connecte,
                    "configuree": configuree,
                    "cle_presente": cle_presente,
                    "oauth_present": oauth_present,
                    "identifiant_present": identifiant_present,
                    "id_configure": bool(
                        service in _IDENTIFIANT_COFFRE_PAR_SERVICE
                        and identifiant_present),
                    "url_obtenir": carte["obtenir_url"],
                    "libelle_obtenir": carte["obtenir_label"],
                    "libelle_cle": carte["champ"],
                    "champ_id": carte.get("identifiant_champ", ""),
                    "libelle_id": carte.get("identifiant_champ", ""),
                    "dernier_test": dernier_test,
                    "oauth_configure": bool(
                        service == "youtube"
                        and _jeton("youtube_client_id")
                        and _jeton("youtube_client_secret")),
                    "youtube_client_type": (
                        youtube_client_type if service == "youtube" else ""),
                    "youtube_redirect_uri": (
                        youtube_redirect_uri(youtube_client_type)
                        if service == "youtube" else ""),
                    "studio_version": STUDIO_VERSION,
                    "chaine_connectee": bool(
                        service == "youtube" and _jeton("youtube"))})
    return out


def enregistrer_cle_api(service: str, cle: str,
                        identifiant: str = "") -> list:
    service = str(service or "").strip().lower()
    if service not in _CLE_CATALOGUE_PAR_SERVICE:
        raise ErreurStudio("Service inconnu : choisis une carte de "
                           "« Mes clés API ».")
    cle = agnes.nettoyer_cle(cle) if service in (
        "agnes", "pexels", "pixabay", "coverr") else str(cle or "").strip()
    identifiant = str(identifiant or "").strip()
    if not cle and not identifiant:
        raise ErreurStudio("Colle d'abord ta clé dans le champ de la carte, "
                           "puis clique Enregistrer.")
    if cle:
        enregistrer_jeton(_CLE_COFFRE_PAR_SERVICE[service], cle)
    if identifiant:
        cible = _IDENTIFIANT_COFFRE_PAR_SERVICE.get(service)
        if not cible:
            raise ErreurStudio("Ce service n'a pas besoin d'identifiant.")
        if not re.fullmatch(r"[A-Za-z0-9_-]{3,80}", identifiant):
            raise ErreurStudio("Identifiant invalide : copie uniquement "
                               "l'ID numérique du compte ou de la Page.")
        enregistrer_jeton(cible, identifiant)
    etat = charger()
    tests = dict(etat["reglages"].get("cles_testees") or {})
    tests.pop(service, None)
    etat["reglages"]["cles_testees"] = tests
    _journal(etat, "cle_api_enregistree",
             f"{_CLE_CATALOGUE_PAR_SERVICE[service]['nom']} : clé "
             "enregistrée au coffre local (valeur jamais affichée)")
    sauver(etat)
    return cles_api_etat()


def _resultat_test_cle(service: str, ok: bool, message: str,
                       http_status=None) -> dict:
    resultat = {"service": service, "ok": bool(ok), "message": message,
                "http_status": http_status, "date": _now().isoformat()}
    etat = charger()
    tests = dict(etat["reglages"].get("cles_testees") or {})
    tests[service] = resultat
    etat["reglages"]["cles_testees"] = tests
    sauver(etat)
    return resultat


async def tester_cle_api(service: str, transport=None) -> dict:
    """Test réel et minimal d'une clé, avec réponse claire en français."""
    service = str(service or "").strip().lower()
    carte = _CLE_CATALOGUE_PAR_SERVICE.get(service)
    if not carte:
        raise ErreurStudio("Service inconnu : choisis une carte de "
                           "« Mes clés API ».")
    nom = carte["nom"]
    cle = _jeton(_CLE_COFFRE_PAR_SERVICE[service])
    oauth = _jeton(service) if service in ("youtube", "tiktok") else ""
    identifiant = _jeton(_IDENTIFIANT_COFFRE_PAR_SERVICE.get(service, ""))
    if service in _IDENTIFIANT_COFFRE_PAR_SERVICE and not identifiant:
        return _resultat_test_cle(
            service, False,
            f"{nom} : il manque l'ID du compte/Page dans la carte. "
            "Colle-le, enregistre, puis reteste.")
    if not cle and not oauth:
        return _resultat_test_cle(
            service, False,
            f"{nom} : aucune clé enregistrée. Clique « Obtenir ma clé "
            "gratuite », colle la clé dans la carte, puis Enregistrer.")
    headers = {"User-Agent": "STUDIO-IA/6.3 (local creator tool)"}
    params = {}
    if service == "pexels":
        url = "https://api.pexels.com/videos/search"
        params = {"query": "nature", "per_page": 1}
        headers["Authorization"] = cle
    elif service == "youtube":
        if cle:
            url = "https://www.googleapis.com/youtube/v3/videos"
            params = {"part": "id", "chart": "mostPopular",
                      "maxResults": 1, "key": cle}
        else:
            url = "https://www.googleapis.com/youtube/v3/channels"
            params = {"part": "id", "mine": "true"}
            headers["Authorization"] = f"Bearer {oauth}"
    elif service == "tiktok":
        url = "https://open.tiktokapis.com/v2/user/info/"
        params = {"fields": "open_id,display_name"}
        headers["Authorization"] = f"Bearer {cle or oauth}"
    elif service in ("instagram", "facebook"):
        url = f"https://graph.facebook.com/v27.0/{identifiant}"
        params = {"fields": "id,name" if service == "facebook"
                  else "id,username"}
        headers["Authorization"] = f"Bearer {cle}"
    elif service == "agnes":
        url = agnes.BASE + "/models"
        headers["Authorization"] = f"Bearer {cle}"
    elif service == "pixabay":
        url = "https://pixabay.com/api/"
        params = {"key": cle, "q": "nature", "per_page": 3,
                  "safesearch": "true"}
    elif service == "jamendo":
        url = "https://api.jamendo.com/v3.0/tracks/"
        params = {"client_id": cle, "format": "json", "limit": 1}
    elif service == "openverse":
        url = "https://api.openverse.org/v1/images/"
        params = {"q": "nature", "license": "cc0,by", "page_size": 1}
        headers["Authorization"] = f"Bearer {cle}"
    else:  # coverr
        url = "https://api.coverr.co/videos"
        params = {"query": "nature", "page_size": 1}
        headers["x-api-key"] = cle
    try:
        async with httpx.AsyncClient(timeout=25, follow_redirects=True,
                                     transport=transport) as client:
            reponse = await client.get(url, params=params, headers=headers)
    except Exception as exc:
        return _resultat_test_cle(
            service, False,
            f"{nom} : test impossible pour le moment ({_masquer(str(exc))[:180]}). "
            "Vérifie ta connexion internet, puis reteste.")
    if reponse.status_code == 200:
        # Certaines API répondent 200 avec une erreur métier dans le JSON.
        try:
            data = reponse.json()
        except ValueError:
            data = {}
        erreur_metier = ""
        if isinstance(data, dict):
            erreur = data.get("error")
            if isinstance(erreur, dict):
                erreur_metier = str(erreur.get("message") or erreur.get("code") or "")
            elif erreur:
                erreur_metier = str(erreur)
            entete = data.get("headers") or {}
            if isinstance(entete, dict) and str(entete.get("status") or "").lower() \
                    not in ("", "success", "ok"):
                erreur_metier = str(entete.get("error_message") or entete.get("status"))
        if erreur_metier:
            return _resultat_test_cle(
                service, False,
                f"{nom} : clé refusée par le service "
                f"({_masquer(erreur_metier)[:220]}). Recopie la clé "
                "complète, sans espace, puis reteste.", 200)
        return _resultat_test_cle(
            service, True,
            f"Clé {nom} OK : le service répond et ta connexion est prête.",
            200)
    if reponse.status_code == 402:
        return _resultat_test_cle(
            service, False,
            f"{nom} : paiement/quota refusé (HTTP 402"
            + (f" : {_masquer(reponse.text)[:180]}" if reponse.text else "")
            + "). Pour Agnes, la promo gratuite est peut-être "
            "terminée : aucun payant n'a été engagé, le studio "
            "continuera en stock licencié seul. Vérifie ton compte "
            "sur le service officiel si tu veux réactiver, puis reteste.",
            402)
    if service == "agnes" and reponse.status_code == 200:
        # /models répond ≠ le modèle vidéo gratuit est accessible.
        try:
            modeles = [str(m.get("id") or "") for m in
                       (reponse.json().get("data") or [])
                       if isinstance(m, dict)]
        except ValueError:
            modeles = []
        if modeles and agnes.MODELE not in modeles:
            return _resultat_test_cle(
                service, False,
                f"{nom} : clé reconnue mais le modèle gratuit "
                f"{agnes.MODELE} n'est pas dans la liste de ton compte. "
                "Vérifie ton compte sur apihub.agnes-ai.com ; en "
                "attendant, repli stock, aucun payant engagé.", 200)
    if reponse.status_code == 402:
        return _resultat_test_cle(
            service, False,
            f"{nom} : paiement demandé (HTTP 402), promo gratuite "
            "peut-être terminée ou solde épuisé. Ne paie rien sans "
            "décider ; le studio reste en stock licencié.", 402)
    if reponse.status_code == 429:
        return _resultat_test_cle(
            service, True,
            f"Clé {nom} reconnue, mais quota temporairement atteint "
            "(HTTP 429). Réessaie plus tard ; ne crée pas une autre clé.",
            429)
    if reponse.status_code in (400, 401, 403):
        return _resultat_test_cle(
            service, False,
            f"{nom} : clé ou autorisation refusée (HTTP "
            f"{reponse.status_code}"
            + (f" : {_masquer(reponse.text)[:180]}" if reponse.text else "")
            + "). Vérifie que tu as copié la clé "
            "complète, que l'API est activée et que les permissions "
            "demandées sont approuvées, puis reteste.",
            reponse.status_code)
    return _resultat_test_cle(
        service, False,
        f"{nom} : réponse inattendue du service (HTTP "
        f"{reponse.status_code}). Réessaie dans quelques minutes.",
        reponse.status_code)


def parcours_demarrage() -> list:
    """Checklist premier lancement, états réels uniquement."""
    etat = charger()
    voix_etat = voix_module.etat_voix(
        dossier(), etat["reglages"].get("voix", voix_module.VOIX_DEFAUT))
    voix_installees = [v for v in voix_etat["voix"] if v["installee"]]
    installation = voix_etat.get("installation") or {}
    if voix_installees:
        detail_voix = "Voix prête : " + voix_installees[0]["nom"] + "."
    elif installation.get("en_cours"):
        detail_voix = installation.get("message") or "Installation en cours…"
    elif installation.get("erreur"):
        detail_voix = ("Installation à réparer : "
                       + str(installation.get("message") or "voir Voix"))
    else:
        detail_voix = "Kokoro s'installe automatiquement ; Piper prend le relais si besoin."
    return [
        {"id": "test_video", "numero": 1, "titre": "Tester la vidéo",
         "fait": bool(etat["reglages"].get("test_production_ok_le")),
         "detail": ("Test réussi le "
                    + str(etat["reglages"]["test_production_ok_le"])[:10] + ".")
                   if etat["reglages"].get("test_production_ok_le")
                   else "Vérifie image + voix sur ton Mac en 3 secondes.",
         "action": "tester-production", "lien": "#demarrage-section", "bouton": "Lancer le test"},
        {"id": "pexels", "numero": 2, "titre": "Clé Pexels",
         "fait": bool((etat["reglages"].get("cles_testees") or {})
                      .get("pexels", {}).get("ok")),
         "detail": "Clé Pexels testée : vraies vidéos en mouvement."
                   if (etat["reglages"].get("cles_testees") or {})
                      .get("pexels", {}).get("ok") else
                   ("Clé enregistrée : clique encore « Tester la clé »."
                    if _jeton("pexels") else
                    "Tu as déjà un compte : colle ta clé gratuite."),
         "action": "aller_pexels", "lien": "#cles-section",
         "bouton": "Mettre ma clé Pexels"},
        {"id": "voix", "numero": 3, "titre": "Voix réaliste",
         "fait": bool(voix_installees), "detail": detail_voix,
         "action": "aller_voix", "lien": "#voix-section", "bouton": "Voir la voix"},
        {"id": "youtube", "numero": 4, "titre": "YouTube",
         "fait": bool(_jeton("youtube")),
         "detail": "Chaîne connectée pour publier."
                   if _jeton("youtube") else
                   "Connecte ta chaîne avec OAuth durable.",
         "action": "aller_youtube", "lien": "#oauth-section", "bouton": "Connecter YouTube"},
        {"id": "tiktok", "numero": 5, "titre": "TikTok",
         "fait": bool(_jeton("tiktok") or _jeton("tiktok_sandbox")),
         "detail": "Compte connecté ; brouillon officiel disponible."
                   if (_jeton("tiktok") or _jeton("tiktok_sandbox")) else
                   "Crée l'app, lance la revue, connecte ton compte.",
         "action": "aller_tiktok", "lien": "#oauth-section", "bouton": "Connecter TikTok"},
    ]


# ——— v6.2 : OAuth durable — échange du code + refresh automatique ———
# Sans ceci, un jeton d'accès collé expire (YouTube ~1 h, TikTok ~24 h)
# et l'autonomie s'arrête. Le refresh token + identifiants d'app restent
# au coffre 0600, jamais affichés, jamais dans le chat.

_OAUTH = {
    "youtube": {"url": "https://oauth2.googleapis.com/token",
                "id": "youtube_client_id", "secret": "youtube_client_secret",
                "refresh": "youtube_refresh", "expire": "youtube_expire",
                "champ_id": "client_id"},
    "tiktok": {"url": "https://open.tiktokapis.com/v2/oauth/token/",
               "id": "tiktok_client_key", "secret": "tiktok_client_secret",
               "refresh": "tiktok_refresh", "expire": "tiktok_expire",
               "champ_id": "client_key"},
}


TIKTOK_REDIRECT_URI = "http://127.0.0.1:7895/oauth/tiktok/callback"
# Scopes TikTok demandés à l'autorisation (doc officielle vérifiée) :
# - user.info.basic   : avatar + nom affiché ;
# - user.info.profile : @username, bio, compte vérifié ;
# - user.info.stats   : abonnés, abonnements, j'aime totaux, vidéos ;
# - video.list        : Display API, vues récentes par vidéo ;
# - video.upload / video.publish : brouillon inbox / direct.
# ⚠️ Ces scopes doivent d'abord être ACTIVÉS dans l'app TikTok
# (Sandbox ET Production, portail développeur) et, en production,
# approuvés à la revue. Un jeton déjà émis sans eux reste valable
# pour l'ancien périmètre : profil_tiktok() retombe alors sur les
# champs basic, affiche l'erreur TikTok exacte et demande à Wallas
# de ré-autoriser (bouton « Connecter TikTok ») — jamais de chiffre
# inventé, jamais de jeton cassé.
TIKTOK_SCOPES = ("user.info.basic,user.info.profile,user.info.stats,"
                 "video.list,video.upload,video.publish")
TIKTOK_NOTE_SCOPES = (
    "Pour les abonnés, j'aime, vidéos et vues récentes, active "
    "user.info.profile, user.info.stats et video.list dans ton app "
    "TikTok (Sandbox ET Production), puis clique « Connecter TikTok » "
    "pour ré-autoriser ton compte. En production, ces scopes doivent "
    "être approuvés à la revue TikTok (resubmit de la review).")


def tiktok_environnement() -> str:
    env = str(charger()["reglages"].get("tiktok_environnement")
              or "").strip().lower()
    if env in ("sandbox", "production"):
        return env
    # v6.18 : reglage absent/perdu (etat.json reinitialise) — deduire
    # du coffre au lieu de retomber sur production et de rendre le
    # compte Sandbox connecte (doc2choc25, v6.11) invisible.
    if _jeton("tiktok_sandbox") and not _jeton("tiktok"):
        return "sandbox"
    if _jeton("tiktok_sandbox_client_key") \
            and not _jeton("tiktok_client_key"):
        return "sandbox"
    return "production"


def _tiktok_cfg(environnement: str | None = None) -> dict:
    env = str(environnement or tiktok_environnement()).strip().lower()
    if env not in ("sandbox", "production"):
        raise ErreurStudio("Environnement TikTok inconnu : sandbox ou production.")
    if env == "sandbox":
        return {"environnement": env, "url": _OAUTH["tiktok"]["url"],
                "id": "tiktok_sandbox_client_key",
                "secret": "tiktok_sandbox_client_secret",
                "jeton": "tiktok_sandbox",
                "refresh": "tiktok_sandbox_refresh",
                "expire": "tiktok_sandbox_expire", "champ_id": "client_key"}
    return {"environnement": env, "url": _OAUTH["tiktok"]["url"],
            "id": "tiktok_client_key", "secret": "tiktok_client_secret",
            "jeton": "tiktok", "refresh": "tiktok_refresh",
            "expire": "tiktok_expire", "champ_id": "client_key"}


def etat_connexion_tiktok() -> dict:
    env = tiktok_environnement()
    cfg = _tiktok_cfg(env)
    configure = bool(_jeton(cfg["id"]) and _jeton(cfg["secret"]))
    connecte = bool(_jeton(cfg["jeton"]))
    reglages = charger()["reglages"]
    nom = str(reglages.get("tiktok_display_name") or "")
    if connecte:
        message = ("✅ Compte TikTok connecté"
                   + (f" : {nom}" if nom else "")
                   + f" ({env}).")
    elif _jeton("tiktok_sandbox") or _jeton("tiktok"):
        autre = "production" if env == "sandbox" else "sandbox"
        message = (f"✅ Compte TikTok connecté ({autre}) — tes jetons "
                   "sont bien au coffre local. Choisis "
                   f"« {autre} » ci-dessous pour l'utiliser.")
    elif configure:
        message = (f"✅ Identifiants TikTok {env} enregistrés. Clique "
                   "« Connecter TikTok » et autorise ton compte cible.")
    else:
        message = ("Colle la client key et le client secret du Sandbox "
                   "TikTok, puis clique « Connecter TikTok ».")
    return {"ok": True, "version": STUDIO_VERSION, "environnement": env,
            "configure": configure, "connecte": connecte,
            "display_name": nom, "redirect_uri": TIKTOK_REDIRECT_URI,
            "scopes": TIKTOK_SCOPES.split(","), "message": message,
            "note_scopes": TIKTOK_NOTE_SCOPES,
            "sandbox_configure": bool(
                _jeton("tiktok_sandbox_client_key")
                and _jeton("tiktok_sandbox_client_secret")),
            "sandbox_connecte": bool(_jeton("tiktok_sandbox")),
            "production_configure": bool(
                _jeton("tiktok_client_key")
                and _jeton("tiktok_client_secret")),
            "production_connecte": bool(_jeton("tiktok"))}


def enregistrer_identifiants_tiktok(environnement: str, client_key: str,
                                    client_secret: str) -> dict:
    cfg = _tiktok_cfg(environnement)
    key = _valeur_identifiant(client_key, "la Client Key TikTok")
    secret = _valeur_identifiant(client_secret, "le Client Secret TikTok")
    enregistrer_jeton(cfg["id"], key)
    enregistrer_jeton(cfg["secret"], secret)
    etat = charger()
    etat["reglages"]["tiktok_environnement"] = cfg["environnement"]
    _journal(etat, "identifiants_tiktok",
             f"TikTok {cfg['environnement']} : identifiants enregistrés "
             "au coffre local, jamais réaffichés", plateforme="tiktok")
    sauver(etat)
    return {**etat_connexion_tiktok(),
            "message": f"✅ Identifiants TikTok {cfg['environnement']} "
                       "enregistrés au coffre local. Clique maintenant "
                       "« Connecter TikTok »."}


def url_autorisation_tiktok(environnement: str | None = None) -> dict:
    cfg = _tiktok_cfg(environnement)
    if not (_jeton(cfg["id"]) and _jeton(cfg["secret"])):
        raise ErreurStudio(
            "Colle d'abord la client key et le client secret TikTok "
            f"{cfg['environnement']} dans la section TikTok Sandbox.")
    etat_oauth = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)[:96]
    # TikTok Login Kit Desktop exige SHA256(code_verifier) en
    # hexadécimal (doc officielle), pas le base64url du RFC 7636 :
    # en base64url, TikTok refuse l'échange (invalid_grant).
    challenge = hashlib.sha256(verifier.encode()).hexdigest()
    enregistrer_jeton("tiktok_pkce_verifier", verifier)
    reglages = charger()
    reglages["reglages"]["tiktok_environnement"] = cfg["environnement"]
    reglages["reglages"]["tiktok_oauth_state_hash"] = hashlib.sha256(
        etat_oauth.encode()).hexdigest()
    reglages["reglages"]["tiktok_oauth_state_expire"] = int(
        _now().timestamp()) + 900
    sauver(reglages)
    params = {"client_key": _jeton(cfg["id"]),
              "scope": TIKTOK_SCOPES, "response_type": "code",
              "redirect_uri": TIKTOK_REDIRECT_URI, "state": etat_oauth,
              "code_challenge": challenge, "code_challenge_method": "S256"}
    return {"ok": True, "version": STUDIO_VERSION,
            "environnement": cfg["environnement"],
            "url": "https://www.tiktok.com/v2/auth/authorize/?"
                   + urlencode(params),
            "redirect_uri": TIKTOK_REDIRECT_URI,
            "scopes": TIKTOK_SCOPES.split(","),
            "note_scopes": TIKTOK_NOTE_SCOPES,
            "message": "Écran TikTok officiel ouvert : connecte ton "
                       "compte cible Sandbox et autorise STUDIO-IA."}


async def terminer_autorisation_tiktok(code: str, state: str,
                                       transport=None) -> dict:
    reglages = charger()
    attendu = str(reglages["reglages"].get("tiktok_oauth_state_hash") or "")
    expire = int(reglages["reglages"].get("tiktok_oauth_state_expire") or 0)
    recu = hashlib.sha256(str(state or "").encode()).hexdigest()
    if not attendu or expire < int(_now().timestamp()) \
            or not secrets.compare_digest(attendu, recu):
        raise ErreurStudio(
            "Autorisation TikTok expirée ou non reconnue. Reviens dans "
            "le studio et clique à nouveau « Connecter TikTok ».")
    reglages["reglages"].pop("tiktok_oauth_state_hash", None)
    reglages["reglages"].pop("tiktok_oauth_state_expire", None)
    sauver(reglages)
    resultat = await echanger_code_oauth(
        "tiktok", code, TIKTOK_REDIRECT_URI, transport=transport)
    # user.info.basic : prouver le compte autorisé et l'afficher.
    cfg = _tiktok_cfg()
    async with httpx.AsyncClient(timeout=25, transport=transport) as c:
        r = await c.get(
            "https://open.tiktokapis.com/v2/user/info/",
            params={"fields": "open_id,union_id,avatar_url,display_name"},
            headers={"Authorization": f"Bearer {_jeton(cfg['jeton'])}"})
    if r.status_code < 400:
        user = ((r.json().get("data") or {}).get("user") or {})
        nom = str(user.get("display_name") or "")
        if nom:
            etat = charger()
            etat["reglages"]["tiktok_display_name"] = nom[:100]
            sauver(etat)
            resultat["display_name"] = nom
    return {**resultat, **etat_connexion_tiktok(),
            "message": "✅ Compte TikTok connecté via Login Kit "
                       f"({cfg['environnement']}). Tu peux valider une "
                       "vidéo puis l'envoyer en brouillon inbox."}


# ——— Données du compte TikTok (profil, stats, vues récentes) ———
# GET /v2/user/info/ : display_name/avatar_url = user.info.basic ;
# username/bio_description/is_verified = user.info.profile ;
# follower_count/following_count/likes_count/video_count =
# user.info.stats. POST /v2/video/list/ (Display API, scope
# video.list) : vues/j'aime/commentaires/partages par vidéo récente.
# Un ancien jeton sans ces scopes reçoit scope_not_authorized : on
# retombe sur basic, on montre l'erreur TikTok EXACTE et on demande
# la ré-autorisation. Aucun chiffre n'est jamais inventé : un champ
# absent ou refusé vaut None, affiché « — » dans l'interface.

TIKTOK_CHAMPS_PROFIL = ("display_name,username,avatar_url,"
                        "bio_description,is_verified,follower_count,"
                        "following_count,likes_count,video_count")
TIKTOK_CHAMPS_BASIC = "open_id,union_id,avatar_url,display_name"
TIKTOK_CHAMPS_VIDEOS = ("id,title,view_count,like_count,"
                        "comment_count,share_count,create_time")


def _erreur_tiktok_exacte(statut: int, data) -> tuple[str, str]:
    """(code, texte exact) d'une erreur API TikTok, sans secret.

    Forme Display/Login Kit : {"data": {}, "error": {"code": ...,
    "message": ..., "log_id": ...}} ; forme OAuth : error +
    error_description. Le code « ok » n'est pas une erreur.
    """
    code = message = log_id = ""
    if isinstance(data, dict):
        erreur = data.get("error")
        if isinstance(erreur, dict):
            code = str(erreur.get("code") or "").strip()
            message = str(erreur.get("message") or "").strip()
            log_id = str(erreur.get("log_id")
                         or data.get("log_id") or "").strip()
        elif erreur:
            code = str(erreur).strip()
            message = str(data.get("error_description") or "").strip()
            log_id = str(data.get("log_id") or "").strip()
    if code.lower() == "ok":
        return "", ""
    morceaux = [f"TikTok refuse (HTTP {statut})"]
    if code:
        morceaux.append(f"erreur TikTok : {code}")
    if message:
        morceaux.append(message)
    if log_id:
        morceaux.append(f"log_id {log_id}")
    if not code and not message:
        morceaux.append("réponse sans détail d'erreur")
    return code, _masquer(" — ".join(morceaux))[:500]


def _nombre_tiktok(valeur):
    """Nombre réel renvoyé par TikTok, sinon None (jamais inventé)."""
    if isinstance(valeur, bool) or valeur is None:
        return None
    try:
        return int(valeur)
    except (TypeError, ValueError):
        return None


def _profil_depuis_user(user: dict) -> dict:
    user = user if isinstance(user, dict) else {}
    return {
        "display_name": str(user.get("display_name") or "")[:100],
        "username": str(user.get("username") or "")[:100],
        "avatar_url": str(user.get("avatar_url") or "")[:500],
        "bio_description": str(user.get("bio_description") or "")[:300],
        "is_verified": (bool(user["is_verified"])
                        if isinstance(user.get("is_verified"), bool)
                        else None),
        "follower_count": _nombre_tiktok(user.get("follower_count")),
        "following_count": _nombre_tiktok(user.get("following_count")),
        "likes_count": _nombre_tiktok(user.get("likes_count")),
        "video_count": _nombre_tiktok(user.get("video_count")),
    }


async def _appel_tiktok(client, methode: str, url: str, jeton: str,
                        **kwargs):
    """(statut, json, code_erreur, texte_exact) ; réseau = texte honnête."""
    try:
        reponse = await client.request(
            methode, url,
            headers={"Authorization": f"Bearer {jeton}"}, **kwargs)
    except httpx.HTTPError as exc:
        return 0, {}, "reseau", (
            f"TikTok injoignable ({type(exc).__name__}). "
            "Vérifie ta connexion, puis clique « Rafraîchir ».")
    try:
        data = reponse.json()
    except ValueError:
        data = {}
    code, texte = _erreur_tiktok_exacte(reponse.status_code, data)
    if reponse.status_code >= 400 and not code:
        code, texte = _erreur_tiktok_exacte(reponse.status_code, {})
    return reponse.status_code, data, code, texte


async def profil_tiktok(transport=None) -> dict:
    """Profil + stats + vues récentes du compte TikTok autorisé.

    Ne lève pas pour les états attendus (non connecté, scope refusé,
    vidéo refusée) : l'interface affiche l'état honnête et l'erreur
    TikTok exacte. Le profil lu est mis en cache dans les réglages
    (jamais le jeton, qui reste au coffre).
    """
    env = tiktok_environnement()
    cfg = _tiktok_cfg(env)
    base = {"version": STUDIO_VERSION, "environnement": env,
            "scopes": TIKTOK_SCOPES.split(","),
            "note_scopes": TIKTOK_NOTE_SCOPES,
            "profil": None, "videos": [],
            "stats_disponibles": False, "videos_disponibles": False,
            "reautorisation_requise": False,
            "erreur_exacte": "", "videos_erreur_exacte": "",
            "maj_le": ""}
    if not _jeton(cfg["jeton"]):
        return {**base, "ok": False, "connecte": False,
                "message": "Compte TikTok non connecté : colle les "
                           "identifiants Sandbox/Production puis clique "
                           "« Connecter TikTok »."}
    try:
        jeton = await _jeton_frais("tiktok", transport=transport)
    except ErreurStudio as exc:
        return {**base, "ok": False, "connecte": True,
                "reautorisation_requise": True,
                "erreur_exacte": _masquer(str(exc))[:500],
                "message": "Jeton TikTok à renouveler : clique "
                           "« Connecter TikTok » pour ré-autoriser "
                           "ton compte."}
    except httpx.HTTPError as exc:
        return {**base, "ok": False, "connecte": True,
                "erreur_exacte": f"TikTok injoignable "
                                 f"({type(exc).__name__}).",
                "message": "TikTok injoignable pour renouveler le "
                           "jeton. Réessaie dans quelques minutes."}
    if not jeton:
        return {**base, "ok": False, "connecte": False,
                "message": "Compte TikTok non connecté : clique "
                           "« Connecter TikTok »."}

    erreur_profil = code_profil = ""
    profil = None
    async with httpx.AsyncClient(timeout=25, transport=transport) as c:
        statut, data, code, texte = await _appel_tiktok(
            c, "GET", "https://open.tiktokapis.com/v2/user/info/",
            jeton, params={"fields": TIKTOK_CHAMPS_PROFIL})
        user = ((data.get("data") or {}).get("user")
                if isinstance(data, dict) else None)
        if statut < 400 and not code and isinstance(user, dict) and user:
            profil = _profil_depuis_user(user)
        else:
            # Ancien jeton (sans profile/stats) ou refus : repli basic
            # pour ne pas casser la connexion existante, erreur exacte
            # conservée et ré-autorisation demandée si scope manquant.
            code_profil, erreur_profil = code, texte
            statut_b, data_b, code_b, texte_b = await _appel_tiktok(
                c, "GET", "https://open.tiktokapis.com/v2/user/info/",
                jeton, params={"fields": TIKTOK_CHAMPS_BASIC})
            user_b = ((data_b.get("data") or {}).get("user")
                      if isinstance(data_b, dict) else None)
            if statut_b < 400 and not code_b \
                    and isinstance(user_b, dict) and user_b:
                profil = _profil_depuis_user(user_b)
            else:
                return {**base, "ok": False, "connecte": True,
                        "reautorisation_requise":
                            code_profil == "scope_not_authorized"
                            or code_b == "scope_not_authorized",
                        "erreur_exacte": erreur_profil,
                        "message": "TikTok refuse la lecture du profil. "
                                   + (erreur_profil or texte_b)
                                   + " " + TIKTOK_NOTE_SCOPES}

        # Vues récentes (Display API) : tentées même si le profil est
        # en repli basic ; refus = erreur exacte, pas de fausse liste.
        videos, videos_erreur, videos_ok = [], "", False
        statut_v, data_v, code_v, texte_v = await _appel_tiktok(
            c, "POST", "https://open.tiktokapis.com/v2/video/list/",
            jeton, params={"fields": TIKTOK_CHAMPS_VIDEOS},
            json={"max_count": 20})
        liste = ((data_v.get("data") or {}).get("videos")
                 if isinstance(data_v, dict) else None)
        if statut_v < 400 and not code_v and isinstance(liste, list):
            videos_ok = True
            for v in liste[:20]:
                if not isinstance(v, dict):
                    continue
                videos.append({
                    "id": str(v.get("id") or "")[:64],
                    "title": str(v.get("title") or "")[:200],
                    "view_count": _nombre_tiktok(v.get("view_count")),
                    "like_count": _nombre_tiktok(v.get("like_count")),
                    "comment_count": _nombre_tiktok(
                        v.get("comment_count")),
                    "share_count": _nombre_tiktok(v.get("share_count")),
                    "create_time": _nombre_tiktok(v.get("create_time")),
                })
        else:
            videos_erreur = texte_v

    stats_ok = profil["follower_count"] is not None
    reautoriser = (code_profil == "scope_not_authorized"
                   or "scope_not_authorized" in videos_erreur)
    maj_le = _now().isoformat()
    etat = charger()
    etat["reglages"]["tiktok_profil_cache"] = {
        "profil": profil, "videos": videos, "maj_le": maj_le,
        "environnement": env, "stats_disponibles": stats_ok,
        "videos_disponibles": videos_ok,
        "erreur_exacte": erreur_profil,
        "videos_erreur_exacte": videos_erreur}
    if profil["display_name"]:
        etat["reglages"]["tiktok_display_name"] = \
            profil["display_name"][:100]
    sauver(etat)
    if stats_ok and videos_ok:
        message = "✅ Profil TikTok à jour : abonnés, j'aime, vidéos " \
                  "et vues récentes lus sur ton compte."
    elif reautoriser:
        message = ("⚠️ Ton jeton TikTok actuel ne couvre pas encore "
                   "les stats/vues. " + TIKTOK_NOTE_SCOPES)
    else:
        message = ("Profil TikTok lu, mais une partie est refusée : "
                   "voir l'erreur TikTok exacte ci-dessous.")
    return {**base, "ok": True, "connecte": True, "profil": profil,
            "videos": videos, "stats_disponibles": stats_ok,
            "videos_disponibles": videos_ok,
            "reautorisation_requise": reautoriser,
            "erreur_exacte": erreur_profil,
            "videos_erreur_exacte": videos_erreur,
            "maj_le": maj_le, "message": message}


# v6.8 double mode OAuth YouTube, selon le type du fichier importé :
# - Application de bureau : boucle locale SANS chemin ;
# - Application Web : URI complète enregistrée dans Google Cloud.
# Même URI exacte à l'autorisation et à l'échange du code.
YOUTUBE_REDIRECT_URI_BUREAU = "http://127.0.0.1:7895"
YOUTUBE_REDIRECT_URI_WEB = "http://127.0.0.1:7895/oauth/youtube/callback"
# Compatibilité historique : adresse Bureau par défaut.
YOUTUBE_REDIRECT_URI = YOUTUBE_REDIRECT_URI_BUREAU


def youtube_redirect_uri(type_client: str | None = None) -> str:
    if type_client is None:
        type_client = str(charger()["reglages"].get(
            "youtube_client_type") or "inconnu")
    return (YOUTUBE_REDIRECT_URI_WEB if type_client == "web"
            else YOUTUBE_REDIRECT_URI_BUREAU)
YOUTUBE_SCOPES = ("https://www.googleapis.com/auth/youtube.upload "
                  "https://www.googleapis.com/auth/youtube.readonly "
                  "https://www.googleapis.com/auth/yt-analytics.readonly")


def _valeur_identifiant(valeur, nom: str) -> str:
    valeur = str(valeur or "").strip()
    if not valeur or len(valeur) > 1000 or any(c.isspace() for c in valeur):
        raise ErreurStudio(
            f"Identifiant invalide : {nom} absent ou illisible "
            "(vide, trop long ou avec des espaces). "
            "Colle la valeur complète, sans espace, dans le champ "
            "prévu (ou réimporte le fichier d'identifiants), puis "
            "enregistre à nouveau.")
    return valeur


def _extraire_identifiants(contenu, service: str) -> tuple[str, str, str]:
    """Lit un fichier d'identifiants localement, sans journaliser son contenu."""
    if isinstance(contenu, (bytes, bytearray)):
        if len(contenu) > 200_000:
            raise ErreurStudio("Fichier trop gros : importe uniquement le "
                               "petit fichier JSON téléchargé depuis Google.")
        try:
            contenu = contenu.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ErreurStudio("Fichier illisible : choisis le fichier JSON "
                               "téléchargé depuis Google.")
    if isinstance(contenu, str):
        if len(contenu.encode("utf-8")) > 200_000:
            raise ErreurStudio("Fichier trop gros : importe uniquement le "
                               "petit fichier JSON téléchargé depuis Google.")
        texte = contenu.strip().lstrip("\ufeff")
        try:
            data = json.loads(texte)
        except ValueError:
            # Alternative simple pour TikTok/Meta : lignes cle=valeur.
            data = {}
            for ligne in texte.splitlines():
                if "=" in ligne:
                    k, v = ligne.split("=", 1)
                    data[k.strip().lower()] = v.strip().strip('"\'')
            if not data:
                raise ErreurStudio(
                    "Ce fichier n'est pas le JSON Google attendu. Dans Google, "
                    "clique « Télécharger au format JSON », puis importe le "
                    "fichier client_secret… téléchargé.")
    elif isinstance(contenu, dict):
        data = contenu
    else:
        raise ErreurStudio("Fichier d'identifiants invalide.")
    if not isinstance(data, dict):
        raise ErreurStudio("Fichier d'identifiants invalide.")
    bloc = data
    type_client = "inconnu"
    for cle in ("installed", "web", "oauth", "credentials", "client"):
        if isinstance(data.get(cle), dict):
            bloc = data[cle]
            # Le JSON Google dit lui-même le type : "installed" =
            # Application de bureau (le bon pour ce studio local),
            # "web" = Application Web (URI complète enregistrée
            # dans Google Cloud, gérée en double mode v6.8).
            type_client = {"installed": "bureau", "web": "web"}.get(
                cle, "inconnu")
            break
    if service == "youtube":
        return (_valeur_identifiant(bloc.get("client_id"), "l'ID client"),
                _valeur_identifiant(bloc.get("client_secret"),
                                    "le code secret du client"),
                type_client)
    if service == "tiktok":
        cid = bloc.get("client_key") or bloc.get("client_id")
        return (_valeur_identifiant(cid, "la Client Key TikTok"),
                _valeur_identifiant(bloc.get("client_secret"),
                                    "le Client Secret TikTok"),
                type_client)
    raise ErreurStudio("Import de fichier disponible pour YouTube et TikTok.")


def importer_identifiants_fichier(service: str, contenu,
                                  nom_fichier: str = "") -> dict:
    """Import en un clic : aucun copier-coller, secrets jamais réaffichés."""
    service = str(service or "").strip().lower()
    if service not in ("youtube", "tiktok"):
        raise ErreurStudio("Import de fichier disponible pour YouTube et TikTok.")
    if nom_fichier and not str(nom_fichier).lower().endswith(
            (".json", ".txt")):
        raise ErreurStudio("Choisis le fichier JSON téléchargé depuis le "
                           "service officiel (nom en .json).")
    client_id, client_secret, type_client = _extraire_identifiants(
        contenu, service)
    cfg = _OAUTH[service]
    enregistrer_jeton(cfg["id"], client_id)
    enregistrer_jeton(cfg["secret"], client_secret)
    etat = charger()
    tests = dict(etat["reglages"].get("cles_testees") or {})
    tests.pop(service, None)
    etat["reglages"]["cles_testees"] = tests
    if service == "youtube":
        # Diagnostic non secret : bureau / web / inconnu. Le mode
        # détermine l'adresse de retour exacte envoyée à Google.
        etat["reglages"]["youtube_client_type"] = type_client
    _journal(etat, "identifiants_importes",
             f"{service} : fichier d'identifiants importé localement "
             f"(type {type_client}), secrets au coffre 0600 et jamais "
             "réaffichés",
             plateforme=service)
    sauver(etat)
    nom = "YouTube" if service == "youtube" else "TikTok"
    if service == "youtube":
        libelle = {"bureau": "« Application de bureau »",
                   "web": "« Application Web »"}.get(
                       type_client, "Google")
        message = (
            "✅ YouTube configuré : fichier " + libelle
            + " reconnu, aucun copier-coller. Mode "
            + ("Web" if type_client == "web" else "Bureau")
            + " — adresse de retour envoyée à Google : "
            + youtube_redirect_uri(type_client)
            + ". Clique maintenant « Autoriser ma chaîne ».")
        oauth_configure = True
    else:
        message = ("✅ TikTok configuré : fichier importé, aucun "
                   "copier-coller. Autorise ton compte sur l'écran "
                   "officiel, puis colle seulement le code reçu.")
        oauth_configure = True
    return {"ok": True, "service": service, "configure": True,
            "oauth_configure": oauth_configure,
            "youtube_client_type": type_client if service == "youtube" else "",
            "redirect_uri": (youtube_redirect_uri(type_client)
                             if service == "youtube" else ""),
            "version": STUDIO_VERSION,
            "message": message,
            "youtube_connexion": etat_connexion_youtube()
            if service == "youtube" else None,
            "cles_api": cles_api_etat(),
            "demarrage": parcours_demarrage()}


def importer_client_secret_google(contenu, nom_fichier: str = "") -> dict:
    return importer_identifiants_fichier("youtube", contenu, nom_fichier)


def etat_connexion_youtube() -> dict:
    configure = bool(_jeton("youtube_client_id")
                     and _jeton("youtube_client_secret"))
    connecte = bool(_jeton("youtube"))
    type_client = str(charger()["reglages"].get(
        "youtube_client_type") or "inconnu")
    mode = "web" if type_client == "web" else "bureau"
    redirect_uri = youtube_redirect_uri(type_client)
    if connecte:
        message = "✅ Chaîne YouTube connectée."
    elif configure and type_client == "web":
        message = ("✅ YouTube configuré (client Web). Clique "
                   "« Autoriser ma chaîne ».")
    elif configure and type_client == "inconnu":
        message = ("✅ YouTube configuré. Si Google affiche "
                   "redirect_uri_mismatch, réimporte le même fichier "
                   "Google ici pour détecter son mode Web ou Bureau.")
    elif configure:
        message = ("✅ YouTube configuré (client Bureau). Clique "
                   "« Autoriser ma chaîne ».")
    else:
        message = "Importe d'abord le fichier Google client_secret.json."
    return {"configure": configure,
            "oauth_configure": configure,
            "connecte": connecte, "chaine_connectee": connecte,
            "version": STUDIO_VERSION,
            "client_type": type_client,
            "youtube_client_type": type_client,
            "mode": mode,
            "redirect_uri": redirect_uri,
            "message": message}

def url_autorisation_youtube() -> dict:
    connexion = etat_connexion_youtube()
    if not connexion["configure"]:
        raise ErreurStudio(
            "Importe d'abord le fichier Google avec le bouton "
            "« Importer le fichier Google (client_secret.json) ».")
    etat = str(secrets.token_urlsafe(32))
    reglages = charger()
    reglages["reglages"]["youtube_oauth_state_hash"] = hashlib.sha256(
        etat.encode()).hexdigest()
    reglages["reglages"]["youtube_oauth_state_expire"] = int(
        _now().timestamp()) + 900
    sauver(reglages)
    redirect_uri = connexion["redirect_uri"]
    params = {"client_id": _jeton("youtube_client_id"),
              "redirect_uri": redirect_uri,
              "response_type": "code", "scope": YOUTUBE_SCOPES,
              "access_type": "offline", "prompt": "consent",
              "include_granted_scopes": "true", "state": etat}
    return {"ok": True, "version": STUDIO_VERSION,
            "client_type": connexion["client_type"],
            "mode": connexion["mode"],
            "url": "https://accounts.google.com/o/oauth2/v2/auth?"
                   + urlencode(params),
            "redirect_uri": redirect_uri,
            "message": "Écran Google officiel ouvert (studio v"
                       + STUDIO_VERSION + ", mode " + connexion["mode"]
                       + ", adresse de retour " + redirect_uri
                       + ") : choisis ta chaîne, "
                       "accepte, puis reviens dans le studio. Aucun code "
                       "à copier."}


async def terminer_autorisation_youtube(code: str, state: str,
                                       transport=None) -> dict:
    reglages = charger()
    attendu = str(reglages["reglages"].get("youtube_oauth_state_hash") or "")
    expire = int(reglages["reglages"].get("youtube_oauth_state_expire") or 0)
    recu = hashlib.sha256(str(state or "").encode()).hexdigest()
    if not attendu or expire < int(_now().timestamp()) \
            or not secrets.compare_digest(attendu, recu):
        raise ErreurStudio(
            "Autorisation YouTube expirée ou non reconnue. Reviens dans le "
            "studio et clique à nouveau « Autoriser ma chaîne ».")
    reglages["reglages"].pop("youtube_oauth_state_hash", None)
    reglages["reglages"].pop("youtube_oauth_state_expire", None)
    sauver(reglages)
    resultat = await echanger_code_oauth(
        "youtube", code, youtube_redirect_uri(), transport=transport)
    return {**resultat, "message": "✅ Chaîne YouTube connectée. "
                                   "Le renouvellement est automatique."}


async def tester_connexion_youtube(transport=None) -> dict:
    if not _jeton("youtube"):
        raise ErreurStudio(
            "Chaîne pas encore autorisée : importe le fichier Google, puis "
            "clique « Autoriser ma chaîne ».")
    jeton = await _jeton_frais("youtube", transport=transport)
    async with httpx.AsyncClient(timeout=25, transport=transport) as client:
        reponse = await client.get(
            "https://www.googleapis.com/youtube/v3/channels",
            params={"part": "snippet", "mine": "true"},
            headers={"Authorization": f"Bearer {jeton}",
                     "User-Agent": "STUDIO-IA/6.19 (local creator tool)"})
    if reponse.status_code >= 400:
        raise ErreurStudio(
            f"YouTube refuse le test (HTTP {reponse.status_code}). Clique "
            "« Autoriser ma chaîne » pour reconnecter proprement.")
    items = (reponse.json() or {}).get("items") or []
    if not items:
        raise ErreurStudio(
            "YouTube répond, mais aucune chaîne n'est liée à ce compte. "
            "Autorise le compte qui possède ta chaîne.")
    snippet = items[0].get("snippet") or {}
    resultat = _resultat_test_cle(
        "youtube", True,
        "✅ Connexion YouTube OK : chaîne « "
        + str(snippet.get("title") or "connectée") + " » reconnue.", 200)
    return {"ok": True, **resultat,
            "chaine": {"id": items[0].get("id"),
                       "titre": snippet.get("title")},
            "cles_api": cles_api_etat(),
            "demarrage": parcours_demarrage()}


def _supprimer_jeton(plateforme: str) -> None:
    with _verrou_coffre():
        coffre = _lire_coffre_locked()
        if plateforme in coffre:
            coffre.pop(plateforme, None)
            _ecrire_coffre_locked(coffre)


def _erreur_oauth_exacte(plateforme: str, statut: int, data) -> str:
    """Code + description exacts du fournisseur, jamais secret/jeton."""
    code = description = log_id = ""
    if isinstance(data, dict):
        bloc = data.get("data") if isinstance(data.get("data"), dict) else data
        code = str(data.get("error") or bloc.get("error") or "").strip()
        description = str(data.get("error_description")
                          or bloc.get("error_description") or "").strip()
        log_id = str(data.get("log_id") or bloc.get("log_id") or "").strip()
    morceaux = [f"{plateforme} OAuth refusé (HTTP {statut})"]
    if code:
        morceaux.append(f"erreur TikTok : {code}" if plateforme == "tiktok"
                         else f"erreur : {code}")
    if description:
        morceaux.append(description)
    if log_id:
        morceaux.append(f"log_id {log_id}")
    if not code and not description:
        morceaux.append("réponse sans jeton d'accès ni détail d'erreur")
    return _masquer(" — ".join(morceaux))[:500]


def _journal_oauth(evenement: str, detail: str) -> None:
    try:
        etat = charger()
        _journal(etat, evenement, _masquer(detail)[:500],
                 plateforme="tiktok")
        sauver(etat)
    except Exception:
        pass

def _stocker_oauth(plateforme: str, data: dict) -> None:
    cfg = _tiktok_cfg() if plateforme == "tiktok" else _OAUTH[plateforme]
    if isinstance(data, dict) and isinstance(data.get("data"), dict) \
            and not data.get("access_token"):
        data = data["data"]
    acces = str((data or {}).get("access_token") or "")
    if not acces:
        raise ErreurStudio(_erreur_oauth_exacte(plateforme, 200, data)
                           + " — rien enregistré.")
    enregistrer_jeton(cfg.get("jeton", plateforme), acces)
    if data.get("refresh_token"):
        enregistrer_jeton(cfg["refresh"], str(data["refresh_token"]))
    try:
        duree = int(data.get("expires_in") or 3600)
    except (TypeError, ValueError):
        duree = 3600
    enregistrer_jeton(cfg["expire"],
                      str(int(_now().timestamp()) + duree))


async def echanger_code_oauth(plateforme: str, code: str,
                              redirect_uri: str = "",
                              client_id: str = "", client_secret: str = "",
                              transport=None) -> dict:
    """Échange le code d'autorisation (écran officiel) contre un jeton
    d'accès + refresh token, stockés au coffre. Jamais de mot de passe."""
    if plateforme not in _OAUTH:
        raise ErreurStudio("OAuth durable : youtube ou tiktok.")
    cfg = _tiktok_cfg() if plateforme == "tiktok" else _OAUTH[plateforme]
    if plateforme == "youtube" and (client_id or client_secret):
        # Identifiants saisis à la main : type inconnu tant que le
        # fichier Google n'a pas été importé pour le diagnostiquer.
        reglages = charger()
        reglages["reglages"]["youtube_client_type"] = "inconnu"
        sauver(reglages)
    if client_id:
        enregistrer_jeton(cfg["id"], client_id.strip())
    if client_secret:
        enregistrer_jeton(cfg["secret"], client_secret.strip())
    cid, secret = _jeton(cfg["id"]), _jeton(cfg["secret"])
    if not cid or not secret:
        raise ErreurStudio("Identifiants d'app manquants : importe le "
                           "fichier d'identifiants en un clic dans "
                           "Réseaux sociaux ou Mes clés API.")
    if not str(code or "").strip():
        raise ErreurStudio("Code d'autorisation manquant : autorise ton "
                           "compte sur l'écran officiel, puis colle le code.")
    # v6.8 : le serveur force l'adresse selon le type importé,
    # même si le formulaire manuel envoie autre chose.
    redirect_effective = (youtube_redirect_uri()
                          if plateforme == "youtube"
                          else TIKTOK_REDIRECT_URI)
    corps = {cfg["champ_id"]: cid, "client_secret": secret,
             "code": str(code).strip(),
             "grant_type": "authorization_code",
             "redirect_uri": redirect_effective}
    if plateforme == "tiktok" and _jeton("tiktok_pkce_verifier"):
        corps["code_verifier"] = _jeton("tiktok_pkce_verifier")
    try:
        async with httpx.AsyncClient(timeout=45, transport=transport) as c:
            r = await c.post(cfg["url"], data=corps,
                             headers={"Content-Type":
                                      "application/x-www-form-urlencoded",
                                      "Cache-Control": "no-cache"})
    except httpx.HTTPError as exc:
        detail = (f"{plateforme} OAuth : réseau injoignable "
                  f"({type(exc).__name__}). Réessaie l'autorisation.")
        if plateforme == "tiktok":
            _journal_oauth("tiktok_oauth_echec", detail)
        raise ErreurStudio(detail)
    finally:
        if plateforme == "tiktok":
            # Verifier à usage unique, persisté au coffre disque entre
            # autorisation et callback, supprimé après l'échange.
            _supprimer_jeton("tiktok_pkce_verifier")
    try:
        data = r.json()
    except ValueError:
        data = {}
    bloc = data.get("data") if isinstance(data, dict) and \
        isinstance(data.get("data"), dict) else data
    if r.status_code >= 400 or not (isinstance(bloc, dict)
                                    and bloc.get("access_token")):
        # TikTok renvoie souvent HTTP 200 avec error/error_description :
        # afficher le refus exact au lieu de « sans jeton ».
        detail = _erreur_oauth_exacte(plateforme, r.status_code, data)
        if plateforme == "tiktok":
            _journal_oauth("tiktok_oauth_echec", detail)
        raise ErreurStudio(detail + " — rien enregistré. Reviens dans le "
                           "studio et clique à nouveau « Connecter TikTok ».")
    _stocker_oauth(plateforme, data)
    if plateforme == "tiktok":
        _journal_oauth(
            "tiktok_oauth_ok",
            "TikTok OAuth OK ("
            + str(cfg.get("environnement") or "") + ", scopes "
            + str(bloc.get("scope") or "") + ")")
    return {"plateforme": plateforme, "connecte": True,
            "version": STUDIO_VERSION,
            "redirect_uri": redirect_effective,
            "refresh_automatique": bool(_jeton(cfg["refresh"])),
            "note": "Jeton + renouvellement automatique enregistrés au "
                    "coffre local. Rien n'est affiché."}


async def _jeton_frais(plateforme: str, transport=None) -> str:
    """Jeton d'accès valide : refresh automatique si expiré/proche."""
    cfg = _tiktok_cfg() if plateforme == "tiktok" else _OAUTH.get(plateforme)
    acces = _jeton(cfg.get("jeton", plateforme)) if cfg else _jeton(plateforme)
    if not cfg:
        return acces
    refresh, cid, secret = (_jeton(cfg["refresh"]), _jeton(cfg["id"]),
                            _jeton(cfg["secret"]))
    if not (refresh and cid and secret):
        return acces
    try:
        expire = int(_jeton(cfg["expire"]) or 0)
    except ValueError:
        expire = 0
    if acces and expire > int(_now().timestamp()) + 60:
        return acces
    corps = {cfg["champ_id"]: cid, "client_secret": secret,
             "grant_type": "refresh_token", "refresh_token": refresh}
    async with httpx.AsyncClient(timeout=45, transport=transport) as c:
        r = await c.post(cfg["url"], data=corps,
                         headers={"Content-Type":
                                  "application/x-www-form-urlencoded"})
    try:
        data = r.json()
    except ValueError:
        data = {}
    bloc = data.get("data") if isinstance(data, dict) and \
        isinstance(data.get("data"), dict) else data
    if r.status_code >= 400 or not (isinstance(bloc, dict)
                                    and bloc.get("access_token")):
        detail = _erreur_oauth_exacte(plateforme, r.status_code, data)
        if plateforme == "tiktok":
            _journal_oauth("tiktok_oauth_echec", "Renouvellement : " + detail)
        raise ErreurStudio(detail + " — reconnecte ton compte dans "
                           "Réseaux sociaux → OAuth durable.")
    _stocker_oauth(plateforme, data)
    return _jeton(cfg.get("jeton", plateforme))


CONNECTEURS = [
 {"id":"tiktok_login","nom":"TikTok Login Kit","apport":"Connexion OAuth officielle de ton compte","cout":"Gratuit, revue app requise","cle":"Compte développeur + scopes approuvés","licence":"Conditions développeur TikTok","etat":"pret_a_brancher"},
 {"id":"tiktok_posting","nom":"TikTok Content Posting API","apport":"Publication directe ou brouillon officiel","cout":"Gratuit, audit requis pour posts publics","cle":"video.publish ou video.upload","licence":"Conditions développeur TikTok","etat":"integre"},
 {"id":"tiktok_display","nom":"TikTok Display API","apport":"Profil, abonnés et vidéos publiques de ton compte autorisé","cout":"Gratuit, revue/scopes requis","cle":"user.info.stats + video.list","licence":"Conditions développeur TikTok","etat":"integre"},
 {"id":"tiktok_research","nom":"TikTok Research API","apport":"Données publiques à grande échelle","cout":"Réservée chercheurs académiques/non-profit approuvés","cle":"Éligibilité spéciale","licence":"Non éligible pour un usage créateur ordinaire","etat":"non_eligible"},
 {"id":"youtube_data","nom":"YouTube Data API v3","apport":"Upload, miniatures, sous-titres, statistiques publiques","cout":"Gratuit par quota (100 uploads/jour par défaut)","cle":"OAuth chaîne; clé API pour données publiques","licence":"Conditions YouTube API","etat":"integre"},
 {"id":"youtube_analytics","nom":"YouTube Analytics API","apport":"Vues, rétention, revenus si éligible et scope monétaire","cout":"Gratuit par quota","cle":"OAuth yt-analytics.readonly / monetary","licence":"Conditions YouTube API","etat":"integre"},
 {"id":"google_trends_rss","nom":"Google Trends RSS France","apport":"Recherches qui montent en France, sans clé","cout":"Gratuit","cle":"Aucune","licence":"Attribuer Google comme source","etat":"integre_teste"},
 {"id":"google_trends_api","nom":"Google Trends API alpha","apport":"Tendances programmables échelonnées","cout":"Alpha sur candidature, pas d'accès général","cle":"Candidature Google","licence":"Conditions Google","etat":"pret_a_brancher"},
 {"id":"tiktok_creative_center","nom":"TikTok Creative Center","apport":"Hashtags, sons et formats qui montent (consultation manuelle)","cout":"Gratuit sur le site","cle":"Aucune pour consulter; pas d'API publique générale","licence":"Aucun scraping/contournement","etat":"guide_manuel"},
 {"id":"google_news_rss","nom":"Google News RSS","apport":"Signaux d'actualité français pour la veille","cout":"Gratuit","cle":"Aucune","licence":"Flux public, attribution source","etat":"integre_teste"},
 {"id":"wikimedia","nom":"Wikimedia Commons API","apport":"Images libres avec licence et auteur par fichier","cout":"Gratuit sans clé, limites par minute","cle":"Aucune, User-Agent identifiable","licence":"Licence propre à chaque fichier","etat":"integre_teste"},
 {"id":"openverse","nom":"Openverse API","apport":"Images et audio CC0/CC BY avec attribution","cout":"Gratuit anonyme très limité; inscription gratuite recommandée","cle":"Optionnelle","licence":"CC par élément; filtrer cc0,by pour monétisation","etat":"integre"},
 {"id":"pixabay","nom":"Pixabay API","apport":"Photos et vidéos libres, musique sur le site","cout":"Gratuit, 100 requêtes/60 s, cache 24 h","cle":"Clé gratuite Pixabay","licence":"Pixabay Content License, source à indiquer","etat":"pret_a_brancher"},
 {"id":"pexels","nom":"Pexels API — vidéos stock prioritaires","apport":"Vraies vidéos stock en mouvement, recherchées par scène selon le script (source prioritaire dès la clé collée)","cout":"Gratuit : 200 requêtes/heure, 20 000/mois par défaut","cle":"Clé API gratuite sur ton compte Pexels","licence":"Pexels License : usage commercial libre, crédit du vidéaste journalisé en description","etat":"pret_a_brancher"},
 {"id":"jamendo","nom":"Jamendo API","apport":"Musique par piste avec licence CC","cout":"Client ID gratuit; usage commercial selon piste/licence","cle":"Client ID Jamendo","licence":"Vérifier chaque piste, éviter NC pour monétisation","etat":"pret_a_brancher"},
 {"id":"voix_locale","nom":"Voix réaliste locale — Kokoro / Piper","apport":"Narration française réaliste hors ligne, choix de voix avec aperçu dans le menu Voix","cout":"Gratuit local, modèle téléchargé une fois (60 à 120 Mo)","cle":"Aucune, aucun compte","licence":"Kokoro Apache-2.0 ; Piper MLS CC BY 4.0, Gilles CC0, Siwis CC BY 4.0","etat":"integre"},
 {"id":"whisper","nom":"whisper.cpp","apport":"Transcription locale et contrôle sous-titres","cout":"Gratuit local","cle":"Aucune, modèle à installer","licence":"MIT","etat":"pret_a_brancher"},
 {"id":"ffmpeg","nom":"FFmpeg","apport":"Montage, sous-titres brûlés, miniature, QC","cout":"Gratuit local","cle":"Aucune","licence":"LGPL/GPL selon build","etat":"integre"},
 {"id":"ollama","nom":"Ollama local","apport":"Scripts IA hors ligne","cout":"Gratuit local","cle":"Aucune","licence":"MIT, licence du modèle à vérifier","etat":"integre"},
 {"id":"coverr","nom":"Coverr API","apport":"Vidéos stock HD/4K verticales, musique","cout":"Clé gratuite démo 50 requêtes/h ; production payante selon Coverr","cle":"Clé gratuite Coverr","licence":"Coverr License, attribution selon palier","etat":"pret_a_brancher"},
 {"id":"moneyprinterturbo","nom":"MoneyPrinterTurbo local","apport":"Moteur stock footage déjà installé sur ton Mac (API 8080), optionnel","cout":"Gratuit local (MIT) ; fournisseurs configurés dedans à vérifier","cle":"Aucune côté STUDIO-IA","licence":"MIT (code) ; médias selon source","etat":"optionnel_local"},
 {"id":"library_of_congress","nom":"Library of Congress","apport":"Photos/films d'archives, droits par item","cout":"Gratuit sans clé, limites par minute","cle":"Aucune","licence":"Droits propres à chaque item, filtrés","etat":"integre"},
 {"id":"internet_archive","nom":"Internet Archive","apport":"Films domaine public / CC BY","cout":"Gratuit sans clé","cle":"Aucune","licence":"Déclarée par l'uploader : filtre, pas preuve","etat":"integre"},
 {"id":"instagram","nom":"Instagram Reels (Meta Graph API)","apport":"Publication Reels via API officielle","cout":"Gratuit, app Meta + compte pro + revue selon scopes","cle":"Jeton Meta officiel","licence":"Conditions Meta","etat":"pret_a_brancher"},
 {"id":"facebook","nom":"Facebook Pages/Reels (Meta Graph API)","apport":"Publication Page/Reels via API officielle","cout":"Gratuit, app Meta + Page + revue selon scopes","cle":"Jeton Meta officiel","licence":"Conditions Meta","etat":"pret_a_brancher"},
 {"id":"wordpress","nom":"Site / WordPress REST","apport":"Publication des articles sur ton site","cout":"Gratuit si tu as un site WordPress","cle":"URL + mot de passe d'application WordPress","licence":"Ton site, tes règles","etat":"pret_a_brancher"},
 {"id":"freellmapi","nom":"FreeLLMAPI / Ollama (STAR-IA)","apport":"IA locale/gratuite déjà sur ton Mac, réutilisée sans toucher STAR-IA","cout":"Gratuit local","cle":"Aucune","licence":"Selon modèle local","etat":"optionnel_local"},
 {"id":"whisper_local","nom":"whisper.cpp (STAR-IA)","apport":"Transcription locale déjà installée","cout":"Gratuit local","cle":"Aucune","licence":"MIT","etat":"optionnel_local"},
 {"id":"affiliation","nom":"Liens d'affiliation de Wallas","apport":"Liens ajoutés aux descriptions avec divulgation claire","cout":"Selon programme choisi par Wallas","cle":"Ses propres comptes d'affiliation","licence":"Divulgation commerciale obligatoire","etat":"integre"},
]


def connecteurs() -> list:
    out = []
    for c in CONNECTEURS:
        item = dict(c)
        cle = {"tiktok_login":"tiktok","tiktok_posting":"tiktok",
               "tiktok_display":"tiktok","youtube_data":"youtube",
               "youtube_analytics":"youtube","pixabay":"pixabay",
               "pexels":"pexels","openverse":"openverse",
               "jamendo":"jamendo","coverr":"coverr",
               "instagram":"instagram","facebook":"facebook",
               "wordpress":"wordpress"}.get(c["id"])
        item["configure"] = bool(cle and _jeton(cle))
        item["guide"] = _GUIDES.get(c["id"], ["Aucune action requise : "
            "outil local ou source publique sans clé."])
        item["sante"] = _sante_connecteur(c["id"], item["configure"])
        item["cle_coffre"] = cle
        out.append(item)
    return out


def _masquer(texte: str) -> str:
    out = str(texte or "")
    for p in CONNECTEURS_CLES:
        j = _jeton(p)
        if len(j) >= 4:
            out = out.replace(j, "••••")
    return re.sub(r"(?i)(bearer\s+)[^\s\"',}]+", r"\1••••", out)



_GUIDES = {
 "tiktok_login": ["1. developers.tiktok.com → te connecter avec ton compte TikTok → Manage apps → Connect an app", "2. Ajouter Login Kit + Content Posting API + Display API", "3. Scopes : user.info.basic, user.info.profile, user.info.stats, video.list, video.upload (brouillon) et video.publish (direct) — à activer dans l'app Sandbox ET Production, puis ré-autoriser le compte", "4. Soumettre l'app en revue (TikTok annonce plusieurs jours à 2 semaines)", "5. Une fois approuvée : autoriser TON compte via l'écran OAuth officiel, coller le jeton dans 🔑 Mes clés API ou OAuth durable (jamais ton mot de passe)"],
 "tiktok_posting": ["Mode recommandé en attendant l'audit : BROUILLON inbox (video.upload) — la vidéo arrive dans ton TikTok, tu publies en 1 tap, aucun audit public requis, 5 brouillons en attente/24 h", "Direct public (video.publish) : seulement après audit Content Posting passé ; sans audit, posts privés SELF_ONLY et compte privé obligatoire", "Après audit : ~15 posts/jour/créateur, 6 requêtes/min/jeton", "Attention honnête : TikTok peut refuser l'audit aux outils personnels ; le mode brouillon reste alors la voie officielle durable"],
 "tiktok_display": ["Même app → Display API, scopes user.info.profile + user.info.stats + video.list (Sandbox ET Production)", "Revue TikTok requise en production ; après activation, ré-autoriser le compte pour les vues par vidéo"],
 "youtube_data": ["1. console.cloud.google.com → créer un projet (gratuit, sans carte pour ce quota)", "2. APIs et services → activer YouTube Data API v3 + YouTube Analytics API", "3. Écran de consentement OAuth → identifiants OAuth type Bureau/Desktop", "4. Autoriser TA chaîne via l'écran Google officiel, coller le jeton dans 🔑 Mes clés API ou OAuth durable (jamais ton mot de passe)", "Quota gratuit par défaut : 100 uploads/jour + 10 000 unités/jour, reset minuit Pacifique ; audit seulement pour dépasser"],
 "youtube_analytics": ["Activer YouTube Analytics API dans le même projet", "Scope yt-analytics.readonly (+ monetary si Partenaire)"],
 "pixabay": ["pixabay.com/api/docs → clé gratuite", "Coller la clé dans 🔑 Mes clés API (coffre 0600)"],
 "pexels": ["1. Tu as déjà un compte Pexels : va sur pexels.com/api et connecte-toi avec ton compte", "2. Clique « Your API Key » / « Get Started » : crée une clé gratuite (nom de l'app : STUDIO-IA, usage : vidéos de contenu)", "3. Copie la clé affichée par Pexels", "4. Dans STUDIO-IA → 🔑 Mes clés API → carte Pexels → colle la clé → Enregistrer → Tester la clé", "Jamais la clé dans le chat : elle reste dans le coffre 0600 de ton Mac", "Dès la clé collée, chaque scène cherche d'abord une vraie vidéo Pexels en mouvement ; si quota ou erreur, repli automatique sur les archives libres"],
 "openverse": ["Fonctionne sans clé (limité)", "Inscription gratuite api.openverse.org pour plus de quota"],
 "jamendo": ["devportal.jamendo.com → client_id gratuit", "Vérifier la licence de chaque piste (éviter NC)"],
 "whisper": ["Installer whisper.cpp + modèle ggml local", "Aucune clé, tout reste sur ton Mac"],
 "ollama": ["Installer Ollama + modèle qwen2.5:3b", "Aucune clé, scripts IA hors ligne"],
 "coverr": ["coverr.co/developers → créer une app gratuite", "Coller la clé dans 🔑 Mes clés API (coffre 0600)", "Palier démo gratuit limité ; ne pas activer de palier payant sans ton accord"],
 "moneyprinterturbo": ["Déjà sur ton Mac : lancer son API sur le port 8080", "Vérifier dans sa config : LLM gratuit/local, voix, musique fournie (droits incertains, désactivée par STUDIO-IA)", "Activer le moteur MoneyPrinterTurbo dans Connecteurs seulement si tu le choisis ; sinon moteur interne v6"],
 "instagram": ["developers.facebook.com → app Meta → Instagram Graph API", "Compte Instagram professionnel lié à une Page Facebook", "Autoriser via OAuth officiel Meta, coller le jeton dans 🔑 Mes clés API ou OAuth durable (jamais ton mot de passe)", "Publication Reels : vidéo hébergée par URL publique requise par Meta"],
 "facebook": ["developers.facebook.com → app Meta → Pages API", "Autoriser ta Page via OAuth officiel Meta, coller le jeton dans 🔑 Mes clés API ou OAuth durable"],
 "wordpress": ["Ton site WordPress → Utilisateurs → Profil → Mots de passe d'application", "Coller le jeton dans le mode avancé de Comptes ; l'URL du site se règle dans l'Usine à contenus"],
 "tiktok_creative_center": ["Consulter manuellement tiktok.com/creativecenter", "Noter hashtags/sons qui montent, aucun scraping"],
}

def _sante_connecteur(cid, configure):
    if cid in ("ffmpeg",):
        return "ok" if trouver_ffmpeg() else "outil_absent"
    if cid == "voix_locale":
        return "ok" if any(shutil.which(x) for x in ("say","piper","espeak-ng","espeak")) else "outil_absent"
    if cid == "ollama":
        return "a_verifier_local"
    if cid in ("google_trends_rss","google_news_rss","wikimedia",
               "library_of_congress","internet_archive"):
        return "sans_cle"
    if cid in ("moneyprinterturbo","freellmapi","whisper_local"):
        return "a_verifier_local"
    if cid in ("tiktok_research",):
        return "non_eligible"
    return "configure" if configure else "a_connecter"

def sante_connecteurs():
    return [{"id": c["id"], "nom": c["nom"], "etat": c["etat"],
             "sante": c["sante"], "configure": c["configure"],
             "guide": c["guide"]} for c in connecteurs()]

# ——— v4 : outils GitHub/internet audités + quotas de publication ———
# Recherche du 2026-12-30. Idées reprises en code original uniquement ;
# aucun code tiers copié. Sources citées dans RAPPORT_STUDIO_IA_V4.md.
OUTILS_GITHUB = [
 {"nom":"TikTok Content Posting API (officielle)","url":"https://developers.tiktok.com/docs/en/content-posting-api-overview",
  "apport":"Direct Post (video.publish) ou brouillon inbox (video.upload)",
  "cout":"Gratuit. Sans audit : direct = privé seulement, compte privé, 5 utilisateurs/24 h ; ~15 posts/jour/créateur après audit ; brouillons : 5 en attente/24 h ; 6 requêtes/min/jeton",
  "licence":"Conditions développeur TikTok","decision":"integre"},
 {"nom":"TikTok Login Kit + Display API (officielles)","url":"https://developers.tiktok.com/docs/en/getting-started-faq",
  "apport":"OAuth officiel, profil/abonnés/vidéos autorisées",
  "cout":"Gratuit, revue app (plusieurs jours à 2 semaines selon TikTok)",
  "licence":"Conditions développeur TikTok","decision":"integre"},
 {"nom":"YouTube Data API v3 (officielle)","url":"https://developers.google.com/youtube/data/determine_quota_cost",
  "apport":"Upload resumable, miniature, sous-titres, programmation publishAt",
  "cout":"Gratuit par quota : 100 uploads/jour (bucket dédié, 1/upload), 100 recherches/jour, 10 000 unités/jour autres méthodes (miniature 50, sous-titres 400) ; reset minuit Pacifique",
  "licence":"Conditions YouTube API","decision":"integre"},
 {"nom":"YouTube Analytics API (officielle)","url":"https://developers.google.com/youtube/data/guides/quota_and_compliance_audits",
  "apport":"Vues, rétention, revenus si Partenaire + scope monétaire",
  "cout":"Gratuit par quota ; audit conformité seulement pour dépasser le quota par défaut",
  "licence":"Conditions YouTube API","decision":"integre"},
 {"nom":"8TrafficAI/tiktok-skills","url":"https://github.com/8TrafficAI/tiktok-skills",
  "apport":"Bonnes pratiques Content Posting API : brouillon par défaut, prévisualisation, vérification du statut async",
  "cout":"Gratuit","licence":"MIT","decision":"idees_reprises_code_original"},
 {"nom":"AceDataCloud/Skills (tiktok)","url":"https://github.com/acedatacloud/skills/blob/HEAD/skills/tiktok/SKILL.md",
  "apport":"Flux direct/brouillon documenté, FILE_UPLOAD local",
  "cout":"Gratuit (leur app auditée, pas la tienne)","licence":"Apache-2.0",
  "decision":"idees_reprises_code_original"},
 {"nom":"social-media-skills/tiktok-skill + WoopSocial MCP","url":"https://github.com/social-media-skills/tiktok-skill",
  "apport":"Publication via tiers sans app développeur",
  "cout":"Service tiers, conditions/prix du prestataire","licence":"MIT (skill)",
  "decision":"ecarte_service_tiers_payant_ou_opaque"},
 {"nom":"sergebulaev/tiktok-skills + Publora","url":"https://github.com/sergebulaev/tiktok-skills?utm_source=viralaistack&utm_medium=directory&utm_campaign=organic",
  "apport":"Accroches/hashtags + publication via Publora",
  "cout":"Clé Publora requise, service tiers","licence":"MIT (skills)",
  "decision":"ecarte_service_tiers"},
 {"nom":"simple-tiktok-uploader (Playwright)","url":"https://pypi.org/project/simple-tiktok-uploader/0.1.0/",
  "apport":"Upload par automatisation navigateur, sans API",
  "cout":"Gratuit","licence":"MIT",
  "decision":"ecarte_contournement_cgu_risque_compte"},
 {"nom":"Matthew-Selvam/Open-Dispatch","url":"https://@github.com/Matthew-Selvam/Open-Dispatch",
  "apport":"Dispatch multi-plateformes auto-hébergé TikTok/YouTube",
  "cout":"Gratuit auto-hébergé, tes propres apps développeur requises",
  "licence":"MIT","decision":"alternative_documentee_non_installee"},
 {"nom":"gitroomhq/postiz-app (Postiz)","url":"https://github.com/gitroomhq/postiz-app",
  "apport":"Planificateur social complet TikTok/YouTube, calendrier, analytics",
  "cout":"Auto-hébergé gratuit (Docker+Postgres+Redis) ; cloud payant ; tes apps + approbations requises en auto-hébergé",
  "licence":"AGPL-3.0","decision":"alternative_documentee_non_installee"},
 {"nom":"inovector/mixpost (Mixpost Lite)","url":"https://github.com/inovector/mixpost",
  "apport":"Planificateur auto-hébergé",
  "cout":"Lite gratuit mais sans TikTok/YouTube ; Pro payant pour ces réseaux",
  "licence":"AGPL-3.0 (Lite actuel)","decision":"ecarte_tiktok_youtube_payants"},
 {"nom":"khan-masud/YT-Automator","url":"https://github.com/khan-masud/YT-Automator",
  "apport":"Pipeline Shorts complet, upload Data API v3 OAuth desktop",
  "cout":"Gratuit, quotas YouTube","licence":"MIT",
  "decision":"idees_reprises_code_original"},
 {"nom":"ahmedissamramadan/youtube-cloud-autopilot","url":"https://github.com/ahmedissamramadan/youtube-cloud-autopilot/",
  "apport":"Upload resumable + publishAt + LaunchAgent macOS",
  "cout":"Gratuit, quotas YouTube","licence":"MIT",
  "decision":"idees_reprises_code_original"},
 {"nom":"adamanz/youtube-mcp-server","url":"https://github.com/adamanz/youtube-mcp-server",
  "apport":"Upload YouTube via MCP/OAuth",
  "cout":"Gratuit, quotas YouTube","licence":"MIT",
  "decision":"alternative_documentee_non_installee"},
 {"nom":"odysseusmax/utube","url":"https://@github.com/odysseusmax/utube",
  "apport":"Bot Telegram upload YouTube",
  "cout":"Gratuit","licence":"GPL-3.0",
  "decision":"ecarte_licence_et_hors_besoin"},
 {"nom":"harry0703/MoneyPrinterTurbo","url":"https://github.com/harry0703/MoneyPrinterTurbo",
  "apport":"Pipeline stock footage complet : script, termes, voix, sous-titres, Pexels/Pixabay/Coverr, rendu 9:16/16:9, API 8080",
  "cout":"Gratuit local ; clés stock gratuites ; LLM/voix selon configuration, certains payants",
  "licence":"MIT","decision":"integre_optionnel_local_desactive_par_defaut"},
 {"nom":"RayVentura/ShortGPT","url":"https://github.com/RayVentura/ShortGPT",
  "apport":"Framework faceless : script, Pexels, voix, sous-titres, MoviePy",
  "cout":"Gratuit mais LLM cloud requis, projet dormant depuis 2025",
  "licence":"MIT","decision":"idees_reprises_code_original_non_installe"},
 {"nom":"Remotion","url":"https://www.remotion.dev",
  "apport":"Compositions vidéo React, rendus programmables",
  "cout":"Gratuit individu/≤3 personnes, sinon licence entreprise payante",
  "licence":"Source-available, pas open source",
  "decision":"ecarte_licence_et_poids_mac_intel_ffmpeg_suffit"},
 {"nom":"Coverr API","url":"https://coverr.co/developers",
  "apport":"Vidéos stock verticales HD/4K + musique, filtre is_vertical",
  "cout":"Clé gratuite démo 50 requêtes/h ; production payante selon Coverr",
  "licence":"Coverr License","decision":"pret_a_brancher_cle_gratuite"},
 {"nom":"Bots navigateur / faux comptes / achat de vues","url":"",
  "apport":"Promesses d'autonomie sans API officielle","cout":"Risque bannissement",
  "licence":"Violation CGU plateformes","decision":"ecarte_interdit"},
]

def outils_github():
    return [dict(o) for o in OUTILS_GITHUB]

LIMITES_QUOTA = {
 "tiktok_direct_jour": 15, "tiktok_brouillons_attente_24h": 5,
 "tiktok_requetes_minute": 6, "youtube_uploads_jour": 100,
 "youtube_unites_jour": 10000, "youtube_miniature": 50,
 "youtube_sous_titres": 400, "youtube_recherche_jour": 100}

def _debut_jour_pacifique():
    try:
        from zoneinfo import ZoneInfo
        now = datetime.now(ZoneInfo("America/Los_Angeles"))
        debut = now.replace(hour=0, minute=0, second=0, microsecond=0)
        return debut.astimezone(timezone.utc)
    except Exception:
        return _now().replace(hour=0, minute=0, second=0, microsecond=0)

def quotas_etat(etat=None):
    etat = etat or charger()
    evenements = etat.get("quotas") or []
    il_y_a_24h = _now() - timedelta(hours=24)
    debut_pt = _debut_jour_pacifique()
    def compte(plateforme, action, depuis):
        n = 0
        for e in evenements:
            if e.get("plateforme") != plateforme or e.get("action") != action:
                continue
            try:
                d = datetime.fromisoformat(str(e.get("date")))
            except ValueError:
                continue
            if d >= depuis:
                n += int(e.get("quantite") or 1)
        return n
    tt_direct = compte("tiktok", "direct", il_y_a_24h)
    tt_brouillon = compte("tiktok", "brouillon", il_y_a_24h)
    yt_uploads = compte("youtube", "upload", debut_pt)
    yt_unites = compte("youtube", "unites", debut_pt)
    reglages = etat.get("reglages") or {}
    return {
      "limites": LIMITES_QUOTA,
      "tiktok": {"mode": reglages.get("tiktok_mode", "brouillon"),
                 "audit_ok": bool(reglages.get("tiktok_audit_ok")),
                 "direct_24h": tt_direct,
                 "direct_restants_estimes": max(0, 15 - tt_direct),
                 "brouillons_24h": tt_brouillon,
                 "brouillons_restants_estimes": max(0, 5 - tt_brouillon),
                 "note": "Estimations locales : TikTok compte aussi les posts des autres apps (~15/jour/créateur)."},
      "youtube": {"uploads_jour": yt_uploads,
                  "uploads_restants_estimes": max(0, 100 - yt_uploads),
                  "unites_jour": yt_unites,
                  "unites_restantes_estimees": max(0, 10000 - yt_unites),
                  "reset": "minuit heure du Pacifique",
                  "note": "Quota gratuit par défaut du projet Google ; audit seulement pour dépasser."}}

def _enregistrer_quota(etat, plateforme, action, quantite=1):
    etat.setdefault("quotas", []).append(
        {"date": _now().isoformat(), "plateforme": plateforme,
         "action": action, "quantite": int(quantite)})
    etat["quotas"] = etat["quotas"][-1000:]

def _verifier_quota(etat, plateforme):
    q = quotas_etat(etat)
    if plateforme == "tiktok":
        mode = q["tiktok"]["mode"]
        if mode == "direct" and q["tiktok"]["direct_restants_estimes"] <= 0:
            raise ErreurStudio("Quota TikTok estimé atteint (~15 direct/jour) : "
                               "publication reportée, aucun contournement.",
                               statut="quota", http_status=429)
        if mode != "direct" and q["tiktok"]["brouillons_restants_estimes"] <= 0:
            raise ErreurStudio("5 brouillons TikTok déjà en attente sur 24 h : "
                               "publie-les dans l'app TikTok ou attends.",
                               statut="quota", http_status=429)
    if plateforme == "youtube" and q["youtube"]["uploads_restants_estimes"] <= 0:
        raise ErreurStudio("Quota YouTube uploads du jour atteint (100) : "
                           "reprise après minuit Pacifique.",
                           statut="quota", http_status=429)
    return q

def regler_mode_publication(tiktok_mode=None, tiktok_audit_ok=None,
                            youtube_programme=None):
    etat = charger()
    if tiktok_mode is not None:
        if tiktok_mode not in ("brouillon", "direct"):
            raise ErreurStudio("Mode TikTok inconnu (brouillon ou direct).")
        if tiktok_mode == "direct" and tiktok_environnement() != "sandbox" and not (tiktok_audit_ok
                or etat["reglages"].get("tiktok_audit_ok")):
            raise ErreurStudio("Direct public TikTok réservé aux apps auditées : "
                               "reste en brouillon inbox ou confirme l'audit passé.")
        etat["reglages"]["tiktok_mode"] = tiktok_mode
    if tiktok_audit_ok is not None:
        etat["reglages"]["tiktok_audit_ok"] = bool(tiktok_audit_ok)
        if not tiktok_audit_ok:
            etat["reglages"]["tiktok_mode"] = "brouillon"
    if youtube_programme is not None:
        etat["reglages"]["youtube_programme"] = bool(youtube_programme)
    _journal(etat, "mode_publication",
             f"TikTok {etat['reglages'].get('tiktok_mode')} · "
             f"audit {etat['reglages'].get('tiktok_audit_ok')} · "
             f"YouTube programmé {etat['reglages'].get('youtube_programme')}")
    sauver(etat)
    return {"reglages": etat["reglages"], "quotas": quotas_etat(etat)}

# ——— Cerveau v3 : apprentissage, scoring, décisions explicables ———
_NICHES = {"psychologie": ("cerveau","psychologie","habitude","memoire","sommeil"),
 "science": ("science","decouverte","espace","planete","animal","histoire"),
 "ia_techno": ("intelligence artificielle","technologie","robot","ordinateur"),
 "motivation": ("motivation","reussite","discipline","argent","business"),
 "faits_etonnants": ("incroyable","secret","jamais","premier","plus grand","mythe")}

def detecter_niche(sujet):
    t=_sans_accents(sujet)
    for niche,mots in _NICHES.items():
        if any(m in t for m in mots): return niche
    return "general"

def _bonus_apprentissage(table, cle):
    v=(table or {}).get(cle) or {}
    n=v.get("n",0)
    if not n: return 0.0
    return round(max(-12.0,min(18.0,(v.get("score_moyen",0)-50)/4.0))*min(1,n/5),2)

def noter_sujet(signal, historique=None, apprentissage=None):
    titre=str(signal.get("titre") or ""); texte=_sans_accents(titre)
    niche=detecter_niche(titre)
    potentiel=10+4*sum(1 for m in _MOTS if m in texte)+(3 if 30<=len(titre)<=100 else 0)
    if "?" in titre: potentiel+=2
    if any(c.isdigit() for c in titre): potentiel+=2
    concurrence=max(0,14-len(set(texte.split()))//3)  # proxy honnête, pas une mesure plateforme
    adequation=8 if niche!="general" else 3
    recents=[_sans_accents(s) for s in (historique or [])]
    diversite=-50 if texte in recents else (6 if not any(niche==detecter_niche(s) for s in (historique or [])[-3:]) else 0)
    app=apprentissage or {}
    bonus=_bonus_apprentissage(app.get("niches"),niche)
    total=potentiel-concurrence/2+adequation+diversite+bonus
    return {"sujet":titre[:200],"niche":niche,"potentiel":round(potentiel,1),
      "concurrence_proxy":concurrence,"adequation":adequation,
      "diversite":diversite,"bonus_apprentissage":bonus,
      "score_total":round(total,1),
      "pourquoi":(f"potentiel {potentiel:.0f}, adéquation niche {niche} +{adequation}, "
        f"diversité {diversite:+.0f}, apprentissage {bonus:+.1f}, "
        f"concurrence estimée -{concurrence/2:.1f} (proxy mots, pas une donnée plateforme)")}

def enregistrer_performance(item_id, vues, retention_pct=None, likes=None, commentaires=None):
    for v in (vues,):
        if isinstance(v,bool) or not isinstance(v,int) or v<0: raise ErreurStudio("Vues invalides.")
    if retention_pct is not None and not (0<=float(retention_pct)<=100): raise ErreurStudio("Rétention 0-100.")
    etat=charger(); item=_trouver(etat,item_id)
    item["vues"]=vues; item["vues_maj_le"]=_now().isoformat()
    if retention_pct is not None: item["retention_pct"]=float(retention_pct)
    # Score relatif documenté : vues log + rétention, jamais une promesse.
    import math
    score=round(min(100, math.log10(vues+1)*18 + (float(retention_pct or 0)*0.35)),1)
    app=etat.setdefault("apprentissage",_etat_defaut()["apprentissage"])
    niche=detecter_niche(item["sujet"]); script=item.get("script") or {}
    accroche=(script.get("variante_choisie") or {}).get("type","standard")
    heure=str((item.get("publication") or {}).get("publie_le") or item.get("cree_le") or "")[11:13]
    duree=str(int((script.get("duree_secondes") or 70)//30*30))
    for table,cle in (("niches",niche),("accroches",accroche),("heures",heure),("durees",duree),("formats",item["plateforme"])):
        if not cle: continue
        v=app[table].setdefault(cle,{"n":0,"score_moyen":0.0,"vues_totales":0})
        v["score_moyen"]=round((v["score_moyen"]*v["n"]+score)/(v["n"]+1),2)
        v["n"]+=1; v["vues_totales"]+=vues
    app["observations"]=app.get("observations",0)+1
    etat.setdefault("performances",[]).append({"item_id":item_id,"vues":vues,
      "retention_pct":retention_pct,"likes":likes,"commentaires":commentaires,
      "score":score,"niche":niche,"date":_now().isoformat()})
    etat["performances"]=etat["performances"][-365:]
    _journal(etat,"apprentissage",f"{item['script']['titre']} : {vues} vues, score {score}, niche {niche}",item["plateforme"],item_id)
    sauver(etat)
    return {"item_id":item_id,"score":score,"niche":niche,"apprentissage":resume_apprentissage(etat)}

def resume_apprentissage(etat=None):
    etat=etat or charger(); app=etat.get("apprentissage") or {}
    def top(table):
        items=sorted((app.get(table) or {}).items(),key=lambda kv:-kv[1].get("score_moyen",0))
        return [{"cle":k,**v} for k,v in items[:5]]
    return {"observations":app.get("observations",0),
      "meilleures_niches":top("niches"),"meilleures_accroches":top("accroches"),
      "meilleures_heures":top("heures"),"meilleures_durees":top("durees"),
      "note":"Apprentissage sur tes résultats réels uniquement ; sans observation, aucun bonus inventé."}

def suggerer_heures():
    app=charger().get("apprentissage") or {}
    heures=sorted((app.get("heures") or {}).items(),key=lambda kv:-kv[1].get("score_moyen",0))
    if not heures or heures[0][1].get("n",0)<2:
        return {"suggestion":None,"note":"Pas assez de résultats réels (2+ par heure) pour changer tes heures."}
    return {"suggestion":heures[0][0]+":00","base":heures[0][1],
            "note":"Heure la mieux performante sur tes vidéos réelles."}

def planifier_journee(signaux=None):
    etat=charger(); historique=[i.get("sujet","") for i in etat["file"]]
    app=etat.get("apprentissage") or {}
    notes=sorted([noter_sujet(s,historique,app) for s in (signaux or [])
                  if s.get("titre") and not sujet_exclu(s["titre"])],
                 key=lambda x:-x["score_total"])
    plan={"date":_now().date().isoformat(),"candidats":notes[:10],
          "choix":{},"apprentissage":resume_apprentissage(etat)}
    utilises=set()
    for plateforme in ("tiktok","youtube"):
        choix=next((n for n in notes if n["sujet"] not in utilises),None)
        if choix:
            utilises.add(choix["sujet"]); plan["choix"][plateforme]=choix
    etat["decisions"]=(etat.get("decisions") or [])[-100:]+[
        {"date":_now().isoformat(),"plan":plan["choix"]}]
    etat["plan_du_jour"]={"date":plan["date"],"choix":plan["choix"],
                          "statut":"planifié par le cerveau"}
    _journal(etat,"plan_journee","; ".join(f"{p}: {c['sujet']} ({c['pourquoi']})" for p,c in plan["choix"].items()) or "aucun candidat")
    sauver(etat)
    return plan

def reprendre_echecs():
    etat=charger(); repris=[]
    for item in etat["file"]:
        # v5.2 : ne jamais ressusciter un échec QC en « prête ».
        if item["statut"]=="publication_en_cours" and qc_ok(item):
            item["statut"]="pret_a_publier"; repris.append(item["id"])
        elif item["statut"]=="echec" and qc_ok(item) \
                and not item.get("erreur_production"):
            item["statut"]="pret_a_publier"; repris.append(item["id"])
    if repris: _journal(etat,"reprise_echecs",f"{len(repris)} vidéo(s) remises en file")
    sauver(etat)
    return {"repris":repris}

# ——— Agent 2 · Veille Tendances (signaux publics réels) ———

def _sans_accents(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", str(t or ""))
                   if not unicodedata.combining(c)).lower()


def sujet_exclu(sujet: str) -> bool:
    return any(m in _sans_accents(sujet) for m in _EXCLUS)


async def veille_signaux() -> list:
    """RSS Google News public (sans clé, sans contournement).

    Limite honnête : aucune API publique gratuite ne donne les tendances
    internes TikTok/YouTube ; on lit des signaux publics d'actualité.
    """
    requetes = ["histoire étonnante science", "psychologie cerveau habitude",
                "intelligence artificielle découverte", "motivation réussite"]
    signaux = []
    async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
        for q in requetes:
            url = ("https://news.google.com/rss/search?q="
                   + q.replace(" ", "+") + "&hl=fr&gl=FR&ceid=FR:fr")
            try:
                r = await client.get(url, headers={"User-Agent": "STUDIO-IA/1.0"})
                if r.status_code != 200:
                    continue
                racine = ET.fromstring(r.content)
                for item in racine.iter("item"):
                    titre = (item.findtext("title") or "").strip()
                    lien = (item.findtext("link") or "").strip()
                    if titre:
                        signaux.append({"titre": titre[:200], "url": lien,
                                        "moteur": "Google News RSS"})
                    if len(signaux) >= 40:
                        break
            except Exception:
                continue
        # Google Trends RSS France : recherches qui montent, sans clé.
        try:
            r = await client.get(
                "https://trends.google.com/trending/rss?geo=FR",
                headers={"User-Agent": "STUDIO-IA/1.0 (local creator tool)"})
            if r.status_code == 200:
                racine = ET.fromstring(r.content)
                for item in racine.iter("item"):
                    titre = (item.findtext("title") or "").strip()
                    lien = (item.findtext("link") or "").strip()
                    if titre and not sujet_exclu(titre):
                        signaux.append({"titre": titre[:200], "url": lien,
                                        "moteur": "Google Trends RSS FR"})
        except Exception:
            pass
    # Déduplication en gardant l'ordre et les sources.
    vus, uniques = set(), []
    for signal in signaux:
        cle = _sans_accents(signal.get("titre", ""))
        if cle and cle not in vus:
            vus.add(cle); uniques.append(signal)
    return uniques[:60]


_MOTS = ("pourquoi", "comment", "secret", "erreur", "jamais", "histoire",
         "incroyable", "personne ne", "verite", "mythe", "cerveau",
         "habitude", "decouverte", "premier", "plus grand")


def choisir_sujet(signaux, historique=None):
    etat=charger(); app=etat.get("apprentissage") or {}
    notes=[noter_sujet(sig,historique,app) for sig in (signaux or [])
           if sig.get("titre") and not sujet_exclu(sig["titre"])]
    if not notes: return None
    meilleur=max(notes,key=lambda x:x["score_total"])
    signal=next(sig for sig in signaux if str(sig.get("titre") or "")[:200]==meilleur["sujet"])
    return {"sujet":meilleur["sujet"],"source_url":str(signal.get("url") or "")[:500],
            "source":str(signal.get("moteur") or "")[:80],
            "score_tendance":meilleur["score_total"],"niche":meilleur["niche"],
            "pourquoi":meilleur["pourquoi"],"detail_score":meilleur}


# ——— Agents 3/5 · Scénaristes (IA locale gratuite si dispo, repli étiqueté) ———

def _est_demande_fiction(sujet: str) -> bool:
    bas = _sans_accents(sujet)
    return bool(re.search(
        r"\b(multiverse|manga|vs|super.?heros?|affrontement|duel|combat|"
        r"animation|dessin anime|jeu video)\b", bas))


def _demande_videos_sans_photos(*sujets: str) -> bool:
    bas = _sans_accents(" ".join(str(sujet or "") for sujet in sujets))
    return any(motif in bas for motif in (
        "pas photo", "pas de photo", "pas de photos", "que video",
        "que videos", "video uniquement", "videos uniquement",
        "sans photo", "sans photos"))

def hashtags(sujet: str, plateforme: str) -> list:
    texte = _sans_accents(sujet)
    if _est_demande_fiction(sujet):
        tags = ["#pourtoi", "#fiction"] if plateforme == "tiktok" \
            else ["#shorts", "#fiction"]
        if "manga" in texte or "anime" in texte:
            tags.append("#manga")
        if "combat" in texte or " vs " in f" {texte} ":
            tags.append("#combat")
        if "multiverse" in texte:
            tags.append("#multiverse")
        return tags[:6]
    tags = ["#pourtoi", "#apprendre", "#histoire"] if plateforme == "tiktok" \
        else ["#shorts", "#apprendre", "#histoire"]
    if "cerveau" in texte or "psychologie" in texte:
        tags.append("#psychologie")
    if "intelligence artificielle" in texte or "technologie" in texte:
        tags.append("#ia")
    if "motivation" in texte or "habitude" in texte:
        tags.append("#motivation")
    return tags[:6]


def duree_cible(plateforme: str, duree_secondes=None) -> int:
    """Durée libre : choisie par Wallas, sinon par le Cerveau selon la
    plateforme. Aucun plafond type 73 s ; seule borne, la raison
    (15 s minimum pour une vraie vidéo, 4 h maximum technique)."""
    if duree_secondes is None:
        try:
            duree_secondes = (charger()["reglages"].get("durees_videos")
                              or {}).get(plateforme)
        except Exception:
            duree_secondes = None
    if duree_secondes is None:
        duree_secondes = 90 if plateforme == "tiktok" else 180
    return max(15, min(4 * 3600, int(duree_secondes)))


# Presets durée v6.13, visibles dans l'interface. La durée explicite
# en secondes gagne toujours sur le preset ; aucun défaut silencieux
# ne remplace plus une demande de Wallas (bug 500 s -> 90 s : la
# route cycle ignorait le corps envoyé par l'interface).
PRESETS_DUREE = {
    "short": {"nom": "Short 60-90 s", "secondes": 75,
              "min": 60, "max": 90},
    "longue": {"nom": "Longue 8-12 min", "secondes": 600,
               "min": 480, "max": 720},
    "personnalisee": {"nom": "Personnalisée (secondes)",
                      "secondes": None, "min": 15, "max": 4 * 3600},
}
TOLERANCE_DUREE = 0.10  # ±10 %, QC bloquant


def resoudre_duree_cible(plateforme: str = "youtube",
                         duree_secondes=None, preset: str = None) -> dict:
    # {secondes, preset, source} : explicite > preset > réglage > défaut.
    if duree_secondes:
        return {"secondes": duree_cible(plateforme, duree_secondes),
                "preset": preset if preset in PRESETS_DUREE
                          else "personnalisee",
                "source": "secondes demandées par Wallas"}
    if preset in PRESETS_DUREE and PRESETS_DUREE[preset]["secondes"]:
        return {"secondes": PRESETS_DUREE[preset]["secondes"],
                "preset": preset,
                "source": f"preset {PRESETS_DUREE[preset]['nom']}"}
    return {"secondes": duree_cible(plateforme),
            "preset": preset or "personnalisee",
            "source": "réglage du studio / défaut plateforme"}


def choix_voix() -> str:
    try:
        return charger()["reglages"].get("voix", voix_module.VOIX_DEFAUT)
    except Exception:
        return voix_module.VOIX_DEFAUT


def debit_voix(voix_id: str = None) -> dict:
    # Débit mots/min de la voix : calibré mesuré si dispo, sinon
    # défaut documenté (A/B 2026-12-30). Sert à dimensionner le
    # script : mots = durée cible × débit.
    voix_id = voix_id or choix_voix()
    try:
        calibres = charger()["reglages"].get("debit_voix_par_voix") or {}
    except Exception:
        calibres = {}
    try:
        calibre = float(calibres.get(voix_id) or 0)
    except (TypeError, ValueError):
        calibre = 0.0
    # Un débit calibré corrompu/extrême dans l'état (10000, "abc",
    # NaN) ne doit ni planter ni dimensionner un script absurde.
    if calibre and math.isfinite(calibre) and \
            voix_module.DEBIT_MIN_MOTS_MIN <= calibre \
            <= voix_module.DEBIT_MAX_MOTS_MIN:
        return {"mots_min": calibre, "voix_id": voix_id,
                "source": "débit mesuré et calibré sur tes productions"}
    return {"mots_min": voix_module.debit_defaut(voix_id),
            "voix_id": voix_id,
            "source": "débit par défaut documenté (A/B 2026-12-30), "
                      "calibré dès la première production"}


def calibrer_debit_voix(voix_infos: list) -> dict:
    # Après synthèse réelle : débit mesuré par voix, moyenne mobile
    # persistée. La prochaine vidéo est dimensionnée juste.
    mesures = {}
    for info in voix_infos or []:
        if info.get("debit_mesure_mots_min") and info.get("voix_id"):
            mesures.setdefault(info["voix_id"], []).append(
                info["debit_mesure_mots_min"])
    if not mesures:
        return {}
    etat = charger()
    calibres = dict(etat["reglages"].get("debit_voix_par_voix") or {})
    for voix_id, valeurs in mesures.items():
        mesure = sum(valeurs) / len(valeurs)
        calibres[voix_id] = voix_module.calibrer_debit(
            calibres.get(voix_id), mesure)
    etat["reglages"]["debit_voix_par_voix"] = calibres
    sauver(etat)
    return calibres


def verifier_duree(duree_reelle: float, duree_cible_s: float) -> dict:
    # Tolérance ±10 % : 90 s pour 500 demandées = refus QC, toujours.
    if not duree_cible_s:
        return {"ok": True, "cible_secondes": None,
                "reelle_secondes": round(float(duree_reelle or 0), 2),
                "ecart_pct": None, "tolerance_pct": 10}
    ecart = (float(duree_reelle or 0) - duree_cible_s) / duree_cible_s
    return {"ok": abs(ecart) <= TOLERANCE_DUREE,
            "cible_secondes": int(duree_cible_s),
            "reelle_secondes": round(float(duree_reelle or 0), 2),
            "ecart_pct": round(ecart * 100, 1), "tolerance_pct": 10,
            "message": (f"durée {float(duree_reelle or 0):.0f} s pour "
                        f"{int(duree_cible_s)} s demandées "
                        f"({ecart * 100:+.0f} %, tolérance ±10 %)")}


def mots_narration(texte: str) -> int:
    # Mots tels que la voix les dira (nombres en lettres compris).
    return len(voix_module.preparer_texte_voix(texte).split())


def verifier_sujet(sujet: str, titre: str = "", textes: list = None,
                   visuels: list = None,
                   exiger_contenu_specifique: bool = False) -> dict:
    cles = moteur_video.mots_cles_sujet(sujet)
    noms_attendus = moteur_video.noms_propres_sujet(sujet) \
        if exiger_contenu_specifique or _est_demande_fiction(sujet) else []
    if noms_attendus:
        cles = [_sans_accents(nom) for nom in noms_attendus]
    titre_plat = _sans_accents(titre)
    script_plat = _sans_accents(" ".join(textes or []))

    def _present(cle, texte_plat):
        return bool(re.search(r"(?<![a-z0-9])" + re.escape(cle)
                              + r"(?![a-z0-9])", texte_plat))

    cles_titre = [c for c in cles if _present(c, titre_plat)]
    cles_script = [c for c in cles if _present(c, script_plat)]
    mentions = sum(len(re.findall(
        r"(?<![a-z0-9])" + re.escape(c) + r"(?![a-z0-9])",
        script_plat)) for c in cles)
    couverture = (len(cles_script) / len(cles)) if cles else 1.0
    visuels_notes = []
    for v in visuels or []:
        score = moteur_video.score_pertinence(v, sujet)
        visuels_notes.append({"source": v.get("source"),
                              "type": v.get("type"),
                              "titre": str(v.get("titre") or "")[:80],
                              "pertinence": score,
                              "derive": score < 2})
    derive_titre = bool(cles) and \
        len(cles_titre) < (len(cles) + 1) // 2
    derive_script = bool(cles) and couverture < 0.5
    derive_contenu = False
    couverture_noms = 1.0
    if exiger_contenu_specifique:
        marqueurs = (
            "pour comprendre", "gardons donc le fil complet",
            "regardons maintenant la chronologie",
            "les sources completes sont en description",
            "ce que tu vas entendre va changer ton regard",
            "voila pourquoi")
        derive_contenu = any(marqueur in script_plat
                             for marqueur in marqueurs)
        if noms_attendus:
            presents = [nom for nom in noms_attendus
                        if _present(_sans_accents(nom), script_plat)]
            couverture_noms = len(presents) / len(noms_attendus)
            if couverture_noms < 1.0:
                derive_contenu = True
        if textes and len(textes) >= 3:
            sujet_plat = _sans_accents(sujet)
            repetitions = sum(
                1 for texte in textes
                if sujet_plat and sujet_plat in _sans_accents(texte))
            if repetitions >= len(textes) * 0.6:
                derive_contenu = True
    return {"sujet": sujet, "mots_cles": cles,
            "cles_dans_titre": cles_titre,
            "cles_dans_script": cles_script,
            "couverture_script": round(couverture, 2),
            "mentions_sujet": mentions,
            "derive_titre": derive_titre,
            "derive_script": derive_script,
            "derive_contenu": derive_contenu,
            "couverture_noms": round(couverture_noms, 2),
            "visuels": visuels_notes,
            "visuels_en_derive": sum(1 for v in visuels_notes
                                     if v["derive"]),
            "ok": not derive_titre and not derive_script
                  and not derive_contenu,
            "message": ("sujet présent dans le titre et le script"
                        if not derive_titre and not derive_script
                        and not derive_contenu else
                        "DÉRIVE : " + (
                            "titre sans le sujet imposé. "
                            if derive_titre else "") + (
                            "script qui ne parle pas assez du sujet "
                            f"({couverture:.0%} des mots-clés). "
                            if derive_script else "") + (
                            "script de fiction générique, répétitif ou sans "
                            "tous les personnages attendus. "
                            if derive_contenu else ""))}

def _phrases_faits(texte: str) -> list:
    texte = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", str(texte or "")))
    morceaux = re.split(r"(?<=[.!?…])\s+(?=[A-ZÀ-Þ0-9«])", texte)
    return [m.strip() for m in morceaux
            if 45 <= len(m.strip()) <= 340
            and not m.strip().lower().startswith(
                ("voir aussi", "références", "liens externes"))]


# ——— Recherche approfondie multi-sources v6.19 ———
# Plainte Wallas 30/12/2026 23:46 : « Politique 2027 » 400 s refusé,
# 230 mots de faits. Causes mesurées : (1) aucune expansion de requête,
# le titre direct tombait sur l'article « 2027 » (année commune) ;
# (2) exchars partagé entre pages Wikipédia : presque tous les extraits
# de recherche arrivaient vides ; (3) aucune source d'actualité.
# Correctif : angles complémentaires, extraits article par article,
# actualité datée et attribuée, neutralité stricte.

_MOIS_FR = ["janvier", "février", "mars", "avril", "mai", "juin",
            "juillet", "août", "septembre", "octobre", "novembre",
            "décembre"]
_MOTS_OPINION = ("édito", "edito", "tribune", "opinion", "chronique",
                 "point de vue", "billet", "nous devons", "il faut que",
                 "gonfler", "honte", "scandale", "incompétent",
                 "menteur", "corrompu")


def _sujet_actualite(sujet: str) -> bool:
    bas = _sans_accents(sujet)
    return bool(re.search(
        r"politique|election|presidentielle|legislatives|sondage|"
        r"candidat|gouvernement|assemblee|senat|mairie|municipales|"
        r"referendum|actualite|reforme|budget|greve|manifestation",
        bas)) or bool(re.search(r"\b20[2-9]\d\b", bas))


def requetes_recherche(sujet: str) -> list:
    """Angles complémentaires ancrés, jamais un sujet inventé : le
    sujet imposé reste le centre, on décline ses facettes documentées
    (candidats, sondages, programmes, échéances, contexte)."""
    sujet = moteur_video.nettoyer_titre(sujet)["sujet"]
    bas = _sans_accents(sujet)
    annee = (re.search(r"\b(20[2-9]\d)\b", sujet) or [None, ""])[1]
    requetes = [sujet]
    if re.search(r"politique|election|presidentielle|candidat|"
                 r"sondage|gouvernement", bas):
        suffixe = f" {annee}" if annee else ""
        requetes += [
            f"élection présidentielle française{suffixe}",
            f"candidatures élection présidentielle{suffixe}",
            f"sondages élection présidentielle{suffixe}",
            f"présidentielle{suffixe} candidats programmes",
            f"présidentielle{suffixe} calendrier dates scrutin",
            "politique française partis contexte",
        ]
    elif _sujet_actualite(sujet):
        requetes += [f"{sujet} actualité", f"{sujet} contexte",
                     f"{sujet} enjeux", f"{sujet} calendrier"]
    elif len(sujet.split()) <= 4:
        requetes += [f"{sujet} histoire", f"{sujet} contexte",
                     f"{sujet} conséquences"]
    vues, sortie = set(), []
    for q in requetes:
        cle = _sans_accents(q)
        if cle not in vues:
            vues.add(cle)
            sortie.append(q)
    return sortie[:7]


def _date_fr(rfc822: str) -> str:
    try:
        from email.utils import parsedate_to_datetime
        d = parsedate_to_datetime(str(rfc822 or ""))
        return f"{d.day} {_MOIS_FR[d.month - 1]} {d.year}"
    except Exception:
        return ""


async def _actualite_google_news(client, requete: str,
                                 limite: int = 25) -> list:
    """Actualité récente datée et attribuée (Google News RSS, sans
    clé). Neutralité : éditos/tribunes écartés, chaque fait est
    présenté comme « Selon <source>, le <date>, … »."""
    import html as _html
    url = "https://news.google.com/rss/search?" + urlencode(
        {"q": requete, "hl": "fr", "gl": "FR", "ceid": "FR:fr"})
    r = await client.get(url, headers={
        "User-Agent": "STUDIO-IA/6.19 (local creator tool)"})
    if r.status_code != 200:
        return []
    try:
        racine = ET.fromstring(r.content)
    except Exception:
        return []
    articles = []
    for item in racine.iter("item"):
        titre = _html.unescape(item.findtext("title") or "").strip()
        lien = (item.findtext("link") or "").strip()
        source_el = item.find("source")
        source = (source_el.text or "").strip() if source_el is not None \
            else ""
        date = _date_fr(item.findtext("pubDate") or "")
        description = re.sub(
            r"\s+", " ", re.sub(r"<[^>]+>", " ", _html.unescape(
                item.findtext("description") or ""))).strip()
        if not titre or not lien:
            continue
        if any(m in _sans_accents(titre) for m in _MOTS_OPINION):
            continue
        # Le titre RSS finit par « - Nom du média » : on le retire,
        # l'attribution est portée par la phrase elle-même.
        if source and titre.lower().endswith("- " + source.lower()):
            titre = titre[:-(len(source) + 2)].strip()
        articles.append({"titre": titre, "url": lien, "source": source,
                         "date": date, "description": description})
        if len(articles) >= limite:
            break
    return articles


async def rechercher_faits(sujet: str, transport=None,
                           mots_cible: int = None) -> dict:
    # Recherche PROFONDE multi-sources v6.19 : Wikipédia par angles
    # complémentaires (extraits complets article par article, fini le
    # budget exchars partagé qui vidait les pages) + actualité récente
    # datée/attribuée pour les sujets d'actualité et de politique.
    # Pertinence stricte, articles-année et listes creuses rejetés,
    # neutralité : faits attribués, aucune prise de parti.
    import html as _html
    sujet = moteur_video.nettoyer_titre(sujet)["sujet"]
    mots_voulus = int(mots_cible or 1500)
    requetes = requetes_recherche(sujet)
    actualite = _sujet_actualite(sujet)
    cles = set()
    for q in requetes:
        cles.update(moteur_video.mots_cles_sujet(q))
    cles.discard("francaise")
    cles.discard("francais")
    sources, titres_vus = [], set()
    phrases_actu = []

    def ajouter_source(titre, extrait, langue, directe=False):
        titre = str(titre or "").strip()
        extrait = re.sub(r"\s+", " ",
                         _html.unescape(str(extrait or ""))).strip()
        if len(extrait) < 240 or not titre:
            return False
        if re.fullmatch(r"\d{4}", titre):
            return False  # article-année, jamais de la matière
        if titre.lower() in titres_vus:
            return False
        if not directe and cles:
            zone = _sans_accents(titre + " " + extrait[:800])
            if not any(c in zone for c in cles):
                return False
        titres_vus.add(titre.lower())
        sources.append({
            "titre": titre,
            "url": (f"https://{langue}.wikipedia.org/wiki/"
                    + titre.replace(" ", "_")),
            "extrait": extrait[:60000],
            "moteur": f"Wikipédia {langue.upper()}"})
        return True

    def mots_phrases():
        total = sum(len(p["texte"].split()) for p in phrases_actu)
        for source in sources:
            for phrase in _phrases_faits(source["extrait"]):
                total += len(phrase.split())
        return total

    entetes = {"User-Agent": "STUDIO-IA/6.19 (local creator tool)"}
    async with httpx.AsyncClient(timeout=30, follow_redirects=True,
                                 transport=transport) as client:
        # 1) Wikipédia : titres par angle, puis extrait complet de
        #    chaque article retenu (un appel par titre).
        titres_candidats = []
        for requete in requetes:
            if mots_phrases() >= mots_voulus * 1.4 and sources:
                break
            for langue in ("fr", "en"):
                try:
                    r = await client.get(
                        f"https://{langue}.wikipedia.org/w/api.php",
                        params={"action": "query",
                                "generator": "search",
                                "gsrsearch": requete, "gsrlimit": 8,
                                "prop": "info", "format": "json",
                                "formatversion": 2},
                        headers=entetes)
                    if r.status_code != 200:
                        continue
                    pages = r.json().get("query", {}).get("pages", [])
                except Exception:
                    continue
                pages = sorted(
                    pages,
                    key=lambda pg: sum(
                        1 for c in cles
                        if c in _sans_accents(str(pg.get("title") or ""))),
                    reverse=True)
                for page in pages:
                    titre = str(page.get("title") or "").strip()
                    if not titre or re.fullmatch(r"\d{4}", titre):
                        continue
                    if titre.lower() in titres_vus:
                        continue
                    if (titre, langue) not in titres_candidats:
                        titres_candidats.append((titre, langue))
                if langue == "fr" and pages:
                    break
            # Extraits des candidats de cet angle avant l'angle suivant.
            for titre, langue in list(titres_candidats):
                if len(sources) >= 12:
                    break
                if mots_phrases() >= mots_voulus * 1.4 and sources:
                    break
                titres_candidats.remove((titre, langue))
                try:
                    r = await client.get(
                        f"https://{langue}.wikipedia.org/w/api.php",
                        params={"action": "query", "titles": titre,
                                "prop": "extracts", "explaintext": 1,
                                "redirects": 1, "format": "json",
                                "formatversion": 2},
                        headers=entetes)
                    if r.status_code != 200:
                        continue
                    for page in r.json().get("query", {}).get("pages", []):
                        ajouter_source(page.get("title"),
                                       page.get("extract"), langue)
                except Exception:
                    continue
        # 2) Actualité récente : sujets d'actualité/politique, ou
        #    complément si Wikipédia ne couvre pas la durée.
        if actualite or mots_phrases() < mots_voulus:
            titres_actu = set()
            for requete in requetes[:5]:
                if mots_phrases() >= mots_voulus * 1.4 and phrases_actu:
                    break
                try:
                    articles = await _actualite_google_news(
                        client, requete)
                except Exception:
                    articles = []
                for art in articles:
                    cle = _sans_accents(art["titre"])[:90]
                    if cle in titres_actu:
                        continue
                    titres_actu.add(cle)
                    attribution = "Selon " + (art["source"] or "la presse")
                    if art["date"]:
                        attribution += f", le {art['date']}"
                    texte = f"{attribution} : {art['titre']}."
                    if len(art["description"]) >= 60 and \
                            _sans_accents(art["description"][:60]) \
                            not in _sans_accents(art["titre"]):
                        texte += " " + art["description"]
                        if not texte.endswith((".", "!", "?", "…")):
                            texte += "."
                    phrases_actu.append({
                        "texte": texte, "source_url": art["url"],
                        "source_titre": art["source"] or "Actualité",
                        "date": art["date"], "actualite": True})
                    if art["url"] not in titres_vus:
                        titres_vus.add(art["url"])
                        sources.append({
                            "titre": f"{art['source']} — {art['titre']}"[:160],
                            "url": art["url"], "extrait": "",
                            "date": art["date"],
                            "moteur": "Actualité (Google News RSS)"})
    phrases, vues = [], set()
    # L'actualité datée d'abord pour les sujets d'actualité, puis le
    # fond Wikipédia ; déduplication par début de phrase normalisé.
    blocs = []
    for source in sources:
        if source.get("extrait"):
            for phrase in _phrases_faits(source["extrait"]):
                blocs.append({"texte": phrase,
                              "source_url": source["url"],
                              "source_titre": source["titre"]})
    for phrase in (phrases_actu + blocs if actualite
                   else blocs + phrases_actu):
        cle = _sans_accents(phrase["texte"])[:120]
        if cle in vues:
            continue
        vues.add(cle)
        phrases.append(phrase)
    return {"sujet": sujet, "sources": sources, "phrases": phrases,
            "requetes": requetes,
            "mots_sources": sum(len(x["texte"].split())
                                for x in phrases)}


def suggestions_matiere(sujet: str, duree_possible: int,
                        duree_demandee: int) -> list:
    """Alternatives en un clic quand la matière ne tient pas la durée :
    durée atteignable + sujets voisins documentés (angles de recherche
    qui ont de vraies sources), jamais un refus sec."""
    suggestions = []
    if 30 <= duree_possible < duree_demandee:
        suggestions.append({
            "label": f"Produire en {duree_possible} s (durée honnête "
                     "avec la matière trouvée)",
            "sujet": sujet, "duree_secondes": duree_possible})
    for requete in requetes_recherche(sujet)[1:4]:
        suggestions.append({
            "label": f"Sujet voisin documenté : {requete}",
            "sujet": requete, "duree_secondes": duree_demandee})
    return suggestions[:4]

def _elements_ancrage(textes: list) -> dict:
    # Dates, noms propres et chiffres réellement présents dans les
    # faits sourcés : les chapitres d'analyse s'y ancrent sans
    # inventer aucun fait nouveau.
    joint = " ".join(textes or [])
    dates = list(dict.fromkeys(re.findall(r"\b(1[0-9]{3}|20[0-9]{2})\b",
                                          joint)))
    noms = list(dict.fromkeys(re.findall(
        r"\b[A-ZÀ-Þ][a-zà-ÿ]+(?:\s+[A-ZÀ-Þ][a-zà-ÿ]+)+", joint)))
    chiffres = list(dict.fromkeys(re.findall(
        r"\b\d[\d\s]*(?:,\d+)?\s?(?:millions?|milliards?|mètres?|km|"
        r"ans|jours?|heures?|%|euros?|francs?)\b", joint, flags=re.I)))
    return {"dates": dates, "noms": noms, "chiffres": chiffres}


_ANGLES_ANALYSE = [
    ("Le contexte",
     "Pour comprendre {sujet}, il faut d'abord replacer les pièces "
     "dans leur contexte. Rien n'arrive par hasard dans cette "
     "histoire : chaque décision, chaque obstacle et chaque hasard "
     "prépare la suite. C'est précisément ce que les résumés trop "
     "rapides effacent, et c'est là que {sujet} devient vraiment "
     "intéressant. Gardons donc le fil complet, sans sauter "
     "d'étape, parce que le détail qui semble secondaire au début "
     "explique souvent le dénouement."),
    ("La chronologie",
     "Regardons maintenant la chronologie de {sujet}{date}. Les "
     "dates ne sont pas de simples repères : elles montrent le "
     "rythme réel des événements, les longues périodes d'attente "
     "et les moments où tout bascule en quelques jours. Quand on "
     "remet {sujet} dans l'ordre, les causes et les conséquences "
     "deviennent visibles, et certaines idées reçues s'effondrent "
     "d'elles-mêmes. C'est cette lecture patiente que les sources "
     "permettent, et elle change le regard."),
    ("Les acteurs",
     "Derrière {sujet}, il y a des personnes{nom}. Ni héros de "
     "légende ni personnages de papier : des gens avec des "
     "contraintes, des doutes et des choix parfois discutables. "
     "C'est en suivant leurs décisions, une par une, que l'on "
     "comprend pourquoi {sujet} a pris cette direction plutôt "
     "qu'une autre. Et c'est aussi ce qui rend cette histoire "
     "humaine, donc mémorable, bien au-delà des dates et des "
     "chiffres."),
    ("Le mécanisme",
     "Comment {sujet} a-t-il pu se produire concrètement ? Le "
     "mécanisme compte autant que le résultat. Étape par étape, "
     "les sources décrivent une chaîne où chaque maillon rend le "
     "suivant possible. Retire un seul de ces maillons, et "
     "{sujet} ne ressemble plus du tout à ce que l'on connaît. "
     "C'est ce fonctionnement interne, rarement raconté en "
     "entier, qui mérite qu'on s'y arrête vraiment."),
    ("Les preuves",
     "Que savons-nous vraiment de {sujet}, et comment le savons-"
     "nous ? Les preuves sont là, dans les archives et les "
     "sources citées en description{chiffre}. Tout le reste, "
     "rumeurs et embellissements, doit être écarté. Cette "
     "exigence n'enlève rien au récit : au contraire, ce qui "
     "reste de {sujet} après le tri est solide, vérifiable, et "
     "souvent plus étonnant que la légende."),
    ("Les conséquences",
     "Les conséquences de {sujet} dépassent largement le moment "
     "où tout s'est joué. Elles se prolongent dans les "
     "institutions, dans les habitudes, parfois jusque dans "
     "notre vie quotidienne sans que nous le sachions. Suivre "
     "ces effets dans le temps, c'est comprendre pourquoi "
     "{sujet} compte encore aujourd'hui, et pourquoi les "
     "historiens continuent d'y revenir avec de nouvelles "
     "questions."),
    ("Les idées reçues",
     "Sur {sujet}, les idées reçues sont nombreuses. Certaines "
     "viennent de récits simplifiés, d'autres d'images répétées "
     "jusqu'à passer pour des évidences. En revenant aux "
     "sources, on découvre une réalité plus nuancée, parfois "
     "inverse. Ce tri n'est pas un exercice d'école : il change "
     "ce que {sujet} nous apprend, et il protège contre les "
     "histoires trop belles pour être vraies."),
    ("Ce que l'on ne sait pas",
     "Il reste des zones d'ombre autour de {sujet}, et il faut "
     "les dire honnêtement. Les archives sont incomplètes, "
     "certains témoins se contredisent, et des questions "
     "demeurent sans réponse définitive. Reconnaître ces "
     "limites fait partie du récit de {sujet} : c'est ce qui "
     "distingue un documentaire d'une fiction, et c'est aussi "
     "ce qui laisse la porte ouverte aux découvertes futures."),
    ("Pourquoi ça compte",
     "Pourquoi raconter {sujet} aujourd'hui ? Parce que cette "
     "histoire éclaire des questions toujours actuelles : la "
     "persévérance, le hasard, le prix des convictions, la "
     "manière dont une société traite celles et ceux qui la "
     "dérangent ou la font avancer. {sujet} n'est pas seulement "
     "un épisode du passé, c'est un miroir. Et c'est pour cela "
     "que ce récit mérite d'être entendu en entier."),
    ("La synthèse",
     "Rassemblons maintenant les fils de {sujet}. Le contexte, "
     "la chronologie, les acteurs, les preuves et les "
     "conséquences forment un ensemble cohérent, à condition de "
     "ne pas en retirer les parties inconfortables. C'est "
     "exactement ce que nous avons fait ici, sources à l'appui. "
     "La suite de {sujet} appartient à celles et ceux qui "
     "continueront de chercher, de vérifier et de raconter."),
]


def chapitres_complement(sujet: str, faits_textes: list,
                         mots_voulus: int, depart: int = 0) -> list:
    # Chapitres d'analyse générés EN BOUCLE jusqu'à la cible de
    # mots, ancrés sur le sujet imposé et les éléments réels des
    # faits (dates, noms, chiffres). Aucun fait nouveau inventé :
    # liaison, contexte et questions, étiquetés comme tels.
    elements = _elements_ancrage(faits_textes)
    textes, mots, i = [], 0, depart
    while mots < mots_voulus and i < depart + 40:
        titre_angle, modele = _ANGLES_ANALYSE[i % len(_ANGLES_ANALYSE)]
        date = (f", notamment {elements['dates'][i % len(elements['dates'])]}"
                if elements["dates"] else "")
        nom = (f", à commencer par "
               f"{elements['noms'][i % len(elements['noms'])]}"
               if elements["noms"] else "")
        chiffre = (f" — par exemple "
                   f"{elements['chiffres'][i % len(elements['chiffres'])]}"
                   if elements["chiffres"] else "")
        texte = modele.format(sujet=sujet, date=date, nom=nom,
                              chiffre=chiffre)
        if i >= len(_ANGLES_ANALYSE):
            texte = (f"Revenons à {sujet} sous un autre angle. "
                     + texte)
        textes.append({"titre": titre_angle, "texte": texte,
                       "analyse": True})
        mots += mots_narration(texte)
        i += 1
    return textes


def decouper_complement(texte: str, mots_max: int = 14) -> list:
    # Unités fines (~6 s) pour atterrir dans la tolérance ±10 %
    # sans sauter par-dessus la cible : phrases puis virgules,
    # regroupées sans dépasser mots_max. La narration enchaînée
    # reconstitue le texte d'origine.
    morceaux = []
    for phrase in _phrases_faits(texte) or [texte]:
        for bout in re.split(r"(?<=[,;:])\s+", phrase):
            bout = bout.strip()
            if not bout:
                continue
            # Phrase sans ponctuation interne : couper aux mots,
            # sinon l'« unité fine » fait 33 mots et saute par-dessus
            # la tolérance ±10 % au lieu d'y atterrir.
            mots_bout = bout.split()
            if len(mots_bout) <= mots_max:
                morceaux.append(bout)
            else:
                for i in range(0, len(mots_bout), mots_max):
                    morceaux.append(" ".join(mots_bout[i:i + mots_max]))
    unites, courant = [], ""
    for bout in morceaux:
        if courant and len((courant + " " + bout).split()) <= mots_max:
            courant = courant + " " + bout
        else:
            if courant:
                unites.append(courant)
            courant = bout
    if courant:
        unites.append(courant)
    return unites or [texte]


def _scenes_depuis_textes(textes: list, duree_totale: int, sujet: str,
                          titres: list = None, debit: float = None) -> list:
    # Plans de montage de ~30 mots (12-14 s de voix au débit mesuré),
    # regroupés en chapitres d'environ 50 s. La durée de chaque
    # scène = ses mots / débit : la somme tient la cible, sans
    # facteur d'étirement ni silence de remplissage.
    debit = debit or debit_voix()["mots_min"]
    textes = [re.sub(r"\s+", " ", str(t or "")).strip() for t in textes]
    textes = [t for t in textes if t]
    if not textes:
        textes = [sujet]
    plans = []
    for bloc in textes:
        phrases = _phrases_faits(bloc) or [bloc]
        courant = ""
        for phrase in phrases:
            if len((courant + " " + phrase).split()) <= 34:
                courant = (courant + " " + phrase).strip()
            else:
                if courant:
                    plans.append(courant)
                courant = phrase
        if courant:
            plans.append(courant)
    groupes_plans, courant = [], ""
    for plan in plans:
        if courant and len((courant + " " + plan).split()) <= 34:
            courant = courant + " " + plan
        else:
            if courant:
                groupes_plans.append(courant)
            courant = plan
    if courant:
        groupes_plans.append(courant)
    plans = groupes_plans
    scenes = []
    for i, bloc in enumerate(plans):
        duree = round(mots_narration(bloc) / debit * 60, 1)
        chapitre = i // 4 + 1
        scenes.append({
            "titre": (titres[i] if titres and i < len(titres)
                      else ("Accroche" if i == 0 else
                            "Conclusion" if i == len(plans) - 1
                            else f"Partie {i}")),
            "chapitre": chapitre,
            "titre_chapitre": f"Chapitre {chapitre}",
            "texte": bloc, "duree": max(2.5, duree),
            "mots": mots_narration(bloc),
            "requete_visuelle": (moteur_video.requetes_visuelles(
                sujet, bloc) or [sujet])[0],
            "requetes_visuelles": moteur_video.requetes_visuelles(
                sujet, bloc)})
    return scenes


def script_local(sujet: str, plateforme: str, duree_secondes=None,
                 source: str = "", faits: list = None,
                 sources: list = None, preset: str = None) -> dict:
    # Script dimensionné sur la durée cible v6.13 : mots = durée x
    # débit mesuré de la voix, chapitres sourcés puis d'analyse en
    # boucle jusqu'à la cible, sujet verrouillé vérifié, refus
    # honnête chiffré si la matière sourcée ne peut pas tenir la
    # durée (jamais 90 s livrées pour 500 demandées).
    nettoyage = moteur_video.nettoyer_titre(sujet, source)
    sujet_propre = nettoyage["sujet"]
    if not sujet_propre:
        raise ErreurStudio("Sujet requis.")
    if sujet_exclu(sujet_propre):
        raise ErreurStudio("Sujet exclu par tes règles (pas de foot/"
                           "pronostics/paris, pas de promesses de gains).")
    cible = resoudre_duree_cible(plateforme, duree_secondes, preset)
    duree_totale = cible["secondes"]
    debit = debit_voix()
    mots_cible = voix_module.mots_pour_duree(duree_totale,
                                             debit["mots_min"])
    titre = nettoyage["titre_propre"]
    sujet_bas = sujet_propre
    accroche = (f"Ce que tu vas entendre va changer ton regard sur "
                f"{sujet_bas}.")
    variantes = [
        {"type": "question",
         "texte": f"Et si tout ce que tu croyais sur {sujet_bas} "
                  f"était à reprendre depuis le début ?"},
        {"type": "choc", "texte": accroche},
        {"type": "promesse",
         "texte": "Reste jusqu'au bout : le détail le plus important "
                  "arrive à la fin, et il est vérifiable."}]
    try:
        app = charger().get("apprentissage") or {}
        choisie = max(variantes, key=lambda v: (
            _bonus_apprentissage(app.get("accroches"), v["type"]),
            v["type"] == "choc"))
    except Exception:
        choisie = variantes[1]
    conclusion = (
        f"Voilà pourquoi {sujet_bas} compte encore : les sources "
        "complètes sont en description. Abonne-toi pour la suite."
        if duree_totale <= 90 else
        f"Voilà pourquoi {sujet_bas} compte encore aujourd'hui : "
        "cette histoire se vérifie dans les sources, pas dans les "
        "rumeurs. Les sources complètes sont dans la description. "
        "Si tu veux la suite, abonne-toi et dis-moi en commentaire "
        "le détail qui t'a le plus surpris.")
    reserve_cadre = mots_narration(choisie["texte"]) + \
        mots_narration(conclusion)
    phrases_faits = [str(f.get("texte") if isinstance(f, dict) else f)
                     for f in (faits or [])]
    phrases_faits = [f for f in phrases_faits if len(f) >= 40]
    # Pertinence sujet : écarter les phrases hors sujet seulement
    # s'il reste assez de matière pertinente pour tenir la durée.
    cles = moteur_video.mots_cles_sujet(sujet_propre)
    pertinentes = [f for f in phrases_faits
                   if any(c in _sans_accents(f) for c in cles)]
    if pertinentes and sum(mots_narration(f) for f in pertinentes) \
            >= mots_cible * 0.6:
        phrases_faits = pertinentes
    choisies, mots_faits = [], 0
    for phrase in phrases_faits:
        if mots_faits >= mots_cible - reserve_cadre:
            break
        choisies.append(phrase)
        mots_faits += mots_narration(phrase)
    phrases_reserve = [f for f in phrases_faits
                       if f not in choisies][:40]
    # Complément en boucle : chapitres d'analyse ancrés, plafonnés
    # à 45 % du script quand il y a des faits (majorité sourcée).
    mots_complement = 0
    textes_complement = []
    deficit = mots_cible - reserve_cadre - mots_faits
    if deficit > mots_cible * 0.03:
        plafond = int(mots_cible * 0.45) if choisies else mots_cible
        if not choisies and duree_totale > 240:
            raise ErreurStudio(
                f"Aucune matière sourcée trouvée sur « {sujet_propre} » "
                f"pour tenir {duree_totale} s : je refuse de remplir "
                f"{duree_totale} s de texte générique ou de livrer "
                "une vidéo courte à la place. Choisis un sujet mieux "
                "documenté ou une durée plus courte.",
                statut="sources_insuffisantes", http_status=422,
                suggestions=suggestions_matiere(
                    sujet_propre, 0, duree_totale))
        chapitres = chapitres_complement(
            sujet_propre, choisies, min(deficit, plafond))
        textes_complement = [c["texte"] for c in chapitres]
        mots_complement = sum(mots_narration(t)
                              for t in textes_complement)
    mots_script = reserve_cadre + mots_faits + mots_complement
    if mots_script < mots_cible * (1 - TOLERANCE_DUREE):
        duree_possible = int(mots_script / debit["mots_min"] * 60)
        raise ErreurStudio(
            f"Matière sourcée insuffisante pour {duree_totale} s sur "
            f"« {sujet_propre} » : {mots_faits} mots de faits "
            f"vérifiés + {mots_complement} mots d'analyse ancrée = "
            f"environ {duree_possible} s honnêtes au débit mesuré "
            f"({debit['mots_min']:.0f} mots/min). Je refuse de "
            f"livrer {duree_possible} s pour {duree_totale} s "
            "demandées : choisis une durée proche de "
            f"{duree_possible} s ou un sujet plus documenté.",
            statut="sources_insuffisantes", http_status=422,
            suggestions=suggestions_matiere(
                sujet_propre, duree_possible, duree_totale))
    # Dépassement : retirer d'abord l'analyse, puis des faits de fin
    # (ils partent en réserve pour le complément à la production).
    # Avant, un seul fait énorme (270 mots pour 60 s) restait entier :
    # script de 127 s livré pour 60 demandées, borne haute jamais
    # vérifiée. Le dernier bloc est découpé en unités qui tiennent.
    while mots_script > mots_cible * 1.04 and textes_complement:
        retiree = textes_complement.pop()
        mots_complement -= mots_narration(retiree)
        mots_script -= mots_narration(retiree)
    while mots_script > mots_cible * 1.04 and len(choisies) > 1:
        retiree = choisies.pop()
        phrases_reserve.insert(0, retiree)
        mots_faits -= mots_narration(retiree)
        mots_script -= mots_narration(retiree)
    if mots_script > mots_cible * 1.04 and choisies:
        budget = max(0, int(mots_cible * 1.02) - reserve_cadre
                     - mots_complement)
        gardees, mots_gardes = [], 0
        for unite in decouper_complement(choisies[0]):
            if mots_gardes + mots_narration(unite) > budget:
                phrases_reserve.insert(0, unite)
                continue
            gardees.append(unite)
            mots_gardes += mots_narration(unite)
        # Unité unique plus grande que le budget : couper aux mots,
        # la suite part en réserve (jamais perdue en silence).
        if not gardees and budget >= 10:
            mots_bloc = choisies[0].split()
            gardees = [" ".join(mots_bloc[:budget])]
            mots_gardes = mots_narration(gardees[0])
            phrases_reserve.insert(
                0, " ".join(mots_bloc[budget:]))
        choisies = gardees
        mots_faits = mots_gardes
        mots_script = reserve_cadre + mots_faits + mots_complement
    # Ajustement fin : unités courtes de réserve sourcée, puis
    # d'analyse ancrée, jusqu'à 97 % de la cible sans la dépasser.
    unites = []
    for phrase in phrases_reserve:
        unites.extend(decouper_complement(phrase))
    index_unite = 0
    while mots_script < mots_cible * 0.97:
        if index_unite < len(unites):
            texte = unites[index_unite]
            index_unite += 1
            if mots_script + mots_narration(texte) > mots_cible * 1.04:
                continue
            choisies.append(texte)
            mots_faits += mots_narration(texte)
            mots_script += mots_narration(texte)
        elif mots_complement < mots_cible * 0.45 or not choisies:
            chapitre = chapitres_complement(
                sujet_propre, choisies, 90,
                depart=len(textes_complement) + index_unite)[0]
            ajout = 0
            for texte in decouper_complement(chapitre["texte"]):
                if mots_script >= mots_cible * 0.97:
                    break
                if mots_script + mots_narration(texte) \
                        > mots_cible * 1.04:
                    continue
                textes_complement.append(texte)
                mots_complement += mots_narration(texte)
                mots_script += mots_narration(texte)
                ajout += 1
            if not ajout:
                break
        else:
            break
    textes = [choisie["texte"]] + choisies + textes_complement + \
        [conclusion]
    origine = ("script sourcé (faits Wikipédia + actualité datée "
               "attribuée, rédaction locale, neutralité stricte)"
               if choisies and not textes_complement else
               "script sourcé + chapitres d'analyse ancrés étiquetés "
               "(aucun fait inventé)" if choisies else
               "script local structuré (repli sans matière sourcée, "
               "aucun fait inventé)")
    scenes = _scenes_depuis_textes(textes, duree_totale, sujet_propre,
                                   debit=debit["mots_min"])
    verification = verifier_sujet(
        sujet_propre, titre, [sc["texte"] for sc in scenes])
    if not verification["ok"]:
        raise ErreurStudio(
            "Script rejeté, dérive du sujet imposé : "
            + verification["message"]
            + f" Sujet verrouillé : « {sujet_propre} ».",
            statut="derive_sujet", http_status=422)
    tags = hashtags(sujet_propre, plateforme)
    description = (f"{titre}\n\nVidéo originale des agents STUDIO-IA "
                   "de Wallas. Contenu IA étiqueté selon les règles "
                   "de la plateforme.")
    if nettoyage["source_detectee"]:
        description += (f"\n\nSujet repéré via "
                        f"{nettoyage['source_detectee']} (source citée "
                        "ici, jamais à l'écran).")
    if sources:
        description += "\n\nSources des faits :\n" + "\n".join(
            f"- {x.get('titre')} : {x.get('url')}" for x in sources)
    duree_estimee = round(mots_script / debit["mots_min"] * 60)
    return {"titre": titre[:100], "sujet_propre": sujet_propre,
            "sujet_verrouille": sujet_propre,
            "titre_original": nettoyage["titre_original"],
            "source_detectee": nettoyage["source_detectee"],
            "accroche": choisie["texte"],
            "variantes_accroche": variantes, "variante_choisie": choisie,
            "titres_variantes": [titre[:100],
                                 f"{titre} : ce que les archives racontent"[:100],
                                 f"Pourquoi {sujet_bas} compte encore"[:100]],
            "hashtags_paliers": {"large": tags[:2], "niche": tags[2:4],
                                 "longue_traine": tags[4:]},
            "etiquette_ia": "Contenu généré avec IA — à étiqueter selon les règles TikTok/YouTube.",
            "description": description,
            "hashtags": tags,
            "duree_secondes": duree_estimee,
            "duree_estimee_secondes": duree_estimee,
            "duree_demandee_secondes": duree_totale,
            "duree_cible_secondes": duree_totale,
            "preset_duree": cible["preset"],
            "duree_source": cible["source"],
            "mots_cible": mots_cible, "mots_script": mots_script,
            "mots_faits": mots_faits,
            "mots_complement_analyse": mots_complement,
            "debit_voix_mots_min": debit["mots_min"],
            "debit_voix_source": debit["source"],
            "voix_id": debit["voix_id"],
            "chapitres": max((sc["chapitre"] for sc in scenes),
                             default=1),
            "verification_sujet": verification,
            "phrases_reserve": phrases_reserve,
            "plateforme": plateforme,
            "origine": origine,
            "sources": sources or [],
            "scenes": scenes,
            "exiger_videos_uniquement": _demande_videos_sans_photos(
                sujet_propre)}


async def _script_fiction_ia(sujet: str, plateforme: str,
                             duree_totale: int, source: str = "",
                             preset: str = None, nettoyage: dict = None,
                             cible: dict = None, transport=None) -> dict:
    nettoyage = nettoyage or moteur_video.nettoyer_titre(sujet, source)
    sujet_propre = nettoyage["sujet"]
    if not sujet_propre:
        raise ErreurStudio("Sujet requis.")
    if sujet_exclu(sujet_propre):
        raise ErreurStudio("Sujet exclu par tes règles (pas de foot/"
                           "pronostics/paris, pas de promesses de gains).")
    cible = cible or resoudre_duree_cible(plateforme, duree_totale, preset)
    duree_totale = cible["secondes"]
    debit = debit_voix()
    mots_cible = voix_module.mots_pour_duree(duree_totale, debit["mots_min"])
    nombre_chapitres = max(1, min(16, round(mots_cible / 160)))
    mots_par_chapitre = max(30, mots_cible // nombre_chapitres)
    maximum_chapitres = max(nombre_chapitres, 16)
    noms = moteur_video.noms_propres_sujet(sujet_propre)
    textes_ia, requetes_par_chapitre = [], []
    async with httpx.AsyncClient(timeout=120, transport=transport) as client:
        for chapitre in range(maximum_chapitres):
            prompt = (
                f"SUJET VERROUILLÉ : {sujet_propre}. Écris une FICTION de "
                "combat, pas un documentaire et pas un résumé sourcé. "
                f"Chapitre {chapitre + 1}, narration orale française d'environ "
                f"{mots_par_chapitre} mots. Décris des actions de combat "
                "concrètes avec les personnages nommés dans le sujet, dans "
                "une arène remplie, avec un rythme de bataille et un style "
                "manga. Fais avancer l'action à chaque chapitre. N'utilise "
                "aucune formule générique sur les sources, la chronologie ou "
                "l'analyse.")
            if noms:
                prompt += " Personnages à faire apparaître : " + ", ".join(noms) + "."
            prompt += (
                " Réponds en JSON strict : "
                '{"texte": "...", "requetes_visuelles": ["...", "..."]}')
            try:
                r = await client.post(
                    "http://127.0.0.1:11434/api/generate",
                    json={"model": os.environ.get(
                              "STUDIO_IA_OLLAMA_MODEL", "qwen2.5:3b"),
                          "prompt": prompt, "stream": False,
                          "format": "json"})
            except Exception as exc:
                raise ErreurStudio(
                    "Ollama local est indisponible pour écrire cette fiction : "
                    + _masquer(str(exc))[:200],
                    statut="ollama_indisponible", http_status=503) from exc
            if r.status_code != 200:
                raise ErreurStudio(
                    f"Ollama local a refusé la génération (HTTP {r.status_code}). "
                    "Vérifie le modèle configuré dans STUDIO_IA_OLLAMA_MODEL.",
                    statut="ollama_indisponible", http_status=503)
            try:
                reponse = r.json().get("response") or "{}"
                data = json.loads(reponse) if isinstance(reponse, str) else reponse
            except (ValueError, TypeError) as exc:
                raise ErreurStudio(
                    "Ollama local a renvoyé une réponse illisible pour la fiction.",
                    statut="script_fiction_insuffisant", http_status=422) from exc
            texte = str(data.get("texte") or "").strip()
            if not texte:
                raise ErreurStudio(
                    "Ollama local a renvoyé un texte vide pour la fiction.",
                    statut="script_fiction_insuffisant", http_status=422)
            textes_ia.append(texte)
            queries = data.get("requetes_visuelles") or []
            if isinstance(queries, str):
                queries = [queries]
            requetes_par_chapitre.append(
                [str(q).strip()[:120] for q in queries if str(q).strip()][:4]
                if isinstance(queries, list) else [])
            if sum(mots_narration(t) for t in textes_ia) >= mots_cible * 0.98:
                break
    mots_ia = sum(mots_narration(t) for t in textes_ia)
    if mots_ia < mots_cible * 0.9 or mots_ia > mots_cible * 1.12:
        raise ErreurStudio(
            f"Le script de fiction fait {mots_ia} mots pour {mots_cible} visés. "
            "Ollama n'a pas produit une narration assez complète ; aucune "
            "vidéo générique ou courte n'a été livrée.",
            statut="script_fiction_insuffisant", http_status=422)
    scenes = _scenes_depuis_textes(
        textes_ia, duree_totale, sujet_propre, debit=debit["mots_min"])
    if requetes_par_chapitre:
        for i, scene in enumerate(scenes):
            queries = requetes_par_chapitre[i % len(requetes_par_chapitre)]
            if queries:
                existantes = scene.get("requetes_visuelles") or []
                scene["requetes_visuelles"] = list(dict.fromkeys(
                    queries + existantes))[:6]
                scene["requete_visuelle"] = scene["requetes_visuelles"][0]
    titre = nettoyage["titre_propre"][:100]
    verification = verifier_sujet(
        sujet_propre, titre, [sc["texte"] for sc in scenes],
        exiger_contenu_specifique=True)
    if not verification["ok"]:
        raise ErreurStudio(
            "Script de fiction refusé : " + verification["message"],
            statut="derive_sujet", http_status=422)
    tags = hashtags(sujet_propre, plateforme)
    duree_estimee = round(mots_ia / debit["mots_min"] * 60)
    accroche = textes_ia[0][:200]
    variantes = [
        {"type": "choc", "texte": accroche},
        {"type": "question", "texte": f"Qui va gagner dans {sujet_propre} ?"},
        {"type": "promesse", "texte": "Reste jusqu'au bout pour voir le combat décider."}]
    return {
        "titre": titre,
        "sujet_propre": sujet_propre,
        "sujet_verrouille": sujet_propre,
        "titre_original": nettoyage["titre_original"],
        "source_detectee": nettoyage["source_detectee"],
        "accroche": accroche,
        "variantes_accroche": variantes,
        "variante_choisie": variantes[0],
        "titres_variantes": [
            titre, f"{titre} : combat multiverse"[:100],
            f"Qui va gagner ? {titre}"[:100]],
        "hashtags_paliers": {"large": tags[:2], "niche": tags[2:4],
                             "longue_traine": tags[4:]},
        "etiquette_ia": "Contenu généré avec IA — à étiqueter selon les règles TikTok/YouTube.",
        "description": (
            f"{titre}\n\nFiction générée avec IA par STUDIO-IA. "
            "Contenu IA étiqueté selon les règles de la plateforme."),
        "hashtags": tags,
        "duree_secondes": duree_estimee,
        "duree_estimee_secondes": duree_estimee,
        "duree_demandee_secondes": duree_totale,
        "duree_cible_secondes": duree_totale,
        "preset_duree": cible["preset"],
        "duree_source": cible["source"],
        "mots_cible": mots_cible,
        "mots_script": mots_ia,
        "mots_faits": 0,
        "mots_complement_analyse": 0,
        "debit_voix_mots_min": debit["mots_min"],
        "debit_voix_source": debit["source"],
        "voix_id": debit["voix_id"],
        "chapitres": max((sc["chapitre"] for sc in scenes), default=1),
        "verification_sujet": verification,
        "phrases_reserve": [],
        "plateforme": plateforme,
        "origine": (
            "IA locale Ollama — fiction/combat, sujet verrouillé vérifié, "
            f"{mots_ia} mots pour {mots_cible} visés"),
        "sources": [],
        "scenes": scenes,
        "mode_fiction": True,
        "exiger_videos_uniquement": _demande_videos_sans_photos(sujet_propre)}


async def script_ia(sujet: str, plateforme: str, duree_secondes=None,
                    source: str = "", preset: str = None,
                    transport=None) -> dict:
    # Recherche sourcée profonde d'abord, Ollama local gratuit en
    # chapitres jusqu'à la cible de mots si disponible, sinon script
    # sourcé local dimensionné. Sujet verrouillé transmis partout :
    # tout chapitre Ollama hors sujet ou trop court fait basculer
    # sur le script sourcé, jamais de livraison courte ou dérivante.
    nettoyage = moteur_video.nettoyer_titre(sujet, source)
    sujet_propre = nettoyage["sujet"]
    cible = resoudre_duree_cible(plateforme, duree_secondes, preset)
    duree_totale = cible["secondes"]
    debit = debit_voix()
    mots_cible = voix_module.mots_pour_duree(duree_totale,
                                             debit["mots_min"])
    if _est_demande_fiction(sujet_propre):
        return await _script_fiction_ia(
            sujet, plateforme, duree_totale, source=source, preset=preset,
            nettoyage=nettoyage, cible=cible, transport=transport)
    recherche = {"sources": [], "phrases": []}
    try:
        recherche = await rechercher_faits(sujet_propre,
                                           mots_cible=mots_cible)
    except Exception:
        pass
    faits = recherche.get("phrases") or []
    sources = recherche.get("sources") or []
    base = None
    # Ollama seulement si matière sourcée réelle à reformuler.
    if len(faits) >= 3:
        nombre_chapitres = max(1, min(16, round(mots_cible / 160)))
        mots_par_chapitre = max(60, mots_cible // nombre_chapitres)
        textes_ia = []
        try:
            async with httpx.AsyncClient(
                    timeout=120, transport=transport) as client:
                for chapitre in range(nombre_chapitres):
                    debut = chapitre * len(faits) // nombre_chapitres
                    fin = max(debut + 1, (chapitre + 1) * len(faits)
                              // nombre_chapitres)
                    extraits = "\n".join(
                        f"- {f['texte']}" for f in faits[debut:fin][:12])
                    prompt = (
                        f"SUJET VERROUILLÉ, ne parle que de lui : "
                        f"{sujet_propre}. Écris le chapitre "
                        f"{chapitre + 1}/{nombre_chapitres} d'un script "
                        f"vidéo français, environ {mots_par_chapitre} "
                        "mots de narration orale, en utilisant "
                        "uniquement ces faits sourcés, sans rien "
                        f"inventer :\n{extraits}\n"
                        "Nommer le sujet dans le chapitre. Ne cite "
                        "aucun nom de média. Neutralité stricte : "
                        "faits attribués, aucune prise de parti, "
                        "aucun jugement sur les personnes ou les "
                        "partis. Réponds en JSON strict : "
                        "{\"texte\": \"...\"}")
                    r = await client.post(
                        "http://127.0.0.1:11434/api/generate",
                        json={"model": os.environ.get(
                                  "STUDIO_IA_OLLAMA_MODEL", "qwen2.5:3b"),
                              "prompt": prompt, "stream": False,
                              "format": "json"})
                    if r.status_code != 200:
                        textes_ia = []
                        break
                    data = json.loads(r.json().get("response") or "{}")
                    texte = str(data.get("texte") or "").strip()
                    source_cle = _sans_accents(
                        nettoyage["source_detectee"])
                    if not texte or (source_cle and source_cle
                                     in _sans_accents(texte)):
                        textes_ia = []
                        break
                    textes_ia.append(texte)
                    if sum(mots_narration(t) for t in textes_ia) \
                            >= mots_cible * 1.02:
                        break
        except Exception:
            textes_ia = []
        mots_ia = sum(mots_narration(t) for t in textes_ia)
        if textes_ia and mots_ia >= mots_cible * 0.9:
            base = script_local(sujet, plateforme, duree_totale,
                                source=source, faits=faits,
                                sources=sources, preset=preset)
            verification = verifier_sujet(
                sujet_propre, base["titre"], textes_ia)
            if verification["ok"] and mots_ia <= mots_cible * 1.12:
                base["scenes"] = _scenes_depuis_textes(
                    textes_ia, duree_totale, sujet_propre,
                    debit=debit["mots_min"])
                base["accroche"] = textes_ia[0][:200]
                base["mots_script"] = mots_ia
                base["duree_secondes"] = round(
                    mots_ia / debit["mots_min"] * 60)
                base["duree_estimee_secondes"] = base["duree_secondes"]
                base["verification_sujet"] = verification
                base["origine"] = (
                    "IA locale Ollama par chapitres sur faits sourcés "
                    "Wikipédia (gratuite), sujet verrouillé vérifié, "
                    f"{mots_ia} mots pour {mots_cible} visés")
                return base
    # Repli : script sourcé local dimensionné (refus honnête si la
    # matière ne tient pas la durée, voir script_local).
    return script_local(sujet, plateforme, duree_totale, source=source,
                        faits=faits, sources=sources, preset=preset)


# ——— Connecteurs médias libres, calendrier, affiliation ———

async def rechercher_medias(requete: str, type_media: str = "images") -> dict:
    """Recherche d'assets libres. Sans clé : Wikimedia + Openverse (CC0/BY).
    Avec clé au coffre : Pixabay / Pexels / Jamendo. Aucun contournement,
    licences et attributions conservées, cache local 24 h pour Pixabay."""
    requete = str(requete or "").strip()[:120]
    if not requete:
        raise ErreurStudio("Requête média requise.")
    if type_media not in ("images", "videos", "audio"):
        raise ErreurStudio("Type média inconnu.")
    if type_media == "videos":
        cles = {nom: _jeton(nom) for nom in ("pexels", "pixabay", "coverr")}
        recherche = await moteur_video.rechercher_visuels_reels(
            moteur_video.requetes_visuelles(requete), nombre=12,
            cles=cles)
        return {"requete": requete, "type": type_media,
                "resultats": recherche["visuels"],
                "notes": recherche["notes"],
                "regle": "Visuels réels licenciés uniquement, crédits "
                         "journalisés à la production."}
    resultats, notes = [], []
    headers = {"User-Agent": "STUDIO-IA/1.0 (local creator tool)"}
    async with httpx.AsyncClient(timeout=25, follow_redirects=True) as client:
        if type_media in ("images", "audio"):
            try:
                r = await client.get(
                    f"https://api.openverse.org/v1/{type_media}/",
                    params={"q": requete, "license": "cc0,by",
                            "license_type": "commercial", "page_size": 8},
                    headers=headers)
                if r.status_code == 200:
                    for x in r.json().get("results", []):
                        resultats.append({
                            "source": "Openverse", "titre": x.get("title"),
                            "url": x.get("url"), "page": x.get("foreign_landing_url"),
                            "licence": x.get("license"), "licence_url": x.get("license_url"),
                            "attribution": x.get("attribution")})
                elif r.status_code == 429:
                    notes.append("Openverse anonyme limité (429) : inscription "
                                 "gratuite recommandée, aucun contournement.")
            except Exception as exc:
                notes.append("Openverse indisponible : " + _masquer(str(exc))[:160])
        if type_media == "images":
            try:
                r = await client.get(
                    "https://commons.wikimedia.org/w/api.php",
                    params={"action":"query","generator":"search",
                            "gsrsearch":requete,"gsrnamespace":6,"gsrlimit":8,
                            "prop":"imageinfo","iiprop":"url|extmetadata",
                            "format":"json","formatversion":2}, headers=headers)
                if r.status_code == 200:
                    pages = r.json().get("query", {}).get("pages", [])
                # Pertinence : l'article doit parler du sujet, pas d'un
                # voisin célèbre (Marie Curie ne doit pas devenir Einstein).
                mots_sujet = {m.lower() for m in re.findall(
                    r"[A-Za-zÀ-ÿ]{4,}", sujet)
                    if m.lower() not in ("vie", "incroyable", "histoire",
                                         "découverte", "secret")}
                def pertinence(page):
                    titre = str(page.get("title") or "").lower()
                    return sum(1 for m in mots_sujet if m in titre)
                pages = sorted(pages, key=pertinence, reverse=True)
                if pages and pertinence(pages[0]) > 0:
                    pages = [pg for pg in pages if pertinence(pg) > 0]
                elif noms_propres:
                    pages = []  # hors sujet : rien plutôt qu'un voisin
                for page in pages:
                        info = (page.get("imageinfo") or [{}])[0]
                        meta = info.get("extmetadata") or {}
                        licence = ((meta.get("LicenseShortName") or {}).get("value") or "")
                        if licence and not any(x in licence.upper() for x in
                                               ("CC0", "PUBLIC DOMAIN", "CC BY")):
                            continue
                        resultats.append({
                            "source":"Wikimedia Commons", "titre":page.get("title"),
                            "url":info.get("url"), "page":info.get("descriptionurl"),
                            "licence":licence or "à vérifier sur la page du fichier",
                            "attribution":((meta.get("Artist") or {}).get("value") or "")[:300]})
            except Exception as exc:
                notes.append("Wikimedia indisponible : " + _masquer(str(exc))[:160])
        if type_media in ("images", "videos") and _jeton("pixabay"):
            try:
                endpoint = "videos" if type_media == "videos" else ""
                r = await client.get(
                    f"https://pixabay.com/api/{endpoint}",
                    params={"key":_jeton("pixabay"),"q":requete[:100],"per_page":8,
                            "safesearch":"true"}, headers=headers)
                if r.status_code == 200:
                    for x in r.json().get("hits", []):
                        resultats.append({"source":"Pixabay","titre":x.get("tags"),
                            "url":((x.get("videos") or {}).get("medium") or {}).get("url") or x.get("largeImageURL"),
                            "page":x.get("pageURL"),"licence":"Pixabay Content License",
                            "attribution":"Source : Pixabay"})
                else:
                    notes.append(f"Pixabay HTTP {r.status_code}")
            except Exception as exc:
                notes.append("Pixabay indisponible : " + _masquer(str(exc))[:160])
        if type_media in ("images", "videos") and _jeton("pexels"):
            try:
                base = "videos/search" if type_media == "videos" else "search"
                r = await client.get(f"https://api.pexels.com/v1/{base}" if type_media=="images" else "https://api.pexels.com/videos/search",
                    params={"query":requete,"per_page":8},
                    headers={**headers,"Authorization":_jeton("pexels")})
                if r.status_code == 200:
                    items = r.json().get("videos") or r.json().get("photos") or []
                    for x in items:
                        resultats.append({"source":"Pexels","titre":x.get("alt") or x.get("id"),
                            "url":((x.get("src") or {}).get("large2x") or (x.get("src") or {}).get("large") or x.get("url")),"page":x.get("url"),
                            "licence":"Pexels License",
                            "attribution":"Photo/vidéo via Pexels"})
                else:
                    notes.append(f"Pexels HTTP {r.status_code}")
            except Exception as exc:
                notes.append("Pexels indisponible : " + _masquer(str(exc))[:160])
        if type_media == "audio" and _jeton("jamendo"):
            try:
                r = await client.get("https://api.jamendo.com/v3.0/tracks/",
                    params={"client_id":_jeton("jamendo"),"search":requete,
                            "limit":8,"include":"licenses",
                            "audiodownload_allowed":"true"}, headers=headers)
                if r.status_code == 200:
                    for x in r.json().get("results", []):
                        licence = str(x.get("license_ccurl") or "")
                        if "by-nc" in licence:
                            continue
                        resultats.append({"source":"Jamendo","titre":x.get("name"),
                            "url":x.get("audiodownload"),"page":x.get("shareurl"),
                            "licence":licence or "à vérifier par piste",
                            "attribution":f"{x.get('name')} — {x.get('artist_name')} (Jamendo)"})
            except Exception as exc:
                notes.append("Jamendo indisponible : " + _masquer(str(exc))[:160])
    return {"requete":requete,"type":type_media,"resultats":resultats[:24],
            "notes":notes,"regle":"CC0/CC BY et licences commerciales "
            "uniquement pour les vidéos monétisées; conserver l'attribution."}


def calendrier_publication(jours: int = 7) -> list:
    etat = charger(); out = []
    for delta in range(max(1, min(31, int(jours)))):
        date = datetime.now().astimezone().date() + timedelta(days=delta)
        for plateforme in ("tiktok", "youtube"):
            heure = str(etat["reglages"].get("heures", {}).get(plateforme, "18:00"))
            deja = [i for i in etat["file"] if i["plateforme"] == plateforme
                    and str(i.get("cree_le", ""))[:10] == date.isoformat()]
            out.append({"date":date.isoformat(),"plateforme":plateforme,
                        "heure":heure,"videos":len(deja),
                        "statut":deja[-1]["statut"] if deja else "programmé"})
    return out


def regler_heures(tiktok: str, youtube: str) -> dict:
    for heure in (tiktok, youtube):
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(heure or "")):
            raise ErreurStudio("Heure invalide, format HH:MM attendu.")
    etat = charger()
    etat["reglages"]["heures"] = {"tiktok":tiktok,"youtube":youtube}
    _journal(etat, "calendrier", f"TikTok {tiktok} · YouTube {youtube}")
    sauver(etat)
    return etat["reglages"]


def ajouter_lien_affiliation(nom: str, url: str) -> list:
    nom, url = str(nom or "").strip()[:100], str(url or "").strip()[:500]
    if not nom or not re.match(r"https://[^\s]+", url):
        raise ErreurStudio("Nom et URL https d'affiliation requis.")
    etat = charger()
    liens = [x for x in etat.get("liens_affiliation", []) if x.get("url") != url]
    liens.append({"nom":nom,"url":url,"ajoute_le":_now().isoformat()})
    etat["liens_affiliation"] = liens[-20:]
    _journal(etat, "affiliation", f"Lien ajouté : {nom}")
    sauver(etat)
    return etat["liens_affiliation"]


def texte_affiliation() -> str:
    liens = charger().get("liens_affiliation", [])
    if not liens:
        return ""
    lignes = "\n".join(f"- {x['nom']} : {x['url']}" for x in liens)
    return ("\n\nLiens d'affiliation (je peux toucher une commission, "
            "sans coût supplémentaire pour toi) :\n" + lignes)

# ——— Agents 4/6 · Producteurs (vidéo locale ffmpeg, QC) ———

def trouver_ffmpeg():
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    for candidat in (Path.home() / "bin" / "ffmpeg",
                     Path("/opt/homebrew/bin/ffmpeg"),
                     Path("/usr/local/bin/ffmpeg")):
        if candidat.exists():
            return str(candidat)
    return None


def _police():
    for p in ("/System/Library/Fonts/Supplemental/Arial Bold.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
              "/Library/Fonts/Arial.ttf"):
        if Path(p).exists():
            return p
    return None


def _echapper_texte(t: str) -> str:
    return (t.replace("\\", "\\\\").replace(":", "\\:")
             .replace("'", "\\'").replace("%", "\\%"))



def _duree_audio(ffmpeg: str, chemin: Path) -> float:
    try:
        proc = subprocess.run([ffmpeg, "-hide_banner", "-i", str(chemin)],
                              capture_output=True, text=True, timeout=20)
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)",
                      proc.stderr or "")
        if m:
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    except Exception:
        pass
    return 0.0



# ——— Audio réel : volume mesuré, jamais une simple piste présente ———
# Bug « aucun son » : une piste AAC de silence pur (anullsrc quand la
# voix échoue, ou WAV TTS silencieux) passait le QC. On mesure donc le
# volume avec volumedetect et on refuse l'inaudible. Seuils alignés sur
# voix.valider_wav.
SEUIL_VOLUME_MOYEN_DB = voix_module.SEUIL_VOLUME_MOYEN_DB   # -50 dB
SEUIL_VOLUME_MAX_DB = voix_module.SEUIL_VOLUME_MAX_DB       # -40 dB
# Chaîne audio finale unique (agents + documentaire + tests) :
# loudnorm -16 LUFS, 44,1 kHz, AAC 160k stéréo, moov en tête
# (faststart) pour que le lecteur web démarre sans tout télécharger.
FILTRE_LOUDNORM = "loudnorm=I=-16:TP=-1.5:LRA=11,aresample=44100"


def filtre_normalisation(caps: dict) -> tuple:
    """(filtre, note) : loudnorm -16 LUFS si présent, sinon
    dynaudnorm, sinon rien — mais la note le dit, jamais un
    « normalisé » silencieux quand le filtre est absent."""
    if caps.get("loudnorm"):
        return FILTRE_LOUDNORM, ""
    if caps.get("dynaudnorm"):
        return ("dynaudnorm=f=150:g=15,aresample=44100",
                "loudnorm absent de ce ffmpeg : normalisation "
                "dynaudnorm appliquée à la place (-16 LUFS non garanti)")
    return ("aresample=44100",
            "loudnorm et dynaudnorm absents de ce ffmpeg : niveau "
            "audio non normalisé, vérifie le volume à l'écoute")


def params_audio_final() -> list:
    return ["-c:a", "aac", "-b:a", "160k", "-ac", "2", "-ar", "44100"]


def analyser_volume_ffmpeg(texte: str) -> dict:
    """Parse la sortie volumedetect de ffmpeg (mean/max_volume).
    `-inf` = silence numérique total -> None, jamais 0."""
    def _valeur(nom):
        m = re.search(rf"{nom}:\s*(-?inf|-?\d+(?:\.\d+)?)\s*dB",
                      texte or "")
        if not m or "inf" in m.group(1):
            return None
        return float(m.group(1))
    moyen, maxi = _valeur("mean_volume"), _valeur("max_volume")
    audible = (moyen is not None and maxi is not None
               and moyen >= SEUIL_VOLUME_MOYEN_DB
               and maxi >= SEUIL_VOLUME_MAX_DB)
    return {"volume_moyen_db": moyen, "volume_max_db": maxi,
            "audio_audible": audible,
            "silencieux": not audible}


def mesurer_volume_audio(ffmpeg: str, chemin: Path) -> dict:
    """volumedetect sur la première piste audio du fichier réel."""
    try:
        proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", str(chemin),
             "-map", "0:a:0", "-af", "volumedetect", "-f", "null", "-"],
            capture_output=True, text=True, timeout=600)
        return analyser_volume_ffmpeg(proc.stderr or "")
    except Exception:
        return {"volume_moyen_db": None, "volume_max_db": None,
                "audio_audible": False, "silencieux": True}


def valider_wav_voix(chemin: Path) -> dict:
    """Validation du WAV de narration avant montage (voir voix.py)."""
    return voix_module.valider_wav(chemin)


def _formater_db(valeur) -> str:
    return "-inf" if valeur is None else f"{valeur:.1f}"


# ——— QC vidéo réel (v5.1) : piste vidéo + image non noire prouvées ———

def _stats_pixels(brut: bytes) -> dict:
    if not brut:
        return {"moyenne": 0.0, "ecart_type": 0.0, "part_claire": 0.0}
    moyenne = sum(brut) / len(brut)
    variance = sum((x - moyenne) ** 2 for x in brut) / len(brut)
    return {"moyenne": round(moyenne, 1),
            "ecart_type": round(math.sqrt(variance), 1),
            "part_claire": round(sum(1 for x in brut if x > 80) / len(brut), 4)}


def _frame_stats(ffmpeg: str, film: Path, instant: float) -> dict:
    """Échantillon de pixels d'une vraie image du film (gris 64×64)."""
    try:
        proc = subprocess.run(
            [ffmpeg, "-v", "error", "-ss", f"{max(0.0, instant):.2f}",
             "-i", str(film), "-frames:v", "1", "-vf", "scale=64:64",
             "-f", "rawvideo", "-pix_fmt", "gray", "-"],
            capture_output=True, timeout=60)
        return _stats_pixels(proc.stdout or b"")
    except Exception:
        return _stats_pixels(b"")


def inspecter_video(ffmpeg: str, film: Path, largeur: int = 1080,
                    hauteur: int = 1920, exiger_audio: bool = True,
                    exiger_audio_audible: bool = True,
                    duree_cible_secondes=None) -> dict:
    """Vérifie le fichier produit, pas les intentions : piste vidéo aux
    bonnes dimensions, image réellement visible (pas un fond quasi
    noir), et piste audio RÉELLEMENT audible (volumedetect : volume
    moyen et max en dB, pas seulement une piste présente — une piste
    de silence pur est refusée). Sans ffprobe : `ffmpeg -i` + pixels
    + volumedetect. `exiger_audio_audible=False` sert aux segments
    intermédiaires sans voix (la musique finale doit alors porter
    l'audibilité, contrôlée sur le film final)."""
    film = Path(film)
    resultat = {"fichier_present": film.exists(),
                "taille_octets": film.stat().st_size if film.exists() else 0,
                "piste_video": False, "piste_audio": False,
                "largeur": None, "hauteur": None, "duree_reelle": 0.0,
                "image_visible": False, "echantillons": [], "ok": False,
                "codec_audio": None, "frequence_audio": None,
                "canaux_audio": None, "volume_moyen_db": None,
                "volume_max_db": None, "audio_audible": False,
                "duree_cible_secondes": duree_cible_secondes,
                "duree_ecart_pct": None, "duree_conforme": None,
                "problemes": []}
    if not resultat["fichier_present"] or resultat["taille_octets"] < 1024:
        resultat["problemes"].append("fichier vidéo absent ou trop petit")
        return resultat
    try:
        proc = subprocess.run([ffmpeg, "-hide_banner", "-i", str(film)],
                              capture_output=True, text=True, timeout=60)
        infos = proc.stderr or ""
    except Exception as exc:
        resultat["problemes"].append(f"lecture du fichier impossible : {exc}")
        return resultat
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", infos)
    if m:
        resultat["duree_reelle"] = round(
            int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)), 2)
    mv = re.search(r"Stream .*?: Video:.*? (\d{3,5})x(\d{3,5})", infos)
    if mv:
        resultat["piste_video"] = True
        resultat["largeur"], resultat["hauteur"] = int(mv.group(1)), int(mv.group(2))
    ma = re.search(r"Stream .*?: Audio:\s*(\w+)[^,]*,\s*(\d+)\s*Hz,\s*"
                   r"(mono|stereo|\d+\.\d+(?:\(side\))?|\d+ channels)",
                   infos)
    if ma:
        resultat["piste_audio"] = True
        resultat["codec_audio"] = ma.group(1)
        resultat["frequence_audio"] = int(ma.group(2))
        resultat["canaux_audio"] = ma.group(3)
    else:
        resultat["piste_audio"] = bool(
            re.search(r"Stream .*?: Audio:", infos))
    if not resultat["piste_video"]:
        resultat["problemes"].append("aucune piste vidéo dans le fichier")
    elif (resultat["largeur"], resultat["hauteur"]) != (largeur, hauteur):
        resultat["problemes"].append(
            f"dimensions {resultat['largeur']}x{resultat['hauteur']} "
            f"au lieu de {largeur}x{hauteur}")
    if exiger_audio and not resultat["piste_audio"]:
        resultat["problemes"].append("aucune piste audio dans le fichier")
    if resultat["piste_audio"]:
        volume = mesurer_volume_audio(ffmpeg, film)
        resultat["volume_moyen_db"] = volume["volume_moyen_db"]
        resultat["volume_max_db"] = volume["volume_max_db"]
        resultat["audio_audible"] = volume["audio_audible"]
        if exiger_audio and exiger_audio_audible \
                and not volume["audio_audible"]:
            resultat["problemes"].append(
                "piste audio présente mais silencieuse/inaudible : "
                f"volume moyen {_formater_db(volume['volume_moyen_db'])} "
                f"dB, max {_formater_db(volume['volume_max_db'])} dB "
                f"(seuils : moyen >= {SEUIL_VOLUME_MOYEN_DB:.0f} dB et "
                f"max >= {SEUIL_VOLUME_MAX_DB:.0f} dB) — voix absente "
                "ou silencieuse, clique « Tester l'audio » dans 🎙 Voix")
    duree = resultat["duree_reelle"]
    if duree_cible_secondes:
        controle_duree = verifier_duree(duree, duree_cible_secondes)
        resultat["duree_ecart_pct"] = controle_duree["ecart_pct"]
        resultat["duree_conforme"] = controle_duree["ok"]
        if not controle_duree["ok"]:
            resultat["problemes"].append(
                "durée hors tolérance : " + controle_duree["message"]
                + " — vidéo refusée, jamais livrée courte ou longue "
                  "à la place de la durée demandée")
    instants = sorted({round(min(1.0, duree / 2), 2),
                       round(duree / 2, 2),
                       round(max(0.0, duree - 1.0), 2)}) if duree else [0.0]
    for instant in instants:
        stats = _frame_stats(ffmpeg, film, instant)
        stats["instant"] = instant
        resultat["echantillons"].append(stats)
        # Une image visible : pas un fond quasi noir uniforme. L'ancien
        # rendu (fond 0x1b0636 seul) mesurait moyenne ~17, écart ~6.
        if (stats["moyenne"] >= 26 or stats["ecart_type"] >= 20
                or stats["part_claire"] >= 0.03):
            resultat["image_visible"] = True
    if resultat["piste_video"] and not resultat["image_visible"]:
        resultat["problemes"].append(
            "image quasi noire : aucune image visible dans le film")
    resultat["ok"] = not resultat["problemes"]
    return resultat

# ——— Capacités ffmpeg réelles (v5.2) : micro-rendu avant production ———

_CAPACITES_CACHE: dict = {}


def _params_codec(codec: str) -> list:
    if codec == "libx264":
        return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21"]
    # Codec natif MPEG-4 : présent dans tous les builds ffmpeg, y
    # compris imageio-ffmpeg sans libx264. Qualité moindre, mais une
    # vraie piste vidéo vaut mieux qu'un échec.
    return ["-c:v", "mpeg4", "-q:v", "3"]


def capacites_ffmpeg(ffmpeg: str, forcer: bool = False) -> dict:
    """Teste réellement le binaire de la machine : encodeurs, filtres,
    et micro-rendu image+audio de 1 s vérifié par le QC. Le résultat
    choisit la chaîne de production qui marche sur CE Mac."""
    # Anti-cache : un ffmpeg remplacé/mis à jour au même chemin
    # (mtime/taille différents) invalide les capacités mémorisées.
    try:
        stat_ff = Path(ffmpeg).stat()
        empreinte_ff = f"{ffmpeg}|{stat_ff.st_mtime_ns}|{stat_ff.st_size}"
    except OSError:
        empreinte_ff = str(ffmpeg)
    if not forcer and _CAPACITES_CACHE.get("empreinte") == empreinte_ff:
        return dict(_CAPACITES_CACHE)
    caps = {"ffmpeg": ffmpeg, "version": "", "libx264": False,
            "mpeg4": False, "aac": False, "zoompan": False,
            "subtitles": False, "drawtext": False, "eq": False,
            "vignette": False, "fade": False, "xfade": False,
            "sidechaincompress": False, "loudnorm": False,
            "deesser": False, "volumedetect": False,
            "boxblur": False, "dynaudnorm": False,
            "empreinte": empreinte_ff,
            "codec_retenu": None, "micro_rendu_ok": False,
            "micro_rendu_detail": "", "teste_le": _now().isoformat()}
    try:
        v = subprocess.run([ffmpeg, "-version"], capture_output=True,
                           text=True, timeout=20)
        caps["version"] = (v.stdout or "").splitlines()[0][:120] \
            if v.stdout else ""
        enc = subprocess.run([ffmpeg, "-hide_banner", "-encoders"],
                             capture_output=True, text=True, timeout=20)
        texte_enc = enc.stdout or ""
        caps["libx264"] = " libx264 " in texte_enc
        caps["mpeg4"] = bool(re.search(r"\bmpeg4\b", texte_enc))
        caps["aac"] = bool(re.search(r"^\s*A.....\s+aac\b", texte_enc,
                                     re.M))
        fil = subprocess.run([ffmpeg, "-hide_banner", "-filters"],
                             capture_output=True, text=True, timeout=20)
        texte_fil = fil.stdout or ""
        for nom in ("zoompan", "subtitles", "drawtext", "eq", "vignette",
                    "fade", "xfade", "sidechaincompress", "loudnorm",
                    "deesser", "volumedetect", "boxblur", "dynaudnorm"):
            caps[nom] = bool(re.search(rf"^\s*\S+\s+{nom}\s", texte_fil,
                                       re.M))
    except Exception as exc:
        caps["micro_rendu_detail"] = f"détection impossible : {exc}"
    # Micro-rendu réel : fond lumineux + tonalité, codec candidat,
    # vérifié piste vidéo + image visible. libx264 d'abord, sinon natif.
    for codec in ("libx264", "mpeg4"):
        if not caps.get(codec):
            continue
        try:
            with tempfile.TemporaryDirectory() as tmp:
                sortie = Path(tmp) / "micro.mp4"
                proc = subprocess.run(
                    [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                     "-f", "lavfi", "-t", "1", "-i",
                     "color=c=0x4c1d95:s=1080x1920:r=10",
                     "-f", "lavfi", "-t", "1", "-i",
                     "sine=frequency=440:sample_rate=44100",
                     "-vf", "format=yuv420p",
                     *_params_codec(codec), "-pix_fmt", "yuv420p",
                     *params_audio_final(), "-t", "1",
                     "-movflags", "+faststart", str(sortie)],
                    capture_output=True, text=True, timeout=90)
                if proc.returncode == 0 and sortie.exists():
                    controle = inspecter_video(ffmpeg, sortie, 1080, 1920)
                    if controle["ok"]:
                        caps["codec_retenu"] = codec
                        caps["micro_rendu_ok"] = True
                        caps["micro_rendu_detail"] = (
                            f"micro-rendu 1 s OK en {codec} : piste "
                            "vidéo et image visible prouvées")
                        break
                    caps["micro_rendu_detail"] = (
                        f"{codec} : QC micro-rendu refusé ("
                        + " ; ".join(controle["problemes"]) + ")")
                else:
                    caps["micro_rendu_detail"] = (
                        f"{codec} : " + (proc.stderr or "")[-400:])
        except Exception as exc:
            caps["micro_rendu_detail"] = f"{codec} : {exc}"
    _CAPACITES_CACHE.clear()
    _CAPACITES_CACHE.update(caps)
    return caps


async def tester_production_video() -> dict:
    """Bouton diagnostic : produit une vraie vidéo de test de 3 s
    (image locale + voix ou tonalité) et renvoie le QC complet."""
    ffmpeg = trouver_ffmpeg()
    if not ffmpeg:
        raise ErreurStudio(
            "ffmpeg introuvable sur ton Mac : installe-le gratuitement "
            "(python3 -m pip install --user imageio-ffmpeg puis lien "
            "vers ~/bin/ffmpeg), puis réessaie.",
            statut="not_configured", http_status=503)
    caps = capacites_ffmpeg(ffmpeg, forcer=True)
    sortie_dir = dossier() / "videos" / "test-production"
    sortie_dir.mkdir(parents=True, exist_ok=True)
    image = sortie_dir / "test.jpg"
    image_ok = _image_scene_locale(
        image, "Test de production STUDIO-IA",
        "Si tu vois cette image et que tu entends la voix, la "
        "production vidéo fonctionne sur ton Mac.", 1, 1, graine=1)
    voix = sortie_dir / "test-voix.wav"
    info_voix = await _synthese_vocale(
        "Test de production Studio I A. Image et voix fonctionnent.",
        voix)
    film = sortie_dir / "test-production.mp4"
    codec = caps.get("codec_retenu") or "mpeg4"
    entrees = []
    if image_ok:
        entrees += ["-loop", "1", "-t", "3", "-i", str(image)]
        filtre = ("scale=1080:1920:force_original_aspect_ratio=increase,"
                  "crop=1080:1920,fps=30,format=yuv420p")
    else:
        entrees += ["-f", "lavfi", "-t", "3", "-i",
                    "color=c=0x4c1d95:s=1080x1920:r=30"]
        filtre = "format=yuv420p"
    if info_voix["ok"]:
        entrees += ["-i", str(voix)]
    else:
        entrees += ["-f", "lavfi", "-t", "3", "-i",
                    "sine=frequency=440:sample_rate=44100"]
    normalisation = FILTRE_LOUDNORM if caps.get("loudnorm") \
        else "aresample=44100"
    args = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", *entrees,
            "-filter_complex",
            f"[0:v]{filtre}[v];[1:a]apad=whole_dur=3,{normalisation}[a]",
            "-map", "[v]", "-map", "[a]", *_params_codec(codec),
            "-pix_fmt", "yuv420p", *params_audio_final(), "-t", "3",
            "-movflags", "+faststart", str(film)]
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE)
    _, err = await proc.communicate()
    controle = inspecter_video(ffmpeg, film, 1080, 1920) \
        if film.exists() else {"ok": False, "piste_video": False,
                               "image_visible": False,
                               "problemes": ["fichier de test absent"]}
    reussi = bool(proc.returncode == 0 and controle["ok"])
    if reussi:
        etat = charger()
        etat["reglages"]["test_production_ok_le"] = _now().isoformat()
        _journal(etat, "test_production",
                 "Production vidéo testée OK sur ce Mac")
        sauver(etat)
    return {"ok": reussi,
            "capacites": caps, "qc": controle,
            "voix": info_voix, "image_locale": image_ok,
            "codec": codec, "chemin": str(film),
            "detail_technique": _masquer(
                err.decode(errors="ignore"))[-2000:],
            "message": (
                "Production vidéo OK sur ton Mac : piste vidéo, image "
                "visible et voix prouvées."
                if reussi and info_voix.get("ok") else
                "Image vidéo OK sur ton Mac. La voix publiable n'est pas "
                "encore prête : va dans 🎙 Voix, l'installation automatique "
                "ou le repli Piper y est visible."
                if reussi else
                "Le test a échoué : envoie le détail technique "
                "ci-dessous, il contient l'erreur exacte.")}


def chemin_test_audio() -> Path:
    return dossier() / "videos" / "test-audio" / "test-audio.mp4"


async def tester_audio() -> dict:
    """Diagnostic « Tester l'audio » : tonalité 0,8 s + phrase de la
    voix choisie, rendues par la chaîne finale exacte (loudnorm,
    AAC 160k stéréo 44,1 kHz, faststart), volume mesuré par
    volumedetect. Dit en français ce qui marche et ce qui casse :
    ffmpeg, AAC, moteur de voix, volume réel du fichier produit."""
    ffmpeg = trouver_ffmpeg()
    diagnostic = {"ok": False, "url": "/api/audio/test/fichier",
                  "ffmpeg": {"present": bool(ffmpeg),
                             "chemin": ffmpeg or "", "version": "",
                             "aac": False, "loudnorm": False,
                             "volumedetect": False},
                  "voix": {"ok": False, "moteur": "", "validation": None},
                  "volume": {"volume_moyen_db": None,
                             "volume_max_db": None,
                             "audio_audible": False},
                  "qc": None, "message": "", "detail_technique": ""}
    if not ffmpeg:
        diagnostic["message"] = (
            "❌ ffmpeg introuvable sur ton Mac : aucun son ne peut être "
            "produit. Installe-le gratuitement (python3 -m pip install "
            "--user imageio-ffmpeg), puis reclique « Tester l'audio ».")
        return diagnostic
    caps = capacites_ffmpeg(ffmpeg)
    diagnostic["ffmpeg"].update(
        {"version": caps.get("version", ""), "aac": bool(caps.get("aac")),
         "loudnorm": bool(caps.get("loudnorm")),
         "volumedetect": bool(caps.get("volumedetect"))})
    sortie_dir = chemin_test_audio().parent
    sortie_dir.mkdir(parents=True, exist_ok=True)
    voix = sortie_dir / "test-voix.wav"
    info_voix = await _synthese_vocale(
        "Test audio Studio I A. Si tu entends cette phrase, la voix "
        "fonctionne sur ton Mac.", voix)
    validation = valider_wav_voix(voix) if info_voix.get("ok") else \
        (info_voix.get("validation") or valider_wav_voix(voix))
    voix_ok = bool(info_voix.get("ok") and validation["ok"])
    diagnostic["voix"] = {"ok": voix_ok,
                          "moteur": info_voix.get("moteur", ""),
                          "validation": validation}
    duree_voix = validation["duree_secondes"] if voix_ok else 1.7
    duree = round(0.8 + duree_voix + 0.2, 2)
    film = chemin_test_audio()
    codec = caps.get("codec_retenu") or "mpeg4"
    normalisation = FILTRE_LOUDNORM if caps.get("loudnorm") \
        else "aresample=44100"
    entrees = ["-f", "lavfi", "-t", str(duree), "-i",
               "color=c=0x4c1d95:s=720x1280:r=10",
               "-f", "lavfi", "-t", "0.8", "-i",
               "sine=frequency=880:sample_rate=44100"]
    if voix_ok:
        entrees += ["-i", str(voix)]
        graphe_voix = "[2:a]aresample=44100[voix]"
    else:
        entrees += ["-f", "lavfi", "-t", "1.7", "-i",
                    "sine=frequency=660:sample_rate=44100"]
        graphe_voix = "[2:a]volume=0.25,aresample=44100[voix]"
    args = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", *entrees,
            "-filter_complex",
            "[0:v]format=yuv420p[v];"
            "[1:a]volume=0.25,aresample=44100[ton];"
            + graphe_voix + ";"
            f"[ton][voix]concat=n=2:v=0:a=1,apad=whole_dur={duree},"
            f"{normalisation}[a]",
            "-map", "[v]", "-map", "[a]", *_params_codec(codec),
            "-pix_fmt", "yuv420p", *params_audio_final(),
            "-t", str(duree), "-movflags", "+faststart", str(film)]
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE)
    _, err = await proc.communicate()
    diagnostic["detail_technique"] = _masquer(
        err.decode(errors="ignore"))[-2000:]
    if proc.returncode != 0 or not film.exists():
        diagnostic["message"] = (
            "❌ Le rendu du test audio a échoué sur ton Mac : envoie le "
            "détail technique ci-dessous, il contient l'erreur exacte.")
        return diagnostic
    controle = inspecter_video(ffmpeg, film, 720, 1280)
    diagnostic["qc"] = controle
    diagnostic["volume"] = {
        "volume_moyen_db": controle["volume_moyen_db"],
        "volume_max_db": controle["volume_max_db"],
        "audio_audible": controle["audio_audible"],
        "codec_audio": controle["codec_audio"],
        "frequence_audio": controle["frequence_audio"],
        "canaux_audio": controle["canaux_audio"],
        "duree_secondes": controle["duree_reelle"]}
    diagnostic["ok"] = bool(controle["ok"] and voix_ok)
    volume_txt = (f"volume moyen "
                  f"{_formater_db(controle['volume_moyen_db'])} dB, max "
                  f"{_formater_db(controle['volume_max_db'])} dB")
    if diagnostic["ok"]:
        diagnostic["message"] = (
            f"✅ Audio OK : tonalité + voix rendues et mesurées "
            f"({volume_txt}, AAC stéréo 44,1 kHz). Écoute le lecteur "
            "ci-dessous : si tu n'entends rien alors que ce test est "
            "vert, c'est le volume/haut-parleur du Mac ou du navigateur.")
    elif controle["audio_audible"] and not voix_ok:
        diagnostic["message"] = (
            f"⚠️ Le son du fichier fonctionne ({volume_txt}, tonalité "
            "audible ci-dessous) mais la voix est absente/inaudible : "
            + str(info_voix.get("moteur") or validation["raison"])
            + " Les vidéos auront de la musique mais pas de narration "
              "tant que la voix n'est pas réparée.")
    else:
        diagnostic["message"] = (
            "❌ Audio inaudible dans le fichier de test ("
            + volume_txt + ") : "
            + " ; ".join(controle["problemes"])
            + ". Envoie ce diagnostic à Bulle.")
    return diagnostic


def _image_scene_locale(chemin: Path, titre: str, texte: str,
                        numero: int, total: int, graine: int = 0) -> bool:
    """Image de scène dessinée localement (Pillow) : dégradé lumineux,
    formes, titre et texte de la scène intégrés à l'image. Ainsi la vidéo
    a une vraie image même si le filtre subtitles/libass ne trouve aucune
    police sur le Mac. Retourne False si Pillow est absent."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception:
        return False
    L, H = 1080, 1920
    hauts = [(64, 22, 140), (10, 80, 110), (110, 24, 90), (24, 60, 150)]
    bas = [(16, 120, 130), (90, 30, 160), (20, 110, 90), (130, 40, 110)]
    c1, c2 = hauts[graine % 4], bas[graine % 4]
    img = Image.new("RGB", (L, H))
    d = ImageDraw.Draw(img, "RGBA")
    for y in range(H):
        t = y / H
        d.line([(0, y), (L, y)], fill=tuple(
            int(c1[k] + (c2[k] - c1[k]) * t) for k in range(3)))
    for i in range(16):
        x = (graine * 173 + i * 241) % L
        y = (graine * 211 + i * 331) % H
        r = 60 + (i * 53) % 260
        d.ellipse([x - r, y - r, x + r, y + r],
                  fill=(255, 255, 255, 22) if i % 2 else (25, 242, 230, 26))
    d.rectangle([0, 0, L, 18], fill=(25, 242, 230, 255))
    police_path = _police() or ""
    def fonte(taille):
        try:
            return ImageFont.truetype(police_path, taille)
        except Exception:
            return ImageFont.load_default()
    def lignes_wrap(texte_, fonte_, largeur_max):
        mots, lignes, ligne = str(texte_).split(), [], ""
        for mot in mots:
            essai = (ligne + " " + mot).strip()
            if d.textlength(essai, font=fonte_) > largeur_max and ligne:
                lignes.append(ligne); ligne = mot
            else:
                ligne = essai
        if ligne:
            lignes.append(ligne)
        return lignes
    d.rounded_rectangle([64, 90, 64 + 250, 90 + 64], radius=32,
                        fill=(5, 2, 20, 190))
    d.text((92, 104), f"SCÈNE {numero}/{total}", font=fonte(34),
           fill=(160, 255, 248, 255))
    y = 230
    for ligne in lignes_wrap(titre, fonte(76), L - 160)[:4]:
        d.text((80, y), ligne, font=fonte(76), fill=(255, 255, 255, 255))
        y += 96
    carte_y = max(y + 70, 760)
    lignes_texte = lignes_wrap(texte, fonte(58), L - 240)[:9]
    hauteur_carte = 90 + 78 * len(lignes_texte)
    d.rounded_rectangle([64, carte_y, L - 64, carte_y + hauteur_carte],
                        radius=36, fill=(5, 2, 20, 205),
                        outline=(168, 85, 247, 255), width=4)
    ty = carte_y + 48
    for ligne in lignes_texte:
        d.text((120, ty), ligne, font=fonte(58), fill=(248, 246, 255, 255))
        ty += 78
    # Barre de progression des scènes, bien visible en bas.
    d.rounded_rectangle([80, H - 150, L - 80, H - 118], radius=16,
                        fill=(255, 255, 255, 70))
    part = numero / max(1, total)
    d.rounded_rectangle([80, H - 150, 80 + int((L - 160) * part), H - 118],
                        radius=16, fill=(25, 242, 230, 255))
    d.text((80, H - 96), "STUDIO-IA", font=fonte(36),
           fill=(255, 255, 255, 230))
    img.save(chemin, quality=92)
    return chemin.exists() and chemin.stat().st_size > 8000

async def _synthese_vocale(texte: str, sortie: Path) -> dict:
    """Narration française réaliste locale (v6.1) : voix choisie par
    Wallas dans le menu Voix (Kokoro ff_siwis par défaut, Apache-2.0),
    replis Piper publiables, say en maquette étiquetée. Voir voix.py
    pour le catalogue, les licences et la prosodie."""
    try:
        choix = charger()["reglages"].get("voix", voix_module.VOIX_DEFAUT)
    except Exception:
        choix = voix_module.VOIX_DEFAUT
    return await voix_module.synthese(texte, sortie, dossier(), choix)


def _ts_ass(secondes: float) -> str:
    # Arrondi en centisecondes totales : avant, 59,997 s donnait
    # l'horodatage invalide « 0:00:60.00 » rejeté par libass.
    total_cs = max(0, int(round(float(secondes or 0) * 100)))
    h, reste = divmod(total_cs, 360000)
    m, reste = divmod(reste, 6000)
    sec, cs = divmod(reste, 100)
    return f"{h}:{m:02d}:{sec:02d}.{cs:02d}"


def _evenements_ass(scenes: list, durees: list, style: str) -> list:
    """Dialogues karaoké synchronisés : durée de chaque bloc
    proportionnelle à son nombre de mots (avant, le dernier bloc
    d'un mot durait autant que 7 mots : synchro fausse)."""
    lignes, t = [], 0.0
    for scene, duree in zip(scenes, durees):
        texte = re.sub(r"\s+", " ", str(scene["texte"])) \
            .replace("{", "(").replace("}", ")")
        mots = texte.split()
        blocs = [mots[i:i + 7] for i in range(0, len(mots), 7)] or [[]]
        total_mots = max(1, sum(len(b) for b in blocs))
        curseur = t
        for bloc in blocs:
            part = duree * len(bloc) / total_mots if bloc else duree
            cs = max(1, int(part * 100 / max(1, len(bloc))))
            kara = " ".join("{\\k" + str(cs) + "}" + m for m in bloc)
            lignes.append(f"Dialogue: 0,{_ts_ass(curseur)},"
                          f"{_ts_ass(curseur + part)},{style},{kara}")
            curseur += part
        t += duree
    return lignes


def _ass_sous_titres(scenes: list, durees: list, largeur: int = 1080,
                     hauteur: int = 1920) -> str:
    """Une seule couche de sous-titres karaoké, blocs lisibles de ~7
    mots, jamais le titre ni le nom de source."""
    taille = 56 if hauteur > largeur else 46
    marge_v = 210 if hauteur > largeur else 90
    lignes = ["[Script Info]", "ScriptType: v4.00+",
              f"PlayResX: {largeur}", f"PlayResY: {hauteur}", "",
              "[V4+ Styles]",
              "Format: Name, Fontname, Fontsize, PrimaryColour, "
              "SecondaryColour, OutlineColour, BackColour, Bold, "
              "Alignment, MarginL, MarginR, MarginV, Outline, Shadow",
              # Karaoké : mot chanté turquoise, à venir blanc — jamais
              # noir sur fond sombre (preuve démo v6.1).
              f"Style: Studio,Arial,{taille},&H00E6F219,&H00FFFFFF,"
              f"&H00000000,&H99000000,-1,2,70,70,{marge_v},4,1",
              "", "[Events]",
              "Format: Layer, Start, End, Style, Text"]
    lignes.extend(_evenements_ass(scenes, durees, "Studio"))
    return "\n".join(lignes) + "\n"


def _scenes_plans_forts(scenes: list, maximum: int) -> list:
    # Plans Agnes seulement là où ils comptent : ouverture, débuts
    # de chapitres, conclusion — répartis, jamais toute la vidéo.
    if maximum <= 0 or not scenes:
        return []
    candidats = [0]
    chapitre_vu = scenes[0].get("chapitre")
    for i, scene in enumerate(scenes):
        if scene.get("chapitre") != chapitre_vu:
            chapitre_vu = scene.get("chapitre")
            candidats.append(i)
    if len(scenes) - 1 not in candidats:
        candidats.append(len(scenes) - 1)
    if len(candidats) <= maximum:
        return candidats
    pas = len(candidats) / maximum
    return sorted({candidats[int(i * pas)] for i in range(maximum)})


PART_PHOTOS_MAX = 0.20  # v6.15 vraie vidéo : QC bloquant

def composition_qc(assignes: list, exiger_videos_uniquement: bool = False) -> dict:
    assignes = [x for x in (assignes or []) if x]
    total = len(assignes)
    photos = sum(1 for x in assignes if x.get("type") == "image")
    videos = sum(1 for x in assignes if x.get("type") == "video")
    inconnus = total - photos - videos
    part = round(photos / total, 4) if total else 1.0
    if not total:
        probleme = "aucun visuel assigné : composition non prouvée"
    elif inconnus:
        probleme = (f"{inconnus} visuel(s) de type inconnu : "
                    "composition vraie vidéo non prouvée")
    elif exiger_videos_uniquement and photos:
        probleme = (f"vidéos uniquement demandées : {photos} photo(s) "
                    "parmi " f"{total} scène(s)")
    elif part > PART_PHOTOS_MAX:
        probleme = (f"trop de photos animées : {photos}/{total} scènes "
                    f"({part:.0%}) > 20 % — vraie vidéo exigée : ajoute "
                    "une clé Agnes/Pixabay/Pexels/Coverr dans Mes clés "
                    "API ou choisis un sujet mieux couvert en vidéo")
    else:
        probleme = ""
    return {"scenes": total, "plans_video_mouvement": videos,
            "photos_animees": photos, "part_photos": part,
            "part_photos_max": PART_PHOTOS_MAX,
            "exiger_videos_uniquement": bool(exiger_videos_uniquement),
            "ok": not probleme, "probleme": probleme}

async def _visuels_pour_scenes(item: dict, scenes: list, orientation: str,
                               transport=None) -> dict:
    # Plans mixtes v6.13, un visuel par scène, pertinence sujet :
    # 1) visuels pré-fournis, 2) plans Agnes générés pour les
    # scènes fortes si clé au coffre (promo gratuite signalée,
    # file+cache+reprise), 3) vidéos stock Pixabay/Pexels par
    # scène, 4) archives libres / photos animées en secours
    # seulement. Dérive visuelle signalée dans les notes et le QC.
    script = item["script"]
    sujet = script.get("sujet_verrouille") or script.get("sujet_propre") \
        or script.get("titre") or item["sujet"]
    exiger_videos_uniquement = bool(
        script.get("exiger_videos_uniquement")
        or _demande_videos_sans_photos(sujet, item.get("sujet")))
    # Style cinéma + mode film choisis dans l'interface, transmis
    # jusqu'aux prompts Agnes (continuité, caméra, même graine).
    style_cinema = (script.get("style_cinema") or item.get("style_cinema")
                    or "documentaire")
    if style_cinema not in agnes.STYLES_CINEMA:
        style_cinema = "documentaire"
    mode_film = bool(script.get("mode_film") or item.get("mode_film"))
    plans_film = agnes.plan_film(
        [{"texte": sc.get("texte", ""),
          "duree_s": round(float(sc.get("duree") or 8))} for sc in scenes],
        style=style_cinema) if mode_film else []
    cles = {nom: _jeton(nom) for nom in ("pexels", "pixabay", "coverr")}
    assignes = [None] * len(scenes)
    notes, pool = [], []
    dossier_visuels = dossier() / "visuels" / item["id"]
    dossier_visuels.mkdir(parents=True, exist_ok=True)
    for i, scene in enumerate(scenes):
        local = scene.get("visuel_local")
        if local and Path(local).exists() and (
                not exiger_videos_uniquement
                or (scene.get("visuel") or {}).get("type") == "video"):
            assignes[i] = {**(scene.get("visuel") or {}),
                           "type": (scene.get("visuel") or {}).get(
                               "type", "image"),
                           "chemin_local": str(local),
                           "source": (scene.get("visuel") or {}).get(
                               "source", "bibliothèque locale"),
                           "licence": (scene.get("visuel") or {}).get(
                               "licence", "à vérifier"),
                           "attribution": (scene.get("visuel") or {}).get(
                               "attribution", "Visuel local fourni"),
                           "visuel_reel": True}
    def _prompt_agnes(i, scene):
        if mode_film and i < len(plans_film):
            pf = plans_film[i]
            return (agnes.prompt_style(
                        sujet, scene.get("texte", ""), orientation,
                        style=style_cinema, camera=pf["camera"],
                        continuite=pf["continuite"]), pf["seed"])
        if style_cinema != "documentaire":
            return (agnes.prompt_style(
                        sujet, scene.get("texte", ""), orientation,
                        style=style_cinema), None)
        return (agnes.prompt_plan(sujet, scene.get("texte", ""),
                                  orientation), None)

    # 2) Agnes : plans forts / reconstitutions seulement.
    cle_agnes = _jeton("agnes")
    try:
        max_agnes = int(charger()["reglages"].get("plans_agnes_max", 12))
    except Exception:
        max_agnes = agnes.MAX_PLANS_DEFAUT
    # File ~1/min : au-delà de 12 plans, l'attente dépasse le quart
    # d'heure. Plafond dur, jamais 100 plans par réglage égaré.
    max_agnes = max(0, min(agnes.MAX_PLANS_DEFAUT, max_agnes))
    agnes_bloque = False  # 401/402/403/429/5xx : stopper, pas 12 essais
    plans_agnes = 0
    if cle_agnes and max_agnes > 0:
        notes.append(agnes.NOTE_PROMO)
        for i in _scenes_plans_forts(scenes, max_agnes):
            if assignes[i] is not None:
                continue
            scene = scenes[i]
            duree_clip = max(agnes.DUREE_CLIP_MIN, min(
                agnes.DUREE_CLIP_MAX,
                round(float(scene.get("duree") or 8))))
            prompt, graine = _prompt_agnes(i, scene)
            resultat = await agnes.generer_plan(
                prompt, duree_clip, orientation, cle_agnes, dossier(),
                transport=transport, seed=graine)
            if resultat["ok"]:
                assignes[i] = agnes.media_plan(resultat, sujet, duree_clip,
                                               orientation)
                plans_agnes += 1
                notes.append(
                    f"scène {i + 1} : plan Agnes généré"
                    + (" (cache, aucune requête)" if resultat["cache"]
                       else " (file ~1/min respectée)"))
            else:
                notes.append(f"scène {i + 1} : {resultat['erreur']}")
                if resultat.get("bloquant"):
                    agnes_bloque = True
                    notes.append("Agnes arrêté pour cette production "
                                 "(erreur bloquante ci-dessus) : stock "
                                 "licencié pour les autres scènes.")
                    break
    elif max_agnes > 0:
        notes.append("Agnes non branché (aucune clé dans 🔑 Mes clés "
                     "API) : plans stock licencié seuls. " +
                     agnes.NOTE_PROMO)
    # 3) Stock vidéo par scène, Pixabay + Pexels + Coverr.
    if (cles.get("pexels") or cles.get("pixabay") or cles.get("coverr")):
        urls_utilisees = set()
        for i, scene in enumerate(scenes):
            if assignes[i] is not None:
                continue
            requetes_scene = (scene.get("requetes_visuelles")
                              or moteur_video.requetes_visuelles(
                                  sujet, scene.get("texte", "")))
            medias = await moteur_video.rechercher_stock_scene(
                requetes_scene, cles, orientation, transport=transport,
                sujet=sujet, texte_scene=scene.get("texte", ""),
                notes=notes)
            for media in medias:
                if media["url"] in urls_utilisees:
                    continue
                destination = dossier_visuels / f"stock_{i:03d}.mp4"
                resultat = await moteur_video.telecharger_visuel(
                    media, destination, transport=transport)
                if resultat["ok"]:
                    assignes[i] = {**media,
                                   "chemin_local": str(destination),
                                   "telechargement": resultat}
                    urls_utilisees.add(media["url"])
                    break
                notes.append(f"stock scène {i + 1} refusé "
                             f"({media['source']}) : {resultat['erreur']}")
    # 3bis) Agnes en remplissage v6.15 : scènes sans stock vidéo
    # générées en vrai mouvement avant tout recours aux photos,
    # dans la limite plans_agnes_max (file ~1/min, cache).
    if cle_agnes and not agnes_bloque and plans_agnes < max_agnes:
        for i, scene in enumerate(scenes):
            if assignes[i] is not None or plans_agnes >= max_agnes:
                continue
            duree_clip = max(agnes.DUREE_CLIP_MIN, min(
                agnes.DUREE_CLIP_MAX,
                round(float(scene.get("duree") or 8))))
            prompt, graine = _prompt_agnes(i, scene)
            resultat = await agnes.generer_plan(
                prompt, duree_clip, orientation, cle_agnes, dossier(),
                transport=transport, seed=graine)
            if resultat["ok"]:
                assignes[i] = agnes.media_plan(resultat, sujet, duree_clip,
                                               orientation)
                plans_agnes += 1
                notes.append(f"scène {i + 1} : plan Agnes de "
                             "remplissage (vrai mouvement, pas photo)")
            else:
                notes.append(f"scène {i + 1} : {resultat['erreur']}")
                if resultat.get("bloquant"):
                    notes.append("Agnes arrêté pour cette production "
                                 "(erreur bloquante ci-dessus).")
                    break
    # 4) Archives libres / photos animées : secours exceptionnel,
    # vidéos d'archives toujours avant photos.
    if any(a is None for a in assignes):
        requetes = []
        for scene in scenes:
            for r in (scene.get("requetes_visuelles")
                      or moteur_video.requetes_visuelles(
                          sujet, scene.get("texte", ""))):
                if r not in requetes:
                    requetes.append(r)
        recherche = await moteur_video.rechercher_visuels_reels(
            requetes, nombre=max(12, len(scenes) * 2),
            orientation=orientation, cles=cles, transport=transport,
            sujet=sujet)
        notes.extend(recherche["notes"])
        candidats = [m for m in recherche["visuels"]
                     if not exiger_videos_uniquement
                     or m.get("type") == "video"]
        for i, scene in enumerate(scenes):
            if assignes[i] is not None:
                continue
            ordonnes = moteur_video.trier_pertinence(
                list(candidats), sujet, scene.get("texte", ""))
            ordonnes.sort(key=lambda m: 0 if m.get("type") == "video" else 1)
            for media in ordonnes:
                ext = ".mp4" if media["type"] == "video" else ".jpg"
                destination = dossier_visuels / (
                    f"visuel_{i:03d}_{abs(hash(media['url'])) % 99999}"
                    f"{ext}")
                if destination.exists() \
                        and destination.stat().st_size > 8000 \
                        and (media["type"] != "video"
                             or moteur_video.fichier_video_valide(destination)):
                    assignes[i] = {**media,
                                   "chemin_local": str(destination)}
                    candidats.remove(media)
                    break
                resultat = await moteur_video.telecharger_visuel(
                    media, destination, transport=transport)
                if resultat["ok"]:
                    assignes[i] = {**media,
                                   "chemin_local": str(destination),
                                   "telechargement": resultat}
                    candidats.remove(media)
                    break
                notes.append(f"visuel refusé ({media['source']}) : "
                             f"{resultat['erreur']}")
                candidats.remove(media)
        pool = candidats
    trouves = [a for a in assignes if a is not None]
    if not trouves:
        raise ErreurStudio(
            "Aucun visuel réel licencié trouvé pour ce sujet : je "
            "refuse de fabriquer des diapos texte à la place. Ajoute "
            "une clé gratuite Pixabay/Pexels/Agnes dans 🔑 Mes clés "
            "API, ou choisis un sujet mieux documenté en archives "
            "libres.",
            statut="visuels_introuvables", http_status=422,
            detail_technique="\n".join(notes))
    reutilisations = 0
    for i in range(len(assignes)):
        if assignes[i] is None:
            assignes[i] = trouves[i % len(trouves)]
            reutilisations += 1
    composition = {
        "plans_agnes": sum(1 for a in assignes if a.get("genere_ia")),
        "videos_stock": sum(1 for a in assignes
                            if a["type"] == "video"
                            and a.get("source") in
                            ("Pexels", "Pixabay", "Coverr")),
        "videos_archives": sum(1 for a in assignes
                               if a["type"] == "video"
                               and not a.get("genere_ia")
                               and a.get("source") not in
                               ("Pexels", "Pixabay", "Coverr")),
        "photos_animees_secours": sum(1 for a in assignes
                                      if a["type"] == "image"),
    }
    comp_qc = composition_qc(
        assignes, exiger_videos_uniquement=exiger_videos_uniquement)
    composition.update(comp_qc)
    if not comp_qc["ok"]:
        raise ErreurStudio(
            "Contrôle vraie vidéo refusé : " + comp_qc["probleme"]
            + ". La vidéo n'est pas fabriquée en photos animées.",
            statut="qc_vraie_video", http_status=422,
            detail_technique="\n".join(notes))
    verification = verifier_sujet(sujet, "", [], assignes)
    if verification["visuels_en_derive"]:
        notes.append(
            f"{verification['visuels_en_derive']} visuel(s) en "
            "dérive possible du sujet (pertinence faible), signalé "
            "dans le QC : vérifie-les à l'écran.")
    notes.append(
        f"Style cinéma : {style_cinema}"
        + (" · mode film (continuité + même graine Agnes)" if mode_film
           else "") + ".")
    notes.append(
        "Plans mixtes : "
        f"{composition['plans_agnes']} Agnes généré(s), "
        f"{composition['videos_stock']} vidéo(s) stock, "
        f"{composition['videos_archives']} vidéo(s) d'archives, "
        f"{composition['photos_animees_secours']} photo(s) animée(s) "
        "en secours.")
    return {"assignes": assignes, "pool": pool, "notes": notes,
            "reutilisations": reutilisations,
            "composition": composition,
            "verification_visuels": verification}


def _filtre_visuel_reel(media: dict, largeur: int, hauteur: int,
                        duree: float, index: int, caps: dict,
                        analyse: dict = None) -> str:
    """Montage d'un visuel réel avec cadrage intelligent (v6.1) :
    document entier sur fond flou, portrait centré sujet, paysage
    plein écran Ken Burns. Retourne le filtergraph [0:v]…[v]."""
    return cadrage.graphe_cadrage(media, largeur, hauteur, duree,
                                  index, caps, analyse)


async def _produire_video_interne(item_id: str, transport=None) -> dict:
    etat = charger()
    item = _trouver(etat, item_id)
    agent = f"producteur_{item['plateforme']}"
    _activite(etat, agent, "production vidéo v6 visuels réels",
              item["script"]["titre"])
    item.pop("erreur_production", None)
    sauver(etat)
    ffmpeg = trouver_ffmpeg()
    if not ffmpeg:
        raise ErreurStudio(
            "ffmpeg introuvable sur ton Mac : installe-le gratuitement "
            "(python3 -m pip install --user imageio-ffmpeg puis lien "
            "vers ~/bin/ffmpeg), puis réessaie.",
            statut="not_configured", http_status=503)
    caps = capacites_ffmpeg(ffmpeg)
    codec = caps.get("codec_retenu") or "mpeg4"
    format_video = item.get("format_video") or \
        item["script"].get("format_video") or "vertical"
    largeur, hauteur = (1920, 1080) if format_video == "horizontal" \
        else (1080, 1920)
    orientation = "landscape" if format_video == "horizontal" else "portrait"
    scenes = item["script"]["scenes"]
    if not scenes:
        raise ErreurStudio("Le script n'a aucune scène : impossible de "
                           "produire une vidéo sans image ni texte.")
    # Sujet verrouillé + durée cible : vérifiés AVANT montage.
    sujet_verrouille = item["script"].get("sujet_verrouille") or \
        item["script"].get("sujet_propre") or item["sujet"]
    mode_fiction = bool(item["script"].get("mode_fiction")
                        or _est_demande_fiction(sujet_verrouille))
    duree_cible_s = item["script"].get("duree_cible_secondes") or \
        item["script"].get("duree_demandee_secondes")
    verification = verifier_sujet(
        sujet_verrouille, item["script"].get("titre", ""),
        [sc["texte"] for sc in scenes],
        exiger_contenu_specifique=mode_fiction)
    # Blocage seulement pour un sujet imposé/verrouillé explicite ;
    # les anciens items sans verrou sont signalés dans le QC.
    if not verification["ok"] and item["script"].get(
            "sujet_verrouille"):
        raise ErreurStudio(
            "Production refusée, dérive du sujet imposé : "
            + verification["message"]
            + f" Sujet verrouillé : « {sujet_verrouille} ». "
              "Régénère le script sur ce sujet.",
            statut="derive_sujet", http_status=422)
    if duree_cible_s:
        mots_script = sum(mots_narration(sc["texte"]) for sc in scenes)
        debit_est = debit_voix()["mots_min"]
        duree_estimee = mots_script / debit_est * 60
        reserve = item["script"].get("phrases_reserve") or []
        deficit = duree_cible_s - duree_estimee
        if deficit > duree_cible_s * 0.45 and not reserve:
            raise ErreurStudio(
                f"Production refusée avant montage : le script fait "
                f"environ {duree_estimee:.0f} s ({mots_script} mots) "
                f"pour {int(duree_cible_s)} s demandées, et il n'y a "
                "pas de matière de complément. Jamais de vidéo courte "
                "livrée à la place : régénère le script avec la "
                "durée cible, la recherche sourcée ira plus profond.",
                statut="duree_hors_tolerance", http_status=422)
    # Garde-fou qualité : jamais de nom de source à l'écran.
    source_cle = _sans_accents(item["script"].get("source_detectee") or "")
    if source_cle and (source_cle in _sans_accents(item["script"]["titre"])
                       or any(source_cle in _sans_accents(s["texte"])
                              for s in scenes)):
        raise ErreurStudio(
            "Script refusé : le nom de la source apparaîtrait à l'écran. "
            "Régénère le script, le titre doit être nettoyé.",
            statut="qualite_refusee", http_status=422)

    # Moteur MoneyPrinterTurbo optionnel, seulement si Wallas l'a activé.
    moteur_choisi = etat["reglages"].get("moteur_video", "interne")
    notes_moteur = []
    if moteur_choisi == "moneyprinter":
        etat_mpt = await moteur_video.etat_moneyprinter(transport=transport)
        if etat_mpt["present"]:
            script_texte = "\n".join(s["texte"] for s in scenes)
            termes = moteur_video.requetes_visuelles(
                item["script"].get("sujet_propre") or item["sujet"])
            resultat_mpt = await moteur_video.produire_via_moneyprinter(
                item["script"]["titre"], script_texte, termes,
                aspect="16:9" if format_video == "horizontal" else "9:16",
                transport=transport)
            if resultat_mpt.get("ok") and resultat_mpt.get("videos"):
                sortie_dir = dossier() / "videos" / item_id
                sortie_dir.mkdir(parents=True, exist_ok=True)
                film = sortie_dir / "video.mp4"
                url = str(resultat_mpt["videos"][0])
                if url.startswith("/"):
                    url = moteur_video.MONEYPRINTER_URL + url
                async with httpx.AsyncClient(timeout=180,
                                             follow_redirects=True,
                                             transport=transport) as c:
                    r = await c.get(url)
                    if r.status_code == 200 and len(r.content) > 10000:
                        film.write_bytes(r.content)
                controle = inspecter_video(
                    ffmpeg, film, largeur, hauteur,
                    duree_cible_secondes=duree_cible_s) \
                    if film.exists() else {"ok": False, "problemes": ["absent"]}
                if controle["ok"]:
                    notes_moteur.append(
                        "rendu MoneyPrinterTurbo local, QC STUDIO-IA passé")
                    return await _finaliser_video(
                        item_id, film, largeur, hauteur, controle, caps,
                        codec, scenes, [], [], notes_moteur,
                        moteur="moneyprinterturbo_local")
                notes_moteur.append(
                    "MoneyPrinterTurbo : QC refusé, repli moteur interne")
            else:
                notes_moteur.append(
                    "MoneyPrinterTurbo échec, repli moteur interne : "
                    + str(resultat_mpt.get("erreur") or "")[:200])
        else:
            notes_moteur.append("MoneyPrinterTurbo absent, moteur interne")

    sortie_dir = dossier() / "videos" / item_id
    sortie_dir.mkdir(parents=True, exist_ok=True)
    replis = list(notes_moteur)
    # ——— Voix d'abord : durée réelle mesurée avant montage ———
    # Complément automatique (phrases de réserve sourcées, puis
    # chapitres d'analyse ancrés plafonnés) si la voix est trop
    # courte pour la cible, retrait de scènes si trop longue.
    # Le QC final ±10 % reste bloquant dans tous les cas.
    async def synthetiser(scene, index):
        chemin = sortie_dir / f"voix_{index:03d}.wav"
        info = await _synthese_vocale(scene["texte"], chemin)
        if not info.get("ok"):
            raison = (info.get("validation", {}).get("raison")
                      or info.get("moteur") or "voix absente")
            raise ErreurStudio(
                f"Narration absente ou inaudible pour la scène {index + 1} : "
                f"{raison}", statut="voix_absente", http_status=422)
        if info["ok"]:
            validation = valider_wav_voix(chemin)
            info = {**info, "validation": validation}
            if not validation["ok"]:
                raise ErreurStudio(
                    f"Voix de la scène {index + 1} refusée avant "
                    f"montage : {validation['raison']} (moteur : "
                    f"{info.get('moteur', '?')}). Clique « Tester "
                    "l'audio » dans 🎙 Voix pour le diagnostic, puis "
                    "réessaie la production.",
                    statut="voix_inaudible", http_status=422)
        duree_v = _duree_audio(ffmpeg, chemin) if info["ok"] else 0
        return chemin, info, duree_v

    voix_par_scene = []
    for i, scene in enumerate(scenes):
        voix_par_scene.append(await synthetiser(scene, i))
    if not any(info["ok"] for _c, info, _d in voix_par_scene):
        replis.append(
            "voix absente/inaudible sur ce Mac : musique seule "
            "normalisée, narration à réparer dans 🎙 Voix ("
            + str(voix_par_scene[0][1].get("moteur", ""))
            + ")")

    def duree_prevue():
        total = 0.0
        for scene, (_c, info, duree_v) in zip(scenes, voix_par_scene):
            total += (duree_v + 0.3) if info["ok"] and duree_v \
                else float(scene.get("duree") or 8)
        return total

    if duree_cible_s:
        reserve = list(item["script"].get("phrases_reserve") or [])
        unites_reserve = []
        complement_mots = 0
        garde = 0
        while duree_prevue() < duree_cible_s * 0.95 and garde < 120:
            garde += 1
            if not unites_reserve and reserve:
                unites_reserve = decouper_complement(reserve.pop(0))
                origine_complement = "phrase sourcée de réserve"
            if unites_reserve:
                texte = unites_reserve.pop(0)
                origine_complement = "phrase sourcée de réserve"
            elif not mode_fiction and complement_mots < duree_cible_s * 0.45 * \
                    debit_voix()["mots_min"] / 60:
                chapitre = chapitres_complement(
                    sujet_verrouille,
                    [sc["texte"] for sc in scenes], 90,
                    depart=garde)[0]
                unites_reserve = decouper_complement(chapitre["texte"])
                texte = unites_reserve.pop(0)
                origine_complement = "chapitre d'analyse ancré"
            else:
                break
            nouvelle = _scenes_depuis_textes(
                [texte], duree_cible_s, sujet_verrouille)[0]
            nouvelle["titre"] = "Complément durée"
            position = max(0, len(scenes) - 1)
            scenes.insert(position, nouvelle)
            voix_par_scene.insert(
                position, await synthetiser(nouvelle, 900 + garde))
            complement_mots += mots_narration(texte)
            replis.append(
                f"complément automatique durée : {origine_complement} "
                f"ajouté (prévision {duree_prevue():.0f} s / "
                f"{int(duree_cible_s)} s demandées)")
        garde_trim = 0
        while duree_prevue() > duree_cible_s * 1.08 and len(scenes) > 2 \
                and garde_trim < 10:
            garde_trim += 1
            position = len(scenes) - 2
            scene = scenes[position]
            duree_scene = voix_par_scene[position][2] + 0.3
            if duree_prevue() - duree_scene < duree_cible_s * 0.92 \
                    and mots_narration(scene["texte"]) > 14:
                # Retrait fin : garder juste les unités qui tiennent
                # dans la cible, re-synthétiser la scène raccourcie.
                place = duree_cible_s - (duree_prevue() - duree_scene)
                debit_reel = (mots_narration(scene["texte"])
                              / max(1.0, duree_scene) * 60)
                mots_place = max(6, int(place * debit_reel / 60))
                garde_texte, mots_gardes = [], 0
                for unite in decouper_complement(scene["texte"]):
                    if mots_gardes + mots_narration(unite) > mots_place:
                        break
                    garde_texte.append(unite)
                    mots_gardes += mots_narration(unite)
                if garde_texte and len(garde_texte) < len(
                        decouper_complement(scene["texte"])):
                    scene = dict(scene)
                    scene["texte"] = " ".join(garde_texte)
                    scenes[position] = scene
                    voix_par_scene[position] = await synthetiser(
                        scene, 950 + garde_trim)
                    replis.append(
                        "scène raccourcie automatiquement : voix trop "
                        f"longue pour la cible (prévision "
                        f"{duree_prevue():.0f} s / "
                        f"{int(duree_cible_s)} s)")
                    continue
            scenes.pop(position)
            voix_par_scene.pop(position)
            replis.append(
                "scène retirée automatiquement : voix trop longue "
                f"pour la cible (prévision {duree_prevue():.0f} s / "
                f"{int(duree_cible_s)} s)")
        item["script"]["scenes"] = scenes
    verification = verifier_sujet(
        sujet_verrouille, item["script"].get("titre", ""),
        [sc["texte"] for sc in scenes],
        exiger_contenu_specifique=mode_fiction)
    if not verification["ok"] and (
            item["script"].get("sujet_verrouille") or mode_fiction):
        raise ErreurStudio(
            "Production refusée après ajustement de durée : "
            + verification["message"] + " Régénère le script.",
            statut="derive_sujet", http_status=422)
    calibrer_debit_voix([info for _c, info, _d in voix_par_scene])

    visuels = await _visuels_pour_scenes(item, scenes, orientation,
                                         transport=transport)
    assignes = visuels["assignes"]
    segments, durees_reelles, voix_infos = [], [], []
    cadrages = []
    replis.extend(visuels["notes"])
    if visuels["reutilisations"]:
        replis.append(f"{visuels['reutilisations']} scène(s) réutilisent "
                      "un visuel du pool (archives limitées pour ce sujet)")
    sous_titres_brules = True
    for i, scene in enumerate(scenes):
        seg = sortie_dir / f"seg_{i:03d}.mp4"
        voix, info_voix, duree_voix_pre = voix_par_scene[i]
        voix_infos.append(info_voix)
        duree_voix = duree_voix_pre
        # La voix décide de la durée du plan (plus de silence de
        # remplissage jusqu'à la durée planifiée : c'est lui qui
        # faussait la durée finale).
        duree = max(2.5, duree_voix + 0.3) if duree_voix else \
            max(2.5, float(scene.get("duree") or 8))
        # Plan de montage : jamais plus de 20 s sur le même visuel sans
        # raison ; la voix décide, le visuel boucle ou zoome.
        durees_reelles.append(round(duree, 2))
        ass = sortie_dir / f"sous_titres_{i:03d}.ass"
        ass.write_text(_ass_sous_titres([scene], [duree], largeur, hauteur),
                       encoding="utf-8")
        chemin_ass = str(ass).replace("\\", "/").replace(":", "\\:")
        media = assignes[i]
        chemin_visuel = media["chemin_local"]
        analyse_cadrage = cadrage.analyser_visuel(media, largeur, hauteur)
        cadrages.append({"scene": i + 1, **analyse_cadrage})
        graphe = _filtre_visuel_reel(media, largeur, hauteur, duree, i,
                                     caps, analyse_cadrage)
        # Transition : le fondu entrée/sortie est déjà dans le graphe
        # de cadrage (_finitions, si caps fade). L'ajouter ici aussi
        # doublait les fondus (image noire plus tôt, entrée écrasée)
        # et faisait échouer les tentatives si fade était absent.
        entrees_visuel = ([ "-stream_loop", "-1", "-i", chemin_visuel]
                          if media.get("type") == "video"
                          else ["-loop", "1", "-i", chemin_visuel])
        entrees_audio = (["-i", str(voix)] if info_voix["ok"] else
                         ["-f", "lavfi", "-t", str(duree), "-i",
                          "anullsrc=channel_layout=stereo:sample_rate=44100"])

        def args_segment(graphe_video):
            return [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                    *entrees_visuel, *entrees_audio,
                    "-filter_complex",
                    f"{graphe_video};[1:a]aresample=44100,"
                    f"apad=whole_dur={duree}[a]",
                    "-map", "[v]", "-map", "[a]",
                    *_params_codec(codec), "-pix_fmt", "yuv420p",
                    *params_audio_final(),
                    "-t", str(duree), str(seg)]

        tentatives = []
        if caps.get("subtitles"):
            graphe_st = graphe[:-3] + f",subtitles='{chemin_ass}'[v]"
            tentatives.append(("visuel réel cadré + mouvement + sous-titres",
                               args_segment(graphe_st)))
        tentatives.append(("visuel réel cadré + mouvement (SRT fourni)",
                           args_segment(graphe)))
        # Repli minimal : même cadrage intelligent, aucun filtre
        # exotique (jamais de crop aveugle de document, même en repli).
        caps_min = {k: False for k in caps}
        tentatives.append(("visuel réel cadré fixe minimal",
                           args_segment(cadrage.graphe_cadrage(
                               media, largeur, hauteur, duree, i,
                               caps_min, analyse_cadrage))))
        erreurs = []
        for nom_tentative, args in tentatives:
            proc = await asyncio.create_subprocess_exec(
                *args, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE)
            _, err = await proc.communicate()
            if proc.returncode != 0 or not seg.exists():
                erreurs.append(f"{nom_tentative} : "
                               + err.decode(errors="ignore")[-800:])
                continue
            # Segment avec voix : audible exigé. Sans voix (repli
            # musique seule), l'audibilité est exigée sur le film
            # final normalisé, pas sur ce segment intermédiaire muet.
            controle = inspecter_video(
                ffmpeg, seg, largeur, hauteur,
                exiger_audio_audible=bool(info_voix["ok"]))
            if controle["ok"]:
                if "SRT" in nom_tentative or "minimal" in nom_tentative:
                    replis.append(f"scène {i + 1} : {nom_tentative}")
                    sous_titres_brules = False
                break
            erreurs.append(f"{nom_tentative} : QC refusé ("
                           + " ; ".join(controle["problemes"]) + ")")
        else:
            raise ErreurStudio(
                f"La scène {i + 1} n'a pas pu être montée avec son visuel "
                "réel. Envoie le détail technique ci-dessous : il contient "
                "l'erreur exacte de ton Mac.",
                detail_technique="\n\n".join(erreurs))
        segments.append(seg)

    # Assemblage par segments (mémoire Mac Intel préservée), puis
    # musique originale synthétisée duckée sous la voix + whoosh sobres.
    liste = sortie_dir / "liste.txt"
    liste.write_text("".join(f"file '{s.name}'\n" for s in segments),
                     encoding="utf-8")
    brut = sortie_dir / "brut.mp4"
    proc = await asyncio.create_subprocess_exec(
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", str(liste),
        "-c", "copy", str(brut),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    _, err = await proc.communicate()
    if proc.returncode != 0 or not brut.exists():
        proc = await asyncio.create_subprocess_exec(
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "concat", "-safe", "0", "-i", str(liste),
            *_params_codec(codec), "-pix_fmt", "yuv420p",
            *params_audio_final(), str(brut),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        _, err2 = await proc.communicate()
        if proc.returncode != 0 or not brut.exists():
            raise ErreurStudio(
                "Assemblage vidéo échoué sur ton Mac. Envoie le détail "
                "technique ci-dessous.",
                detail_technique=(err.decode(errors="ignore")[-1000:]
                                  + "\n" + err2.decode(errors="ignore")[-1000:]))
    duree_totale = round(sum(durees_reelles), 2)
    film = sortie_dir / "video.mp4"
    transitions, cumul = [], 0.0
    for d in durees_reelles[:-1]:
        cumul += d
        transitions.append(round(cumul, 2))
    sfx_filtres, sfx_labels = [], []
    for k, instant in enumerate(transitions[:24]):
        sfx_filtres.append(
            f"[2:a]atrim=0:0.6,asetpts=PTS-STARTPTS,highpass=f=500,"
            f"lowpass=f=3400,volume=0.06,afade=t=in:st=0:d=0.2,"
            f"afade=t=out:st=0.35:d=0.25,"
            f"adelay={int(instant*1000)}|{int(instant*1000)}[sfx{k}]")
        sfx_labels.append(f"[sfx{k}]")
    # Voix : highpass + de-essing léger si le filtre existe sur ce
    # ffmpeg (son absence faisait échouer tout le mix en silence,
    # puis le brut mono sans faststart était livré tel quel).
    chaine_voix = "highpass=f=70" + (",deesser=i=0.4"
                                     if caps.get("deesser") else "") \
        + ",aresample=44100"
    if caps.get("sidechaincompress"):
        filtre_mix = (f"[0:a]{chaine_voix},asplit=2[voix_sc][voix_mix];"
                      "[1:a]volume=0.14[nappe];"
                      "[nappe][voix_sc]sidechaincompress=threshold=0.02:"
                      "ratio=8:attack=80:release=600[duck];"
                      + (";".join(sfx_filtres) + ";" if sfx_filtres else "")
                      + "[duck][voix_mix]" + "".join(sfx_labels)
                      + f"amix=inputs={2 + len(sfx_labels)}:duration=first:"
                        "normalize=0[amixout]")
    else:
        filtre_mix = (f"[0:a]{chaine_voix}[voixn];"
                      "[1:a]volume=0.07[nappe];"
                      + (";".join(sfx_filtres) + ";" if sfx_filtres else "")
                      + "[voixn][nappe]" + "".join(sfx_labels)
                      + f"amix=inputs={2 + len(sfx_labels)}:duration=first:"
                        "normalize=0[amixout]")
    # Normalisation du MIX FINAL entier (-16 LUFS) : voix audible au
    # niveau plateforme, et musique seule clairement audible si la
    # voix est absente (avant : nappe à ~-38 dB, perçue comme muette).
    normalisation, note_norm = filtre_normalisation(caps)
    if note_norm:
        replis.append(note_norm)
    filtre_mix += f";[amixout]{normalisation}[aout]"
    proc = await asyncio.create_subprocess_exec(
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(brut),
        "-f", "lavfi", "-i",
        f"aevalsrc='0.09*sin(2*PI*110*t)+0.06*sin(2*PI*164.81*t)+"
        f"0.045*sin(2*PI*220*t)+0.03*sin(2*PI*277.18*t)':s=44100:d={duree_totale}",
        "-f", "lavfi", "-i",
        f"anoisesrc=color=pink:sample_rate=44100:duration={duree_totale}",
        "-filter_complex", filtre_mix,
        "-map", "0:v", "-map", "[aout]", "-c:v", "copy",
        *params_audio_final(), "-t", str(duree_totale),
        "-movflags", "+faststart", str(film),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    _, err = await proc.communicate()
    musique_ok = proc.returncode == 0 and film.exists()
    if not musique_ok:
        # Repli : normaliser le brut (loudnorm + AAC stéréo 44,1 kHz
        # + faststart) au lieu de le renommer tel quel — l'ancien
        # renommage livrait un fichier mono, non normalisé, moov en
        # fin de fichier, que le lecteur web peinait à démarrer.
        replis.append("musique/SFX non mixés sur ce ffmpeg : voix "
                      "normalisée et image conservées")
        proc = await asyncio.create_subprocess_exec(
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(brut), "-map", "0:v", "-map", "0:a",
            "-c:v", "copy", "-af", normalisation,
            *params_audio_final(), "-t", str(duree_totale),
            "-movflags", "+faststart", str(film),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        await proc.communicate()
        if proc.returncode != 0 or not film.exists():
            replis.append("normalisation finale impossible : fichier "
                          "brut conservé tel quel (niveau et "
                          "faststart non garantis)")
            brut.replace(film)
    controle = inspecter_video(
        ffmpeg, film, largeur, hauteur,
        duree_cible_secondes=duree_cible_s)
    if not controle["ok"]:
        raise ErreurStudio(
            "Contrôle qualité refusé, la vidéo n'est pas présentée "
            "comme prête : " + " ; ".join(controle["problemes"])
            + ". Réessaie la production : le débit de la voix vient "
              "d'être calibré sur cette mesure.",
            statut="qc_refuse", http_status=422)
    return await _finaliser_video(
        item_id, film, largeur, hauteur, controle, caps, codec, scenes,
        assignes, voix_infos, replis, durees_reelles=durees_reelles,
        sous_titres_brules=sous_titres_brules, musique_ok=musique_ok,
        cadrages=cadrages, composition_visuels=visuels.get("composition"),
        verification_sujet=verification)


async def _finaliser_video(item_id, film, largeur, hauteur, controle, caps,
                           codec, scenes, assignes, voix_infos, replis,
                           durees_reelles=None, sous_titres_brules=True,
                           musique_ok=True, moteur="interne_v614",
                           cadrages=None, composition_visuels=None,
                           verification_sujet=None):
    sortie_dir = Path(film).parent
    durees_reelles = durees_reelles or [float(s.get("duree") or 8)
                                        for s in scenes]
    # SRT propre, une seule couche, aucun nom de source.
    srt, t = [], 0.0
    for i, scene in enumerate(scenes):
        d = durees_reelles[i] if i < len(durees_reelles) else scene["duree"]
        def horloge(s):
            return (f"{int(s // 3600):02d}:{int(s % 3600 // 60):02d}:"
                    f"{int(s % 60):02d},{int((s % 1) * 1000):03d}")
        srt.append(f"{i + 1}\n{horloge(t)} --> {horloge(t + d)}\n"
                   f"{scene['texte']}\n")
        t += d
    (sortie_dir / "video.srt").write_text("\n".join(srt), encoding="utf-8")
    (sortie_dir / "video.ass").write_text(
        _ass_sous_titres(scenes, durees_reelles, largeur, hauteur),
        encoding="utf-8")
    # Crédits médias : chaque visuel, sa licence, son attribution.
    credits = []
    for i, media in enumerate(assignes or []):
        credits.append({"scene": i + 1, "source": media.get("source"),
                        "type": media.get("type"), "titre": media.get("titre"),
                        "licence": media.get("licence"),
                        "licence_url": media.get("licence_url"),
                        "auteur": media.get("auteur"),
                        "page": media.get("page"),
                        "attribution": media.get("attribution")})
    (sortie_dir / "credits.md").write_text(
        "Crédits et licences des visuels\n\n" + "\n".join(
            f"Scène {c['scene']} : {c['attribution']} · licence "
            f"{c['licence']} · {c['page'] or c['source']}" for c in credits)
        + "\n\nMusique et effets : synthétisés localement, originaux.\n"
          "Voix : voir QC. Contenu généré avec IA.\n",
        encoding="utf-8")
    # Miniature DESIGNER : vraie image du film + titre court lisible.
    miniature = sortie_dir / "miniature.jpg"
    ffmpeg = trouver_ffmpeg()
    brut_min = sortie_dir / "miniature-brut.jpg"
    proc = await asyncio.create_subprocess_exec(
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-ss", "1.2", "-i", str(film), "-frames:v", "1",
        "-q:v", "3", str(brut_min),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    await proc.communicate()
    etat_tmp = charger()
    item_tmp = _trouver(etat_tmp, item_id)
    titre_min = item_tmp["script"]["titre"]
    sujet_script_tmp = (item_tmp["script"].get("sujet_verrouille")
                        or item_tmp["script"].get("sujet_propre"))
    exiger_videos_uniquement = bool(
        item_tmp["script"].get("exiger_videos_uniquement")
        or _demande_videos_sans_photos(sujet_script_tmp,
                                       item_tmp.get("sujet")))
    composition_finale = {
        **(composition_visuels or {}),
        **composition_qc(
            assignes,
            exiger_videos_uniquement=exiger_videos_uniquement)}
    if brut_min.exists():
        try:
            from PIL import Image, ImageDraw, ImageFont
            img = Image.open(brut_min).convert("RGB")
            img = img.resize((largeur, hauteur))
            d = ImageDraw.Draw(img, "RGBA")
            d.rectangle([0, hauteur - int(hauteur * 0.30), largeur, hauteur],
                        fill=(3, 2, 16, 185))
            d.rectangle([0, hauteur - int(hauteur * 0.30), largeur,
                         hauteur - int(hauteur * 0.30) + 8],
                        fill=(25, 242, 230, 255))
            police_path = _police() or ""
            def fonte(taille):
                try:
                    return ImageFont.truetype(police_path, taille)
                except Exception:
                    return ImageFont.load_default()
            taille = 84 if hauteur > largeur else 72
            mots, lignes, ligne = titre_min.split(), [], ""
            for mot in mots:
                essai = (ligne + " " + mot).strip()
                if d.textlength(essai, font=fonte(taille)) > largeur - 140 and ligne:
                    lignes.append(ligne); ligne = mot
                else:
                    ligne = essai
            if ligne:
                lignes.append(ligne)
            y = hauteur - int(hauteur * 0.30) + 44
            for ligne in lignes[:3]:
                d.text((70, y), ligne, font=fonte(taille),
                       fill=(255, 255, 255, 255))
                y += taille + 18
            img.save(miniature, quality=92)
        except Exception:
            shutil.copyfile(brut_min, miniature)
    taille = Path(film).stat().st_size
    voix_ok = bool(voix_infos and all(v["ok"] for v in voix_infos))
    voix_publiable = bool(voix_infos and all(v.get("publiable")
                                             for v in voix_infos))
    qc = {"fichier_present": True, "taille_octets": taille,
          "format": f"{largeur}x{hauteur}",
          "duree_secondes": round(sum(durees_reelles), 1),
          "duree_reelle": controle["duree_reelle"],
          "duree_cible_secondes": controle.get("duree_cible_secondes"),
          "duree_ecart_pct": controle.get("duree_ecart_pct"),
          "duree_conforme": controle.get("duree_conforme"),
          "composition_visuels": composition_finale,
          "verification_sujet": verification_sujet or {},
          "debit_voix_mesure_mots_min": (
              voix_infos[0].get("debit_mesure_mots_min")
              if voix_infos else None),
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
          "visuels_reels": len(assignes or []),
          "scenes": len(scenes),
          "types_visuels": sorted({m.get("type") for m in (assignes or [])}),
          "sources_visuels": sorted({m.get("source") for m in (assignes or [])}),
          "licences_journalisees": len(credits),
          "credits": credits,
          "moteur": moteur, "codec": codec,
          "capacites_ffmpeg": {k: caps.get(k) for k in
                               ("version", "libx264", "mpeg4", "zoompan",
                                "subtitles", "drawtext", "micro_rendu_ok")},
          "replis": replis, "sous_titres_srt": True,
          "sous_titres_brules": sous_titres_brules,
          "miniature": miniature.exists(), "original": True,
          "musique": ("originale synthétisée localement, duckée sous la voix"
                      if musique_ok else "non mixée sur ce ffmpeg"),
          "audio": (voix_infos[0]["moteur"] if voix_ok else
                    "voix locale absente sur cette machine : installer "
                    "Piper fr_FR-siwis-medium ou utiliser macOS say"),
          "voix_ok": voix_ok, "voix_publiable": voix_publiable,
          "cadrages": cadrages or [],
          "qc_cadrage": cadrage.qc_cadrage(cadrages or []),
          "droits_medias": "visuels réels licenciés, crédits en description",
          "ok": bool(controle["ok"] and miniature.exists()
                     and composition_finale["ok"]
                     and len(assignes or []) >= 1
                     and voix_ok and voix_publiable
                     and cadrage.qc_cadrage(cadrages or [])["ok"])}
    if not qc["ok"]:
        # QC bloquant de bout en bout : ne jamais enregistrer une
        # vidéo « en validation » dont le QC est en échec (voix
        # absente/non publiable, photos > 20 %, miniature absente).
        raisons = list(controle.get("problemes") or [])
        if not voix_ok:
            raisons.append("narration absente ou inaudible sur "
                           "au moins une scène")
        elif not voix_publiable:
            raisons.append("voix non publiable (licence) : installe "
                           "une voix publiable dans 🎙 Voix")
        comp = composition_finale
        if not comp["ok"]:
            raisons.append(comp["probleme"])
        if not miniature.exists():
            raisons.append("miniature absente")
        raisons.extend(cadrage.qc_cadrage(cadrages or [])["problemes"])
        raise ErreurStudio(
            "Contrôle qualité refusé, la vidéo n'est pas présentée "
            "comme prête : " + " ; ".join(raisons),
            statut="qc_refuse", http_status=422)
    etat = charger()
    item = _trouver(etat, item_id)
    # Scènes finales réellement montées (ajustement durée v6.13).
    item["script"]["scenes"] = scenes
    item.pop("erreur_production", None)
    if item.get("statut") == "echec":
        item["statut"] = "en_validation"
    # Crédits + source en description uniquement, jamais à l'écran.
    if credits and "Crédits des visuels" not in item["script"]["description"]:
        item["script"]["description"] += (
            "\n\nCrédits des visuels :\n" + "\n".join(
                f"- {c['attribution']} · {c['licence']}"
                + (f" · {c['page']}" if c.get("page") else "")
                for c in credits))
    credit_voix = (voix_infos[0].get("credit_description")
                   if voix_infos else "")
    if voix_publiable and credit_voix and \
            credit_voix not in item["script"]["description"]:
        item["script"]["description"] += "\n" + credit_voix
    item["credits_medias"] = credits
    item["video"] = {"chemin": str(film), "qc": qc,
                     "srt": str(sortie_dir / "video.srt"),
                     "credits": str(sortie_dir / "credits.md"),
                     "miniature": str(miniature) if miniature.exists() else None,
                     "produit_le": _now().isoformat()}
    # Bibliothèque médias du centre de commande.
    bibliotheque = etat.setdefault("bibliotheque_medias", [])
    for c in credits:
        bibliotheque.append({**c, "item_id": item_id,
                             "titre_video": item["script"]["titre"],
                             "ajoute_le": _now().isoformat()})
    etat["bibliotheque_medias"] = bibliotheque[-500:]
    etat["credits_medias"] = (etat.get("credits_medias") or [])[-500:] + credits
    _activite(etat, f"producteur_{item['plateforme']}", "vidéo prête v6",
              f"{taille // 1024} Ko · {len(assignes or [])} visuels réels")
    _journal(etat, "video_produite",
             f"{item['script']['titre']} · {len(assignes or [])} visuels "
             f"réels licenciés · {qc['duree_secondes']} s",
             item["plateforme"], item_id)
    sauver(etat)
    # Nettoyage des intermédiaires : segments/voix/brut ne doivent pas
    # saturer le Mac de Wallas (film, miniature, SRT, crédits conservés).
    for motif in ("seg_*.mp4", "voix_*.wav", "sous_titres_*.ass",
                  "brut.mp4", "liste.txt"):
        for fichier in sortie_dir.glob(motif):
            try:
                fichier.unlink()
            except OSError:
                pass
    return item


async def produire_video(item_id: str, transport=None) -> dict:
    """Production avec erreur persistée et lisible dans la page : si ça
    échoue, Wallas voit la cause en français et peut réessayer, au lieu
    d'un fichier audio seul présenté comme prêt."""
    try:
        return await _produire_video_interne(item_id, transport=transport)
    except Exception as exc:
        message = _masquer(str(exc))[:500] or "Production vidéo échouée."
        try:
            etat = charger()
            item = _trouver(etat, item_id)
            item["statut"] = "echec"
            item["video"] = None
            item["erreur_production"] = {
                "message": message, "date": _now().isoformat(),
                "detail_technique": _masquer(
                    getattr(exc, "detail_technique", ""))[:4000]}
            _journal(etat, "video_echec", message,
                     item.get("plateforme", ""), item_id)
            sauver(etat)
        except Exception:
            pass
        if isinstance(exc, ErreurStudio):
            raise
        raise ErreurStudio("Production vidéo échouée : " + message)



def regler_moteur_video(moteur: str, duree_tiktok=None, duree_youtube=None,
                        format_video=None) -> dict:
    if moteur not in ("interne", "moneyprinter"):
        raise ErreurStudio("Moteur inconnu : interne ou moneyprinter.")
    etat = charger()
    etat["reglages"]["moteur_video"] = moteur
    durees = dict(etat["reglages"].get("durees_videos") or {})
    if duree_tiktok is not None:
        durees["tiktok"] = duree_cible("tiktok", duree_tiktok)
    if duree_youtube is not None:
        durees["youtube"] = duree_cible("youtube", duree_youtube)
    etat["reglages"]["durees_videos"] = durees
    if format_video in ("vertical", "horizontal"):
        etat["reglages"]["format_video"] = format_video
    _journal(etat, "moteur_video",
             f"moteur {moteur} · durées {durees} · format "
             f"{etat['reglages'].get('format_video')}")
    sauver(etat)
    return etat["reglages"]


async def produire_versions(item_id: str, transport=None) -> dict:
    """Plusieurs versions du même contenu : 9:16 et 16:9, chacune
    produite et QC séparément, descriptions adaptées par plateforme."""
    etat = charger()
    item = _trouver(etat, item_id)
    versions = {}
    for format_video in ("vertical", "horizontal"):
        if item.get("format_video") == format_video and qc_ok(item):
            versions[format_video] = item
            continue
        clone_script = json.loads(json.dumps(item["script"]))
        clone = ajouter(clone_script, item["sujet"] + f" [{format_video}]",
                        item["plateforme"], source=item.get("source"),
                        format_video=format_video)
        if clone.get("doublon_evite") and qc_ok(clone):
            versions[format_video] = clone
            continue
        versions[format_video] = await produire_video(
            clone["id"], transport=transport)
    return {"versions": versions,
            "formats": {"vertical": "1080x1920 (9:16 TikTok/Reels/Shorts)",
                        "horizontal": "1920x1080 (16:9 YouTube)"}}


def descriptions_plateformes(item: dict) -> dict:
    """Descriptions adaptées TikTok / Instagram Reels / Facebook /
    YouTube Shorts, crédits et étiquette IA inclus, jamais de source
    de presse en accroche."""
    script = item["script"]
    titre = script["titre"]
    tags = " ".join(script.get("hashtags") or [])
    credits = ""
    if item.get("credits_medias"):
        credits = "\nCrédits visuels : " + " · ".join(
            f"{c.get('attribution')} ({c.get('licence')})"
            for c in item["credits_medias"][:6])
    ia = "\nContenu généré avec IA."
    return {
        "tiktok": f"{titre}\n{tags}{ia}"[:2200],
        "instagram": f"{titre}\n\n{script.get('accroche','')}\n{tags} "
                     f"#reels{ia}{credits}"[:2200],
        "facebook": f"{titre}\n\n{script.get('description','')}{ia}"
                    f"{credits}"[:5000],
        "youtube": f"{titre}\n\n{script.get('description','')}\n{tags} "
                   f"#shorts{ia}"[:5000],
    }


# ——— File, validation, pilote automatique, pause ———

def _trouver(etat, item_id):
    for item in etat["file"]:
        if item.get("id") == item_id:
            return item
    raise ErreurStudio("Vidéo introuvable.", http_status=404)


def ajouter(script, sujet, plateforme, source=None, format_video=None):
    if plateforme not in ("tiktok", "youtube"):
        raise ErreurStudio("Plateforme inconnue.")
    script = dict(script)
    sujet_script = script.get("sujet_verrouille") or script.get("sujet_propre")
    script["exiger_videos_uniquement"] = bool(
        script.get("exiger_videos_uniquement")
        or _demande_videos_sans_photos(sujet_script, sujet))
    etat = charger()
    cle = hashlib.sha256(
        f"{plateforme}|{_sans_accents(sujet)}|"
        f"{_sans_accents(script.get('titre', ''))}".encode()).hexdigest()[:24]
    for item in etat["file"]:
        if item.get("cle") == cle and item.get("statut") not in ("rejete", "echec"):
            return {**item, "doublon_evite": True}
    pilote = bool(etat["reglages"].get("pilote_automatique"))
    item = {"id": uuid.uuid4().hex[:12], "cle": cle, "plateforme": plateforme,
            "sujet": str(sujet)[:200], "script": script, "source": source or {},
            "format_video": format_video or script.get("format_video")
                            or etat["reglages"].get("format_video", "vertical"),
            "statut": "en_validation",
            "cree_le": _now().isoformat(), "video": None, "publication": None,
            "vues": None, "vues_maj_le": None, "revenus": None}
    etat["file"].append(item)
    etat["file"] = etat["file"][-200:]
    _journal(etat, "video_en_file",
             f"{plateforme} : {script.get('titre', '')} "
             f"({'pilote automatique' if pilote else 'validation requise'})",
             plateforme, item["id"])
    sauver(etat)
    return item


def valider(item_id):
    etat = charger()
    item = _trouver(etat, item_id)
    if item["statut"] == "publie":
        raise ErreurStudio("Déjà publiée.")
    if item.get("video") and not qc_ok(item):
        raise ErreurStudio(
            "Impossible de valider : le contrôle qualité de cette vidéo "
            "est en échec (pas de piste vidéo ou d'image visible). "
            "Réessaie la production.", statut="qc_echec", http_status=409)
    if item["statut"] == "echec":
        raise ErreurStudio(
            "Impossible de valider une production en échec : réessaie "
            "d'abord la production.", statut="qc_echec", http_status=409)
    item["statut"] = "pret_a_publier"
    _journal(etat, "video_validee", item["script"]["titre"],
             item["plateforme"], item_id)
    sauver(etat)
    return item


def rejeter(item_id):
    etat = charger()
    item = _trouver(etat, item_id)
    if item["statut"] == "publie":
        raise ErreurStudio("Déjà publiée.")
    item["statut"] = "rejete"
    _journal(etat, "video_rejetee", item["script"]["titre"],
             item["plateforme"], item_id)
    sauver(etat)
    return item


def regler_pilote(actif, confirmation):
    if actif and confirmation is not True:
        raise ErreurStudio("Confirmation explicite requise pour le pilote "
                           "automatique.")
    etat = charger()
    etat["reglages"]["pilote_automatique"] = bool(actif)
    _journal(etat, "pilote_automatique",
             "activé par Wallas" if actif else "désactivé par Wallas")
    sauver(etat)
    return etat["reglages"]


def pause_urgence(actif):
    etat = charger()
    etat["reglages"]["pause_urgence"] = bool(actif)
    _journal(etat, "pause_urgence",
             "PAUSE : publications bloquées" if actif else "pause levée")
    sauver(etat)
    return etat["reglages"]


# ——— Publication API officielles ———

async def _publier_tiktok(video: Path, legende: str, mode: str = "brouillon") -> dict:
    jeton = await _jeton_frais("tiktok")
    headers = {"Authorization": f"Bearer {jeton}",
               "Content-Type": "application/json; charset=UTF-8"}
    async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=30)) as c:
        info = await c.post(
            "https://open.tiktokapis.com/v2/post/publish/creator_info/query/",
            headers=headers, json={})
        if info.status_code >= 400:
            raise ErreurStudio(f"TikTok HTTP {info.status_code}: "
                               f"{_masquer(info.text[:300])}")
        options = ((info.json().get("data") or {})
                   .get("privacy_level_options") or [])
        if mode != "direct":
            taille0 = video.stat().st_size
            chunk0 = min(taille0, 10 * 1024 * 1024) if taille0 > 64 * 1024 * 1024 else taille0
            total0 = (taille0 + chunk0 - 1) // chunk0
            r0 = await c.post(
                "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/",
                headers=headers,
                json={"source_info": {"source": "FILE_UPLOAD",
                                      "video_size": taille0,
                                      "chunk_size": chunk0,
                                      "total_chunk_count": total0}})
            if r0.status_code >= 400:
                raise ErreurStudio(f"TikTok brouillon HTTP {r0.status_code}: "
                                   f"{_masquer(r0.text[:300])}")
            d0 = r0.json().get("data") or {}
            url0, pid0 = d0.get("upload_url"), d0.get("publish_id")
            if not url0 or not pid0:
                raise ErreurStudio("Réponse TikTok brouillon invalide.")
            with video.open("rb") as f:
                start = 0
                while True:
                    bloc = f.read(chunk0)
                    if not bloc:
                        break
                    ur = await c.put(url0, content=bloc, headers={
                        "Content-Type": "video/mp4",
                        "Content-Length": str(len(bloc)),
                        "Content-Range": f"bytes {start}-{start + len(bloc) - 1}/{taille0}"})
                    if ur.status_code not in (200, 201, 206):
                        raise ErreurStudio(f"Transfert TikTok HTTP {ur.status_code}")
                    start += len(bloc)
            return {"platform": "tiktok", "publish_id": pid0,
                    "status": "brouillon_inbox",
                    "note": "Brouillon dans ton inbox TikTok : ouvre la "
                            "notification et publie en 1 tap."}
        privacy = "PUBLIC_TO_EVERYONE" if "PUBLIC_TO_EVERYONE" in options \
            else (options[0] if options else None)
        if not privacy:
            raise ErreurStudio("TikTok n'a renvoyé aucune option de "
                               "confidentialité.")
        taille = video.stat().st_size
        chunk = min(taille, 10 * 1024 * 1024) if taille > 64 * 1024 * 1024 \
            else taille
        total = (taille + chunk - 1) // chunk
        r = await c.post(
            "https://open.tiktokapis.com/v2/post/publish/video/init/",
            headers=headers,
            json={"post_info": {"title": legende[:2200],
                                "privacy_level": privacy,
                                "disable_comment": False,
                                "disable_duet": False,
                                "disable_stitch": False,
                                "brand_content_toggle": False,
                                "is_aigc": True},
                  "source_info": {"source": "FILE_UPLOAD",
                                  "video_size": taille, "chunk_size": chunk,
                                  "total_chunk_count": total}})
        if r.status_code >= 400:
            raise ErreurStudio(f"TikTok init HTTP {r.status_code}: "
                               f"{_masquer(r.text[:300])}")
        data = r.json().get("data") or {}
        upload_url, publish_id = data.get("upload_url"), data.get("publish_id")
        if not upload_url or not publish_id:
            raise ErreurStudio("Réponse TikTok invalide.")
        with video.open("rb") as f:
            start = 0
            while True:
                bloc = f.read(chunk)
                if not bloc:
                    break
                ur = await c.put(upload_url, content=bloc, headers={
                    "Content-Type": "video/mp4",
                    "Content-Length": str(len(bloc)),
                    "Content-Range": f"bytes {start}-{start + len(bloc) - 1}/{taille}"})
                if ur.status_code not in (200, 201, 206):
                    raise ErreurStudio(f"Transfert TikTok HTTP {ur.status_code}")
                start += len(bloc)
    return {"platform": "tiktok", "publish_id": publish_id,
            "status": "processing", "privacy": privacy, "mode": "direct"}


async def _publier_youtube(video: Path, titre: str, description: str,
                           miniature: Path | None = None,
                           srt: Path | None = None,
                           publier_le: str | None = None) -> dict:
    jeton = await _jeton_frais("youtube")
    taille = video.stat().st_size
    headers = {"Authorization": f"Bearer {jeton}",
               "Content-Type": "application/json; charset=UTF-8",
               "X-Upload-Content-Type": "video/mp4",
               "X-Upload-Content-Length": str(taille)}
    async with httpx.AsyncClient(timeout=httpx.Timeout(600, connect=30),
                                 follow_redirects=True) as c:
        init = await c.post(
            "https://www.googleapis.com/upload/youtube/v3/videos"
            "?uploadType=resumable&part=snippet,status",
            headers=headers,
            json={"snippet": {"title": titre[:100],
                              "description": description[:5000],
                              "categoryId": "22"},
                  "status": ({"privacyStatus": "private",
                              "publishAt": publier_le} if publier_le
                             else {"privacyStatus": "public"})})
        if init.status_code >= 400:
            raise ErreurStudio(f"YouTube init HTTP {init.status_code}: "
                               f"{_masquer(init.text[:300])}")
        upload_url = init.headers.get("Location")
        if not upload_url:
            raise ErreurStudio("YouTube n'a pas fourni l'URL de transfert.")

        async def blocs():
            with video.open("rb") as f:
                while True:
                    bloc = f.read(1024 * 1024)
                    if not bloc:
                        break
                    yield bloc

        r = await c.put(upload_url, content=blocs(), headers={
            "Content-Type": "video/mp4", "Content-Length": str(taille)})
        if r.status_code >= 400:
            raise ErreurStudio(f"YouTube upload HTTP {r.status_code}: "
                               f"{_masquer(r.text[:300])}")
        video_id = str(r.json().get("id") or "")
        extras = {}
        if video_id and miniature and miniature.exists():
            try:
                mr = await c.post(
                    "https://www.googleapis.com/upload/youtube/v3/thumbnails/set",
                    params={"videoId": video_id},
                    headers={"Authorization": f"Bearer {jeton}",
                             "Content-Type": "image/jpeg"},
                    content=miniature.read_bytes())
                extras["miniature"] = mr.status_code < 400
            except Exception:
                extras["miniature"] = False
        if video_id and srt and srt.exists():
            try:
                meta = {"snippet": {"videoId": video_id, "language": "fr",
                                    "name": "Français (STUDIO-IA)",
                                    "isDraft": False}}
                boundary = "studioia" + uuid.uuid4().hex
                corps = (f"--{boundary}\r\nContent-Type: application/json; "
                         f"charset=UTF-8\r\n\r\n{json.dumps(meta)}\r\n"
                         f"--{boundary}\r\nContent-Type: application/octet-stream"
                         f"\r\n\r\n").encode() + srt.read_bytes() + \
                        f"\r\n--{boundary}--".encode()
                cr = await c.post(
                    "https://www.googleapis.com/upload/youtube/v3/captions",
                    params={"part": "snippet", "uploadType": "multipart"},
                    headers={"Authorization": f"Bearer {jeton}",
                             "Content-Type": f"multipart/related; boundary={boundary}"},
                    content=corps)
                extras["sous_titres"] = cr.status_code < 400
            except Exception:
                extras["sous_titres"] = False
    return {"platform": "youtube", "video_id": video_id or None, "extras": extras,
            "status": "uploaded",
            "url": f"https://www.youtube.com/watch?v={video_id}"
                   if video_id else ""}


async def publier(item_id: str) -> dict:
    etat = charger()
    item = _trouver(etat, item_id)
    if etat["reglages"].get("pause_urgence"):
        raise ErreurStudio("Pause d'urgence active : aucune publication.",
                           statut="pause", http_status=409)
    if item["statut"] == "publie":
        raise ErreurStudio("Déjà publiée : anti-double-publication.",
                           statut="deja_publie", http_status=409)
    if item["statut"] == "publication_en_cours":
        raise ErreurStudio("Publication déjà en cours.", statut="en_cours",
                           http_status=409)
    pilote = bool(etat["reglages"].get("pilote_automatique"))
    if item["statut"] not in ("pret_a_publier", "valide") and not pilote:
        raise ErreurStudio("En attente de validation : valide-la ou active "
                           "le pilote automatique.",
                           statut="validation_requise", http_status=409)
    if not item.get("video") or not Path(item["video"]["chemin"]).exists():
        raise ErreurStudio("Vidéo pas encore produite.",
                           statut="video_absente", http_status=409)
    if not qc_ok(item):
        raise ErreurStudio(
            "Publication bloquée : le contrôle qualité est en échec "
            "(pas de piste vidéo ou d'image visible). Réessaie la "
            "production.", statut="qc_echec", http_status=409)
    plateforme = item["plateforme"]
    _verifier_quota(etat, plateforme)
    configure = (bool(_jeton(_tiktok_cfg()["jeton"]))
                 if plateforme == "tiktok"
                 else comptes_connectes()[plateforme]["configured"])
    if not configure:
        raise ErreurStudio(f"Compte {plateforme} non connecté : suis le "
                           "guide OAuth dans la page (jamais ton mot de passe).",
                           statut="not_configured", http_status=409)
    item["statut"] = "publication_en_cours"
    _activite(etat, f"producteur_{plateforme}", "publication",
              item["script"]["titre"])
    sauver(etat)
    video = Path(item["video"]["chemin"])
    script = item["script"]
    legende = (f"{script['titre']} " + " ".join(script["hashtags"])
               + texte_affiliation())[:2200]
    try:
        if plateforme == "tiktok":
            mode_tt = etat["reglages"].get("tiktok_mode", "brouillon")
            resultat = await _publier_tiktok(video, legende, mode_tt)
        else:
            resultat = await _publier_youtube(
                video, script["titre"],
                script["description"] + texte_affiliation() + "\n"
                + " ".join(script["hashtags"]),
                Path(item["video"]["miniature"]) if item["video"].get("miniature") else None,
                Path(item["video"]["srt"]) if item["video"].get("srt") else None,
                publier_le=(prochaine_execution("youtube")
                            if etat["reglages"].get("youtube_programme")
                            else None))
    except Exception as exc:
        etat = charger()
        item = _trouver(etat, item_id)
        item["statut"] = "echec"
        item["erreur"] = _masquer(str(exc))[:400]
        _journal(etat, "publication_echec", item["erreur"], plateforme, item_id)
        sauver(etat)
        raise
    etat = charger()
    item = _trouver(etat, item_id)
    item["statut"] = "publie"
    if plateforme == "tiktok":
        _enregistrer_quota(etat, "tiktok",
                           "direct" if resultat.get("mode") == "direct"
                           else "brouillon")
    else:
        _enregistrer_quota(etat, "youtube", "upload")
        unites = (50 if (resultat.get("extras") or {}).get("miniature") else 0) + \
                 (400 if (resultat.get("extras") or {}).get("sous_titres") else 0)
        if unites:
            _enregistrer_quota(etat, "youtube", "unites", unites)
    item["publication"] = {**resultat, "publie_le": _now().isoformat()}
    _activite(etat, f"producteur_{plateforme}", "publié", script["titre"])
    _journal(etat, "video_publiee", script["titre"], plateforme, item_id)
    sauver(etat)
    return item


_META_GRAPH = "https://graph.facebook.com/v27.0"


def _erreur_meta(plateforme: str, reponse) -> ErreurStudio:
    detail = ""
    try:
        erreur = (reponse.json() or {}).get("error") or {}
        detail = str(erreur.get("message") or "")
    except Exception:
        detail = reponse.text[:300]
    return ErreurStudio(
        f"{plateforme} a refusé l'envoi (HTTP {reponse.status_code}) : "
        f"{_masquer(detail)[:320]} Vérifie le jeton, les permissions "
        "approuvées et l'ID dans « Mes clés API », puis teste la connexion.",
        statut="meta_refus", http_status=502)


async def _publier_instagram(video_url: str, legende: str,
                             transport=None, delai_poll: float = 5.0,
                             essais_poll: int = 36) -> dict:
    jeton, ig_id = _jeton("instagram"), _jeton("instagram_user_id")
    if not jeton or not ig_id:
        raise ErreurStudio(
            "Instagram non connecté : dans « Mes clés API », colle le "
            "jeton Meta et l'ID du compte Instagram professionnel, "
            "enregistre, puis teste.", statut="not_configured",
            http_status=409)
    if not str(video_url or "").startswith("https://") or \
            any(x in video_url for x in ("127.0.0.1", "localhost")):
        raise ErreurStudio(
            "Instagram exige une URL publique HTTPS de la vidéo : Meta "
            "doit pouvoir la télécharger. Héberge temporairement le MP4 "
            "sur ton site ou ton stockage, colle son URL publique dans "
            "la carte vidéo, puis relance. Aucun faux envoi n'a été fait.",
            statut="url_publique_requise", http_status=409)
    headers = {"Authorization": f"Bearer {jeton}"}
    async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=30),
                                 transport=transport) as c:
        creation = await c.post(
            f"{_META_GRAPH}/{ig_id}/media", headers=headers,
            data={"media_type": "REELS", "video_url": video_url,
                  "caption": legende[:2200], "share_to_feed": "true"})
        if creation.status_code >= 400:
            raise _erreur_meta("Instagram", creation)
        container_id = str((creation.json() or {}).get("id") or "")
        if not container_id:
            raise ErreurStudio("Instagram n'a pas renvoyé de conteneur vidéo.")
        statut = ""
        for _ in range(max(1, essais_poll)):
            suivi = await c.get(f"{_META_GRAPH}/{container_id}",
                                headers=headers,
                                params={"fields": "status_code,status"})
            if suivi.status_code >= 400:
                raise _erreur_meta("Instagram", suivi)
            statut = str((suivi.json() or {}).get("status_code") or "")
            if statut == "FINISHED":
                break
            if statut in ("ERROR", "EXPIRED"):
                raise ErreurStudio(
                    f"Instagram n'a pas pu traiter la vidéo ({statut}). "
                    "Vérifie que l'URL publique donne bien un MP4 H.264 "
                    "vertical, puis réessaie.")
            if delai_poll:
                await asyncio.sleep(delai_poll)
        if statut != "FINISHED":
            raise ErreurStudio(
                "Instagram traite encore la vidéo : le conteneur est créé "
                f"({container_id}), mais rien n'est publié. Réessaie plus "
                "tard ; ne recrée pas un doublon sans vérifier ton compte.",
                statut="meta_en_cours", http_status=409)
        publication = await c.post(
            f"{_META_GRAPH}/{ig_id}/media_publish", headers=headers,
            data={"creation_id": container_id})
        if publication.status_code >= 400:
            raise _erreur_meta("Instagram", publication)
        media_id = str((publication.json() or {}).get("id") or "")
    return {"platform": "instagram", "id": media_id, "media_id": media_id,
            "container_id": container_id, "status": "published"}


async def _publier_facebook(video: Path, legende: str,
                            video_url: str = "", transport=None,
                            duree_secondes: float | None = None) -> dict:
    jeton, page_id = _jeton("facebook"), _jeton("facebook_page_id")
    if not jeton or not page_id:
        raise ErreurStudio(
            "Facebook non connecté : dans « Mes clés API », colle le "
            "jeton de ta Page et l'ID de la Page, enregistre, puis teste.",
            statut="not_configured", http_status=409)
    headers = {"Authorization": f"Bearer {jeton}"}
    async with httpx.AsyncClient(timeout=httpx.Timeout(600, connect=30),
                                 transport=transport) as c:
        if duree_secondes is not None and duree_secondes > 90:
            if not str(video_url or "").startswith("https://"):
                raise ErreurStudio(
                    "Cette vidéo dépasse 90 secondes : ce n'est plus un "
                    "Reel Facebook. Colle une URL publique HTTPS pour la "
                    "publier comme vidéo de Page, ou produis une version "
                    "de 90 secondes maximum. Aucun faux envoi n'a été fait.",
                    statut="url_publique_requise", http_status=409)
            r = await c.post(f"{_META_GRAPH}/{page_id}/videos",
                             headers=headers,
                             data={"file_url": video_url,
                                   "description": legende[:5000]})
            if r.status_code >= 400:
                raise _erreur_meta("Facebook", r)
            video_id = str((r.json() or {}).get("id") or "")
            return {"platform": "facebook", "id": video_id,
                    "video_id": video_id,
                    "status": "published", "format": "video_page"}
        debut = await c.post(f"{_META_GRAPH}/{page_id}/video_reels",
                             headers=headers,
                             data={"upload_phase": "start"})
        if debut.status_code >= 400:
            raise _erreur_meta("Facebook", debut)
        data = debut.json() or {}
        video_id = str(data.get("video_id") or "")
        upload_url = str(data.get("upload_url") or "")
        if not video_id or not upload_url:
            raise ErreurStudio("Facebook n'a pas ouvert la session Reel.")
        taille = video.stat().st_size
        if str(video_url or "").startswith("https://"):
            transfert = await c.post(
                upload_url,
                headers={"Authorization": f"OAuth {jeton}",
                         "file_url": video_url})
        else:
            transfert = await c.post(
                upload_url, content=video.read_bytes(),
                headers={"Authorization": f"OAuth {jeton}",
                         "offset": "0", "file_size": str(taille),
                         "Content-Type": "application/octet-stream"})
        if transfert.status_code >= 400:
            raise _erreur_meta("Facebook", transfert)
        fin = await c.post(
            f"{_META_GRAPH}/{page_id}/video_reels", headers=headers,
            data={"upload_phase": "finish", "video_id": video_id,
                  "video_state": "PUBLISHED",
                  "description": legende[:5000]})
        if fin.status_code >= 400:
            raise _erreur_meta("Facebook", fin)
    return {"platform": "facebook", "id": video_id, "video_id": video_id,
            "status": "published", "format": "reel"}


async def publier_meta(item_id: str, plateforme: str,
                       video_url: str = "", transport=None,
                       delai_poll: float = 5.0) -> dict:
    """Publication Instagram/Facebook officielle, anti-double et QC."""
    plateforme = str(plateforme or "").strip().lower()
    if plateforme not in ("instagram", "facebook"):
        raise ErreurStudio("Plateforme Meta inconnue : instagram ou facebook.")
    etat = charger()
    item = _trouver(etat, item_id)
    if etat["reglages"].get("pause_urgence"):
        raise ErreurStudio("Pause d'urgence active : aucune publication.",
                           statut="pause", http_status=409)
    publications = item.setdefault("publications", {})
    if publications.get(plateforme):
        raise ErreurStudio(
            f"Déjà envoyée sur {plateforme} : anti-double-publication.",
            statut="deja_publie", http_status=409)
    pilote = bool(etat["reglages"].get("pilote_automatique"))
    if item["statut"] not in ("pret_a_publier", "valide", "publie") \
            and not pilote:
        raise ErreurStudio(
            "Valide d'abord la vidéo dans la file, puis publie-la sur "
            f"{plateforme}.", statut="validation_requise", http_status=409)
    if not item.get("video") or not Path(item["video"]["chemin"]).exists() \
            or not qc_ok(item):
        raise ErreurStudio(
            "Publication bloquée : vidéo absente ou contrôle qualité en "
            "échec. Réessaie la production.", statut="qc_echec",
            http_status=409)
    legende = descriptions_plateformes(item)[plateforme] + texte_affiliation()
    video = Path(item["video"]["chemin"])
    if plateforme == "instagram":
        resultat = await _publier_instagram(
            video_url, legende, transport=transport,
            delai_poll=delai_poll)
    else:
        resultat = await _publier_facebook(
            video, legende, video_url=video_url, transport=transport,
            duree_secondes=(item.get("script") or {}).get("duree_secondes"))
    etat = charger()
    item = _trouver(etat, item_id)
    item.setdefault("publications", {})[plateforme] = {
        **resultat, "publie_le": _now().isoformat()}
    _journal(etat, "video_publiee_meta",
             f"{plateforme} : {item['script']['titre']}",
             plateforme, item_id)
    sauver(etat)
    return item


# ——— Agent 1 · Cerveau : plan du jour + cycles + planificateur ———

async def cycle(plateforme: str, signaux=None, produire: bool = True,
                duree_secondes=None, format_video=None, sujet_force=None,
                preset_duree=None, style_cinema=None,
                mode_film=False) -> dict:
    style = valider_style(style_cinema, mode_film)
    etat = charger()
    if etat["reglages"].get("pause_urgence"):
        return {"ok": False, "statut": "pause",
                "message": "Pause d'urgence active."}
    _activite(etat, "cerveau", f"plan {plateforme}",
              "veille → script → production → file")
    _activite(etat, "veille", "veille des tendances", plateforme)
    sauver(etat)
    if signaux is None:
        try:
            signaux = await veille_signaux()
        except Exception as exc:
            signaux = []
            etat = charger()
            _journal(etat, "veille_echec", _masquer(str(exc))[:300], plateforme)
            sauver(etat)
    historique = [i.get("sujet", "") for i in charger()["file"]]
    if sujet_force:
        nettoyage = moteur_video.nettoyer_titre(sujet_force)
        choix = {"sujet": nettoyage["sujet"], "source_url": "",
                 "source": nettoyage["source_detectee"],
                 "score_tendance": None, "niche": detecter_niche(sujet_force),
                 "pourquoi": "sujet choisi par Wallas"}
    else:
        choix = choisir_sujet(signaux, historique)
    if choix is None:
        etat = charger()
        _activite(etat, "veille", "aucun sujet retenu",
                  "aucun signal exploitable, rien d'inventé")
        _journal(etat, "aucun_sujet", "Veille sans signal exploitable.",
                 plateforme)
        sauver(etat)
        return {"ok": False, "statut": "aucun_signal",
                "message": "Aucun sujet tendance exploitable dans les "
                           "sources publiques : les agents n'inventent rien."}
    etat = charger()
    _activite(etat, f"scenariste_{plateforme}", "écriture du script",
              choix["sujet"])
    sauver(etat)
    script = await script_ia(choix["sujet"], plateforme,
                             duree_secondes=duree_secondes,
                             source=choix.get("source") or "",
                             preset=preset_duree)
    script.update(style)
    item = ajouter(script, choix["sujet"], plateforme,
                   format_video=format_video,
                   source={"url": choix["source_url"],
                           "moteur": choix["source"],
                           "score_tendance": choix["score_tendance"], "pourquoi": choix.get("pourquoi",""), "niche": choix.get("niche","")})
    if item.get("doublon_evite"):
        return {"ok": True, "statut": "doublon_evite", "item": item}
    if produire:
        try:
            item = await produire_video(item["id"])
        except Exception as exc:
            etat = charger()
            item = _trouver(etat, item["id"])
            _journal(etat, "production_echec", _masquer(str(exc))[:300],
                     plateforme, item["id"])
            sauver(etat)
    etat = charger()
    etat["dernieres_executions"][plateforme] = _now().isoformat()
    etat["plan_du_jour"] = {"date": _now().date().isoformat(),
                            "plateforme": plateforme, "sujet": choix["sujet"],
                            "statut": item["statut"]}
    _activite(etat, "cerveau", "cycle terminé",
              f"{plateforme} : {item['statut']}")
    sauver(etat)
    if etat["reglages"].get("pilote_automatique") \
            and comptes_connectes()[plateforme]["configured"] \
            and qc_ok(item):
        item = await publier(item["id"])
    return {"ok": True, "statut": item["statut"], "item": item, "sujet": choix}


def prochaine_execution(plateforme: str) -> str:
    etat = charger()
    heure = str(etat["reglages"].get("heures", {}).get(plateforme, "18:00"))
    try:
        h, m = (int(x) for x in heure.split(":"))
    except ValueError:
        h, m = 18, 0
    now = datetime.now().astimezone()
    cible = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if cible <= now:
        cible += timedelta(days=1)
    return cible.isoformat()


_PLANIFICATEUR = None


async def _boucle():
    while True:
        try:
            etat = charger()
            if etat["reglages"].get("routines_actives") \
                    and not etat["reglages"].get("pause_urgence"):
                reprendre_echecs()
                aujourd_hui = datetime.now().astimezone().date().isoformat()
                for plateforme in ("tiktok", "youtube"):
                    derniere = str(etat["dernieres_executions"]
                                   .get(plateforme, ""))[:10]
                    heure = str(etat["reglages"].get("heures", {})
                                .get(plateforme, "18:00"))
                    if derniere != aujourd_hui and \
                            datetime.now().astimezone().strftime("%H:%M") >= heure:
                        await cycle(plateforme)
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        await asyncio.sleep(60)


def demarrer_planificateur():
    global _PLANIFICATEUR
    if _PLANIFICATEUR is None or _PLANIFICATEUR.done():
        _PLANIFICATEUR = asyncio.create_task(_boucle())


def arreter_planificateur():
    global _PLANIFICATEUR
    if _PLANIFICATEUR is not None:
        _PLANIFICATEUR.cancel()
        _PLANIFICATEUR = None


# ——— Agent 7 · Analyste : métriques, seuils, vues, rapport ———

def enregistrer_metriques(plateforme, abonnes, vues_30_jours, revenus=None,
                          heures_12_mois=None, vues_shorts_90_jours=None):
    if plateforme not in ("tiktok", "youtube"):
        raise ErreurStudio("Plateforme inconnue.")
    for v in (abonnes, vues_30_jours):
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            raise ErreurStudio("Métriques invalides (entiers >= 0).")
    ligne = {"plateforme": plateforme, "abonnes": abonnes,
             "vues_30_jours": vues_30_jours, "revenus": revenus,
             "heures_12_mois": heures_12_mois,
             "vues_shorts_90_jours": vues_shorts_90_jours,
             "source": "saisie manuelle de Wallas", "date": _now().isoformat()}
    etat = charger()
    etat["metriques"].append(ligne)
    etat["metriques"] = etat["metriques"][-365:]
    _journal(etat, "metriques", f"{plateforme} : {abonnes} abonnés",
             plateforme)
    sauver(etat)
    return ligne


def _progression(valeur, seuil):
    if valeur is None:
        return {"valeur": None, "seuil": seuil, "pourcent": None,
                "atteint": False, "manquant": None}
    return {"valeur": valeur, "seuil": seuil,
            "pourcent": round(min(100.0, 100.0 * valeur / seuil), 1),
            "atteint": valeur >= seuil, "manquant": max(0, seuil - valeur)}


def progression_monetisation() -> dict:
    etat = charger()
    dernieres = {}
    for ligne in etat["metriques"]:
        dernieres[ligne["plateforme"]] = ligne
    out = {"seuils": SEUILS, "plateformes": {}}
    for plateforme in ("tiktok", "youtube"):
        m = dernieres.get(plateforme)
        if plateforme == "tiktok":
            barres = {"abonnes": _progression(m["abonnes"] if m else None,
                                              SEUILS["tiktok"]["abonnes"]),
                      "vues_30_jours": _progression(
                          m["vues_30_jours"] if m else None,
                          SEUILS["tiktok"]["vues_30_jours"])}
        else:
            barres = {"abonnes": _progression(m["abonnes"] if m else None,
                                              SEUILS["youtube"]["abonnes"]),
                      "heures_12_mois": _progression(
                          m.get("heures_12_mois") if m else None,
                          SEUILS["youtube"]["heures_12_mois"]),
                      "vues_shorts_90_jours": _progression(
                          m.get("vues_shorts_90_jours") if m else None,
                          SEUILS["youtube"]["vues_shorts_90_jours"])}
        out["plateformes"][plateforme] = {
            "compte_connecte": comptes_connectes()[plateforme]["configured"],
            "source_metriques": m["source"] if m else
                "aucune donnée : connecte le compte ou saisis tes chiffres",
            "revenus": m.get("revenus") if m else None,
            "revenus_note": "revenus réels uniquement, aucun revenu inventé"
                if m and m.get("revenus") is not None
                else "en attente du seuil de monétisation",
            "barres": barres}
    return out


async def rafraichir_vues() -> dict:
    etat = charger()
    publiees = [i for i in etat["file"] if i["statut"] == "publie"]
    resultat = {"maj_le": _now().isoformat(), "notes": []}
    if any(i["plateforme"] == "youtube" for i in publiees) \
            and comptes_connectes()["youtube"]["configured"]:
        fin = _now().date()
        debut = fin - timedelta(days=90)
        try:
            async with httpx.AsyncClient(timeout=45) as c:
                r = await c.get(
                    "https://youtubeanalytics.googleapis.com/v2/reports",
                    params={"ids": "channel==MINE",
                            "startDate": debut.isoformat(),
                            "endDate": fin.isoformat(),
                            "metrics": "views,likes,comments,shares",
                            "dimensions": "video", "sort": "-views",
                            "maxResults": 50},
                    headers={"Authorization": f"Bearer {await _jeton_frais('youtube')}"})
            if r.status_code >= 400:
                raise ErreurStudio(f"YouTube Analytics HTTP {r.status_code}")
            vues = {str(l[0]): l[1] for l in r.json().get("rows", [])
                    if isinstance(l, list) and len(l) >= 2}
            resultat["youtube_analytics"] = {"lignes": len(vues),
                                             "source": "YouTube Analytics API"}
            for item in publiees:
                vid = str((item.get("publication") or {}).get("video_id") or "")
                if vid in vues:
                    item["vues"] = vues[vid]
                    item["vues_maj_le"] = resultat["maj_le"]
        except Exception as exc:
            resultat["notes"].append("YouTube Analytics indisponible : "
                                     + _masquer(str(exc))[:200])
    if any(i["plateforme"] == "tiktok" for i in publiees):
        if comptes_connectes()["tiktok"]["configured"]:
            try:
                async with httpx.AsyncClient(timeout=45) as c:
                    headers = {"Authorization": f"Bearer {await _jeton_frais('tiktok')}",
                               "Content-Type": "application/json; charset=UTF-8"}
                    # Statut de publication officiel, vidéo par vidéo.
                    for item in publiees:
                        if item["plateforme"] != "tiktok":
                            continue
                        pid = str((item.get("publication") or {}).get("publish_id") or "")
                        if pid:
                            sr = await c.post(
                                "https://open.tiktokapis.com/v2/post/publish/status/fetch/",
                                headers=headers, json={"publish_id": pid})
                            if sr.status_code < 400:
                                item["publication"]["statut_api"] = (
                                    (sr.json().get("data") or {}).get("status"))
                    # Display API : profil + vidéos publiques autorisées.
                    ur = await c.get(
                        "https://open.tiktokapis.com/v2/user/info/",
                        params={"fields": "open_id,display_name,follower_count,"
                                          "following_count,likes_count,video_count"},
                        headers=headers)
                    if ur.status_code < 400:
                        user = ((ur.json().get("data") or {}).get("user") or {})
                        if user.get("follower_count") is not None:
                            etat["metriques"].append({
                                "plateforme":"tiktok",
                                "abonnes":int(user["follower_count"]),
                                "vues_30_jours": int(next(
                                    (m["vues_30_jours"] for m in reversed(etat["metriques"])
                                     if m["plateforme"] == "tiktok"), 0)),
                                "revenus":None,"heures_12_mois":None,
                                "vues_shorts_90_jours":None,
                                "source":"TikTok Display API officielle",
                                "date":resultat["maj_le"]})
                    vr = await c.post(
                        "https://open.tiktokapis.com/v2/video/list/",
                        params={"fields":"id,title,view_count,like_count,"
                                         "comment_count,share_count,create_time"},
                        headers=headers, json={"max_count": 20})
                    if vr.status_code < 400:
                        videos = ((vr.json().get("data") or {}).get("videos") or [])
                        resultat["tiktok_videos_recentes"] = videos[:20]
                        resultat["notes"].append(
                            "TikTok Display API : profil et vidéos publiques "
                            "récupérés via ton autorisation.")
                    else:
                        resultat["notes"].append(
                            f"TikTok Display API HTTP {vr.status_code} : "
                            "scope video.list probablement non approuvé.")
            except Exception as exc:
                resultat["notes"].append("TikTok Display API indisponible : "
                                         + _masquer(str(exc))[:200])
        else:
            resultat["notes"].append(
                "TikTok non connecté : Display API prête, aucun chiffre inventé.")
    sauver(etat)
    resultat["videos"] = [{"id": i["id"], "plateforme": i["plateforme"],
                           "titre": i["script"]["titre"], "vues": i.get("vues"),
                           "vues_maj_le": i.get("vues_maj_le")}
                          for i in publiees]
    return resultat


def rapport_quotidien() -> dict:
    etat = charger()
    aujourd_hui = _now().date().isoformat()
    publiees = [i for i in etat["file"] if i["statut"] == "publie"]
    attente = [i for i in etat["file"] if i["statut"] == "en_validation"]
    lignes = [f"Rapport du {aujourd_hui} — STUDIO-IA",
              f"Vidéos publiées : {len(publiees)} · en attente de ta "
              f"validation : {len(attente)}.",
              f"Pilote automatique : "
              f"{'ACTIVÉ' if etat['reglages'].get('pilote_automatique') else 'désactivé'} · "
              f"pause d'urgence : "
              f"{'ACTIVE' if etat['reglages'].get('pause_urgence') else 'inactive'}."]
    for p in ("tiktok", "youtube"):
        lignes.append(f"{p.capitalize()} : prochaine exécution "
                      f"{prochaine_execution(p)} (Mac allumé requis).")
    monet = progression_monetisation()["plateformes"]
    for p, info in monet.items():
        revenus = info.get("revenus")
        lignes.append(f"{p.capitalize()} : revenus réels "
                      f"{revenus if revenus is not None else 'en attente du seuil'} · "
                      f"source {info.get('source_metriques')}.")
    app=resume_apprentissage(etat)
    lignes.append(f"Apprentissage : {app['observations']} résultat(s) réel(s) analysé(s).")
    lignes.append("Aucun revenu promis : seuils affichés dans le tableau "
                  "de bord, chiffres réels uniquement.")
    return {"date": aujourd_hui, "texte": "\n".join(lignes),
            "publiees": len(publiees), "en_attente_validation": len(attente)}


def tableau_de_bord() -> dict:
    etat = charger()
    agents = []
    for agent in AGENTS:
        act = etat["activite"].get(agent["id"], {})
        agents.append({**agent, "etape": act.get("etape", "en attente"),
                       "detail": act.get("detail", ""),
                       "depuis": act.get("depuis")})
    return {"ok": True, "version": STUDIO_VERSION,
            "youtube_connexion": etat_connexion_youtube(),
            "agents": agents, "reglages": etat["reglages"],
            "comptes": comptes_connectes(),
            "cles_api": cles_api_etat(),
            "demarrage": parcours_demarrage(),
            "file": list(reversed(etat["file"][-50:])),
            "journal": list(reversed(etat["journal"][-50:])),
            "monetisation": progression_monetisation(),
            "historique_metriques": etat["metriques"][-90:],
            "rapport": rapport_quotidien(),
            "connecteurs": connecteurs(), "quotas": quotas_etat(etat),
            "outils_github": outils_github(),
            "calendrier": calendrier_publication(7),
            "liens_affiliation": etat.get("liens_affiliation", []),
            "documentaires": list(reversed((etat.get("documentaires") or [])[-20:])),
            "style_wallas": etat.get("style_wallas") or {},
            "plan_du_jour": etat.get("plan_du_jour"),
            "cerveau": {"decisions": list(reversed((etat.get("decisions") or [])[-10:])),
                        "apprentissage": resume_apprentissage(etat),
                        "suggestion_heure": suggerer_heures(),
                        "sante_connecteurs": sante_connecteurs()},
            "prochaines_executions": {p: prochaine_execution(p)
                                      for p in ("tiktok", "youtube")},
            "autonomie_note": "Les agents travaillent automatiquement aux "
                              "heures configurées, même quand tu dors, à "
                              "condition que ton Mac soit allumé et le "
                              "serveur STUDIO-IA lancé. Reprise après "
                              "redémarrage, aucune publication en double.",
            "guide_connexion": {
                "tiktok": ["Crée une app sur developers.tiktok.com "
                           "(Login Kit + Content Posting API).",
                           "Autorise ton compte via OAuth officiel TikTok.",
                           "Colle le jeton d'accès ci-dessous (jamais ton "
                           "mot de passe).",
                           "Active le pilote automatique si tu le souhaites."],
                "youtube": ["Crée un projet sur console.cloud.google.com, "
                            "active YouTube Data API v3 + Analytics API.",
                            "Crée des identifiants OAuth et autorise ta "
                            "chaîne via l'écran Google officiel.",
                            "Colle le jeton d'accès ci-dessous (jamais ton "
                            "mot de passe).",
                            "Active le pilote automatique si tu le souhaites.",
                           "Pour les vues/abonnés : ajoute Display API "
                           "(user.info.stats, video.list).",
                           "Publication publique : audit Content Posting "
                           "requis, sinon posts privés."]}}
