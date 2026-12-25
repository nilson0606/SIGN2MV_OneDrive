"""Director effects contract, precedence, material gates and timeline isolation."""
import json
from pathlib import Path
import re

from PIL import Image
import numpy as np
import pytest

from app.mvstudio import director, shot_effects as fx

ROOT = Path(__file__).resolve().parents[1]


def test_rule_ui_and_director_import_use_one_vocabulary(root):
    doc = (ROOT / 'DIRECTOR_JSON_SPEC.md').read_text(encoding='utf8')
    section = doc.split('### 2.3')[1].split('## 3.')[0]
    fields = re.findall(r'^\|[^|]*\| `([a-z_]+)` \|', section, re.M)
    assert tuple(fields) == fx.KEYS and len(fields) == 18
    ui = (ROOT / 'web/mv/shot-effects.js').read_text(encoding='utf8')
    for field in fields:
        assert f"['{field}','" in ui
    fragment, example = [json.loads(s) for s in re.findall(r'```json\s*({.*?)```', doc, re.S)]
    example['shots'][0].update(fragment)
    plan = director.normalize_director_payload(example)
    assert plan['shots'][0]['effects'] == fragment['effects']
    proj = dict(director_plan=plan)
    assert director.sync_shot_timeline(proj) == 2
    tpl = director.build_director_template(proj)
    assert tpl['shots'][0]['effects'] == fragment['effects']
    assert tpl['shots'][1]['effects'] == example['shots'][1]['effects']


@pytest.mark.parametrize('bad', [
    {'rain': True}, {'rain': float('nan')}, {'snow': -.1}, {'unknown': .8},
    {'curtain': .5}, {'water': {'amount': .6, 'region': [0, 1, 1, 0]}},
    {'mist': {'amount': .8, 'speed': 3}}, {'gaze': {'amount': .7, 'direction': 1}},
    {'hair': {'amount': .65, 'direction': 0}}, {'bloom': {'amount': 1, 'off': .2, 'on': .8}},
    {'breathing': {'amount': .6, 'speed': 0}}, {'spatial': {'amount': .6, 'region': [0,0,1,1]}},
])
def test_bad_director_cues_are_actionable(root,bad):
    with pytest.raises(ValueError, match='第 1 段 effects'):
        director.normalize_director_payload({'shots': [{'scene': 1, 'effects': bad}]})


def test_precedence_veto_and_replaced_photo():
    p = dict(cinema_fx_mode="auto", cinema_fx_manual=dict(bloom=.8, snow=.2))
    seg = dict(fx_manual=dict(snow=0, mist=.4), fx_print='old')
    shot = dict(effects=dict(bloom=.6, snow=.7, mist=.8, rain=0))
    auto = fx.suggest(Image.new("RGB", (200, 110)), shot, 'rain', 'warm', 6, True, [])
    cues = {**auto, **fx.settings(p, seg, shot, 'old')}
    assert fx.active(cues, 6) == dict(bloom=.8, mist=.4)
    assert fx.settings(p, seg, shot, 'new') == dict(bloom=.8, snow=.2, mist=.8, rain=0)
    p["cinema_fx_mode"] = 'off'
    assert not fx.settings(p, seg, shot, 'old')
    assert fx.validate({'curtain':0, 'gaze':0}) == {'curtain':0,'gaze':0}


def test_material_and_lens_gates():
    wanted = dict(breathing=.4, hair=.3, gaze=.2, lens_breath=.3, spatial=.4, water=.7, rain=.7)
    ok, heads, skipped = fx.plan_run(wanted, 5, [], None, None, False, 0)
    assert not heads
    assert set(skipped) == set(wanted)-{'rain'}
    assert fx.active(ok, 5) == {'rain':.7}
    face = dict(eyes_norm=(.4,.37),eye_dist_1080=90,blink_l_ok=True,blink_r_ok=True,gaze_ok=True,glasses=False)
    ok, heads, skipped = fx.plan_run(wanted, 5, [face], np.full((4,4,3),240), True, True, .5)
    assert not skipped and heads and ok==wanted
    face['glasses'] = True
    assert 'gaze' in fx.plan_run(wanted, 5, [face], None, True, True, .5)[2]


def test_clock_and_envelope():
    cfg = fx.validate({'petals':dict(amount=.7, region=[0,.12,.65,1], on=.25, off=.9, speed=.5, direction=-1)})
    assert fx.frame(cfg,.2,1)[0] == fx.frame(cfg,.93,5)[0] == 0
    mask, params, areas = fx.frame(cfg,.5,3)
    assert mask == (1 << fx.KEYS.index('petals'))
    assert params[fx.KEYS.index('petals')] == (.7,1.5,-1,1.)
    assert areas[fx.REGIONS.index('petals')] == (0,.12,.65,1)
    assert 0 < fx.frame(cfg,.28,1.2)[1][fx.KEYS.index('petals')][0] < .7


def test_board_switch_preserves_stack_without_copying_it(client,root):
    from test_mv_photos import project
    from app.mvstudio import core

    _, slug, _ = project(client,root)
    p = core.load_project_dict(slug)
    p.update(director_plan={"shots":[{"scene":1}]}, cinema_fx_manual={"rain":.55},
             cinema_fx_mode="auto", timeline=[dict(scene=1, type="lyric", text="A", start=0, end=4,
                                                   fx_manual={"rain":0},fx_print="abc")])
    assert director.switch_board(p, "simple")
    assert "fx_manual" not in p["timeline"][0] and "fx_print" not in p["timeline"][0]
    assert not p.get("cinema_fx_manual")
    p["timeline"][0]["fx_manual"] = {"mist":.2}
    for _ in range(3):
        assert director.switch_board(p,"director")
        assert p["cinema_fx_manual"] == {"rain":.55} and p["cinema_fx_mode"] == "auto"
        assert p["timeline"][0]["fx_manual"] == {"rain":0} and p["timeline"][0]["fx_print"] == "abc"
        assert director.switch_board(p,"simple")
        assert p["timeline"][0]["fx_manual"] == {"mist":.2}


def test_meteor_is_a_region_particle():
    cue = {'meteor': dict(amount=.8, region=[0, 0, 1, .45], speed=1.5, direction=-1, on=.1, off=.9)}
    assert director.normalize_director_payload({'shots': [{'scene': 1, 'effects': cue}]})['shots'][0]['effects'] == cue
    mask, params, areas = fx.frame(fx.validate(cue), .5, 2)
    assert mask == 1 << fx.KEYS.index('meteor')
    assert params[fx.KEYS.index('meteor')] == (.8, 3., -1, 1.)
    assert areas[fx.REGIONS.index('meteor')] == (0, 0, 1, .45)
    with pytest.raises(ValueError):
        fx.validate({'meteor': {'amount': .5, 'speed': 4}})


def test_placed_meteor_and_erase():
    cue = {'meteor': dict(amount=.9, from_xy=[.2, .1], to_xy=[.62, .34], delay_s=1.5, duration_s=1.2,
                          erase_head_xy=[.71, .2], erase_radius=.04, region=[0, 0, 1, .5])}
    assert fx.validate(cue) == cue
    path, timing, erase = fx.meteor_uniforms(cue['meteor'], 2.)
    assert path == (.2, .1, .62, .34) and timing == (1., 1.5, 1.2, 2.) and erase == (.71, .2, .04, 1.)
    assert fx.meteor_uniforms(.5, 1.) == ((0.,) * 4,) * 3
    # Erasing a painted head holds even outside on/off, so the picture never shows it.
    late = fx.validate({'meteor': dict(amount=.5, on=.5, erase_head_xy=[.5, .5])})
    assert fx.frame(late, .1, 1)[0] == 1 << fx.KEYS.index('meteor')
    for bad in ({'from_xy': [.1, .1]}, {'delay_s': 2}, {'from_xy': [.1, .1], 'to_xy': [.1, .1]},
                {'from_xy': [0, 0], 'to_xy': [1, 2]}, {'erase_head_xy': [1.2, .5]}, {'erase_radius': .05},
                {'from_xy': [0, 0], 'to_xy': [1, 1], 'duration_s': 0}):
        with pytest.raises(ValueError, match='meteor'):
            fx.validate({'meteor': dict(amount=.5, **bad)})
    with pytest.raises(ValueError, match='不支援'):
        fx.validate({'snow': dict(amount=.5, delay_s=1)})
