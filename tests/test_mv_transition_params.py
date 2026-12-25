"""Per-shot transition duration, strength, and softness (2026-12-25):
- zero-drift per-boundary frame_bounds (with clamping)
- normalize_transition_spec & field-by-field precedence (project -> director -> manual)
- director.json import/export round-trip and strict validation
- endpoint continuity & bounds across all 32 transitions with non-default strength/softness
- default (strength=1.0, softness=0.0) parity with legacy outputs
- GPU vs CPU PSNR parity across built-in + transitions_more styles at non-default strength/softness
- API save/load + /api/mv/transitions + /api/mv/karaoke_times integration
"""
from __future__ import annotations

import numpy as np
import pytest

from app.mvstudio import core, director, gpu_render, transitions_more as more


def _photo(seed: int, w: int = 320, h: int = 180) -> np.ndarray:
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    return np.stack([
        np.clip(80 + 85 * np.sin((xx + seed * 37) / 29), 0, 255),
        255 * yy / h,
        np.clip(115 + 90 * np.cos((xx + yy) / 43 + seed), 0, 255),
    ], axis=-1)


def test_frame_bounds_per_boundary_and_clamping():
    durs = [2.0, 0.30, 3.0, 1.5, 2.2]
    tr_durs = [0.15, 1.20, 0.40, 2.00]
    for fps in (30, 60):
        b = core.frame_bounds(durs, tr_durs, fps)
        assert len(b) == len(durs)
        assert b[0][0] == 0
        for i in range(len(b) - 1):
            assert b[i][2] == b[i + 1][0]
            assert b[i][1] > b[i][0]
            assert b[i][2] >= b[i][1]
        assert b[-1][1] == b[-1][2]
        assert abs(b[-1][2] / fps - sum(durs)) <= 0.5 / fps
        assert abs((b[0][2] - b[0][1]) / fps - 0.15) <= 1.0 / fps
        assert abs((b[1][2] - b[1][1]) / fps - 0.25) <= 1.0 / fps
        assert abs((b[2][2] - b[2][1]) / fps - 0.40) <= 1.0 / fps
        assert abs((b[3][2] - b[3][1]) / fps - 1.45) <= 1.0 / fps
    # Scalar fallback unchanged
    bs = core.frame_bounds([2.0, 2.0, 2.0], 0.4, 60)
    bl = core.frame_bounds([2.0, 2.0, 2.0], [0.4, 0.4], 60)
    assert bs == bl


def test_normalize_transition_spec_and_precedence():
    assert core.normalize_transition_spec(None) is None
    assert core.normalize_transition_spec("") is None
    assert core.normalize_transition_spec({}) is None
    assert core.normalize_transition_spec("filmburn") == {"style": "filmburn"}
    assert core.normalize_transition_spec("unknown_xyz") == {"style": "fade"}
    assert core.normalize_transition_spec(
        {"style": "warmfade", "duration": 1.1, "strength": 0.75, "softness": 0.6}, strict=True
    ) == {"style": "warmfade", "duration": 1.1, "strength": 0.75, "softness": 0.6}

    for bad in (
        {"duration": 0.01},
        {"duration": 3.5},
        {"strength": -0.1},
        {"strength": 2.5},
        {"softness": -0.05},
        {"softness": 1.2},
        {"duration": True},
        {"style": 123},
        {"unknown": 1},
        123,
    ):
        with pytest.raises(ValueError):
            core.normalize_transition_spec(bad, strict=True)

    proj = {
        "transition_mode": "fixed",
        "transition_style": "fade",
        "trans_duration": 0.40,
        "timeline": [
            {"scene": 1, "start": 0.0, "end": 4.0, "type": "intro", "text": "",
             "transition": {"duration": 1.2}},
            {"scene": 2, "start": 4.0, "end": 8.0, "type": "lyric", "text": "A",
             "transition": {"style": "ink", "strength": 0.8}},
            {"scene": 3, "start": 8.0, "end": 12.0, "type": "outro", "text": ""},
        ],
        "director_plan": {
            "shots": [
                {"scene": 1, "start": 0.0, "end": 4.0, "transition": {"style": "filmburn", "duration": 0.9, "softness": 0.5}},
                {"scene": 2, "start": 4.0, "end": 8.0, "transition": "ripple"},
                {"scene": 3, "start": 8.0, "end": 12.0},
            ]
        },
    }
    specs = core.transition_specs(proj)
    assert len(specs) == 2
    assert specs[0] == {"style": "filmburn", "duration": 1.2, "strength": 1.0, "softness": 0.5, "explicit_style": True}
    assert specs[1] == {"style": "ink", "duration": 0.4, "strength": 0.8, "softness": 0.0, "explicit_style": True}


def test_director_transition_object_roundtrip_and_validation():
    payload = {
        "schema": director.DIRECTOR_SCHEMA,
        "mode": "prompt",
        "title": "Test",
        "shots": [
            {"scene": 1, "start": 0.0, "end": 4.0, "type": "intro", "text": "", "transition": "warmfade"},
            {"scene": 2, "start": 4.0, "end": 8.0, "type": "lyric", "text": "Hi",
             "transition": {"style": "filmburn", "duration": 1.1, "strength": 0.75, "softness": 0.6}},
            {"scene": 3, "start": 8.0, "end": 12.0, "type": "outro", "text": ""},
        ],
    }
    norm = director.normalize_director_payload(payload)
    assert norm["shots"][0]["transition"] == "warmfade"
    assert norm["shots"][1]["transition"] == {"style": "filmburn", "duration": 1.1, "strength": 0.75, "softness": 0.6}
    assert "transition" not in norm["shots"][2]

    proj = {"director_plan": norm, "title": "Test"}
    director.sync_shot_timeline(proj)
    tpl = director.build_director_template(proj)
    assert tpl["shots"][0]["transition"] == "warmfade"
    assert tpl["shots"][1]["transition"] == {"style": "filmburn", "duration": 1.1, "strength": 0.75, "softness": 0.6}
    assert "transition" not in tpl["shots"][2]

    # Manual override merges on export
    proj["timeline"][0]["transition"] = {"softness": 0.4}
    tpl2 = director.build_director_template(proj)
    assert tpl2["shots"][0]["transition"] == {"style": "warmfade", "softness": 0.4}

    bad = {
        "schema": director.DIRECTOR_SCHEMA,
        "mode": "prompt",
        "title": "Bad",
        "shots": [
            {"scene": 1, "start": 0.0, "end": 4.0, "type": "intro", "text": "",
             "transition": {"style": "fade", "duration": 9.9}},
        ],
    }
    with pytest.raises(ValueError, match="第 1 段 transition"):
        director.normalize_director_payload(bad)


@pytest.mark.parametrize("style", list(core.ALL_TRANSITION_KEYS))
def test_all_transitions_endpoints_and_params(style):
    A, B = _photo(2), _photo(7)
    for st, sf in ((1.0, 0.0), (0.6, 0.5), (1.5, 0.8)):
        assert np.array_equal(core.apply_bg_transition(style, A, B, 0.0, st, sf), A)
        assert np.array_equal(core.apply_bg_transition(style, A, B, 1.0, st, sf), B)
        first = core.apply_bg_transition(style, A, B, 0.0004, st, sf)
        last = core.apply_bg_transition(style, A, B, 0.9996, st, sf)
        assert np.abs(first - A).mean() < 8 and np.abs(last - B).mean() < 8
        mid = core.apply_bg_transition(style, A, B, 0.5, st, sf)
        assert mid.shape == A.shape and np.isfinite(mid).all()
        assert mid.min() >= -0.05 and mid.max() <= 255.05


@pytest.mark.parametrize("style", [
    "fade", "fadeblack", "fadewhite", "wipe_lr", "circleopen", "diagonal", "radial",
    "hblinds", "slideleft", "dooropen", "zoomin", "warmfade", "softwipe",
    *more.KEYS,
])
def test_gpu_and_cpu_parity_with_params(style):
    ok, why = gpu_render.gpu_available(True)
    if not ok:
        pytest.skip(why)
    from PIL import Image
    A, B = (np.floor(_photo(n, 640, 360)) for n in (3, 9))
    ident = ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0))
    sess = gpu_render.GpuFrameSession(640, 360)
    try:
        for slot, arr in enumerate((A, B)):
            sess.render_scene_slot(slot, sess.upload_plate(str(slot), Image.fromarray(arr.astype(np.uint8))), sess.t_flat_depth, ident)
        for st, sf in ((1.0, 0.0), (0.55, 0.45), (1.5, 0.75)):
            for s in (0.25, 0.5, 0.75):
                ref = np.clip(core.apply_bg_transition(style, A, B, s, strength=st, softness=sf, sign_x=1.0), 0, 255)
                raw = sess.composite_frame(
                    trans_kind=gpu_render.TRANSITION_INDEX[style],
                    trans_s=s,
                    sign_x=1.0,
                    trans_strength=st,
                    trans_softness=sf,
                    dither_amp=0.0,
                )
                got = np.frombuffer(raw, dtype=np.uint8).reshape(360, 640, 3).astype(np.float32)
                psnr = 10 * np.log10(255 ** 2 / max(1e-6, float(np.mean((ref - got) ** 2))))
                assert psnr >= 32.0, f"{style} st={st} sf={sf} s={s}: {psnr:.1f} dB"
    finally:
        sess.release()


def test_api_transitions_and_save_roundtrip(client, root):
    meta = client.get("/api/mv/transitions").json()
    assert [x["key"] for x in meta["extra"]] == ["warmfade", "softwipe"]
    assert meta["limits"] == {"duration": [0.05, 3.0], "strength": [0.0, 2.0], "softness": [0.0, 1.0]}

    from test_mv_photos import project
    _, slug, _ = project(client, root, secs=12)
    proj = core.load_project_dict(slug)
    proj["timeline"] = [
        {"scene": 1, "start": 0.0, "end": 4.0, "type": "intro", "text": "",
         "transition": {"style": "filmburn", "duration": 1.1, "strength": 1.4, "softness": 0.6}},
        {"scene": 2, "start": 4.0, "end": 8.0, "type": "lyric", "text": "Hello",
         "transition": {"duration": 99, "strength": -5, "softness": 2}},
        {"scene": 3, "start": 8.0, "end": 12.0, "type": "outro", "text": ""},
    ]
    res = client.post("/api/mv/project/save", json=proj)
    assert res.status_code == 200, res.text
    saved = res.json()["project"]
    assert saved["timeline"][0]["transition"] == {"style": "filmburn", "duration": 1.1, "strength": 1.4, "softness": 0.6}
    assert saved["timeline"][1]["transition"] == {"duration": 3.0, "strength": 0.0, "softness": 1.0}
    kt = client.post("/api/mv/karaoke_times", json={"slug": slug})
    assert kt.status_code == 200, kt.text
