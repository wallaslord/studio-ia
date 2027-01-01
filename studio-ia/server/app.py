"""Serveur local STUDIO-IA (nom de travail) — projet séparé de STAR-IA.

Lancement : ./LANCER_STUDIO_IA.command  (http://127.0.0.1:7895)
"""
from __future__ import annotations

import asyncio
import html
import contextlib
import json
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse,
                               StreamingResponse)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StrictBool

from . import (agents, agnes, documentaire, ugc, usine,
               voix as voix_module, youtube_agent)

WEB = Path(__file__).resolve().parent.parent / "web"


class Bus:
    def __init__(self):
        self.abonnes: set[asyncio.Queue] = set()

    async def publier(self, ev: dict):
        for q in list(self.abonnes):
            q.put_nowait(ev)

    async def flux(self):
        q: asyncio.Queue = asyncio.Queue()
        self.abonnes.add(q)
        try:
            yield "data: {\"type\": \"connecte\"}\n\n"
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=25)
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            self.abonnes.discard(q)


BUS = Bus()


@contextlib.asynccontextmanager
async def lifespan(_app):
    agents.demarrer_planificateur()
    # Premier lancement : voix installée en arrière-plan, progression
    # visible dans Voix et checklist. Jamais bloquant pour le dashboard.
    try:
        choix = agents.charger()["reglages"].get(
            "voix", voix_module.VOIX_DEFAUT)
        voix_module.demarrer_installation_automatique(
            agents.dossier(), choix)
    except Exception:
        pass
    try:
        yield
    finally:
        agents.arreter_planificateur()


app = FastAPI(title="STUDIO-IA", version=agents.STUDIO_VERSION,
              lifespan=lifespan)
app.mount("/assets", StaticFiles(directory=str(WEB / "assets")), name="assets")


@app.middleware("http")
async def anti_cache_interface(request: Request, call_next):
    """v6.8 : jamais d'ancienne interface en cache navigateur.

    Wallas a revu la même erreur après v6.6 : page/JS/CSS/API de
    diagnostic sont toujours relus depuis le serveur qui tourne
    réellement sur 7895, avec sa version en en-tête.
    """
    reponse = await call_next(request)
    chemin = request.url.path
    # Toutes les réponses /api/ (état voix, documentaires, miniature,
    # vidéo re-produite à la même URL…) : avant, seules quelques
    # routes étaient anti-cache et le navigateur pouvait resservir
    # un ancien état/miniature.
    if chemin == "/" or chemin.startswith("/assets/") \
            or chemin.startswith("/api/"):
        reponse.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        reponse.headers["Pragma"] = "no-cache"
        reponse.headers["Expires"] = "0"
    reponse.headers["X-Studio-Version"] = agents.STUDIO_VERSION
    return reponse


def _erreur(exc: Exception) -> JSONResponse:
    # Cause exacte + action + détail technique, et journal d'erreurs
    # visible dans la page (avant : détail perdu, rien au journal).
    if isinstance(exc, agents.ErreurStudio):
        statut, code = exc.statut, exc.http_status
        detail = getattr(exc, "detail_technique", "")
        suggestions = getattr(exc, "suggestions", []) or []
    else:
        statut, code, detail, suggestions = "erreur", 502, "", []
    cause = agents._masquer(str(exc))[:500] or "Erreur inconnue."
    entree = agents.journaliser_erreur(cause, statut, detail)
    return JSONResponse(
        {"ok": False, "statut": statut, "erreur": cause,
         "cause": cause, "action": entree["action"],
         "detail_technique": entree["detail_technique"],
         "suggestions": suggestions},
        status_code=code)



async def _executer(coro):
    try:
        return await coro
    except Exception as exc:
        return _erreur(exc)


def _executer_sync(fn):
    try:
        return fn()
    except Exception as exc:
        return _erreur(exc)

async def _evenement(detail: str):
    await BUS.publier({"type": "contenu", "texte": detail})


@app.get("/", response_class=HTMLResponse)
async def index(request: Request) -> HTMLResponse:
    # Retour OAuth Google « Application de bureau » : boucle locale
    # http://127.0.0.1:7895 SANS chemin (un chemin = redirect_uri_mismatch).
    # On ne traite la racine comme callback que si Google renvoie
    # state + (code ou error) ; sinon, page normale du studio.
    params = request.query_params
    if params.get("state") and (params.get("code") or params.get("error")):
        return await _youtube_callback_html(request)
    return HTMLResponse((WEB / "index.html").read_text(encoding="utf-8"))


@app.get("/api/version")
async def version_studio():
    """Diagnostic v6.8 vérifié par l'installateur avant tout succès."""
    connexion = agents.etat_connexion_youtube()
    return {"ok": True, "version": agents.STUDIO_VERSION,
            "redirect_uri": connexion["redirect_uri"],
            "mode": connexion["mode"],
            "youtube_client_type": connexion["client_type"],
            "youtube_configure": connexion["configure"],
            "youtube_connecte": connexion["connecte"],
            # v6.18 : preuve installeur que les connexions survivent
            # (booleens + noms de cles seulement, jamais de valeur).
            "coffre": agents.coffre_sante()}


@app.get("/api/events")
async def events() -> StreamingResponse:
    return StreamingResponse(BUS.flux(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache"})



# ——— STUDIO-IA v6 : centre de commande, usine, finances ———

class ArticleIn(BaseModel):
    sujet: str


class PublierArticleIn(BaseModel):
    site_url: str = ""


class CampagneIn(BaseModel):
    nom: str = "Campagne"
    cadence: str = "quotidienne"
    plateformes: list = ["tiktok", "youtube"]
    duree_secondes: int | None = None
    preset_duree: str | None = None
    format_video: str = "vertical"
    sujets: list = []
    style_cinema: str | None = None
    mode_film: bool = False


class TransactionIn(BaseModel):
    type: str = "revenu"
    montant: float = 0
    source: str = "autre"
    plateforme: str = ""
    niche: str = ""
    contenu: str = ""
    note: str = ""


class WorkflowIn(BaseModel):
    sujet: str = ""
    plateforme: str = "tiktok"
    duree_secondes: int | None = None
    preset_duree: str | None = None
    format_video: str = "vertical"
    style_cinema: str | None = None
    mode_film: bool = False


@app.get("/api/presets-duree")
async def presets_duree():
    debit = agents.debit_voix()
    return {"ok": True, "presets": agents.PRESETS_DUREE,
            "styles_cinema": sorted(agnes.STYLES_CINEMA),
            "tolerance_pct": 10, "debit_voix": debit,
            "mots_pour": {nom: (voix_module.mots_pour_duree(
                preset["secondes"], debit["mots_min"])
                if preset["secondes"] else None)
                for nom, preset in agents.PRESETS_DUREE.items()}}


@app.get("/api/agnes")
async def agnes_etat():
    return {"ok": True, **agnes.etat_agnes(
        bool(agents._jeton("agnes")), agents.dossier())}


# ——— Mode UGC : présentateur face caméra (plan seul, aucune
# génération payante déclenchée, aucune publication) ———

class UgcPlanIn(BaseModel):
    script: str
    sujet: str = ""
    produit: str = ""
    presentateur: str = ""
    decor: str = ""
    fournisseur: str = "agnes"
    sponsorise: bool = False
    marque: str = ""


@app.get("/api/ugc")
async def ugc_infos():
    return ugc.infos_ugc()


@app.post("/api/ugc/plan")
async def ugc_plan(body: UgcPlanIn):
    def _plan():
        try:
            return ugc.plan_ugc(
                body.script, sujet=body.sujet, produit=body.produit,
                presentateur=body.presentateur, decor=body.decor,
                fournisseur=body.fournisseur,
                sponsorise=body.sponsorise, marque=body.marque)
        except ValueError as exc:
            return JSONResponse(
                {"ok": False, "erreur": str(exc)}, status_code=400)
    return _executer_sync(_plan)


@app.get("/api/centre-commande")
async def centre_commande():
    return usine.centre_commande()


@app.get("/api/agents12")
async def agents12():
    return {"agents": usine.agents12()}


@app.post("/api/recherche-automatique")
async def recherche_automatique():
    return await _executer(usine.recherche_automatique())


@app.post("/api/article")
async def article(body: ArticleIn):
    return await _executer(usine.generer_article(body.sujet))


@app.post("/api/article/{article_id}/publier-site")
async def publier_article(article_id: str, body: PublierArticleIn):
    return await _executer(
        usine.publier_article(article_id, body.site_url))


@app.post("/api/campagnes")
async def campagnes(body: CampagneIn):
    return _executer_sync(lambda: usine.creer_campagne(
        body.nom, body.cadence, body.plateformes,
        duree_secondes=body.duree_secondes,
        preset_duree=body.preset_duree,
        format_video=body.format_video, sujets=body.sujets,
        style_cinema=body.style_cinema, mode_film=body.mode_film))


@app.post("/api/campagnes/{campagne_id}/lancer")
async def lancer_campagne(campagne_id: str):
    return await _executer(usine.lancer_campagne(campagne_id))


@app.post("/api/finances")
async def finances(body: TransactionIn):
    return _executer_sync(lambda: usine.enregistrer_transaction(
        body.type, body.montant, source=body.source,
        plateforme=body.plateforme, niche=body.niche,
        contenu=body.contenu, note=body.note))


@app.get("/api/finances")
async def finances_lire():
    return usine.tableau_financier()


@app.post("/api/workflow")
async def workflow(body: WorkflowIn):
    return await _executer(usine.workflow_complet(
        sujet=body.sujet, plateforme=body.plateforme,
        duree_secondes=body.duree_secondes,
        preset_duree=body.preset_duree,
        format_video=body.format_video,
        style_cinema=body.style_cinema, mode_film=body.mode_film))


@app.post("/api/produire-versions/{item_id}")
async def produire_versions(item_id: str):
    return await _executer(agents.produire_versions(item_id))


@app.get("/api/descriptions/{item_id}")
async def descriptions(item_id: str):
    def _lire():
        item = agents._trouver(agents.charger(), item_id)
        return {"ok": True,
                "descriptions": agents.descriptions_plateformes(item)}
    return _executer_sync(_lire)


class MoteurVideoIn(BaseModel):
    moteur: str = Field(default="interne", max_length=40)
    duree_tiktok: int | None = None
    duree_youtube: int | None = None
    format_video: str | None = None


@app.post("/api/moteur-video")
async def moteur_video_route(body: MoteurVideoIn):
    return _executer_sync(lambda: agents.regler_moteur_video(
        body.moteur, duree_tiktok=body.duree_tiktok,
        duree_youtube=body.duree_youtube,
        format_video=body.format_video))


@app.get("/api/outils-locaux")
async def outils_locaux():
    return await usine.sante_outils_locaux()



# ——— STUDIO-IA v6.1 : voix réaliste locale, choix + aperçu + install ———

class VoixIn(BaseModel):
    voix: str = Field(default="edge_denise", max_length=40)


@app.get("/api/voix")
async def voix_etat():
    choix = agents.charger()["reglages"].get("voix", voix_module.VOIX_DEFAUT)
    etat = voix_module.etat_voix(agents.dossier(), choix)
    etat["debit_voix"] = agents.debit_voix(choix)
    etat["debits_calibres"] = agents.charger()["reglages"].get(
        "debit_voix_par_voix") or {}
    etat["agnes"] = agnes.etat_agnes(
        bool(agents._jeton("agnes")), agents.dossier())
    return etat


@app.post("/api/voix/choisir")
async def voix_choisir(body: VoixIn):
    voix = voix_module.voix_par_id(body.voix)
    etat = agents.charger()
    etat["reglages"]["voix"] = voix["id"]
    etat["reglages"]["voix_choisie_par_wallas"] = True
    agents.sauver(etat)
    return {"ok": True, "voix": voix["id"],
            "message": f"Voix choisie : {voix['nom']}"}


@app.post("/api/voix/installer")
async def voix_installer(body: VoixIn):
    return voix_module.installer_voix(body.voix, agents.dossier())


@app.post("/api/voix/apercu")
async def voix_apercu(body: VoixIn):
    resultat = await voix_module.apercu(body.voix, agents.dossier())
    if not resultat["ok"]:
        return JSONResponse({"ok": False, "erreur": resultat["message"]},
                            status_code=409)
    return FileResponse(resultat["chemin"], media_type="audio/wav",
                        filename=f"apercu-{body.voix}.wav")

class CleApiIn(BaseModel):
    service: str = Field(default="", max_length=40)
    cle: str = Field(default="", max_length=10000)
    identifiant: str = Field(default="", max_length=100)


class TesterCleIn(BaseModel):
    service: str = Field(default="", max_length=40)


class ImportIdentifiantsIn(BaseModel):
    service: str = Field(default="youtube", max_length=40)
    nom_fichier: str = Field(default="", max_length=300)
    contenu: str = Field(default="", max_length=200000)




# ——— v6.5/v6.6 : YouTube en un clic, retour boucle locale sans chemin ———

@app.post("/api/identifiants/importer")
async def importer_identifiants(body: ImportIdentifiantsIn):
    return _executer_sync(lambda: agents.importer_identifiants_fichier(
        body.service, body.contenu, body.nom_fichier))


@app.post("/api/youtube/importer-client-secret")
async def importer_client_secret(body: ImportIdentifiantsIn):
    return _executer_sync(lambda: agents.importer_client_secret_google(
        body.contenu, body.nom_fichier))


@app.get("/api/youtube/connexion")
async def youtube_connexion():
    return {"ok": True, **agents.etat_connexion_youtube(),
            "cles_api": agents.cles_api_etat(),
            "demarrage": agents.parcours_demarrage()}


@app.get("/api/youtube/autorisation")
async def youtube_autorisation():
    return _executer_sync(agents.url_autorisation_youtube)


@app.post("/api/youtube/tester-connexion")
async def youtube_tester_connexion():
    return await _executer(agents.tester_connexion_youtube())


async def _youtube_callback_html(request: Request) -> HTMLResponse:
    params = request.query_params
    erreur = params.get("error") or ""
    try:
        if erreur:
            raise agents.ErreurStudio(
                "Autorisation refusée sur l'écran Google. Reviens dans le "
                "studio et clique à nouveau « Autoriser ma chaîne ».")
        await agents.terminer_autorisation_youtube(
            params.get("code") or "", params.get("state") or "")
        titre = "✅ Chaîne YouTube connectée"
        texte = ("C'est terminé. Ferme cet onglet et reviens dans "
                 "STUDIO-IA : ta chaîne est connectée et le renouvellement "
                 "est automatique.")
    except Exception as exc:
        titre = "⚠️ Autorisation YouTube à refaire"
        texte = agents._masquer(str(exc))[:500]
    return HTMLResponse(
        "<!doctype html><html lang='fr'><meta charset='utf-8'>"
        "<title>STUDIO-IA — YouTube</title>"
        "<body style='font-family:system-ui;background:#07051a;color:#fff;"
        "display:grid;place-items:center;min-height:100vh;margin:0'>"
        "<main style='max-width:620px;padding:36px;text-align:center'>"
        f"<h1>{titre}</h1><p style='font-size:19px;line-height:1.55'>{texte}</p>"
        "<p><a style='color:#19f2e6;font-weight:800' "
        "href='http://127.0.0.1:7895/#reseaux-section'>"
        "Retourner dans STUDIO-IA</a></p></main></body></html>")

@app.get("/oauth/youtube/callback", response_class=HTMLResponse)
async def youtube_callback(request: Request):
    # Callback client Web v6.8 ; le client Bureau revient sur la racine.
    return await _youtube_callback_html(request)



class TikTokIdentifiantsIn(BaseModel):
    environnement: str = Field(default="sandbox", max_length=20)
    client_key: str = Field(default="", max_length=1000)
    client_secret: str = Field(default="", max_length=1000)


@app.get("/api/tiktok/connexion")
async def tiktok_connexion():
    return agents.etat_connexion_tiktok()


@app.get("/api/tiktok/profil")
async def tiktok_profil():
    # Profil + stats + vues récentes (scopes user.info.profile,
    # user.info.stats, video.list). États honnêtes en HTTP 200 :
    # non connecté / scope refusé portent l'erreur TikTok exacte.
    return await _executer(agents.profil_tiktok())


@app.post("/api/tiktok/identifiants")
async def tiktok_identifiants(body: TikTokIdentifiantsIn):
    return _executer_sync(lambda: agents.enregistrer_identifiants_tiktok(
        body.environnement, body.client_key, body.client_secret))


@app.get("/api/tiktok/autorisation")
async def tiktok_autorisation(environnement: str = "sandbox"):
    return _executer_sync(
        lambda: agents.url_autorisation_tiktok(environnement))


@app.get("/oauth/tiktok/callback", response_class=HTMLResponse)
async def tiktok_callback(request: Request):
    params = request.query_params
    try:
        if params.get("error"):
            detail = "erreur TikTok : " + str(params.get("error"))
            if params.get("error_description"):
                detail += " — " + str(params.get("error_description"))
            agents._journal_oauth("tiktok_oauth_echec", detail)
            raise agents.ErreurStudio(
                detail + ". Reviens dans le studio et clique à nouveau "
                "« Connecter TikTok ».")
        resultat = await agents.terminer_autorisation_tiktok(
            params.get("code") or "", params.get("state") or "")
        titre = "✅ Compte TikTok connecté"
        texte = resultat.get("message") or "Connexion terminée."
    except Exception as exc:
        titre = "⚠️ Autorisation TikTok à refaire"
        texte = agents._masquer(str(exc))[:500]
    return HTMLResponse(
        "<!doctype html><html lang='fr'><meta charset='utf-8'>"
        "<title>STUDIO-IA — TikTok</title>"
        "<body style='font-family:system-ui;background:#07051a;color:#fff;"
        "display:grid;place-items:center;min-height:100vh;margin:0'>"
        "<main style='max-width:620px;padding:36px;text-align:center'>"
        f"<h1>{html.escape(titre)}</h1><p style='font-size:19px;"
        f"line-height:1.55'>{html.escape(texte)}</p>"
        "<p><a style='color:#19f2e6;font-weight:800' "
        "href='http://127.0.0.1:7895/#tiktok-sandbox-section'>"
        "Retourner dans STUDIO-IA</a></p></main></body></html>")

@app.get("/api/cles")
async def cles_api():
    return {"cles_api": agents.cles_api_etat(),
            "demarrage": agents.parcours_demarrage()}


@app.post("/api/cles")
async def enregistrer_cle(body: CleApiIn):
    def _enregistrer():
        cles_api = agents.enregistrer_cle_api(
            body.service, body.cle, body.identifiant)
        carte = next((c for c in cles_api
                      if c["service"] == body.service.strip().lower()), {})
        nom = carte.get("nom") or body.service
        return {
            "ok": True,
            "service": body.service.strip().lower(),
            "configuree": bool(carte.get("configuree")),
            "message": f"Clé {nom} enregistrée ✓ au coffre local. "
                       "Elle ne sera jamais réaffichée. Clique maintenant "
                       "« Tester la clé ».",
            "cles_api": cles_api,
            "demarrage": agents.parcours_demarrage()}
    return _executer_sync(_enregistrer)


@app.post("/api/cles/tester")
async def tester_cle(body: TesterCleIn):
    try:
        resultat = await agents.tester_cle_api(body.service)
        return {"ok": resultat["ok"], **resultat,
                "cles_api": agents.cles_api_etat(),
                "demarrage": agents.parcours_demarrage()}
    except Exception as exc:
        return _erreur(exc)


@app.get("/api/demarrage")
async def demarrage():
    return {"demarrage": agents.parcours_demarrage(),
            "cles_api": agents.cles_api_etat()}


class PublierMetaIn(BaseModel):
    plateforme: str = Field(default="", max_length=20)
    video_url: str = Field(default="", max_length=2000)


@app.post("/api/publier-meta/{item_id}")
async def publier_meta(item_id: str, body: PublierMetaIn):
    try:
        item = await agents.publier_meta(
            item_id, body.plateforme, body.video_url)
        await _evenement(f"Vidéo publiée sur {body.plateforme}")
        return {"ok": True, "item": item,
                "message": f"Publiée sur {body.plateforme} via l'API "
                           "officielle Meta."}
    except Exception as exc:
        return _erreur(exc)


@app.get("/api/etat")
async def etat() -> JSONResponse:
    return JSONResponse(agents.tableau_de_bord())


class DemandePilote(BaseModel):
    actif: StrictBool = False
    confirmation: StrictBool = False


class DemandePause(BaseModel):
    actif: StrictBool = True


class DemandeJeton(BaseModel):
    plateforme: str = Field(default="", max_length=40)
    jeton: str = Field(default="", max_length=10000)


class DemandeOAuth(BaseModel):
    plateforme: str = Field(default="", max_length=20)
    code: str = Field(default="", max_length=2000)
    redirect_uri: str = Field(default="", max_length=500)
    client_id: str = Field(default="", max_length=500)
    client_secret: str = Field(default="", max_length=500)


class DemandeMetriques(BaseModel):
    plateforme: str = Field(default="", max_length=20)
    abonnes: int = Field(default=0, ge=0)
    vues_30_jours: int = Field(default=0, ge=0)
    revenus: float | None = Field(default=None, ge=0)
    heures_12_mois: float | None = Field(default=None, ge=0)
    vues_shorts_90_jours: int | None = Field(default=None, ge=0)


class CycleIn(BaseModel):
    sujet: str = Field(default="", max_length=200)
    duree_secondes: int | None = None
    preset_duree: str | None = None
    format_video: str | None = None
    style_cinema: str | None = None
    mode_film: bool = False


@app.post("/api/cycle/{plateforme}")
async def cycle(plateforme: str, body: CycleIn = CycleIn()) -> JSONResponse:
    # v6.13 : sujet imposé + durée/preset du corps sont TRANSMIS.
    # Avant, ils étaient ignorés : défaut 90 s et sujet de veille,
    # exactement le « 500 s demandées, 90 s reçues, sujet à
    # l'ouest » signalé par Wallas.
    if plateforme not in ("tiktok", "youtube"):
        return JSONResponse({"ok": False, "erreur": "Plateforme inconnue."},
                            status_code=400)
    try:
        resultat = await agents.cycle(
            plateforme,
            duree_secondes=body.duree_secondes,
            preset_duree=body.preset_duree,
            format_video=body.format_video,
            sujet_force=body.sujet.strip() or None,
            style_cinema=body.style_cinema,
            mode_film=body.mode_film)
        await _evenement(f"Cycle {plateforme} : {resultat.get('statut')}")
        return JSONResponse({"ok": resultat.get("ok", True), **resultat})
    except Exception as exc:
        return _erreur(exc)


@app.post("/api/valider/{item_id}")
async def valider(item_id: str) -> JSONResponse:
    try:
        item = agents.valider(item_id)
        await _evenement("Vidéo validée")
        return JSONResponse({"ok": True, "item": item})
    except Exception as exc:
        return _erreur(exc)


@app.post("/api/rejeter/{item_id}")
async def rejeter(item_id: str) -> JSONResponse:
    try:
        item = agents.rejeter(item_id)
        await _evenement("Vidéo rejetée")
        return JSONResponse({"ok": True, "item": item})
    except Exception as exc:
        return _erreur(exc)


@app.post("/api/test-production")
async def test_production() -> JSONResponse:
    try:
        return JSONResponse({"ok": True,
                             **await agents.tester_production_video()})
    except Exception as exc:
        return _erreur(exc)


@app.post("/api/audio/test")
async def audio_test() -> JSONResponse:
    """Diagnostic « Tester l'audio » : tonalité + voix par la chaîne
    finale, volume mesuré, état ffmpeg/AAC/moteur de voix en JSON."""
    try:
        return JSONResponse(await agents.tester_audio())
    except Exception as exc:
        return _erreur(exc)


@app.get("/api/audio/test/fichier")
async def audio_test_fichier() -> FileResponse:
    chemin = agents.chemin_test_audio()
    if chemin.exists():
        return FileResponse(
            chemin, media_type="video/mp4",
            headers={"Cache-Control": "no-cache"})
    return JSONResponse(
        {"erreur": "test audio pas encore lancé : clique "
                   "« Tester l'audio »"}, status_code=404)


@app.post("/api/produire/{item_id}")
async def produire(item_id: str) -> JSONResponse:
    try:
        item = await agents.produire_video(item_id)
        await _evenement("Vidéo produite")
        return JSONResponse({"ok": True, "item": item})
    except Exception as exc:
        return _erreur(exc)


@app.post("/api/publier/{item_id}")
async def publier(item_id: str) -> JSONResponse:
    try:
        item = await agents.publier(item_id)
        await _evenement("Vidéo publiée")
        return JSONResponse({"ok": True, "item": item})
    except Exception as exc:
        return _erreur(exc)


@app.post("/api/pilote-automatique")
async def pilote(d: DemandePilote) -> JSONResponse:
    try:
        reglages = agents.regler_pilote(d.actif, d.confirmation)
        await _evenement("Pilote automatique " +
                         ("activé" if d.actif else "désactivé"))
        return JSONResponse({"ok": True, "reglages": reglages})
    except Exception as exc:
        return _erreur(exc)


@app.post("/api/pause")
async def pause(d: DemandePause) -> JSONResponse:
    reglages = agents.pause_urgence(d.actif)
    await _evenement("Pause d'urgence " + ("active" if d.actif else "levée"))
    return JSONResponse({"ok": True, "reglages": reglages})


@app.post("/api/jeton")
async def jeton(d: DemandeJeton) -> JSONResponse:
    try:
        comptes = agents.enregistrer_jeton(d.plateforme, d.jeton)
        return JSONResponse({"ok": True, "comptes": comptes})
    except Exception as exc:
        return _erreur(exc)


@app.post("/api/oauth/echanger")
async def oauth_echanger(d: DemandeOAuth) -> JSONResponse:
    try:
        resultat = await agents.echanger_code_oauth(
            d.plateforme, d.code, d.redirect_uri, d.client_id,
            d.client_secret)
        return JSONResponse({"ok": True, **resultat})
    except Exception as exc:
        return _erreur(exc)


@app.post("/api/metriques")
async def metriques(d: DemandeMetriques) -> JSONResponse:
    try:
        ligne = agents.enregistrer_metriques(
            d.plateforme, d.abonnes, d.vues_30_jours, d.revenus,
            d.heures_12_mois, d.vues_shorts_90_jours)
        return JSONResponse({"ok": True, "metriques": ligne,
                             "monetisation": agents.progression_monetisation()})
    except Exception as exc:
        return _erreur(exc)


@app.post("/api/rafraichir-vues")
async def rafraichir_vues() -> JSONResponse:
    try:
        return JSONResponse({"ok": True, **await agents.rafraichir_vues()})
    except Exception as exc:
        return _erreur(exc)


class DemandeHeures(BaseModel):
    tiktok: str = Field(default="18:30", max_length=5)
    youtube: str = Field(default="18:00", max_length=5)


class DemandeAffiliation(BaseModel):
    nom: str = Field(default="", max_length=100)
    url: str = Field(default="", max_length=500)


class DemandeMedias(BaseModel):
    requete: str = Field(default="", max_length=120)
    type_media: str = Field(default="images", max_length=20)


@app.post("/api/heures")
async def heures(d: DemandeHeures) -> JSONResponse:
    try:
        return JSONResponse({"ok": True,
                             "reglages": agents.regler_heures(d.tiktok, d.youtube),
                             "calendrier": agents.calendrier_publication(7)})
    except Exception as exc:
        return _erreur(exc)


@app.post("/api/affiliation")
async def affiliation(d: DemandeAffiliation) -> JSONResponse:
    try:
        return JSONResponse({"ok": True, "liens":
                             agents.ajouter_lien_affiliation(d.nom, d.url)})
    except Exception as exc:
        return _erreur(exc)


@app.post("/api/medias")
async def medias(d: DemandeMedias) -> JSONResponse:
    try:
        return JSONResponse({"ok": True, **await agents.rechercher_medias(
            d.requete, d.type_media)})
    except Exception as exc:
        return _erreur(exc)


@app.get("/api/miniature/{item_id}")
async def miniature(item_id: str) -> FileResponse:
    etat = agents.charger()
    for item in etat["file"]:
        if item.get("id") == item_id and (item.get("video") or {}).get("miniature"):
            chemin = Path(item["video"]["miniature"])
            if chemin.exists():
                return FileResponse(chemin, media_type="image/jpeg")
    return JSONResponse({"ok": False, "erreur": "Miniature introuvable.",
                         "action": "Rafraîchis la page, puis réessaie la production."},
                        status_code=404)


@app.get("/api/video/{item_id}")
async def video(item_id: str) -> FileResponse:
    etat = agents.charger()
    for item in etat["file"]:
        if item.get("id") == item_id and item.get("video"):
            chemin = Path(item["video"]["chemin"])
            if chemin.exists():
                # no-cache : après une re-production, le navigateur ne
                # doit pas resservir l'ancienne version (ex. muette)
                # depuis son cache à la même URL.
                return FileResponse(
                    chemin, media_type="video/mp4",
                    headers={"Cache-Control": "no-cache"})
    return JSONResponse({"ok": False, "erreur": "Vidéo introuvable.",
                         "action": "Rafraîchis la page, puis réessaie la production."},
                        status_code=404)


class DemandePerformance(BaseModel):
    vues: int = Field(default=0, ge=0)
    retention_pct: float | None = Field(default=None, ge=0, le=100)
    likes: int | None = Field(default=None, ge=0)
    commentaires: int | None = Field(default=None, ge=0)


@app.post("/api/plan-journee")
async def plan_journee() -> JSONResponse:
    try:
        signaux = await agents.veille_signaux()
        return JSONResponse({"ok": True, **agents.planifier_journee(signaux)})
    except Exception as exc:
        return _erreur(exc)


@app.post("/api/performance/{item_id}")
async def performance(item_id: str, d: DemandePerformance) -> JSONResponse:
    try:
        return JSONResponse({"ok": True, **agents.enregistrer_performance(
            item_id, d.vues, d.retention_pct, d.likes, d.commentaires)})
    except Exception as exc:
        return _erreur(exc)


@app.get("/api/sante-connecteurs")
async def sante_connecteurs() -> JSONResponse:
    return JSONResponse({"ok": True, "connecteurs": agents.sante_connecteurs()})


@app.post("/api/reprendre-echecs")
async def reprendre_echecs() -> JSONResponse:
    return JSONResponse({"ok": True, **agents.reprendre_echecs()})


@app.get("/api/apprentissage")
async def apprentissage() -> JSONResponse:
    return JSONResponse({"ok": True, **agents.resume_apprentissage(),
                         "suggestion_heure": agents.suggerer_heures()})


class DemandeModePublication(BaseModel):
    tiktok_mode: str | None = Field(default=None, max_length=20)
    tiktok_audit_ok: StrictBool | None = None
    youtube_programme: StrictBool | None = None


@app.get("/api/quotas")
async def quotas() -> JSONResponse:
    return JSONResponse({"ok": True, "quotas": agents.quotas_etat()})


@app.get("/api/outils-github")
async def outils_github() -> JSONResponse:
    return JSONResponse({"ok": True, "outils": agents.outils_github()})


@app.post("/api/mode-publication")
async def mode_publication(d: DemandeModePublication) -> JSONResponse:
    try:
        resultat = agents.regler_mode_publication(
            d.tiktok_mode, d.tiktok_audit_ok, d.youtube_programme)
        await _evenement("Mode de publication mis à jour")
        return JSONResponse({"ok": True, **resultat})
    except Exception as exc:
        return _erreur(exc)


class DemandeDocumentaire(BaseModel):
    idee: str = Field(default="", max_length=160)
    duree_min: float = Field(default=3)
    duree_secondes: int | None = None
    preset_duree: str | None = None
    format_video: str = Field(default="vertical", max_length=20)
    ton: str = Field(default="documentaire", max_length=20)
    plateforme: str = Field(default="youtube", max_length=20)
    produire: bool = True
    style_cinema: str | None = None
    mode_film: bool = False


class DemandeModification(BaseModel):
    demande: str = Field(default="", max_length=300)


@app.get("/api/documentaires")
async def documentaires() -> JSONResponse:
    return JSONResponse({"ok": True,
                         "documentaires": documentaire.lister_projets()})


@app.post("/api/documentaire")
async def creer_documentaire(d: DemandeDocumentaire) -> JSONResponse:
    try:
        projet = await documentaire.creer_projet(
            d.idee, d.duree_min, d.format_video, d.ton, d.plateforme,
            duree_secondes=d.duree_secondes, preset=d.preset_duree,
            style_cinema=d.style_cinema, mode_film=d.mode_film)
        if d.produire:
            projet = await documentaire.produire_documentaire(projet["id"])
        await _evenement("Documentaire : " + projet["idee"])
        return JSONResponse({"ok": True, "projet": projet})
    except Exception as exc:
        return _erreur(exc)


@app.post("/api/documentaire/programmer")
async def programmer_documentaire(d: DemandeDocumentaire) -> JSONResponse:
    try:
        projet = await documentaire.programmer_documentaire(
            d.idee, d.duree_min, d.format_video, d.ton, d.plateforme,
            produire=d.produire, duree_secondes=d.duree_secondes,
            preset=d.preset_duree, style_cinema=d.style_cinema,
            mode_film=d.mode_film)
        await _evenement("Documentaire programmé : " + projet["idee"])
        return JSONResponse({"ok": True, "projet": projet})
    except Exception as exc:
        return _erreur(exc)


@app.post("/api/documentaire/{projet_id}/produire")
async def produire_documentaire(projet_id: str) -> JSONResponse:
    try:
        projet = await documentaire.produire_documentaire(projet_id)
        await _evenement("Documentaire produit : " + projet["idee"])
        return JSONResponse({"ok": True, "projet": projet})
    except Exception as exc:
        return _erreur(exc)


@app.post("/api/documentaire/{projet_id}/modifier")
async def modifier_documentaire(projet_id: str,
                                d: DemandeModification) -> JSONResponse:
    try:
        resultat = documentaire.modifier_projet(projet_id, d.demande)
        await _evenement("Documentaire modifié : " +
                         "; ".join(resultat["actions"]))
        return JSONResponse({"ok": True, **resultat})
    except Exception as exc:
        return _erreur(exc)


class DemandeSujet(BaseModel):
    sujet: str = Field(default="", max_length=160)


class DemandeStyle(BaseModel):
    transcriptions: list[str] = Field(default_factory=list)


class DemandePlan(BaseModel):
    heures: float = Field(default=3, gt=0, le=60)
    sujets: list[str] = Field(default_factory=list)


class DemandeOutliers(BaseModel):
    niche: str = Field(default="", max_length=100)
    nombre: int = Field(default=25, ge=5, le=50)


@app.post("/api/youtube/accroches")
async def youtube_accroches(d: DemandeSujet) -> JSONResponse:
    try:
        return JSONResponse({"ok": True, "accroches":
                             youtube_agent.accroches_notees(d.sujet, 5)})
    except Exception as exc:
        return _erreur(exc)


@app.post("/api/youtube/style")
async def youtube_style(d: DemandeStyle) -> JSONResponse:
    try:
        profil = youtube_agent.analyser_style(d.transcriptions[:3])
        await _evenement("Style de Wallas appris depuis ses vidéos")
        return JSONResponse({"ok": True, "profil": profil})
    except Exception as exc:
        return _erreur(exc)


@app.post("/api/youtube/titres")
async def youtube_titres(d: DemandeSujet) -> JSONResponse:
    try:
        return JSONResponse({"ok": True,
                             **youtube_agent.titres_et_miniature(d.sujet)})
    except Exception as exc:
        return _erreur(exc)


@app.post("/api/youtube/plan")
async def youtube_plan(d: DemandePlan) -> JSONResponse:
    try:
        return JSONResponse({"ok": True, **youtube_agent.planifier_semaine(
            d.heures, d.sujets[:10])})
    except Exception as exc:
        return _erreur(exc)


@app.post("/api/youtube/outliers")
async def youtube_outliers(d: DemandeOutliers) -> JSONResponse:
    try:
        resultat = await youtube_agent.detecter_outliers(d.niche, d.nombre)
        await _evenement("Outliers de niche analysés : " + d.niche)
        return JSONResponse({"ok": True, **resultat})
    except Exception as exc:
        return _erreur(exc)
