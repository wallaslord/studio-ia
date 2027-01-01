import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import agents

def test_qc_photos_bloquant():
    ok = agents.composition_qc([{"type":"video"}]*8+[{"type":"image"}]*2)
    assert ok["ok"] and ok["part_photos"] == 0.2
    ko = agents.composition_qc([{"type":"video"}]*5+[{"type":"image"}]*5)
    assert not ko["ok"] and "photos" in ko["probleme"]

def test_version_et_reglages():
    assert agents.STUDIO_VERSION == "6.19"
    src = Path(agents.__file__).read_text(encoding="utf-8")
    assert '"mode_vraie_video": True' in src
    assert "Agnes en remplissage" in src
    assert "fade=t=in" in src

def test_coverr_par_scene():
    from server import moteur_video
    src = Path(moteur_video.__file__).read_text(encoding="utf-8")
    assert src.count("_visuels_coverr") >= 3
