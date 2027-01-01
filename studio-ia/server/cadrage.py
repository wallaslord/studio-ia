"""STUDIO-IA v6.1 — cadrage intelligent des visuels réels.

Preuve Mac du 2026-12-30 : le diplôme Nobel de Marie Curie, image
horizontale, était recadré au centre en vertical — texte coupé,
illisible, « on voit rien du tout ». Le crop aveugle plein écran est
donc interdit dès qu'il détruit le visuel :

- document / diplôme / affiche / image incompatible avec le format :
  image ENTIÈRE contenue sur fond flou élégant issu de l'image
  elle-même, texte lisible, léger zoom lent sur l'ensemble ;
- portrait / sujet : recadrage centré sur le sujet (détection visage
  locale OpenCV si disponible, sinon zone sûre haut-centre), jamais
  de visage coupé ;
- paysage compatible : plein écran Ken Burns dans la zone sûre ;
- vidéo stock : même logique selon orientation et perte au crop.

Chaque scène journalise son mode de cadrage ; le QC vérifie qu'aucun
document n'a subi un crop aveugle.
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

_MOTS_DOCUMENT = (
    "diplome", "diploma", "certificat", "certificate", "nobel prize",
    "prix nobel", "manuscrit", "manuscript", "lettre", "letter",
    "document", "page", "affiche", "poster", "carte", "map",
    "gravure", "engraving", "journal", "newspaper", "livre", "book",
    "cahier", "notebook", "archive document", "brevet", "patent",
    "partition", "score sheet", "plan", "blueprint", "inscription",
    "plaque", "tombe", "tombstone", "gravestone",
)
_MOTS_PORTRAIT = (
    "portrait", "visage", "face", "headshot", "buste", "bust",
)


def _plat(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", str(t or ""))
                   if not unicodedata.combining(c)).lower()


def _dimensions_image(chemin) -> tuple:
    try:
        from PIL import Image
        with Image.open(chemin) as img:
            return img.size
    except Exception:
        return (0, 0)


def _part_fond_clair(chemin) -> float:
    """Proportion de pixels très clairs : un document scanné est
    majoritairement papier clair, une photo de scène non."""
    try:
        from PIL import Image
        with Image.open(chemin) as img:
            petit = img.convert("L").resize((96, 96))
            pixels = list(petit.getdata())
        return sum(1 for p in pixels if p > 200) / max(1, len(pixels))
    except Exception:
        return 0.0


def _centre_visage(chemin):
    """Détection visage 100 % locale si OpenCV est présent sur la
    machine ; sinon None et la zone sûre prend le relais. Aucun envoi
    réseau, aucun modèle téléchargé en silence."""
    try:
        import cv2  # type: ignore
        img = cv2.imread(str(chemin))
        if img is None:
            return None
        gris = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        cascade = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        visages = cascade.detectMultiScale(gris, 1.1, 5, minSize=(60, 60))
        if len(visages) == 0:
            return None
        x, y, w, h = max(visages, key=lambda v: v[2] * v[3])
        hauteur, largeur = gris.shape
        return {"x": (x + w / 2) / largeur, "y": (y + h / 2) / hauteur,
                "part": (w * h) / max(1, largeur * hauteur)}
    except Exception:
        return None


def perte_crop(largeur_src: int, hauteur_src: int,
               largeur_cible: int, hauteur_cible: int) -> float:
    """Part de l'image perdue si on la recadre plein écran (cover)."""
    if not largeur_src or not hauteur_src:
        return 0.0
    ratio_src = largeur_src / hauteur_src
    ratio_cible = largeur_cible / hauteur_cible
    if ratio_src > ratio_cible:      # trop large : on coupe les côtés
        return 1 - ratio_cible / ratio_src
    return 1 - ratio_src / ratio_cible  # trop haut : on coupe haut/bas


def analyser_visuel(media: dict, largeur_cible: int,
                    hauteur_cible: int) -> dict:
    """Nature du visuel + mode de cadrage décidé, avec la raison.

    Modes : ``fond_flou_contenu`` (image entière lisible),
    ``portrait_sujet`` (crop centré sujet), ``plein_ecran`` (cover
    Ken Burns quand la perte est faible).
    """
    titre = _plat(media.get("titre") or "")
    chemin = media.get("chemin_local") or ""
    largeur = int(media.get("largeur") or 0)
    hauteur = int(media.get("hauteur") or 0)
    if (not largeur or not hauteur) and chemin and \
            media.get("type") != "video":
        largeur, hauteur = _dimensions_image(chemin)
    perte = perte_crop(largeur, hauteur, largeur_cible, hauteur_cible)
    est_document = any(m in titre for m in _MOTS_DOCUMENT)
    part_claire = 0.0
    if not est_document and chemin and media.get("type") != "video" \
            and perte > 0.35:
        part_claire = _part_fond_clair(chemin)
        # Papier clair dominant + gros crop = document probable même
        # si le titre ne le dit pas.
        est_document = part_claire > 0.55
    est_portrait = any(m in titre for m in _MOTS_PORTRAIT)
    visage = None
    if not est_document and chemin and media.get("type") != "video":
        visage = _centre_visage(chemin)
        if visage:
            est_portrait = True
    orientation = ("paysage" if largeur > hauteur * 1.15 else
                   "portrait" if hauteur > largeur * 1.15 else "carre")
    if est_document and perte > 0.18:
        mode = "fond_flou_contenu"
        raison = ("document/texte : image entière contenue sur fond "
                  "flou, jamais coupée au centre")
        nature = "document"
    elif perte > 0.45:
        # Incompatible avec le format : contenir plutôt que détruire,
        # même pour une photo (groupe, paysage très large en vertical).
        mode = "fond_flou_contenu"
        raison = (f"perte au recadrage {round(perte * 100)} % : image "
                  "entière sur fond flou plutôt que coupée")
        nature = "portrait" if est_portrait else "paysage"
    elif est_portrait and perte > 0.12:
        mode = "portrait_sujet"
        raison = ("portrait : recadrage centré sur le sujet, zone sûre, "
                  "visage jamais coupé")
        nature = "portrait"
    else:
        mode = "plein_ecran"
        raison = (f"perte au recadrage {round(perte * 100)} % : plein "
                  "écran Ken Burns dans la zone sûre")
        nature = "portrait" if est_portrait else "paysage"
    return {"mode": mode, "nature": nature, "orientation": orientation,
            "largeur_source": largeur, "hauteur_source": hauteur,
            "perte_crop": round(perte, 3), "raison": raison,
            "visage": visage, "part_fond_clair": round(part_claire, 3)}


def _finitions(caps: dict, duree: float) -> list:
    morceaux = []
    if caps.get("eq"):
        morceaux.append("eq=saturation=1.08:contrast=1.05:brightness=0.01")
    if caps.get("vignette"):
        morceaux.append("vignette=angle=PI/5")
    if caps.get("fade"):
        morceaux.append("fade=t=in:st=0:d=0.35")
        morceaux.append(f"fade=t=out:st={max(0.0, duree - 0.35):.2f}:d=0.35")
    morceaux.append("fps=30")
    morceaux.append("format=yuv420p")
    return morceaux


def graphe_cadrage(media: dict, largeur: int, hauteur: int, duree: float,
                   index: int, caps: dict, analyse: dict = None) -> str:
    """Filtergraph complet [0:v]…[v] selon le mode de cadrage.

    Le fond flou utilise split + boxblur (présent dans tous les builds
    ffmpeg, y compris imageio) : fond = image plein écran floutée et
    assombrie, premier plan = image entière contenue, centrée, avec
    un léger zoom lent quand zoompan est disponible.
    """
    analyse = analyse or analyser_visuel(media, largeur, hauteur)
    mode = analyse["mode"]
    fin = ",".join(_finitions(caps, duree))
    frames = max(30, int(duree * 30))
    if mode == "fond_flou_contenu":
        # Premier plan contenu à 94 % du cadre, jamais coupé.
        boite_l, boite_h = int(largeur * 0.94), int(hauteur * 0.94)
        avant = (f"scale={boite_l}:{boite_h}:"
                 "force_original_aspect_ratio=decrease")
        if media.get("type") != "video" and caps.get("zoompan") \
                and analyse.get("largeur_source"):
            # Zoom très lent sur l'image contenue, à ses dimensions
            # exactes (aucune déformation) : le document reste entier
            # et lisible du début à la fin (zoom max +6 %).
            ratio = min(boite_l / analyse["largeur_source"],
                        boite_h / analyse["hauteur_source"])
            cl = max(2, int(analyse["largeur_source"] * ratio) // 2 * 2)
            ch = max(2, int(analyse["hauteur_source"] * ratio) // 2 * 2)
            avant += (f",zoompan=z='min(zoom+0.00035,1.06)':"
                      "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                      f"d={frames}:s={cl}x{ch}:fps=30")
        # boxblur/eq seulement si ce ffmpeg les a : le repli minimal
        # (caps tout à False) les exigeait quand même et échouait
        # donc aussi, document impossible à monter.
        flou = ",boxblur=28:2" if caps.get("boxblur", True) else ""
        assombrir = (",eq=brightness=-0.16:saturation=0.85"
                     if caps.get("eq") else "")
        return (
            "[0:v]split=2[fond][avant];"
            f"[fond]scale={largeur}:{hauteur}:"
            "force_original_aspect_ratio=increase,"
            f"crop={largeur}:{hauteur}{flou}{assombrir}[fondflou];"
            f"[avant]{avant}[contenu];"
            "[fondflou][contenu]overlay=(W-w)/2:(H-h)/2,"
            f"{fin}[v]")
    if mode == "portrait_sujet":
        visage = analyse.get("visage") or {}
        cx = min(0.85, max(0.15, float(visage.get("x", 0.5))))
        # Crop cover centré sur le sujet ; verticalement on garde la
        # tête : fenêtre calée sur le haut du cadre sauf visage bas.
        cy = min(0.7, max(0.2, float(visage.get("y", 0.35))))
        base = (f"scale={largeur}:{hauteur}:"
                "force_original_aspect_ratio=increase,"
                f"crop={largeur}:{hauteur}:"
                f"x='(iw-{largeur})*{cx:.2f}':"
                f"y='(ih-{hauteur})*{cy:.2f}'")
        return f"[0:v]{base},{fin}[v]"
    # Plein écran Ken Burns (photo) ou lecture (vidéo stock).
    if media.get("type") != "video" and caps.get("zoompan"):
        sens = index % 4
        zoom = ("min(zoom+0.0007,1.16)" if sens % 2 == 0
                else "if(eq(on,1),1.16,max(zoom-0.0007,1.0))")
        x = "iw/2-(iw/zoom/2)" if sens < 2 else f"(iw-iw/zoom)*on/{frames}"
        y = "ih/2-(ih/zoom/2)" if sens % 2 == 0 else f"(ih-ih/zoom)*on/{frames}"
        base = (f"scale={int(largeur * 1.25)}:{int(hauteur * 1.25)}:"
                "force_original_aspect_ratio=increase,"
                f"crop={int(largeur * 1.25)}:{int(hauteur * 1.25)},"
                f"zoompan=z='{zoom}':x='{x}':y='{y}':d={frames}:"
                f"s={largeur}x{hauteur}:fps=30")
    else:
        base = (f"scale={largeur}:{hauteur}:"
                "force_original_aspect_ratio=increase,"
                f"crop={largeur}:{hauteur}")
    return f"[0:v]{base},{fin}[v]"


def qc_cadrage(cadrages: list) -> dict:
    """QC cadrage : aucun document en crop aveugle, modes journalisés."""
    problemes = []
    for i, c in enumerate(cadrages or []):
        if c.get("nature") == "document" and \
                c.get("mode") != "fond_flou_contenu" and \
                float(c.get("perte_crop") or 0) > 0.18:
            problemes.append(
                f"scène {i + 1} : document recadré au centre "
                f"(perte {round(float(c['perte_crop']) * 100)} %)")
        if float(c.get("perte_crop") or 0) > 0.45 and \
                c.get("mode") == "plein_ecran":
            problemes.append(
                f"scène {i + 1} : crop aveugle, plus de la moitié de "
                "l'image perdue")
    return {"ok": not problemes, "problemes": problemes,
            "modes": [c.get("mode") for c in (cadrages or [])],
            "scenes": len(cadrages or [])}
