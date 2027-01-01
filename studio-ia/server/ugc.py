"""STUDIO-IA — mode UGC (présentateur face caméra), 2026-12-30.

Contexte : « Muse Vidéo » = Muse Video 2 de Meta (16/12/2026),
très fort en UGC selfie parlé (image + voix + lip-sync en une
prise, 4-30 s, 720p, 9:16 possible). Il existe une API développeur
officielle (Meta Model API, ``muse-video-2.0``) mais PAYANTE :
0,08 $/seconde de vidéo générée ET d'entrée, carte bancaire et
clé ``MODEL_API_KEY`` requises, aucun palier gratuit documenté.
Règle de Wallas : gratuit/local d'abord, jamais de payant
silencieux. Ce module ne génère donc RIEN et n'appelle aucune API :
il prépare un plan UGC complet et honnête, utilisable avec

- ``agnes`` : Agnes Video 2.5 Flash déjà intégré (gratuit promo,
  clips 4-12 s, ~1 req/min). Limite honnête : Agnes ne garantit
  ni dialogue parlé ni lip-sync ; le script est alors porté par
  la voix TTS du studio par-dessus le plan, sous-titres brûlés.
- ``muse`` : prompts prêts pour Muse Video 2 (dans l'app Muse
  via Bulle, ou API Meta si Wallas valide un budget). Coût estimé
  affiché AVANT, génération jamais déclenchée ici.
- ``local`` : Wallas se filme lui-même (le vrai UGC gratuit) ou
  présentateur graphique + voix locale. Aucun faux humain local :
  un Mac Intel 8 Go ne fait pas tourner un avatar photoréaliste.

Garde-fous non négociables (plateformes + honnêteté) :
- présentateur IA étiqueté à l'écran (« Présentateur généré par
  IA ») dans les sous-titres ASS, plus les bascules IA de chaque
  plateforme dans la checklist de publication ;
- si sponsorisé/affiliation : mention « Publicité » à l'écran et
  bascule commerciale séparée (TikTok contenu commercial,
  YouTube promotion payante, Meta partenariat rémunéré) ;
- jamais de faux témoignage : un présentateur fictif ne dit pas
  « je l'ai acheté / testé / adoré ». Le module détecte ces
  formulations et propose une réécriture en présentation.
"""
from __future__ import annotations

import math
import re

PRIX_MUSE_USD_PAR_SECONDE = 0.08  # Meta Model API, vérifié 30/12/2026
DUREE_MAX_CLIP = {"muse": 30, "agnes": 12, "local": 60}
DEBIT_MOTS_MIN_DEFAUT = 150  # français parlé naturel, UGC
ETIQUETTE_IA = "Présentateur généré par IA"
ETIQUETTE_PUB = "Publicité"

# Formulations de faux témoignage pour un présentateur fictif.
_FAUX_TEMOIGNAGE = [
    r"\bje l['’]ai (acheté|testé|essayé|utilisé|commandé)\b",
    r"\bj['’]ai (acheté|testé|essayé|utilisé|commandé)\b",
    r"\bje (l['’])?utilise (depuis|tous les jours|chaque jour)\b",
    r"\bça a changé ma vie\b",
    r"\bmon (avis|retour) (honnête|après \d+ (jours|semaines|mois))\b",
    r"\bje ne peux plus m['’]en passer\b",
]
_PERSONNE_REELLE = [
    r"\b(comme|imite|ressemble à|voix de|visage de)\s+"
    r"(une célébrité|un influenceur connu|un acteur|une actrice)\b",
]


def estimer_duree_s(script: str,
                    debit_mots_min: float = DEBIT_MOTS_MIN_DEFAUT) -> float:
    mots = len(re.findall(r"\S+", str(script or "")))
    if not mots:
        return 0.0
    return round(mots / max(float(debit_mots_min), 60) * 60, 1)


def decouper_script(script: str, duree_max_s: int,
                    debit_mots_min: float = DEBIT_MOTS_MIN_DEFAUT) -> list:
    """Découpe en prises parlées tenant dans un clip fournisseur.

    Coupe aux phrases d'abord, puis aux virgules si une phrase
    dépasse seule la durée d'un clip. Chaque segment porte son
    texte exact à dire et sa durée estimée."""
    texte = " ".join(str(script or "").split())
    if not texte:
        return []
    phrases = [p.strip() for p in
               re.split(r"(?<=[.!?…])\s+", texte) if p.strip()]
    morceaux = []
    for phrase in phrases:
        while estimer_duree_s(phrase, debit_mots_min) > duree_max_s:
            # Coupe à la dernière virgule avant la limite, sinon au mot.
            mots = phrase.split()
            max_mots = max(3, int(duree_max_s * debit_mots_min / 60))
            tete = " ".join(mots[:max_mots])
            virgule = tete.rfind(",")
            if virgule > len(tete) // 3:
                morceaux.append(tete[:virgule + 1].strip())
                phrase = (tete[virgule + 1:] + " " +
                          " ".join(mots[max_mots:])).strip()
            else:
                morceaux.append(tete)
                phrase = " ".join(mots[max_mots:]).strip()
        if phrase:
            morceaux.append(phrase)
    segments, courant = [], ""
    for morceau in morceaux:
        candidat = f"{courant} {morceau}".strip()
        if courant and estimer_duree_s(candidat,
                                       debit_mots_min) > duree_max_s:
            segments.append(courant)
            courant = morceau
        else:
            courant = candidat
    if courant:
        segments.append(courant)
    return [{"texte": s,
             "duree_estimee_s": max(2.0, estimer_duree_s(s, debit_mots_min))}
            for s in segments]


def alertes_honnetete(script: str, sponsorise: bool,
                      marque: str = "") -> list:
    """Alertes bloquantes/à corriger avant toute génération."""
    alertes = []
    bas = str(script or "").lower()
    for motif in _FAUX_TEMOIGNAGE:
        if re.search(motif, bas):
            alertes.append({
                "niveau": "bloquant",
                "message": "Faux témoignage détecté : un présentateur "
                           "généré par IA n'a rien acheté ni testé. "
                           "Réécrire en présentation (« voici ce que "
                           "fait… », « le produit promet… ») ou filmer "
                           "un vrai retour d'expérience.",
            })
            break
    for motif in _PERSONNE_REELLE:
        if re.search(motif, bas):
            alertes.append({
                "niveau": "bloquant",
                "message": "Imitation d'une personne réelle interdite : "
                           "présentateur fictif uniquement, aucun "
                           "visage ni voix de célébrité/influenceur.",
            })
            break
    if sponsorise and not str(marque or "").strip():
        alertes.append({
            "niveau": "bloquant",
            "message": "Contenu sponsorisé sans marque nommée : "
                       "indiquer la marque pour la mention "
                       "« Publicité — partenariat avec … ».",
        })
    return alertes


def prompt_ugc(segment_texte: str, presentateur: str, produit: str,
               decor: str, fournisseur: str) -> str:
    """Prompt UGC selfie prêt à coller, par fournisseur.

    Muse : dialogue exact entre guillemets (il génère la voix).
    Agnes : pas de dialogue garanti, on demande le geste/regard
    caméra et le studio pose la voix TTS + sous-titres par-dessus."""
    presentateur = (presentateur or
                    "une personne fictive d'environ 30 ans, tenue "
                    "simple du quotidien, visage naturel sans filtre")
    decor = decor or "une pièce de vie ordinaire, lumière de fenêtre"
    produit_txt = (f" Elle/il tient et montre : {produit}."
                   if str(produit or "").strip() else "")
    base = (f"Vertical 9:16 selfie video filmed on a phone, handheld "
            f"with slight natural shake, slightly off-center. "
            f"Presenter: {presentateur}. Setting: {decor}."
            f"{produit_txt} One continuous shot, eye contact with "
            f"the lens, already talking when the clip starts, "
            f"natural micro-expressions, no text, no watermark, "
            f"no logo overlay.")
    if fournisseur == "muse":
        return (base + f' She/he says in French, casual and '
                f'conversational, exact words: "{segment_texte}" '
                f"Audio: quiet room, only her/his voice, no music.")
    return (base + " She/he gestures naturally toward the camera "
            "as if explaining something to a friend; mouth movement "
            "is not required (voice-over added in editing).")


def _ts_ass(secondes: float) -> str:
    secondes = max(0.0, float(secondes))
    h = int(secondes // 3600)
    m = int((secondes % 3600) // 60)
    s = secondes % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _ts_srt(secondes: float) -> str:
    secondes = max(0.0, float(secondes))
    h = int(secondes // 3600)
    m = int((secondes % 3600) // 60)
    s = int(secondes % 60)
    ms = int(round((secondes - int(secondes)) * 1000))
    if ms == 1000:
        s, ms = s + 1, 0
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _ass_texte(texte: str) -> str:
    return (str(texte or "").replace("\\", "\\\\")
            .replace("{", "(").replace("}", ")").replace("\n", " "))


def sous_titres_ass(segments: list, sponsorise: bool = False,
                    marque: str = "", largeur: int = 720,
                    hauteur: int = 1280) -> str:
    """ASS 9:16 : sous-titres bas (zone sûre) + étiquette IA en
    haut pendant toute la vidéo (+ Publicité si sponsorisé)."""
    total = sum(s["duree_estimee_s"] for s in segments) or 1
    etiquette = ETIQUETTE_IA
    if sponsorise:
        etiquette += f" · {ETIQUETTE_PUB}"
        if str(marque or "").strip():
            etiquette += f" — partenariat avec {marque.strip()}"
    lignes = [
        "[Script Info]",
        "Title: STUDIO-IA UGC",
        "ScriptType: v4.00+",
        f"PlayResX: {largeur}",
        f"PlayResY: {hauteur}",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, "
        "SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, "
        "MarginV, Encoding",
        # Alignment 2 = bas-centre, marge basse au-dessus de l'UI TikTok.
        f"Style: UGC,Arial,{max(28, largeur // 18)},&H00FFFFFF,"
        f"&H000000FF,&H00000000,&H90000000,-1,0,0,0,100,100,0,0,1,3,1,"
        f"2,40,40,{int(hauteur * 0.16)},1",
        # Alignment 8 = haut-centre pour l'étiquette permanente.
        f"Style: Etiquette,Arial,{max(20, largeur // 28)},&H00FFFFFF,"
        f"&H000000FF,&H00000000,&H90000000,-1,0,0,0,100,100,0,0,1,2,0,"
        f"8,30,30,{int(hauteur * 0.04)},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, "
        "MarginV, Effect, Text",
        f"Dialogue: 1,{_ts_ass(0)},{_ts_ass(total)},Etiquette,,0,0,0,,"
        f"{_ass_texte(etiquette)}",
    ]
    debut = 0.0
    for segment in segments:
        fin = debut + segment["duree_estimee_s"]
        lignes.append(
            f"Dialogue: 0,{_ts_ass(debut)},{_ts_ass(fin)},UGC,,0,0,0,,"
            f"{_ass_texte(segment['texte'])}")
        debut = fin
    return "\n".join(lignes) + "\n"


def sous_titres_srt(segments: list) -> str:
    blocs, debut = [], 0.0
    for i, segment in enumerate(segments, 1):
        fin = debut + segment["duree_estimee_s"]
        blocs.append(f"{i}\n{_ts_srt(debut)} --> {_ts_srt(fin)}\n"
                     f"{segment['texte']}\n")
        debut = fin
    return "\n".join(blocs)


def checklist_publication(sponsorise: bool) -> dict:
    """Bascules à activer à la main avant publication (le studio
    ne publie rien tout seul en mode UGC)."""
    base = {
        "tiktok": ["Activer « Contenu généré par IA » (Plus d'options)"],
        "youtube": ["Répondre Oui à « Utilisation de l'IA » "
                    "(contenu synthétique réaliste) à l'envoi"],
        "meta": ["Activer l'étiquette IA (« AI info ») sur le Reel/la "
                 "publication Facebook-Instagram"],
    }
    if sponsorise:
        base["tiktok"].append(
            "Activer la divulgation de contenu commercial "
            "(promouvoir une marque / son propre produit)")
        base["youtube"].append(
            "Cocher « Promotion payante » et nommer le sponsor "
            "dans la vidéo et la description")
        base["meta"].append(
            "Activer « Partenariat rémunéré » et taguer la marque")
    for plateforme in base:
        base[plateforme].append(
            "Garder l'étiquette brûlée à l'écran et la mention IA "
            "dans la légende : l'étiquette plateforme ne suffit pas "
            "partout, et inversement")
    return base


def legende(sujet: str, sponsorise: bool, marque: str = "") -> str:
    morceaux = [str(sujet or "").strip(),
                "Présentateur généré par IA — vidéo créée avec "
                "l'aide de l'IA, ce n'est pas un témoignage client."]
    if sponsorise:
        morceaux.append(
            f"Publicité — partenariat rémunéré"
            f"{' avec ' + marque.strip() if str(marque or '').strip() else ''}.")
    morceaux.append("#IA #contenugénéréparIA"
                     + (" #publicité #partenariat" if sponsorise else ""))
    return "\n".join(m for m in morceaux if m)


def commande_ffmpeg(clips: list, fichier_ass: str, sortie: str,
                    largeur: int = 720, hauteur: int = 1280) -> list:
    """Assemblage local : clips 9:16 concaténés, sous-titres +
    étiquette brûlés, audio AAC. Liste d'arguments (pas de shell)."""
    if not clips:
        raise ValueError("Aucun clip à assembler.")
    args = ["ffmpeg", "-y"]
    for clip in clips:
        args += ["-i", str(clip)]
    filtres = []
    for i in range(len(clips)):
        filtres.append(
            f"[{i}:v]scale={largeur}:{hauteur}:"
            f"force_original_aspect_ratio=increase,"
            f"crop={largeur}:{hauteur},setsar=1,fps=24[v{i}]")
    entrees = "".join(f"[v{i}][{i}:a]" for i in range(len(clips)))
    filtres.append(f"{entrees}concat=n={len(clips)}:v=1:a=1[vcat][acat]")
    ass = str(fichier_ass).replace("\\", "/").replace(":", "\\:")
    filtres.append(f"[vcat]ass='{ass}'[vout]")
    args += ["-filter_complex", ";".join(filtres),
             "-map", "[vout]", "-map", "[acat]",
             "-c:v", "libx264", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "160k", str(sortie)]
    return args


def plan_ugc(script: str, sujet: str = "", produit: str = "",
             presentateur: str = "", decor: str = "",
             fournisseur: str = "agnes", sponsorise: bool = False,
             marque: str = "",
             debit_mots_min: float = DEBIT_MOTS_MIN_DEFAUT) -> dict:
    """Plan UGC complet, sans aucun appel réseau ni génération."""
    fournisseur = str(fournisseur or "agnes").lower()
    if fournisseur not in DUREE_MAX_CLIP:
        raise ValueError(
            f"Fournisseur UGC inconnu : {fournisseur!r} "
            f"(agnes, muse ou local).")
    if not str(script or "").strip():
        raise ValueError("Script UGC vide : écrire le texte exact "
                         "que le présentateur doit dire.")
    duree_max = DUREE_MAX_CLIP[fournisseur]
    segments = decouper_script(script, duree_max, debit_mots_min)
    duree_totale = round(sum(s["duree_estimee_s"] for s in segments), 1)
    for i, segment in enumerate(segments, 1):
        segment["prise"] = i
        segment["prompt"] = prompt_ugc(
            segment["texte"], presentateur, produit, decor, fournisseur)
        # Durée de clip à demander : arrondi supérieur, borné fournisseur.
        segment["duree_clip_s"] = int(min(
            duree_max, max(4, math.ceil(segment["duree_estimee_s"]))))
    cout_muse = round(
        sum(s["duree_clip_s"] for s in segments)
        * PRIX_MUSE_USD_PAR_SECONDE, 2)
    alertes = alertes_honnetete(script, sponsorise, marque)
    notes = {
        "agnes": "Agnes Video 2.5 Flash (gratuit promo, ~1 req/min, "
                 "clips 4-12 s) : dialogue/lip-sync non garantis, la "
                 "voix TTS du studio porte le script, sous-titres "
                 "brûlés. Qualité UGC inférieure à Muse : à juger "
                 "sur un test réel.",
        "muse": f"Muse Video 2 : {cout_muse:.2f} $ estimés pour "
                f"{sum(s['duree_clip_s'] for s in segments)} s "
                f"générées (0,08 $/s, Meta Model API, hors reprises "
                f"et hors vidéo d'entrée). PAYANT : rien n'est "
                f"déclenché sans budget validé par Wallas et clé "
                f"collée dans Mes clés API. Alternative sans carte : "
                f"demander les prises à Bulle dans l'app Muse "
                f"(max 6 clips par message), puis les importer ici.",
        "local": "Local gratuit : Wallas se filme face caméra "
                 "(vrai UGC, le plus crédible) ou présentateur "
                 "graphique + voix locale. Aucun avatar "
                 "photoréaliste local sur Mac Intel 8 Go.",
    }
    plan = {
        "ok": not any(a["niveau"] == "bloquant" for a in alertes),
        "fournisseur": fournisseur,
        "format": "9:16",
        "resolution": "720x1280",
        "duree_totale_estimee_s": duree_totale,
        "nb_prises": len(segments),
        "segments": segments,
        "alertes": alertes,
        "note_fournisseur": notes[fournisseur],
        "cout_muse_estime_usd": cout_muse,
        "etiquette_ecran": ETIQUETTE_IA + (
            f" · {ETIQUETTE_PUB}" if sponsorise else ""),
        "legende": legende(sujet or produit, sponsorise, marque),
        "checklist_publication": checklist_publication(sponsorise),
        "sous_titres_ass": sous_titres_ass(segments, sponsorise, marque),
        "sous_titres_srt": sous_titres_srt(segments),
        "publication": "Aucune publication automatique : validation "
                       "humaine + bascules plateforme à la main.",
    }
    plan["pack_prompts"] = pack_prompts(plan)
    return plan


def infos_ugc() -> dict:
    return {
        "ok": True,
        "mode": "UGC présentateur face caméra 9:16",
        "fournisseurs": {
            "agnes": "Gratuit promo déjà intégré, clips 4-12 s, "
                     "lip-sync non garanti (voix TTS du studio).",
            "muse": "Muse Video 2 (Meta) : le meilleur UGC parlé, "
                    "API officielle mais payante 0,08 $/s, jamais "
                    "déclenchée sans budget validé. Dans l'app Muse "
                    "via Bulle : max 6 clips par message.",
            "local": "Wallas face caméra ou présentateur graphique "
                     "+ voix locale, 100 % gratuit.",
        },
        "regles": [
            "Étiquette « Présentateur généré par IA » brûlée à "
            "l'écran + bascule IA de chaque plateforme.",
            "Sponsorisé/affiliation = mention Publicité à l'écran "
            "+ bascule commerciale séparée sur chaque plateforme.",
            "Jamais de faux témoignage ni d'imitation de personne "
            "réelle ; présentateur fictif qui présente, pas un "
            "client qui raconte.",
            "Validation humaine avant publication, aucune "
            "publication automatique en mode UGC.",
        ],
    }


def pack_prompts(plan: dict) -> str:
    """Texte prêt à coller dans l'app Muse (ou Agnes), prise par
    prise, pour le flux semi-automatique sans API payante :
    générer là-bas, importer le MP4 ici, étiqueter/monter ici."""
    lignes = [
        "MODE UGC STUDIO-IA — prompts à coller un par un",
        f"Fournisseur visé : {plan.get('fournisseur', '')} · "
        f"{plan.get('nb_prises', 0)} prise(s) 9:16 · "
        f"~{plan.get('duree_totale_estimee_s', 0)} s",
        "Rappel : présentateur fictif, aucun faux témoignage, "
        "étiquette IA ajoutée au montage dans STUDIO-IA.",
        "",
    ]
    for segment in plan.get("segments", []):
        lignes += [
            f"--- Prise {segment['prise']} "
            f"({segment['duree_clip_s']} s, 9:16) ---",
            f"Texte à dire : {segment['texte']}",
            "Prompt :",
            segment["prompt"],
            "",
        ]
    lignes.append(
        "Après génération : importer chaque MP4 dans STUDIO-IA, "
        "assembler avec les sous-titres ASS du plan (étiquette "
        "« Présentateur généré par IA » brûlée), contrôler le "
        "résultat, puis activer les bascules IA/commerciales de "
        "chaque plateforme avant publication manuelle.")
    return "\n".join(lignes)


def verifier_clip_importe(metadonnees: dict) -> dict:
    """Contrôle d'un clip UGC importé (métadonnées ffprobe déjà
    lues par l'appelant) : vertical, durée, piste audio."""
    problemes = []
    largeur = int(metadonnees.get("largeur") or 0)
    hauteur = int(metadonnees.get("hauteur") or 0)
    duree = float(metadonnees.get("duree_s") or 0)
    if not largeur or not hauteur:
        problemes.append("Dimensions illisibles : fichier vidéo "
                         "invalide ou ffprobe absent.")
    elif hauteur <= largeur:
        problemes.append(
            f"Format {largeur}x{hauteur} non vertical : l'UGC "
            f"STUDIO-IA est en 9:16 (ex. 720x1280). Régénérer en "
            f"9:16 plutôt que recadrer un visage.")
    if duree and not (2 <= duree <= 65):
        problemes.append(
            f"Durée {duree:.0f} s hors plage UGC (2-65 s par "
            f"prise importée).")
    if metadonnees.get("audio") is False:
        problemes.append(
            "Aucune piste audio : voix TTS du studio à poser au "
            "montage, ou régénérer avec dialogue (Muse).")
    return {"ok": not problemes, "problemes": problemes,
            "largeur": largeur, "hauteur": hauteur,
            "duree_s": duree}
