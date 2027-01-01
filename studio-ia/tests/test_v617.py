"""STUDIO-IA v6.19 — installeur/lanceur : port 7895 LISTEN seulement.

Bug chez Wallas le 30/12/2026 23:09 : Chrome connecté au studio
(connexion cliente ESTABLISHED) pris pour un occupant du port,
installation refusée. Et dirname "-bash" en collage Terminal.
Aucune publication, aucune vraie clé, aucun réseau.
"""
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")

from server import agents  # noqa: E402


def _installeur():
    return (ROOT.parent / "INSTALLER_STUDIO_IA.command").read_text(
        encoding="utf-8")


def _lanceur():
    return (ROOT / "LANCER_STUDIO_IA.command").read_text(encoding="utf-8")


def test_version_617_partout():
    assert agents.STUDIO_VERSION == "6.19"
    html = (ROOT / "web/index.html").read_text(encoding="utf-8")
    assert "v6.19" in html and "?v=6.19" in html
    assert "STUDIO-IA v6.19 démarre" in _lanceur()
    for marqueur in ("studio-ia-v619.tar.gz", "tests/test_v619.py",
                     'STUDIO_VERSION = "6.19"',
                     'd.get("version") == "6.19"',
                     "STUDIO-IA v6.19 EN LIGNE"):
        assert marqueur in _installeur(), marqueur


def test_port_listen_uniquement_jamais_les_clients():
    for texte in (_installeur(), _lanceur()):
        # Seule la forme LISTEN est utilisée pour décider/tuer.
        assert "lsof -tiTCP:7895 -sTCP:LISTEN" in texte
        # L'ancienne forme qui attrapait aussi les clients Chrome
        # a disparu partout.
        assert "lsof -ti tcp:7895" not in texte
        assert "lsof -tiTCP:7895 " not in texte.replace(
            "lsof -tiTCP:7895 -sTCP:LISTEN", "")
        # On ne tue que le studio, jamais un programme étranger.
        assert "server.app" in texte and "uvicorn" in texte
        assert "Je ne le tue pas" in texte


def test_collage_terminal_dirname_protege():
    installeur = _installeur()
    # $0 = -bash/-zsh en collage : dirname ne doit pas être appelé.
    assert "-bash|-zsh|bash|zsh" in installeur
    assert 'dirname "$0"' in installeur
    assert installeur.index("-bash|-zsh") < \
        installeur.index('dirname "$0"')
    lanceur = _lanceur()
    assert "-bash|-zsh|bash|zsh" in lanceur
