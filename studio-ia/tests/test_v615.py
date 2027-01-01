import sys; sys.path.insert(0,'.')
import pytest
from server.agnes import STYLES_CINEMA, prompt_style, plan_film, corps_requete
def test_styles():
    assert {'documentaire','cinema_noir','epique','mystere','anime','cyberpunk','manga'} <= set(STYLES_CINEMA)
    p=prompt_style("Voynich","manuscrit ancien","paysage","mystere","orbit around subject","même bibliothèque")
    assert "mystery" in p and "orbit" in p and "Continuity" in p
def test_plan_film_coherent():
    plans=plan_film([{"texte":"scène un"},{"texte":"scène deux","duree_s":30}])
    assert plans[0]['mode']=="text" and plans[0]['first_frame_requis'] is False
    # Continuité honnête : URL publique requise, pas un placeholder local.
    assert plans[1]['mode']=="keyframe" and plans[1]['first_frame_url'] is None
    assert plans[1]['first_frame_requis'] is True
    assert plans[0]['seed']==plans[1]['seed'] and plans[1]['duree_s']==12
    assert "scène un" in plans[1]['continuite']
def test_corps_schema_officiel_flash():
    # Schéma officiel agnes-video-2.5-flash : mode, seconds chaîne,
    # size "720P" — duration/resolution/image_url = HTTP 400.
    c=corps_requete("x",8,"portrait")
    assert c=={"model":"agnes-video-2.5-flash","prompt":"x","seconds":"8",
               "size":"720P","n":1,"aspect_ratio":"9:16","mode":"text"}
    k=corps_requete("x",8,"portrait","https://exemple.fr/a.jpg",42,
                    last_frame_url="https://exemple.fr/b.jpg")
    assert k['mode']=="keyframe" and k['first_frame'].endswith('a.jpg')
    assert k['last_frame'].endswith('b.jpg') and k['seed']==42
    assert 'image_url' not in k and 'duration' not in k
    with pytest.raises(ValueError):
        corps_requete("x",8,"paysage","pas-une-url")
    with pytest.raises(ValueError):
        corps_requete("x",8,"paysage","http://127.0.0.1:8000/a.jpg")
