"""The ten photo transitions added on 2026-12-24: one list for the render, the page and the Rule; old projects keep
their transitions; the CPU pictures match the GPU's."""
import re
from pathlib import Path

import numpy as np
import pytest

from app.mvstudio import core, gpu_render, transitions_more as more

ROOT = Path(__file__).resolve().parents[1]


def _photo(seed, w=640, h=360):
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    return np.stack([np.clip(90 + 80 * np.sin((xx + seed * 40) / 37), 0, 255), 255 * yy / h,
                     np.clip(120 + 90 * np.cos((xx + yy) / 51 + seed), 0, 255)], axis=-1)


def test_one_list_everywhere():
    assert core.TRANSITION_KEYS[20:] == more.KEYS and len(core.TRANSITION_KEYS) == len(set(core.TRANSITION_KEYS)) == 30
    page = (ROOT / "web/mv/index.html").read_text(encoding="utf-8")
    block = page.split("const TRANSITION_STYLES = [")[1].split("\n    ];")[0]
    assert re.findall(r"\['(\w+)', '([^']+)'\]", block) == core.TRANSITION_STYLES
    rule = (ROOT / "DIRECTOR_JSON_SPEC.md").read_text(encoding="utf-8")
    table = rule.split("### 2.2.1")[1].split("### 2.3")[0].split("|---|---|")[1]
    named = [n for row in table.split("\n") if row.startswith("| `") for n in re.findall(r"`(\w+)`", row.split("|")[1])]
    assert sorted(named) == sorted(gpu_render.TRANSITION_INDEX)
    kinds = [gpu_render.TRANSITION_INDEX[k] for k in more.KEYS]
    assert kinds == list(range(22, 32))
    glsl = more.GLSL_FILE.read_text(encoding="utf-8")
    assert [int(n) for n in re.findall(r"kind == (\d+)", glsl)] == kinds


def test_a_project_made_before_keeps_its_transitions():
    old = {"transition_mode": "sequence"}
    assert core.transition_plan(old, 45) == [core.TRANSITION_KEYS[k % 20] for k in range(45)]
    rnd = {"transition_mode": "random", "transition_seed": 77}
    assert not set(core.transition_plan(rnd, 400)) & set(more.KEYS)
    assert set(core.transition_plan({**rnd, "transition_pool": 30}, 400)) == set(core.TRANSITION_KEYS)
    for bad in (0, -3, "x", 9):
        assert core.transition_pool({"transition_pool": bad}) == 20
    assert core.transition_pool({"transition_pool": 999}) == 30
    assert core.transition_plan({"transition_mode": "fixed", "transition_style": "heart"}, 2) == ["heart"] * 2


@pytest.mark.parametrize("style", more.KEYS)
def test_starts_at_the_first_photo_and_ends_at_the_second(style):
    A, B = _photo(1), _photo(5)
    assert np.array_equal(core.apply_bg_transition(style, A, B, 0.0), A)
    assert np.array_equal(core.apply_bg_transition(style, A, B, 1.0), B)
    first, last = (core.apply_bg_transition(style, A, B, s) for s in (0.0004, 0.9996))
    # the first and last drawn frames do not jump
    assert np.abs(first - A).mean() < 6 and np.abs(last - B).mean() < 6
    for s in (0.1, 0.5, 0.9):
        got = core.apply_bg_transition(style, A, B, s)
        assert got.shape == A.shape and np.isfinite(got).all() and got.min() >= -0.01 and got.max() <= 255.01


def test_new_project_and_page_api_offer_all(client, root):
    data = client.get("/api/mv/transitions").json()
    assert [x["key"] for x in data["styles"]] == core.TRANSITION_KEYS
    assert data["more"] == more.KEYS and data["first_kind"] == 22 and "vec3 moreTransition(" in data["glsl"]


@pytest.mark.parametrize("style", more.KEYS)
def test_cpu_and_gpu_draw_the_same_picture(style):
    ok, why = gpu_render.gpu_available(True)
    if not ok:
        pytest.skip(why)
    from PIL import Image
    A, B = (np.floor(_photo(n, 1920, 1080)) for n in (1, 5))
    ident = ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0))
    sess = gpu_render.GpuFrameSession(1920, 1080)
    try:
        for slot, arr in enumerate((A, B)):
            sess.render_scene_slot(slot, sess.upload_plate(str(slot), Image.fromarray(arr.astype(np.uint8))), sess.t_flat_depth, ident)
        for s in (0.13, 0.37, 0.5, 0.63, 0.87):
            ref = np.clip(core.apply_bg_transition(style, A, B, s), 0, 255)
            raw = sess.composite_frame(trans_kind=gpu_render.TRANSITION_INDEX[style], trans_s=s, dither_amp=0.0)
            got = np.frombuffer(raw, dtype=np.uint8).reshape(1080, 1920, 3).astype(np.float32)
            psnr = 10 * np.log10(255 ** 2 / max(1e-6, float(np.mean((ref - got) ** 2))))
            assert psnr >= 34, f"{style}@{s}: {psnr:.1f} dB"
    finally:
        sess.release()
