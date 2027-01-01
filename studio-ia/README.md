# STUDIO-IA (nom de travail)

Fabrique de contenu autonome TikTok + YouTube, projet séparé de STAR-IA.
1 cerveau IA orchestrateur + 6 agents : veille tendances, scénaristes et
producteurs TikTok/YouTube, analyste monétisation.

## Lancer sur Mac
Double-clique `LANCER_STUDIO_IA.command`, puis ouvre http://127.0.0.1:7895

## Règles
Contenu 100 % original, comptes officiels de Wallas (OAuth, jamais de mot
de passe), file de validation par défaut, pilote automatique activé par
Wallas, pause d'urgence, chiffres réels uniquement, aucun revenu promis,
fournisseurs gratuits/locaux uniquement (Ollama local si présent, repli
local étiqueté), vidéo locale ffmpeg 1080×1920.

Les agents travaillent aux heures configurées même quand tu dors, à
condition que le Mac soit allumé et le serveur lancé.

## v6.19 — recherche approfondie multi-sources (2026-12-30)

- Plainte Wallas 23:46 : « Politique 2027 » 400 s refusé, 230 mots
  de faits. Causes : aucune expansion de requête (article « 2027 »),
  extraits Wikipédia vidés par le budget exchars partagé, aucune
  source d'actualité.
- Recherche v6.19 : angles complémentaires (candidats, sondages,
  programmes, calendrier, contexte), extraits Wikipédia complets
  article par article, actualité récente datée et attribuée
  (« Selon X, le … »), éditos/opinions écartés, neutralité stricte.
  Preuve réelle 30/12 : Politique 2027 = 3 648 mots, 150 phrases,
  28 sources ; script 411 s pour 400 demandées.
- Matière insuffisante : alternatives en un clic dans l'interface
  (durée atteignable, sujets voisins documentés), plus de refus sec.

## v6.18 — coffre increvable, connexions préservées (2026-12-30)

- Plainte Wallas 23:17 : TikTok connecté en v6.11 plus reconnu après
  v6.17 + clé Agnes. Le coffre (`~/STUDIO-IA-DONNEES/coffre.json`,
  hors du dossier installé) n'est pas écrasé par l'archive, mais
  trois failles pouvaient perdre/rendre invisibles les connexions :
  coffre illisible écrasé par la seule nouvelle clé, écritures
  concurrentes sans verrou, environnement TikTok retombant sur
  production (jeton Sandbox invisible).
- Coffre v6.18 : verrou fichier, quarantaine au lieu d'écrasement,
  sauvegarde horodatée avant chaque écriture (20 gardées) +
  `coffre.bak`, restauration automatique, migration des anciens
  emplacements, dossier 0700 / coffre 0600, environnement TikTok
  déduit du coffre, carte TikTok reconnaissant le Sandbox.
- Installeur v6.18 : sauvegarde horodatée du code ET des données,
  refus d'une archive contenant un coffre/état, fusion des clés
  manquantes depuis les sauvegardes, vérification avant/après,
  preuve API `/api/version` (version + clés présentes, noms seuls).

## v6.17 — installeur/lanceur : port 7895 en écoute seulement (2026-12-30)

- Fausse détection corrigée : Chrome connecté au studio (ESTABLISHED)
  n'est plus pris pour un occupant du port. Seul le processus en
  écoute LISTEN sur 7895 est arrêté, et seulement si c'est le studio
  (python/uvicorn/server.app). Collage de l'installeur dans Terminal
  géré (dirname sur -bash). Preuve API v6.17.

## v6.16 — audit complet après clé Agnes (2026-12-30)
- Schéma Agnes officiel exact (`mode`, `seconds` en chaîne, `size=720P`,
  `aspect_ratio`) : les anciens champs inventés faisaient refuser chaque
  création en HTTP 400. Polling borné et terminal sur 400/401/402/403/404,
  réponses illisibles et erreurs répétées ; jamais d'attente infinie.
- Styles cinéma + mode film branchés de l'interface jusqu'aux prompts
  Agnes (continuité texte + même graine, pas de vraie mémoire d'image).
- Bouton moteur vidéo réparé, durée bornée haut et bas (±10 % QC),
  QC vraie vidéo non contournable (photos >20 %, voix non publiable,
  documentaire inclus), stock filigrané/premium écarté.
- Installeur : archive validée avant tout arrêt de serveur, sauvegarde,
  jamais tuer un programme étranger sur le port 7895, preuve API v6.16.
- Limite honnête : aucun vrai clip Agnes testé sans la clé de Wallas ;
  schéma et polling prouvés en mock fidèle uniquement.

## Complet A à Z (v2)
- Design mix dashboard violet néon + analytics turquoise/rouge : sidebar
  icônes, topbar, KPI colorés, courbe turquoise/rouge, barres d'activité,
  anneau revenus, compte à rebours routine, jauges monétisation, nav basse.
- 20 connecteurs/outils audités dans la page : TikTok Login/Content
  Posting/Display, YouTube Data/Analytics, Google Trends RSS + API alpha,
  Creative Center (manuel), Google News, Wikimedia, Openverse, Pixabay,
  Pexels, Jamendo, voix locale, whisper.cpp, FFmpeg, Ollama, affiliation.
- Voix française locale (macOS `say` Thomas/Amélie, Piper, espeak-ng),
  sous-titres brûlés ASS + SRT, miniature, calendrier 7 jours modifiable,
  liens d'affiliation avec divulgation automatique, rapport quotidien.
- Clés au coffre local 0600, jamais affichées. Aucun payant silencieux,
  aucun scraping, aucun contournement. edge-tts en premier choix v6.13 (gratuit sans clé, conditions
  Microsoft à respecter, droits commerciaux non garantis : dit
  honnêtement, A/B contre Kokoro à valider à l'oreille).


## v6.3 — vraiment utilisable
- Navigation de gauche complète et visible à 1440×900 : Accueil, Agents,
  Vidéos, Documentaire, Revenus, Centre, Usine, Finances, Rapport,
  Connecteurs, **🔑 Mes clés API**, **🎙 Voix**, Réseaux sociaux, Comptes.
- Checklist « Pour démarrer » : tester la vidéo, clé Pexels, voix,
  YouTube, TikTok.
- Cartes clés API avec lien direct, champ visible, enregistrement au
  coffre local, test officiel en un clic et état connecté seulement après
  test réussi. Aucun secret réaffiché.
- Kokoro installé automatiquement en arrière-plan avec progression et
  détail technique exact en cas d'échec ; Piper Gilles automatique en
  repli. Mac Intel : onnxruntime borné <1.24 (dernières roues x86_64).
- Publication Instagram Reels et Facebook Page/Reels via Graph API
  officielle, validation/QC/anti-double. Instagram exige une URL publique
  HTTPS de la vidéo ; Facebook Reels ≤90 s envoie le fichier directement.

## v6.4 — retour visible de chaque clic
- Enregistrer une clé affiche immédiatement, dans la carte cliquée et en
  toast toujours visible : « Clé … enregistrée ✓ », état
  « Enregistrée, à tester », puis bouton Tester mis en avant.
- Champ vide, ID manquant, clé non enregistrée ou erreur serveur :
  message exact en français dans la carte, jamais un silence.
- Tous les formulaires affichent un retour local pendant et après l'envoi.


## v6.5 — YouTube en un clic par import du fichier Google
- Dans **Réseaux sociaux** et **🔑 Mes clés API → YouTube** : bouton
  « Importer le fichier Google (client_secret.json) » + glisser-déposer.
- 3 étapes : 1 Télécharger au format JSON dans Google, 2 Importer ici,
  3 Autoriser ma chaîne. Aucun copier-coller d'ID client ni de secret,
  aucun code d'autorisation à recopier : Google revient automatiquement
  dans le studio (retour boucle locale, état anti-CSRF vérifié).
- Le fichier est lu localement, identifiants au coffre 0600, jamais
  réaffichés ni journalisés. Bouton « Tester la connexion YouTube ».
- Même import de fichier pour TikTok (.json/.txt) dans le secours OAuth ;
  les champs manuels longs ne sont plus obligatoires.

## v6.6 — correctif OAuth YouTube (redirect_uri_mismatch)
- Cause : le studio envoyait `http://127.0.0.1:7895/oauth/youtube/callback`.
  Pour un client Google « Application de bureau », Google n'accepte en
  boucle locale que `http://127.0.0.1:port`, **sans chemin** ; le chemin
  provoquait l'Erreur 400 `redirect_uri_mismatch`.
- Correctif : URI de retour `http://127.0.0.1:7895` (aucun chemin, aucun
  slash final), retour reconnu sur la racine du studio quand Google
  renvoie `code` + `state`, anti-CSRF inchangé, même URI exacte à
  l'échange du code, renouvellement automatique conservé.
- Aucun nouveau client à créer : le fichier `client_secret.json` déjà
  téléchargé fonctionne tel quel. Réimporter n'est même pas nécessaire
  si « YouTube configuré » s'affiche déjà ; recliquer « Autoriser ma
  chaîne » suffit.

## v6.8 — diagnostic OAuth (même erreur après v6.6)
- Version **v6.8 visible en permanence** en haut de la page et dans
  Réseaux sociaux, avec l'adresse de retour envoyée à Google en clair :
  `http://127.0.0.1:7895`.
- Une seule constante d'adresse de retour dans tout le code ; même
  l'ancien formulaire manuel ne peut plus en envoyer une autre.
- Le fichier Google importé est diagnostiqué : **Application de
  bureau** (le bon type) ou **Application Web** (message clair et
  bouton bloqué avant l'écran d'erreur Google, avec la marche pour
  créer le bon identifiant).
- Installateur : ancien serveur arrêté, port 7895 vérifié libre,
  puis preuve par `/api/version` (version 6.8 + adresse exacte)
  avant d'afficher « STUDIO-IA v6.8 EN LIGNE ». Page et assets en
  anti-cache : plus d'ancienne interface servie par le navigateur.


## v6.13 — durée tenue, sujet verrouillé, Edge TTS, plans Agnes
- Cause racine du bug « 500 s demandées, 90 s reçues, sujet à
  l'ouest » : la route cycle ignorait le sujet et la durée envoyés
  par l'interface. Corrigé et testé.
- Presets visibles : Short 60-90 s, Longue 8-12 min, Personnalisée
  en secondes ; sujet imposé prioritaire et verrouillé (titre,
  script et visuels vérifiés contre ses mots-clés, dérive rejetée
  ou signalée).
- Script dimensionné mots = durée x débit mesuré de la voix
  (calibré à chaque production), recherche sourcée profonde,
  chapitres en boucle, complément automatique à la production,
  durée finale mesurée ffprobe, QC bloquant à ±10 % : jamais une
  vidéo courte livrée à la place de la durée demandée, refus
  honnête chiffré si la matière sourcée ne suffit pas.
- Voix : Edge TTS français gratuit en premier choix (Denise,
  Henri, Éloïse), A/B même texte contre Kokoro local réglé
  (vitesse 0,94, pauses ponctuation, loudnorm -16 LUFS).
- Plans mixtes : stock vidéo Pixabay/Pexels par scène en priorité,
  plans générés Agnes Video 2.5 Flash pour les scènes fortes si
  clé collée dans Mes clés API (gratuit en promotion limitée,
  ~1 requête/minute, file + cache + reprise, jamais de payant
  silencieux), archives libres et photos animées en secours.

## Mode UGC — présentateur face caméra (2026-12-30)

Section 🤳 UGC : script parlé découpé en prises 9:16, prompts prêts à
coller (Agnes gratuit promo / Muse Video 2 / local), coût Muse affiché
avant (API Meta payante 0,08 $/s, jamais déclenchée sans budget validé),
sous-titres ASS/SRT, étiquette « Présentateur généré par IA » brûlée,
mention Publicité si sponsorisé, faux témoignage bloquant, checklist
TikTok/YouTube/Meta. Flux semi-automatique : générer les prises dans
l'app Muse via Bulle (max 6 clips/message) ou Agnes, importer les MP4,
assembler en local. Aucune publication automatique en mode UGC.
Détail : `../recherche-video-2026/RAPPORT_MUSE_VIDEO.md`.
