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
    section = doc.split('### 2.3')[1].split('**Parameters.**')[0]
    fields = re.findall(r'^\|[^|]*\| `([a-z_]+)` \|', section, re.M)
    assert tuple(fields) == fx.KEYS and len(fields) == 40
    ui = (ROOT / 'web/mv/shot-effects.js').read_text(encoding='utf8')
    for field in fields:
        assert f"['{field}','" in ui
    # The panel offers a region and a direction exactly where the validator accepts them.
    groups = re.findall(r"^    \['[^']+','[^']+', \[(\[.*?\])\]\],?$", ui, re.M)
    assert [k for g in groups[1:6] for k in re.findall(r"\['([a-z_]+)','", g)] == list(fx.REGIONS)
    undirected = re.search(r"undirected = \[(.*?)\]", ui)[1].replace("'", '').split(',')
    assert set(undirected) == set(fx.KEYS) - fx.DIRECTION
    page = (ROOT / 'web/mv/index.html').read_text(encoding='utf8')
    assert '<span class="fx-count">40 種</span>' in page and '第 2.3 節的 40 種' in page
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


FIRST_18 = ('light_drift', 'bloom', 'lens_breath', 'rain', 'snow', 'petals', 'leaves', 'dust', 'meteor',
            'water', 'mist', 'curtain', 'foliage', 'foreground', 'spatial', 'breathing', 'hair', 'gaze')


def test_effects_are_only_added():
    assert set(FIRST_18) <= set(fx.KEYS) and fx.KEYS[-1] == 'gaze'
    old = {k: dict(amount=.5, region=[0, 0, 1, .5]) if k in fx.REGIONS else .5 for k in FIRST_18}
    assert director.normalize_director_payload({'shots': [{'scene': 1, 'effects': old}]})['shots'][0]['effects'] == old


def test_shader_constants_follow_the_key_order():
    glsl = (ROOT / 'app/mvstudio/shaders/shot_effects.glsl').read_text(encoding='utf8')
    names = dict(re.findall(r'\b([A-Z_]+)=(\d+)', glsl.split('const int')[1].split(';')[0]))
    assert sorted(map(int, names.values())) == list(range(fx.KEYS.index('gaze')))
    short = {'lens_breath': 'BREATH_LENS', 'curtain': 'CLOTH', 'foliage': 'TREE', 'spatial': 'TRAVEL', 'breathing': 'CHEST',
             'sky_lanterns': 'LANTERNS', 'bokeh_lights': 'BOKEH', 'candlelight': 'CANDLE', 'lens_flare': 'FLARE',
             'passing_light': 'PASSING', 'neon_glow': 'NEON'}
    for i, key in enumerate(fx.KEYS[:-1]):
        assert int(names[short.get(key, key.upper())]) == i, key
    assert f'fx[{len(fx.KEYS) - 1}], fxBox[{len(fx.REGIONS)}]' in glsl


def test_new_effects_round_trip_and_reject_unknown_controls():
    new = [k for k in fx.KEYS if k not in FIRST_18]
    assert len(new) == 22
    cue = {k: dict(amount=.6, region=[.1, 0, .9, .5], speed=.8, on=.1, off=.9) for k in new}
    assert fx.validate(cue) == cue
    assert fx.validate({'embers': dict(amount=.5, direction=-1)})
    with pytest.raises(ValueError, match='不支援 direction'):
        fx.validate({'fireworks': dict(amount=.5, direction=1)})
    mask, params, boxes = fx.frame(cue, .5, 2.)
    assert mask == sum(1 << fx.KEYS.index(k) for k in new) and len(boxes) == len(fx.REGIONS)


def test_look_options_reach_the_shader():
    cue = {'fireworks': dict(amount=.8, size=1.5, density=2, color=['#FF0000', '#00ff10'], region=[0, 0, 1, .5]),
           'smoke': dict(amount=.4, color='#0000ff')}
    assert director.normalize_director_payload({'shots': [{'scene': 1, 'effects': cue}]})['shots'][0]['effects'] == cue
    shapes, tints = fx.styles(cue)
    i, j = fx.REGIONS.index('fireworks'), fx.REGIONS.index('smoke')
    assert shapes[i] == (1.5, 2.) and tints[i] == (0xff0000, 0x00ff10, 0, 2) and tints[j] == (255, 0, 0, 1)
    assert fx.styles({'rain': .5, 'snow': dict(amount=.3)}) == ([(1., 1.)] * len(fx.REGIONS), [(0., 0., 0., 0.)] * len(fx.REGIONS))
    assert fx.SIZE | fx.DENSITY | fx.COLOR <= set(fx.REGIONS)


@pytest.mark.parametrize('bad', [
    {'hearts': dict(amount=.5, size=3)}, {'hearts': dict(amount=.5, density=0)}, {'hearts': dict(amount=.5, color='red')},
    {'hearts': dict(amount=.5, color=[])}, {'hearts': dict(amount=.5, color=['#ffffff'] * 4)}, {'hearts': dict(amount=.5, color=[1])},
    {'aurora': dict(amount=.5, size=1)}, {'smoke': dict(amount=.5, density=1)}, {'rainbow': dict(amount=.5, color='#ffffff')},
    {'bloom': dict(amount=.5, color='#ffffff')},
])
def test_bad_look_options(bad):
    with pytest.raises(ValueError, match='effects'):
        fx.validate(bad)


def test_look_options_match_panel_and_rule():
    ui = (ROOT / 'web/mv/shot-effects.js').read_text(encoding='utf8')
    listed = lambda name: set(re.search(rf"const {name} = \[(.*?)\]", ui)[1].replace("'", '').split(','))
    assert listed('sizeable') == fx.SIZE and listed('colorable') == fx.COLOR
    doc = (ROOT / 'DIRECTOR_JSON_SPEC.md').read_text(encoding='utf8')
    for name, keys in (('size', fx.SIZE), ('color', fx.COLOR)):
        line = re.search(rf'^  - `{name}` .*$', doc, re.M)[0].split('Available for ')[1].split('. ')[0]
        assert set(re.findall(r'`([a-z_]+)`', line)) == keys
    for block in re.findall(r'partners = \{(.*?)\};', ui, re.S):
        assert set(re.findall(r"'([a-z_]+)'", block)) | set(re.findall(r'([a-z_]+):\[', block)) <= set(fx.KEYS)
    pairs = doc.split('特效搭配建議')[1].split('Avoid pairs')[0]
    rows = [r.split('|')[2:4] for r in pairs.splitlines() if r.startswith('| ') and '`' in r]
    assert len(rows) == 20 and {k for r in rows for c in r for k in re.findall(r'`([a-z_]+)`', c)} <= set(fx.KEYS)


def test_rule_parameter_variations_all_validate():
    doc = (ROOT / 'DIRECTOR_JSON_SPEC.md').read_text(encoding='utf8')
    section = doc.split('**參數變身配方')[1].split('**特效搭配建議')[0]
    rows = re.findall(r'^\| `([a-z_]+)` \| [^|]+ \| `(\{.*\})` \|$', section, re.M)
    assert len(rows) >= 100, f'expected >= 100 parameter variation recipes, got {len(rows)}'
    for key, raw_json in rows:
        cfg = json.loads(raw_json)
        fx.validate({key: cfg})
