"""STUDIO-IA v6.13 — voix française réaliste et gratuite.

Retours Wallas du 2026-12-30 : voix « pourrie », vidéo de 90 s au
lieu des 500 s demandées. Réponse v6.13 (recherche vidéo 2026) :
Edge TTS français gratuit en premier choix, A/B contre Kokoro local
(même texte, échantillons dans demo-longue/voix-ab), débit de chaque
voix MESURÉ en mots/minute et calibré en continu pour dimensionner
le script (mots = durée cible × débit). Licences vérifiées :

- **Kokoro-82M** (hexgrad) : StyleTTS2, voix française ``ff_siwis``,
  poids Apache-2.0, entraîné sur audio permissif (dont SIWIS CC BY
  4.0, crédit en description). Nettement plus naturel que Piper.
  Modèle int8 ~92 Mo + voix ~28 Mo, CPU, Mac Intel 8 Go OK.
- **Piper** voix françaises dont toute la chaîne d'entraînement
  permet le commercial (page officielle « Commercial use ») :
  ``fr_FR-mls-medium`` (CC BY 4.0, 125 locuteurs LibriVox),
  ``fr_FR-gilles-medium`` (CC0), ``fr_FR-siwis-medium`` (CC BY 4.0).
- Écartées : ``fr_FR-tom-medium`` (AGPLv3, chaîne non revue),
  ``fr_FR-upmc-medium`` (CC BY-SA : imposerait sa licence à la
  vidéo), NeuTTS (licence à seuil de revenu + compte requis),
  macOS ``say`` (licence non commerciale : maquette seulement,
  dit dans le QC).
- **Edge TTS** (Microsoft, gratuit sans clé) : voix fr-FR Denise,
  Henri, Éloïse, souvent plus naturelles que Kokoro. Premier choix
  v6.13 à valider à l'oreille par Wallas (A/B fourni). Honnêteté :
  service cloud gratuit, conditions Microsoft à respecter, droits
  commerciaux non garantis par un contrat : si Edge tombe ou si
  Wallas refuse, Kokoro local prend le relais automatiquement.

Prosodie : texte préparé pour l'oral (nombres/dates en toutes
lettres, abréviations développées), pauses par ponctuation,
rognage des silences de bord, loudnorm -16 LUFS + de-essing léger
au mixage final. Débit par défaut documenté ci-dessous, remplacé
dès la première synthèse par le débit mesuré sur la machine.
"""
from __future__ import annotations

import array
import asyncio
import importlib.util
import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

# Catalogue : Edge TTS fr gratuit en premier choix (A/B à l'oreille),
# Kokoro local en secours hors-ligne, Piper en alternatives.
VOIX_CATALOGUE = [
    {"id": "edge_denise", "nom": "Edge TTS — Denise (femme, gratuite)",
     "moteur": "edge", "voix": "fr-FR-DeniseNeural",
     "licence": "Service Microsoft Edge TTS gratuit sans clé ; "
                "conditions Microsoft à respecter, droits commerciaux "
                "non garantis par contrat (dit honnêtement)",
     "credit_description": "Voix : Microsoft Edge TTS fr-FR-DeniseNeural.",
     "taille_mo": 2, "publiable": True,
     "note": "Premier choix v6.13 : la plus naturelle en français, "
             "gratuite, sans clé. Écoute l'A/B et choisis à l'oreille."},
    {"id": "edge_henri", "nom": "Edge TTS — Henri (homme, gratuite)",
     "moteur": "edge", "voix": "fr-FR-HenriNeural",
     "licence": "Service Microsoft Edge TTS gratuit sans clé ; "
                "conditions Microsoft à respecter",
     "credit_description": "Voix : Microsoft Edge TTS fr-FR-HenriNeural.",
     "taille_mo": 2, "publiable": True,
     "note": "Voix masculine documentaire, gratuite, sans clé."},
    {"id": "edge_eloise", "nom": "Edge TTS — Éloïse (femme, gratuite)",
     "moteur": "edge", "voix": "fr-FR-EloiseNeural",
     "licence": "Service Microsoft Edge TTS gratuit sans clé ; "
                "conditions Microsoft à respecter",
     "credit_description": "Voix : Microsoft Edge TTS fr-FR-EloiseNeural.",
     "taille_mo": 2, "publiable": True,
     "note": "Troisième voix française Edge, pour comparer."},
    {"id": "kokoro_ff_siwis", "nom": "Kokoro — Siwis (femme, locale hors-ligne)",
     "moteur": "kokoro", "voix": "ff_siwis",
     "licence": "Apache-2.0 (poids Kokoro-82M) ; données SIWIS CC BY 4.0, crédit en description",
     "credit_description": "Voix : Kokoro-82M ff_siwis (Apache-2.0), "
                           "données SIWIS (Idiap / Université d'Édimbourg), CC BY 4.0.",
     "taille_mo": 120, "publiable": True,
     "note": "Secours local hors-ligne : seule voix fr de Kokoro-82M, "
             "réglages v6.13 (vitesse 0,94, pauses ponctuation)."},
    {"id": "piper_mls", "nom": "Piper — MLS (lecteurs LibriVox)",
     "moteur": "piper", "modele": "fr_FR-mls-medium.onnx",
     "licence": "CC BY 4.0 (Multilingual LibriSpeech, OpenSLR 94)",
     "credit_description": "Voix : Piper fr_FR-mls-medium, "
                           "Multilingual LibriSpeech (CC BY 4.0).",
     "taille_mo": 77, "publiable": True,
     "note": "Alternative Piper, timbre différent de Siwis."},
    {"id": "piper_gilles", "nom": "Piper — Gilles (homme)",
     "moteur": "piper", "modele": "fr_FR-gilles-medium.onnx",
     "licence": "CC0 (domaine public)",
     "credit_description": "Voix : Piper fr_FR-gilles-medium (CC0).",
     "taille_mo": 63, "publiable": True,
     "note": "Voix masculine, domaine public, aucun crédit imposé."},
    {"id": "piper_siwis", "nom": "Piper — Siwis (ancienne voix v6)",
     "moteur": "piper", "modele": "fr_FR-siwis-medium.onnx",
     "licence": "CC BY 4.0 (SIWIS, Université d'Édimbourg)",
     "credit_description": "Voix : Piper fr_FR-siwis-medium, jeu de "
                           "données SIWIS (Université d'Édimbourg), CC BY 4.0.",
     "taille_mo": 63, "publiable": True,
     "note": "La voix de la démo v6, gardée en choix."},
]
VOIX_DEFAUT = "edge_denise"

# ——— Réglages voix v6.13 (mesurés, pas décoratifs) ———
# Kokoro : ff_siwis est la SEULE voix française de Kokoro-82M v1.0
# (vérifié dans voices-v1.0.bin le 2026-12-30). Vitesse 0,94 posée,
# pauses ajoutées entre phrases selon la ponctuation finale, en plus
# de la prosodie interne du modèle, silences de bord rognés.
REGLAGES_KOKORO = {
    "voix": "ff_siwis", "langue": "fr-fr", "vitesse": 0.94,
    "pause_phrase_s": 0.34, "pause_question_s": 0.42,
    "pause_suspension_s": 0.50, "rognage_silence": True,
    "loudnorm_final": "I=-16:TP=-1.5:LRA=11 (mixage final)",
}
# Edge TTS : débit légèrement ralenti (-6 %) pour la narration,
# hauteur neutre. Le service gère ses propres pauses de ponctuation.
REGLAGES_EDGE = {"rate": "-6%", "pitch": "+0Hz", "volume": "+0%"}

# Débit de narration par défaut, DOCUMENTÉ et mesuré le 2026-12-30
# sur l'A/B même texte (demo-longue/voix-ab) : voir le rapport v6.13
# pour les chiffres par voix. Remplacé dès la première synthèse
# réelle par le débit calibré de la machine (réglages du studio).
DEBIT_DEFAUT_MOTS_MIN = 145.0
# Mesures A/B 2026-12-30, même texte 113 mots : Denise 151,3,
# Henri 155,8, Kokoro 161,7 mots/min ; texte 69 mots : 133/137/152.
# Défauts = moyennes prudentes, calibration réelle ensuite.
DEBITS_DEFAUT_PAR_VOIX = {
    "edge_denise": 142.0, "edge_henri": 146.0, "edge_eloise": 142.0,
    "kokoro_ff_siwis": 157.0, "piper_mls": 140.0,
    "piper_gilles": 140.0, "piper_siwis": 140.0,
}
DEBIT_MIN_MOTS_MIN, DEBIT_MAX_MOTS_MIN = 90.0, 230.0


def mesurer_debit(mots: int, duree_secondes: float):
    """Débit réel en mots/minute, ou None si non mesurable."""
    if not mots or not duree_secondes or duree_secondes < 1:
        return None
    debit = mots / duree_secondes * 60
    if not (DEBIT_MIN_MOTS_MIN <= debit <= DEBIT_MAX_MOTS_MIN):
        return None
    return round(debit, 1)


def calibrer_debit(ancien, mesure) -> float:
    """Moyenne mobile du débit mesuré (poids 0,35) : stable d'une
    production à l'autre, converge en quelques vidéos."""
    if mesure is None:
        return float(ancien or DEBIT_DEFAUT_MOTS_MIN)
    if not ancien:
        return float(mesure)
    calibre = 0.65 * float(ancien) + 0.35 * float(mesure)
    return round(max(DEBIT_MIN_MOTS_MIN,
                     min(DEBIT_MAX_MOTS_MIN, calibre)), 1)


def mots_pour_duree(duree_secondes: float, debit_mots_min: float) -> int:
    """Dimensionnement du script : mots = durée × débit mesuré."""
    return max(10, int(round(duree_secondes * debit_mots_min / 60)))


def debit_defaut(voix_id: str) -> float:
    return DEBITS_DEFAUT_PAR_VOIX.get(voix_id, DEBIT_DEFAUT_MOTS_MIN)


# Comparaison documentée des voix françaises (v6.13, recherche 2026).
COMPARAISON_VOIX_FR = [
    {"id": "edge_denise", "nom": "Edge TTS Denise (femme)",
     "qualite": "souvent la plus naturelle en français, gratuite sans clé",
     "licence": "conditions Microsoft, droits commerciaux non garantis",
     "publiable": True, "recommandee": True,
     "reglages": "rate -6 %, pauses ponctuation du service"},
    {"id": "edge_henri", "nom": "Edge TTS Henri (homme)",
     "qualite": "masculine documentaire, naturelle",
     "licence": "conditions Microsoft", "publiable": True,
     "recommandee": False, "reglages": "rate -6 %"},
    {"id": "kokoro_ff_siwis", "nom": "Kokoro ff_siwis (femme, locale)",
     "qualite": "correcte, seule voix fr Kokoro, 100 % hors-ligne",
     "licence": "Apache-2.0 + SIWIS CC BY 4.0", "publiable": True,
     "recommandee": False,
     "reglages": "vitesse 0,94, pauses 0,34-0,50 s, loudnorm -16 LUFS"},
    {"id": "piper_gilles", "nom": "Piper Gilles (homme, locale)",
     "qualite": "claire, prosodie plus plate", "licence": "CC0",
     "publiable": True, "recommandee": False,
     "reglages": "length-scale 1,06, sentence-silence 0,28 s"},
    {"id": "say", "nom": "macOS say (Thomas/Amélie)",
     "qualite": "intelligible, voix système datée",
     "licence": "non commerciale : maquette seulement",
     "publiable": False, "recommandee": False,
     "reglages": "repli honnête étiqueté"},
    {"id": "espeak", "nom": "espeak-ng fr",
     "qualite": "robotique, dernier recours", "licence": "GPL local",
     "publiable": True, "recommandee": False,
     "reglages": "repli honnête étiqueté"},
]

_URLS_TELECHARGEMENT = {
    "kokoro_ff_siwis": [
        ("kokoro-v1.0.int8.onnx",
         "https://github.com/thewh1teagle/kokoro-onnx/releases/download/"
         "model-files-v1.0/kokoro-v1.0.int8.onnx"),
        ("voices-v1.0.bin",
         "https://github.com/thewh1teagle/kokoro-onnx/releases/download/"
         "model-files-v1.0/voices-v1.0.bin"),
    ],
    "piper_mls": [("fr_FR-mls-medium.onnx",
                   "https://huggingface.co/rhasspy/piper-voices/resolve/"
                   "main/fr/fr_FR/mls/medium/fr_FR-mls-medium.onnx"),
                  ("fr_FR-mls-medium.onnx.json",
                   "https://huggingface.co/rhasspy/piper-voices/resolve/"
                   "main/fr/fr_FR/mls/medium/fr_FR-mls-medium.onnx.json")],
    "piper_gilles": [("fr_FR-gilles-medium.onnx",
                      "https://huggingface.co/rhasspy/piper-voices/resolve/"
                      "main/fr/fr_FR/gilles/medium/fr_FR-gilles-medium.onnx"),
                     ("fr_FR-gilles-medium.onnx.json",
                      "https://huggingface.co/rhasspy/piper-voices/resolve/"
                      "main/fr/fr_FR/gilles/medium/fr_FR-gilles-medium.onnx.json")],
    "piper_siwis": [("fr_FR-siwis-medium.onnx",
                     "https://huggingface.co/rhasspy/piper-voices/resolve/"
                     "main/fr/fr_FR/siwis/medium/fr_FR-siwis-medium.onnx"),
                    ("fr_FR-siwis-medium.onnx.json",
                     "https://huggingface.co/rhasspy/piper-voices/resolve/"
                     "main/fr/fr_FR/siwis/medium/fr_FR-siwis-medium.onnx.json")],
}

_ETAT_INSTALLATION = {"en_cours": False, "voix": None, "message": "",
                      "termine": False, "erreur": "", "etape": "",
                      "progression": 0, "octets_recus": 0,
                      "octets_total": 0, "detail_technique": "",
                      "repli": False, "voix_installee": None,
                      "date": None}
_VERROU_INSTALLATION = threading.Lock()


def voix_par_id(voix_id: str) -> dict:
    for v in VOIX_CATALOGUE:
        if v["id"] == voix_id:
            return v
    return VOIX_CATALOGUE[0]


def dossier_voix(dossier_donnees: Path) -> Path:
    env = os.environ.get("STUDIO_IA_VOIX_DIR", "").strip()
    return Path(env) if env else Path(dossier_donnees) / "voix"


def _chemin_etat_installation(dossier_donnees: Path) -> Path:
    return dossier_voix(dossier_donnees) / "installation.json"


def _etat_installation(dossier_donnees: Path) -> dict:
    """État persisté : l'erreur reste visible après redémarrage."""
    if _ETAT_INSTALLATION.get("en_cours"):
        return dict(_ETAT_INSTALLATION)
    try:
        data = json.loads(_chemin_etat_installation(
            dossier_donnees).read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {**_ETAT_INSTALLATION, **data, "en_cours": False}
    except (OSError, ValueError):
        pass
    return dict(_ETAT_INSTALLATION)


def _maj_installation(dossier_donnees: Path, **changements) -> dict:
    _ETAT_INSTALLATION.update(changements)
    _ETAT_INSTALLATION["date"] = datetime.now(timezone.utc).isoformat()
    try:
        chemin = _chemin_etat_installation(dossier_donnees)
        chemin.parent.mkdir(parents=True, exist_ok=True)
        temporaire = chemin.with_suffix(".tmp")
        temporaire.write_text(json.dumps(
            _ETAT_INSTALLATION, ensure_ascii=False, indent=2),
            encoding="utf-8")
        temporaire.replace(chemin)
    except OSError:
        pass
    return dict(_ETAT_INSTALLATION)


def _moteur_present(voix: dict) -> bool:
    if voix["moteur"] == "edge":
        return importlib.util.find_spec("edge_tts") is not None
    if voix["moteur"] == "kokoro":
        return importlib.util.find_spec("kokoro_onnx") is not None
    dossier_python = Path(sys.executable).resolve().parent
    return bool(shutil.which("piper") or shutil.which("piper-tts")
                or (dossier_python / "piper").exists()
                or (dossier_python / "piper-tts").exists()
                or importlib.util.find_spec("piper") is not None
                or importlib.util.find_spec("piper_tts") is not None)


def _specs_paquets(voix: dict) -> list:
    """Versions compatibles Mac Intel : onnxruntime 1.24+ n'a plus de
    roue macOS x86_64 ; 1.23.2 est la dernière utilisable en Python 3.13."""
    specs = []
    if sys.platform == "darwin" and platform.machine().lower() in (
            "x86_64", "amd64"):
        specs.append("onnxruntime>=1.20.1,<1.24")
    if voix["moteur"] == "edge":
        return ["edge-tts>=7,<8"]
    if voix["moteur"] == "kokoro":
        specs.append("kokoro-onnx>=0.4,<1")
    else:
        specs.append("piper-tts>=1.3,<2")
    return specs


def _installer_paquet(voix: dict) -> None:
    if _moteur_present(voix):
        return
    commande = [sys.executable, "-m", "pip", "install",
                "--disable-pip-version-check", "--no-input",
                *_specs_paquets(voix)]
    proc = subprocess.run(commande, capture_output=True, text=True,
                          timeout=900)
    if proc.returncode != 0 or not _moteur_present(voix):
        detail = (proc.stderr or proc.stdout or "pip sans détail")[-3500:]
        raise RuntimeError(
            "Le composant Python de la voix n'a pas pu s'installer sur "
            "ce Mac. Détail technique ci-dessous.\n" + detail)


def _telecharger_fichier(nom: str, url: str, cible: Path,
                         dossier_donnees: Path, voix: dict,
                         progression_debut: int,
                         progression_fin: int) -> None:
    import httpx
    if cible.exists() and cible.stat().st_size > 10000:
        _maj_installation(
            dossier_donnees, progression=progression_fin,
            etape=f"{nom} déjà présent, vérification…")
        return
    derniere_erreur = None
    for tentative in range(1, 4):
        temporaire = cible.with_name(cible.name + ".part")
        recus, total = 0, 0
        try:
            timeout = httpx.Timeout(30, read=180)
            with httpx.stream("GET", url, follow_redirects=True,
                              timeout=timeout,
                              headers={"User-Agent": "STUDIO-IA/6.3"}) as r:
                r.raise_for_status()
                total = int(r.headers.get("content-length") or 0)
                with temporaire.open("wb") as f:
                    for bloc in r.iter_bytes(262144):
                        f.write(bloc)
                        recus += len(bloc)
                        if total:
                            part = min(1.0, recus / total)
                            progression = int(
                                progression_debut
                                + (progression_fin - progression_debut) * part)
                        else:
                            progression = progression_debut
                        _maj_installation(
                            dossier_donnees, progression=progression,
                            octets_recus=recus, octets_total=total,
                            etape=f"Téléchargement de {voix['nom']} "
                                  f"({recus // 1048576} Mo"
                                  + (f" / {total // 1048576} Mo" if total else "")
                                  + ")…")
            if recus <= 10000:
                raise RuntimeError(f"fichier {nom} trop petit ({recus} octets)")
            if total and recus != total:
                raise RuntimeError(
                    f"fichier {nom} tronqué : {recus}/{total} octets reçus")
            temporaire.replace(cible)
            _maj_installation(dossier_donnees,
                              progression=progression_fin,
                              etape=f"{nom} téléchargé.")
            return
        except Exception as exc:
            derniere_erreur = exc
            try:
                temporaire.unlink()
            except OSError:
                pass
            if tentative < 3:
                _maj_installation(
                    dossier_donnees,
                    etape=f"Téléchargement interrompu, nouvel essai "
                          f"{tentative + 1}/3…")
                time.sleep(2 * tentative)
    raise RuntimeError(
        f"Téléchargement de {nom} impossible après 3 essais : "
        f"{derniere_erreur}")


def _verifier_voix(voix: dict, dossier_donnees: Path) -> None:
    fichiers = _fichiers_voix(voix, dossier_donnees)
    if voix["moteur"] != "edge" and not fichiers:
        raise RuntimeError("Modèle de voix absent après téléchargement.")
    if not _moteur_present(voix):
        raise RuntimeError(
            "Modèle présent, mais le composant Python de la voix est absent.")
    sortie = dossier_voix(dossier_donnees) / f"apercu-{voix['id']}.wav"
    sortie.parent.mkdir(parents=True, exist_ok=True)
    if voix["moteur"] == "edge":
        resultat = asyncio.run(_synthese_edge(PHRASE_APERCU, sortie, voix))
    elif voix["moteur"] == "kokoro":
        resultat = _synthese_kokoro(PHRASE_APERCU, sortie, fichiers)
    else:
        resultat = asyncio.run(_synthese_piper(
            PHRASE_APERCU, sortie, fichiers[0], voix))
    ok, raison = _resultat_synthese(resultat)
    if not ok:
        raise RuntimeError(
            "La voix est installée mais l'essai de synthèse a échoué sur "
            f"ce Mac : {raison}")
    validation = valider_wav(sortie)
    if not validation["ok"]:
        raise RuntimeError(
            "La voix est installée mais son essai est inaudible : "
            + validation["raison"] + ".")


def _installer_une_voix(voix: dict, dossier_donnees: Path,
                        installer_paquet=None, telecharger=None,
                        verifier=None) -> None:
    installer_paquet = installer_paquet or _installer_paquet
    telecharger = telecharger or _telecharger_fichier
    verifier = verifier or _verifier_voix
    _maj_installation(
        dossier_donnees, etape="Préparation du composant voix…",
        progression=5,
        message=f"Installation de {voix['nom']} en cours. "
                "Tu peux laisser cette page ouverte.")
    installer_paquet(voix)
    _maj_installation(dossier_donnees, progression=20,
                      etape="Composant voix prêt, téléchargement du modèle…")
    base = dossier_voix(dossier_donnees)
    base.mkdir(parents=True, exist_ok=True)
    fichiers = _URLS_TELECHARGEMENT.get(voix["id"], [])
    for index, (nom, url) in enumerate(fichiers):
        debut = 20 + int(60 * index / len(fichiers))
        fin = 20 + int(60 * (index + 1) / len(fichiers))
        telecharger(nom, url, base / nom, dossier_donnees, voix,
                    debut, fin)
    _maj_installation(dossier_donnees, progression=88,
                      etape="Essai réel de la voix…")
    verifier(voix, dossier_donnees)


def _fichiers_voix(voix: dict, dossier_donnees: Path) -> list:
    if voix["moteur"] == "edge":
        # Aucun modèle local : le composant edge-tts suffit (cloud
        # gratuit sans clé). Sentinelle pour l'état « installée ».
        return [Path("edge-tts")] if _moteur_present(voix) else []
    base = dossier_voix(dossier_donnees)
    if voix["moteur"] == "kokoro":
        candidats = [
            (base / "kokoro-v1.0.int8.onnx", base / "voices-v1.0.bin"),
            (base / "kokoro-v1.0.onnx", base / "voices-v1.0.bin"),
            (Path.home() / ".local/share/kokoro/kokoro-v1.0.int8.onnx",
             Path.home() / ".local/share/kokoro/voices-v1.0.bin"),
        ]
        env = os.environ.get("STUDIO_IA_KOKORO_MODELE", "")
        if env:
            candidats.insert(0, (Path(env),
                                 Path(os.environ.get(
                                     "STUDIO_IA_KOKORO_VOIX",
                                     str(Path(env).parent / "voices-v1.0.bin")))))
        for modele, voix_bin in candidats:
            # Un fichier vide/tronqué (téléchargement interrompu,
            # page d'erreur HTML) n'est pas un modèle installé :
            # avant, 0 octet suffisait à afficher « prête ».
            if _fichier_modele_valide(modele) \
                    and _fichier_modele_valide(voix_bin):
                return [modele, voix_bin]
        return []
    modele = voix["modele"]
    candidats = [base / modele,
                 Path.home() / ".local/share/piper-voices" / modele]
    env = os.environ.get("STUDIO_IA_PIPER_MODELE", "")
    if env and Path(env).name == modele:
        candidats.insert(0, Path(env))
    for c in candidats:
        # Piper exige aussi sa config .onnx.json à côté du modèle.
        config = Path(str(c) + ".json")
        if _fichier_modele_valide(c) and config.exists() \
                and config.stat().st_size > 100:
            return [c]
    return []


def _fichier_modele_valide(chemin: Path) -> bool:
    try:
        return chemin.exists() and chemin.stat().st_size > 10000
    except OSError:
        return False


def etat_voix(dossier_donnees: Path, choix: str = VOIX_DEFAUT) -> dict:
    """Catalogue + présence réelle des modèles sur la machine."""
    voix = []
    for v in VOIX_CATALOGUE:
        fichiers = _fichiers_voix(v, dossier_donnees)
        moteur_present = _moteur_present(v)
        installee = bool(fichiers) and moteur_present
        if installee:
            probleme = ""
        elif fichiers and not moteur_present:
            probleme = ("Modèle téléchargé, mais composant Python absent : "
                        "clique « Réparer l'installation ».")
        elif moteur_present and not fichiers:
            probleme = "Composant prêt, modèle à télécharger."
        else:
            probleme = "À installer automatiquement, sans compte."
        voix.append({**v, "installee": installee,
                     "modele_present": bool(fichiers),
                     "moteur_present": moteur_present,
                     "probleme": probleme,
                     "choisie": v["id"] == choix})
    return {"voix": voix, "choix": choix,
            "comparaison_voix_fr": COMPARAISON_VOIX_FR,
            "reglages_kokoro": REGLAGES_KOKORO,
            "reglages_edge": REGLAGES_EDGE,
            "debit_defaut_mots_min": DEBIT_DEFAUT_MOTS_MIN,
            "debits_defaut_par_voix": DEBITS_DEFAUT_PAR_VOIX,
            "installation": _etat_installation(dossier_donnees),
            "guide": [
                "Edge TTS français (Denise/Henri) est le premier choix "
                "gratuit v6.13, sans clé ; Kokoro reste le secours "
                "local hors-ligne.",
                "Écoute l'A/B même texte (aperçus ci-dessous) et "
                "choisis à l'oreille : c'est toi qui tranches.",
                "Le débit de la voix choisie est mesuré à chaque "
                "production et sert à dimensionner le script pour "
                "tenir la durée demandée à ±10 %.",
                "La voix choisie est utilisée par toutes les "
                "productions, documentaires compris.",
            ]}


def installer_voix(voix_id: str, dossier_donnees: Path,
                   _installer_paquet_test=None, _telecharger_test=None,
                   _verifier_test=None, _synchrone: bool = False) -> dict:
    """Installe composant + modèle, vérifie par synthèse réelle.

    Le bug v6.2 : le bouton téléchargeait seulement le modèle. Si pip
    avait échoué au lancement, la carte restait « à installer » et le
    clic répondait « déjà installée ». Ici, l'état complet est réparé.
    Kokoro impossible => Piper Gilles automatique, voix publiable.
    """
    voix = voix_par_id(voix_id)
    with _VERROU_INSTALLATION:
        if _ETAT_INSTALLATION.get("en_cours"):
            return {"ok": False,
                    "message": "Installation de la voix déjà en cours : "
                               "regarde la progression ci-dessous.",
                    "installation": dict(_ETAT_INSTALLATION)}
        fichiers_presents = _fichiers_voix(voix, dossier_donnees)
        if fichiers_presents and _moteur_present(voix):
            # « Déjà installée » se prouve par une synthèse réelle :
            # un modèle corrompu > 10 Ko ne doit plus répondre
            # « prête » puis échouer à chaque production.
            try:
                (_verifier_test or _verifier_voix)(voix, dossier_donnees)
            except Exception:
                # Réparation : retirer les modèles locaux douteux
                # pour forcer un vrai re-téléchargement, puis
                # continuer le flux d'installation ci-dessous.
                base = dossier_voix(dossier_donnees)
                for fichier in fichiers_presents:
                    try:
                        if Path(fichier).parent == base:
                            Path(fichier).unlink(missing_ok=True)
                            Path(str(fichier) + ".json").unlink(
                                missing_ok=True)
                    except OSError:
                        pass
            else:
                etat = _maj_installation(
                    dossier_donnees, en_cours=False, voix=voix["id"],
                    termine=True, erreur="", etape="Voix prête.",
                    progression=100, repli=False,
                    voix_installee=voix["id"],
                    message=f"{voix['nom']} est déjà installée et "
                            "vérifiée. Écoute l'aperçu puis choisis-la.")
                return {"ok": True, "message": etat["message"],
                        "installation": etat}
        _maj_installation(
            dossier_donnees, en_cours=True, voix=voix["id"],
            termine=False, erreur="", etape="Démarrage…", progression=1,
            octets_recus=0, octets_total=0, detail_technique="",
            repli=False, voix_installee=None,
            message=f"Installation de {voix['nom']} en cours…")

    def _tache():
        try:
            _installer_une_voix(
                voix, dossier_donnees,
                installer_paquet=_installer_paquet_test,
                telecharger=_telecharger_test,
                verifier=_verifier_test)
            _maj_installation(
                dossier_donnees, en_cours=False, termine=True, erreur="",
                etape="Voix vérifiée par un essai réel.", progression=100,
                repli=False, voix_installee=voix["id"],
                message=f"{voix['nom']} installée et vérifiée. "
                        "Écoute l'aperçu puis choisis-la.")
        except Exception as exc:
            detail = str(exc)[-3500:]
            if voix["moteur"] == "edge":
                repli = voix_par_id("kokoro_ff_siwis")
                _maj_installation(
                    dossier_donnees, etape="Edge TTS impossible : "
                    "installation automatique du repli Kokoro local…",
                    progression=10, detail_technique=detail,
                    message="Edge TTS n'a pas pu s'installer. Je bascule "
                            "automatiquement sur Kokoro local, sans que "
                            "tu aies à cliquer.")
                try:
                    _installer_une_voix(
                        repli, dossier_donnees,
                        installer_paquet=_installer_paquet_test,
                        telecharger=_telecharger_test,
                        verifier=_verifier_test)
                    _maj_installation(
                        dossier_donnees, en_cours=False, termine=True,
                        erreur="", etape="Repli Kokoro vérifié.",
                        progression=100, repli=True,
                        voix_installee=repli["id"],
                        detail_technique=detail,
                        message="Edge TTS était impossible, mais Kokoro "
                                "local est installé et vérifié.")
                    return
                except Exception as exc_repli:
                    detail += "\n\nRepli Kokoro : " + str(exc_repli)[-2500:]
            if voix["id"] == "kokoro_ff_siwis":
                repli = voix_par_id("piper_gilles")
                _maj_installation(
                    dossier_donnees, etape="Kokoro impossible sur ce Mac : "
                    "installation automatique du repli Piper Gilles…",
                    progression=10, detail_technique=detail,
                    message="Kokoro n'a pas pu s'installer sur ce Mac. "
                            "Je bascule automatiquement sur Piper Gilles, "
                            "voix publiable, sans que tu aies à cliquer.")
                try:
                    _installer_une_voix(
                        repli, dossier_donnees,
                        installer_paquet=_installer_paquet_test,
                        telecharger=_telecharger_test,
                        verifier=_verifier_test)
                    _maj_installation(
                        dossier_donnees, en_cours=False, termine=True,
                        erreur="", etape="Repli Piper vérifié par un essai réel.",
                        progression=100, repli=True,
                        voix_installee=repli["id"],
                        detail_technique=detail,
                        message="Kokoro était impossible sur ce Mac, mais "
                                "Piper Gilles est installé et vérifié. "
                                "Ta voix publiable est prête : écoute "
                                "l'aperçu ci-dessous.")
                    return
                except Exception as exc_repli:
                    detail += "\n\nRepli Piper : " + str(exc_repli)[-2500:]
            _maj_installation(
                dossier_donnees, en_cours=False, termine=False,
                etape="Installation échouée.", progression=0,
                erreur=detail[:500], detail_technique=detail,
                message="La voix n'a pas pu s'installer. Copie le détail "
                        "technique ci-dessous et envoie-le à Bulle ; "
                        "rien n'est présenté comme prêt.")

    if _synchrone:
        _tache()
    else:
        threading.Thread(target=_tache, daemon=True).start()
    etat = _etat_installation(dossier_donnees)
    return {"ok": True, "message": etat["message"], "installation": etat}


def demarrer_installation_automatique(dossier_donnees: Path,
                                      choix: str = VOIX_DEFAUT) -> dict:
    """Premier lancement : aucune voix publiable => installation auto.

    Un échec complet n'est pas relancé à chaque redémarrage : l'erreur
    persistée reste visible et le bouton Réparer permet de réessayer.
    """
    if os.environ.get("STUDIO_IA_AUTO_VOIX", "1") == "0":
        return {"ok": False, "message": "Installation automatique désactivée."}
    etat = etat_voix(dossier_donnees, choix)
    if any(v["installee"] for v in etat["voix"]):
        return {"ok": True, "message": "Une voix publiable est déjà prête."}
    installation = etat.get("installation") or {}
    if installation.get("en_cours"):
        return {"ok": True, "message": "Installation de la voix en cours."}
    if installation.get("erreur") and installation.get("date"):
        return {"ok": False,
                "message": "Dernière installation en échec : utilise "
                           "Réparer dans Voix pour réessayer."}
    return installer_voix(choix, dossier_donnees)


# ——— Préparation prosodique du texte ———

_UNITES = ["zéro", "un", "deux", "trois", "quatre", "cinq", "six",
           "sept", "huit", "neuf", "dix", "onze", "douze", "treize",
           "quatorze", "quinze", "seize", "dix-sept", "dix-huit",
           "dix-neuf"]
_DIZAINES = ["", "", "vingt", "trente", "quarante", "cinquante",
             "soixante", "soixante", "quatre-vingt", "quatre-vingt"]


def _nombre_en_lettres(n: int) -> str:
    if n < 20:
        return _UNITES[n]
    if n < 100:
        d, u = divmod(n, 10)
        if d == 7 or d == 9:
            base = _DIZAINES[d]
            reste = _UNITES[10 + u]
            return f"{base}-{reste}" if u else base + "-dix"
        if u == 0:
            return _DIZAINES[d] + ("s" if d == 8 else "")
        if u == 1 and d != 8:
            return f"{_DIZAINES[d]} et un"
        return f"{_DIZAINES[d]}-{_UNITES[u]}"
    if n < 1000:
        c, reste = divmod(n, 100)
        tete = "cent" if c == 1 else f"{_UNITES[c]} cent"
        if reste == 0:
            return tete + ("s" if c > 1 else "")
        return f"{tete} {_nombre_en_lettres(reste)}"
    if n < 1000000:
        m, reste = divmod(n, 1000)
        tete = "mille" if m == 1 else f"{_nombre_en_lettres(m)} mille"
        return tete if reste == 0 else f"{tete} {_nombre_en_lettres(reste)}"
    # Millions/milliards : avant, « 1 000 000 » devenait « un zéro
    # zéro » (groupes de 3 chiffres convertis séparément).
    for valeur, singulier, pluriel in (
            (1000000000, "milliard", "milliards"),
            (1000000, "million", "millions")):
        if n >= valeur:
            q, reste = divmod(n, valeur)
            tete = (f"un {singulier}" if q == 1
                    else f"{_nombre_en_lettres(q)} {pluriel}")
            return tete if reste == 0 else \
                f"{tete} {_nombre_en_lettres(reste)}"
    return str(n)


def preparer_texte_voix(texte: str) -> str:
    """Texte prêt à dire : années et petits nombres en toutes lettres,
    ponctuation respirée. Ne touche jamais au sens."""
    t = re.sub(r"\s+", " ", str(texte or "")).strip()
    t = t.replace("«", "").replace("»", "").replace("“", "").replace("”", "")
    # Abréviations/symboles dits en toutes lettres (sinon la voix
    # épelle ou avale) ; suspension « … » gardée pour la pause longue.
    for motif, dit in (
            (r"\bM\.", "Monsieur"), (r"\bMme\b", "Madame"),
            (r"\bMlle\b", "Mademoiselle"), (r"\bDr\b", "Docteur"),
            (r"\betc\.", "et cetera"),
            (r"\bav\.\s*J\.-C\.", "avant Jésus-Christ"),
            (r"\bap\.\s*J\.-C\.", "après Jésus-Christ"),
            (r"(\d)\s*%", r"\1 pour cent"), (r"(\d)\s*€", r"\1 euros"),
            (r"\bkm\b", "kilomètres"), (r"\bcm\b", "centimètres"),
            (r"\bkg\b", "kilogrammes"), (r"&", " et ")):
        t = re.sub(motif, dit, t)
    # CAPITALES longues : prononcées en minuscules au lieu d'épelées.
    t = re.sub(r"\b[A-ZÀ-Þ]{4,}\b", lambda m: m.group(0).lower(), t)
    # Heures, ordinaux, décimaux et milliers groupés AVANT les
    # nombres simples, sinon « 12h30 » était épelé, « 3,14 » devenait
    # « trois,quatorze » et « 1 000 000 » « un zéro zéro ».
    def _heure(m):
        h, minutes = int(m.group(1)), m.group(2)
        dit = _nombre_en_lettres(h) + (" heure" if h == 1 else " heures")
        if minutes and int(minutes):
            dit += " " + _nombre_en_lettres(int(minutes))
        return dit
    t = re.sub(r"\b(\d{1,2})\s*h(?:\s*(\d{2}))?\b", _heure, t)
    t = re.sub(r"\b1er\b", "premier", t)
    t = re.sub(r"\b1(?:re|ère)\b", "première", t)
    t = re.sub(r"\b2e\b", "deuxième", t)
    _ordinaux = {3: "troisième", 4: "quatrième", 5: "cinquième",
                 6: "sixième", 7: "septième", 8: "huitième",
                 9: "neuvième", 10: "dixième"}
    t = re.sub(r"\b(\d+)(?:e|ème)\b",
               lambda m: _ordinaux.get(
                   int(m.group(1)),
                   _nombre_en_lettres(int(m.group(1))) + "ième"), t)
    def _decimal(m):
        entier, fraction = m.group(1), m.group(2)
        dit_fraction = (_nombre_en_lettres(int(fraction))
                        if len(fraction) <= 2 else " ".join(
                            _UNITES[int(c)] for c in fraction))
        return (f"{_nombre_en_lettres(int(entier))} virgule "
                f"{dit_fraction}")
    t = re.sub(r"\b(\d+),(\d+)\b", _decimal, t)
    t = re.sub(r"\b\d{1,3}(?:[  .]\d{3})+\b",
               lambda m: _nombre_en_lettres(
                   int(re.sub(r"\D", "", m.group(0)))), t)
    # Négatif seulement en début de proposition, jamais dans une
    # plage de dates « 1914-1918 ».
    t = re.sub(r"(^|[\s(])-\s*(\d+)\b",
               lambda m: m.group(1) + "moins "
               + _nombre_en_lettres(int(m.group(2))), t)
    # Années et nombres dits naturellement (1867 → mille huit cent
    # soixante-sept), sans plafond silencieux.
    t = re.sub(r"\b\d+\b",
               lambda m: _nombre_en_lettres(int(m.group(0))), t)
    t = re.sub(r"\s+([,;:!?])", r"\1", t)
    t = re.sub(r"([.!?])\s+", r"\1 ", t)
    if t and t[-1] not in ".!?…":
        t += "."
    # Jamais de troncature silencieuse à 3000 caractères : la voix
    # doit dire tout le texte des sous-titres, le débit mesuré doit
    # porter sur les mêmes mots.
    return t


def segments_prosodie(texte: str) -> list:
    # Phrases séparées pour des pauses naturelles entre elles.
    return [p for p, _pause in segments_prosodie_detail(texte)]


def segments_prosodie_detail(texte: str) -> list:
    # [(phrase, pause_après_s)] selon la ponctuation finale : une
    # question respire plus qu'une affirmation, une suspension crée
    # l'attente. Phrases > 28 mots coupées aux ; : — (pause courte).
    t = preparer_texte_voix(texte)
    morceaux = [p.strip() for p in
                re.split(r"(?<=[.!?…])\s+", t) if p.strip()]
    if not morceaux:
        morceaux = [t] if t else []
    segments = []
    for phrase in morceaux:
        while len(phrase.split()) > 28:
            coupe = None
            for mm in re.finditer(r"[;:—]\s+", phrase):
                if 10 <= len(phrase[:mm.start()].split()) <= 28:
                    coupe = mm
            if coupe is None:
                break
            segments.append(
                (phrase[:coupe.start()].rstrip(";:— ") + ",", 0.16))
            phrase = phrase[coupe.end():].strip()
            if phrase:
                phrase = phrase[0].upper() + phrase[1:]
        if not phrase:
            continue
        if phrase.endswith(("?", "!")):
            pause = REGLAGES_KOKORO["pause_question_s"]
        elif phrase.endswith("…"):
            pause = REGLAGES_KOKORO["pause_suspension_s"]
        else:
            pause = REGLAGES_KOKORO["pause_phrase_s"]
        segments.append((phrase, pause))
    return segments or [(t, REGLAGES_KOKORO["pause_phrase_s"])]


# ——— Validation audio réelle du WAV produit ———
# Un fichier WAV présent et > 1 Ko ne prouve rien : Kokoro/Piper/say
# peuvent écrire un WAV parfaitement silencieux (modèle cassé, voix
# système absente, texte vidé par la préparation). C'est exactement le
# bug « vidéo prête mais aucun son » : le QC ne voyait qu'une piste.
# On mesure donc le volume réel (RMS + crête, en dBFS) avant montage.
SEUIL_VOLUME_MOYEN_DB = -50.0   # en dessous : inaudible
SEUIL_VOLUME_MAX_DB = -40.0     # crête en dessous : inaudible
DUREE_MIN_VOIX_S = 0.3


def _dbfs(valeur: float):
    if valeur <= 0:
        return None  # -inf dB : silence numérique total
    return round(20 * math.log10(valeur), 1)


def valider_wav(chemin) -> dict:
    """Mesure un WAV PCM (8/16/24/32 bits) sans ffmpeg : durée, RMS et
    crête en dBFS. `ok` seulement si réellement audible. La raison est
    exacte et en français, prête à montrer à Wallas."""
    chemin = Path(chemin)
    resultat = {"ok": False, "raison": "", "duree_secondes": 0.0,
                "volume_moyen_db": None, "volume_max_db": None,
                "frequence": None, "canaux": None,
                "taille_octets": chemin.stat().st_size
                if chemin.exists() else 0}
    if not chemin.exists() or resultat["taille_octets"] < 1000:
        resultat["raison"] = ("fichier voix absent ou trop petit "
                              f"({resultat['taille_octets']} octets)")
        return resultat
    try:
        import wave
        with wave.open(str(chemin), "rb") as w:
            canaux, largeur = w.getnchannels(), w.getsampwidth()
            frequence, frames = w.getframerate(), w.getnframes()
            brut = w.readframes(frames)
    except Exception as exc:
        resultat["raison"] = f"WAV illisible : {exc}"
        return resultat
    resultat["frequence"], resultat["canaux"] = frequence, canaux
    resultat["duree_secondes"] = round(frames / frequence, 2) \
        if frequence else 0.0
    if not frames or not frequence:
        resultat["raison"] = "WAV vide : aucun échantillon audio"
        return resultat
    # Échantillons normalisés [-1, 1], tous canaux confondus.
    if largeur == 1:        # 8 bits non signé
        echantillons = [(b - 128) / 128.0 for b in brut]
    elif largeur == 2:      # 16 bits signé (Kokoro, Piper, say LEI16)
        a = array.array("h")
        a.frombytes(brut[:len(brut) - len(brut) % 2])
        if sys.byteorder == "big":
            a.byteswap()
        echantillons = [x / 32768.0 for x in a]
    elif largeur == 3:      # 24 bits signé petit-boutiste
        echantillons = []
        for i in range(0, len(brut) - 2, 3):
            v = int.from_bytes(brut[i:i + 3], "little", signed=True)
            echantillons.append(v / 8388608.0)
    elif largeur == 4:      # 32 bits signé
        a = array.array("i")
        a.frombytes(brut[:len(brut) - len(brut) % 4])
        if sys.byteorder == "big":
            a.byteswap()
        echantillons = [x / 2147483648.0 for x in a]
    else:
        resultat["raison"] = f"WAV non pris en charge : {largeur * 8} bits"
        return resultat
    if not echantillons:
        resultat["raison"] = "WAV vide : aucun échantillon audio"
        return resultat
    rms = math.sqrt(sum(x * x for x in echantillons) / len(echantillons))
    crete = max(abs(x) for x in echantillons)
    resultat["volume_moyen_db"] = _dbfs(rms)
    resultat["volume_max_db"] = _dbfs(crete)
    if resultat["duree_secondes"] < DUREE_MIN_VOIX_S:
        resultat["raison"] = (f"voix trop courte : "
                              f"{resultat['duree_secondes']} s "
                              f"(minimum {DUREE_MIN_VOIX_S} s)")
    elif (resultat["volume_moyen_db"] is None
          or resultat["volume_moyen_db"] < SEUIL_VOLUME_MOYEN_DB
          or resultat["volume_max_db"] is None
          or resultat["volume_max_db"] < SEUIL_VOLUME_MAX_DB):
        moyen = ("-inf" if resultat["volume_moyen_db"] is None
                 else f"{resultat['volume_moyen_db']}")
        maxi = ("-inf" if resultat["volume_max_db"] is None
                else f"{resultat['volume_max_db']}")
        resultat["raison"] = (
            f"voix silencieuse/inaudible : volume moyen {moyen} dB, "
            f"max {maxi} dB (seuils : moyen >= {SEUIL_VOLUME_MOYEN_DB:.0f} "
            f"dB et max >= {SEUIL_VOLUME_MAX_DB:.0f} dB)")
    else:
        resultat["ok"] = True
    return resultat


# ——— Synthèse ———

_KOKORO_CACHE = {}
# Aucun moteur ne doit pendre la production indéfiniment (réseau Edge
# muet, binaire Piper bloqué) : au-delà, repli journalisé.
DELAI_SYNTHESE_S = 120


def _resultat_synthese(resultat) -> tuple:
    """(ok, raison) : les moteurs renvoient la cause exacte de
    l'échec, plus jamais un « synthèse en échec » sans diagnostic.
    Booléen accepté (doubles de test historiques)."""
    if isinstance(resultat, tuple):
        ok = bool(resultat[0])
        raison = str(resultat[1]) if len(resultat) > 1 else ""
        return ok, raison
    return bool(resultat), "" if resultat else "synthèse en échec"


def _raison_exception(exc: Exception) -> str:
    return f"{type(exc).__name__} : {exc}"[:300]


def _rogner_silence(audio, sr: int, seuil: float = 0.004,
                    garde_s: float = 0.03):
    # Retire les silences de bord ajoutés par Kokoro à chaque phrase
    # (blancs morts cumulés = effet « voix pourrie »), garde 30 ms.
    import numpy as np
    if len(audio) == 0:
        return audio
    indices = np.where(np.abs(audio) > seuil)[0]
    if len(indices) == 0:
        return audio
    garde = int(sr * garde_s)
    return audio[max(0, int(indices[0]) - garde):
                 min(len(audio), int(indices[-1]) + garde)]


def _ffmpeg_local():
    candidat = shutil.which("ffmpeg") or str(
        Path.home() / "bin" / "ffmpeg")
    if candidat and Path(candidat).exists():
        return candidat
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


async def _synthese_edge(texte: str, sortie: Path, voix: dict) -> tuple:
    # Edge TTS français gratuit sans clé -> MP3 -> WAV PCM 24 kHz
    # (même format que Kokoro pour le montage). Échec = (False,
    # raison exacte), le repli Kokoro/Piper prend le relais.
    mp3 = sortie.with_suffix(".edge.mp3")
    try:
        import edge_tts
        # Réseaux avec proxy d'entreprise : respecter https_proxy et
        # le bundle CA déclaré (sur le Mac de Wallas, aucun des deux).
        proxy = os.environ.get("https_proxy") or os.environ.get(
            "HTTPS_PROXY") or None
        ca = os.environ.get("SSL_CERT_FILE")
        if ca and Path(ca).exists():
            import ssl
            from edge_tts import communicate as _comm
            _comm.SSL_CTX = ssl.create_default_context(cafile=ca)
        await asyncio.wait_for(edge_tts.Communicate(
            preparer_texte_voix(texte), voix["voix"],
            rate=REGLAGES_EDGE["rate"], pitch=REGLAGES_EDGE["pitch"],
            volume=REGLAGES_EDGE["volume"], proxy=proxy).save(str(mp3)),
            timeout=DELAI_SYNTHESE_S)
        if not mp3.exists() or mp3.stat().st_size < 1000:
            return False, "Edge TTS : MP3 absent ou trop petit"
        ffmpeg = _ffmpeg_local()
        if not ffmpeg:
            return False, "ffmpeg absent pour convertir le MP3 Edge"
        proc = await asyncio.create_subprocess_exec(
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(mp3), "-ar", "24000", "-ac", "1",
            "-c:a", "pcm_s16le", str(sortie),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE)
        _out, err = await asyncio.wait_for(
            proc.communicate(), timeout=DELAI_SYNTHESE_S)
        if proc.returncode != 0:
            return False, ("conversion MP3 Edge échouée : "
                           + err.decode(errors="ignore")[-300:])
        ok = sortie.exists() and sortie.stat().st_size > 1000
        return ok, "" if ok else "WAV Edge absent ou trop petit"
    except Exception as exc:
        return False, "Edge TTS : " + _raison_exception(exc)
    finally:
        mp3.unlink(missing_ok=True)


def _synthese_kokoro(texte: str, sortie: Path, fichiers: list) -> tuple:
    try:
        from kokoro_onnx import Kokoro
        cle = str(fichiers[0])
        if cle not in _KOKORO_CACHE:
            _KOKORO_CACHE.clear()
            _KOKORO_CACHE[cle] = Kokoro(str(fichiers[0]), str(fichiers[1]))
        kokoro = _KOKORO_CACHE[cle]
        import numpy as np
        morceaux, frequence = [], 24000
        for phrase, pause in segments_prosodie_detail(texte):
            echantillons, sr = kokoro.create(
                phrase, voice=REGLAGES_KOKORO["voix"],
                speed=REGLAGES_KOKORO["vitesse"],
                lang=REGLAGES_KOKORO["langue"])
            frequence = int(sr) or frequence
            audio_phrase = np.asarray(echantillons, dtype=np.float32)
            if REGLAGES_KOKORO["rognage_silence"]:
                audio_phrase = _rogner_silence(audio_phrase, sr)
            morceaux.append(audio_phrase)
            morceaux.append(np.zeros(int(sr * pause), dtype=np.float32))
        audio = np.concatenate(morceaux) if morceaux else np.zeros(2400)
        # Crête douce à -1 dBFS avant loudnorm final, SANS amplifier
        # un quasi-silence : avant, une crête à -60 dB était gonflée
        # de x890 et passait le QC d'audibilité. Gain plafonné x4,
        # en dessous de 0,01 on laisse le QC refuser honnêtement.
        crete = float(np.max(np.abs(audio))) if len(audio) else 0.0
        if crete > 0.89:
            audio = audio * (0.89 / crete)
        elif 0.01 <= crete < 0.89:
            audio = audio * min(4.0, 0.89 / crete)
        _ecrire_wav(sortie, audio, frequence)
        ok = sortie.exists() and sortie.stat().st_size > 1000
        return ok, "" if ok else "WAV Kokoro absent ou trop petit"
    except Exception as exc:
        return False, "Kokoro : " + _raison_exception(exc)


def _ecrire_wav(sortie: Path, audio, sr: int) -> None:
    import struct
    import wave
    import numpy as np
    pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2")
    with wave.open(str(sortie), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


async def _synthese_piper(texte: str, sortie: Path, modele: Path,
                          voix: dict) -> tuple:
    dossier_python = Path(sys.executable).resolve().parent
    binaire = shutil.which("piper") or shutil.which("piper-tts") or next(
        (str(dossier_python / nom) for nom in ("piper", "piper-tts")
         if (dossier_python / nom).exists()), None)
    texte_prepare = " ".join(segments_prosodie(texte))
    if binaire:
        proc = await asyncio.create_subprocess_exec(
            binaire, "--model", str(modele),
            "--length-scale", "1.06",  # rythme un peu plus posé
            "--sentence-silence", "0.28",
            "--output_file", str(sortie),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            _out, err = await asyncio.wait_for(
                proc.communicate(texte_prepare.encode("utf-8")),
                timeout=DELAI_SYNTHESE_S)
        except asyncio.TimeoutError:
            proc.kill()
            return False, f"Piper : délai dépassé ({DELAI_SYNTHESE_S} s)"
        if proc.returncode != 0:
            return False, ("Piper : " + err.decode(errors="ignore")[-300:])
        ok = sortie.exists() and sortie.stat().st_size > 1000
        return ok, "" if ok else "WAV Piper absent ou trop petit"
    try:  # piper-tts installé en bibliothèque Python
        def _tache():
            try:
                from piper import PiperVoice
            except ImportError:
                from piper_tts import PiperVoice
            import wave
            v = PiperVoice.load(str(modele))
            with wave.open(str(sortie), "wb") as w:
                v.synthesize_wav(texte_prepare, w)
        await asyncio.wait_for(asyncio.to_thread(_tache),
                               timeout=DELAI_SYNTHESE_S)
        ok = sortie.exists() and sortie.stat().st_size > 1000
        return ok, "" if ok else "WAV Piper absent ou trop petit"
    except Exception as exc:
        return False, "Piper : " + _raison_exception(exc)


async def synthese(texte: str, sortie: Path, dossier_donnees: Path,
                   choix: str = VOIX_DEFAUT) -> dict:
    """Synthèse avec la voix choisie, replis honnêtes et journalisés.

    Ordre : voix choisie → replis LOCAUX publiables (Kokoro/Piper)
    → autres voix Edge (cloud, en dernier : choisir une voix locale
    ne doit pas envoyer le texte chez Microsoft au premier échec,
    et un réseau muet ne doit pas coûter 3 délais avant le local)
    → macOS say (maquette, licence dite) → espeak-ng → échec honnête.
    """
    sortie = Path(sortie)
    sortie.parent.mkdir(parents=True, exist_ok=True)
    # Chaque moteur est validé en volume réel : un WAV silencieux ne
    # vaut pas synthèse réussie, on essaie le moteur suivant et on
    # garde la raison exacte pour le diagnostic.
    raisons = []
    choisie = voix_par_id(choix)
    locaux = [v for v in VOIX_CATALOGUE
              if v["id"] != choix and v["moteur"] != "edge"]
    clouds = [v for v in VOIX_CATALOGUE
              if v["id"] != choix and v["moteur"] == "edge"]
    ordre = [choisie] + locaux + clouds
    for voix in ordre:
        fichiers = _fichiers_voix(voix, dossier_donnees)
        if not fichiers:
            raisons.append(f"{voix['nom']} : non installée")
            continue
        try:
            if voix["moteur"] == "edge":
                resultat = await _synthese_edge(texte, sortie, voix)
            elif voix["moteur"] == "kokoro":
                resultat = await asyncio.wait_for(
                    asyncio.to_thread(_synthese_kokoro, texte, sortie,
                                      fichiers),
                    timeout=DELAI_SYNTHESE_S)
            else:
                resultat = await _synthese_piper(
                    texte, sortie, fichiers[0], voix)
        except Exception as exc:
            resultat = (False, _raison_exception(exc))
        ok, raison = _resultat_synthese(resultat)
        if not ok:
            raisons.append(f"{voix['nom']} : {raison}")
            continue
        validation = valider_wav(sortie)
        if not validation["ok"]:
            raisons.append(f"{voix['nom']} : {validation['raison']}")
            continue
        repli = voix["id"] != choix
        mots = len(preparer_texte_voix(texte).split())
        return {"mots": mots,
                "duree_voix_secondes": validation["duree_secondes"],
                "debit_mesure_mots_min": mesurer_debit(
                    mots, validation["duree_secondes"]),
                "moteur": f"{voix['nom']} — {voix['licence']}"
                          + (" (repli : voix choisie indisponible ou "
                             "inaudible)" if repli else ""),
                "voix_id": voix["id"], "ok": True, "publiable": True,
                "validation": validation, "raisons_replis": raisons,
                "credit_description": voix["credit_description"]}
    say = shutil.which("say")
    if say:
        for nom in dict.fromkeys(
                (os.environ.get("STUDIO_IA_VOIX", "Thomas"),
                 "Amelie", "Thomas")):
            proc = await asyncio.create_subprocess_exec(
                say, "-v", nom, "-r", "168", "-o", str(sortie),
                "--data-format=LEI16@44100", preparer_texte_voix(texte),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE)
            try:
                await asyncio.wait_for(proc.communicate(),
                                       timeout=DELAI_SYNTHESE_S)
            except asyncio.TimeoutError:
                proc.kill()
                raisons.append(f"macOS say ({nom}) : délai dépassé")
                continue
            if proc.returncode == 0 and sortie.exists() \
                    and sortie.stat().st_size > 1000:
                validation = valider_wav(sortie)
                if validation["ok"]:
                    mots = len(preparer_texte_voix(texte).split())
                    return {"mots": mots,
                            "duree_voix_secondes":
                                validation["duree_secondes"],
                            "debit_mesure_mots_min": mesurer_debit(
                                mots, validation["duree_secondes"]),
                            "moteur": f"macOS say ({nom}) — maquette, "
                                      "licence macOS non commerciale : "
                                      "installe Kokoro dans le menu "
                                      "🎙 Voix pour publier",
                            "voix_id": "say", "ok": True,
                            "publiable": False,
                            "validation": validation,
                            "credit_description": ""}
                raisons.append(f"macOS say ({nom}) : "
                               f"{validation['raison']}")
            else:
                raisons.append(f"macOS say ({nom}) : échec "
                               f"(code {proc.returncode})")
    espeak = shutil.which("espeak-ng") or shutil.which("espeak")
    if espeak:
        proc = await asyncio.create_subprocess_exec(
            espeak, "-v", "fr", "-s", "158", "-w", str(sortie),
            preparer_texte_voix(texte),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            await asyncio.wait_for(proc.communicate(),
                                   timeout=DELAI_SYNTHESE_S)
        except asyncio.TimeoutError:
            proc.kill()
            raisons.append("espeak-ng : délai dépassé")
            proc = None
        if proc is not None and proc.returncode == 0 and sortie.exists() \
                and sortie.stat().st_size > 1000:
            validation = valider_wav(sortie)
            if validation["ok"]:
                mots = len(preparer_texte_voix(texte).split())
                return {"mots": mots,
                        "duree_voix_secondes":
                            validation["duree_secondes"],
                        "debit_mesure_mots_min": mesurer_debit(
                            mots, validation["duree_secondes"]),
                        "moteur": "espeak-ng local (fr) — installe "
                                  "Kokoro pour une voix réaliste",
                        "voix_id": "espeak", "ok": True,
                        "publiable": True, "validation": validation,
                        "credit_description": ""}
            raisons.append(f"espeak-ng : {validation['raison']}")
    detail = (" Détail exact : " + " ; ".join(raisons) + "."
              if raisons else "")
    return {"moteur": "aucune voix locale audible : installe Kokoro "
                      "dans le menu 🎙 Voix (gratuit, une fois), ou "
                      "clique « Tester l'audio » pour le diagnostic."
                      + detail,
            "voix_id": None, "ok": False, "publiable": False,
            "validation": valider_wav(sortie),
            "raisons": raisons, "credit_description": ""}

PHRASE_APERCU = ("Bonjour Wallas. Voici ma voix. Je vais raconter des "
                 "histoires étonnantes, avec des images réelles et des "
                 "faits vérifiés.")


async def apercu(voix_id: str, dossier_donnees: Path) -> dict:
    """Aperçu audio d'une voix précise, pour choisir à l'oreille."""
    voix = voix_par_id(voix_id)
    sortie = dossier_voix(dossier_donnees) / f"apercu-{voix_id}.wav"
    fichiers = _fichiers_voix(voix, dossier_donnees)
    if not fichiers:
        return {"ok": False, "message": f"{voix['nom']} n'est pas encore "
                                        "installée : clique Installer."}
    sortie.parent.mkdir(parents=True, exist_ok=True)
    try:
        if voix["moteur"] == "edge":
            resultat = await _synthese_edge(PHRASE_APERCU, sortie, voix)
        elif voix["moteur"] == "kokoro":
            resultat = await asyncio.wait_for(
                asyncio.to_thread(_synthese_kokoro, PHRASE_APERCU,
                                  sortie, fichiers),
                timeout=DELAI_SYNTHESE_S)
        else:
            resultat = await _synthese_piper(
                PHRASE_APERCU, sortie, fichiers[0], voix)
    except Exception as exc:
        resultat = (False, _raison_exception(exc))
    ok, raison = _resultat_synthese(resultat)
    if not ok:
        return {"ok": False, "chemin": None,
                "message": f"Aperçu impossible : {raison}"}
    validation = valider_wav(sortie)
    if not validation["ok"]:
        return {"ok": False, "chemin": None, "validation": validation,
                "message": f"Aperçu de {voix['nom']} inaudible : "
                           f"{validation['raison']}. Réinstalle la voix "
                           "ou clique « Tester l'audio »."}
    return {"ok": True, "chemin": str(sortie), "validation": validation,
            "message": ""}
