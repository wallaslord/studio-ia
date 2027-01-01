#!/bin/bash
# STUDIO-IA — lanceur local Mac, projet séparé de STAR-IA.
set -eu
case "$0" in
  -bash|-zsh|bash|zsh|"") DOSSIER="${HOME}/Desktop/STUDIO-IA" ;;
  *) DOSSIER="$(cd "$(dirname "$0")" 2>/dev/null && pwd || echo "${HOME}/Desktop/STUDIO-IA")" ;;
esac
cd "${DOSSIER}"
if [ ! -d ".venv" ]; then
  echo "Première installation : création de l'environnement…"
  python3 -m venv .venv
fi
if ! ./.venv/bin/python -c "import PIL, fastapi, uvicorn, httpx, pydantic" 2>/dev/null; then
  echo "Installation des dépendances de base (une fois)…"
  ./.venv/bin/pip install -q -r requirements.txt
fi
# Voix réaliste : le serveur l'installe en arrière-plan au premier
# lancement, avec progression et repli Piper automatique. Le lanceur ne
# bloque plus plusieurs minutes sur pip et n'avale plus son erreur.
echo "Voix : installation automatique en arrière-plan si nécessaire (voir menu Voix)."
# v6.19 : seul le processus en ÉCOUTE (LISTEN) sur 7895 est l'ancien
# serveur. Les connexions clientes (Chrome ouvert sur le studio,
# ESTABLISHED) ne sont jamais prises pour un occupant du port et
# ne sont jamais tuées. On ne tue que python/studio/uvicorn.
pids_ecoute() { lsof -tiTCP:7895 -sTCP:LISTEN 2>/dev/null || true; }
verifier_ecoute_studio() {
  for pid in $1; do
    cmd="$(ps -p "${pid}" -o command= 2>/dev/null || true)"
    case "${cmd}" in
      *server.app*|*server/app.py*|*STUDIO-IA*|*uvicorn*) ;;
      *) echo "ERREUR : le port 7895 est en écoute par un autre programme (PID ${pid} : ${cmd})."
         echo "Je ne le tue pas. Ferme-le toi-même, puis relance ce lanceur."
         exit 1 ;;
    esac
  done
}
ANCIEN="$(pids_ecoute)"
if [ -n "${ANCIEN}" ]; then
  verifier_ecoute_studio "${ANCIEN}"
  echo "Ancien serveur en écoute sur le port 7895 (PID ${ANCIEN}) : arrêt…"
  kill ${ANCIEN} 2>/dev/null || true
  for i in 1 2 3 4 5; do
    sleep 1
    if [ -z "$(pids_ecoute)" ]; then break; fi
  done
  RESTE="$(pids_ecoute)"
  if [ -n "${RESTE}" ]; then
    verifier_ecoute_studio "${RESTE}"
    echo "Le port 7895 est encore en écoute (PID ${RESTE}) : arrêt forcé…"
    kill -9 ${RESTE} 2>/dev/null || true
    sleep 1
  fi
  if [ -n "$(pids_ecoute)" ]; then
    echo "ERREUR : impossible de libérer le port 7895."
    echo "Ferme l'ancien Terminal du studio, puis relance ce lanceur."
    exit 1
  fi
  echo "Port 7895 libéré : aucun ancien serveur ne répondra à la place."
fi
echo "STUDIO-IA v6.19 démarre sur http://127.0.0.1:7895"
echo "Retour Google Bureau : http://127.0.0.1:7895 · Web : http://127.0.0.1:7895/oauth/youtube/callback"
echo "Laisse ce Terminal ouvert : tes agents travaillent tant que le serveur tourne."
exec ./.venv/bin/python -m uvicorn server.app:app --host 127.0.0.1 --port 7895
