"""Comprehensive automated tests for SIGN2MV GPU rendering, Cinema Mode, Auto Micro-Expressions,
and unified director.json import/export.

Runs cleanly with either pytest or `python tests/test_gpu_mv_render.py` inside the engine venv.
"""
from __future__ import annotations

import math
import os
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.mvstudio import cardprompt, cardworld, cinema, core, depth, director, gpu_render, micro_expr, motion


def _psnr(a: np.ndarray, b: np.ndarray) -> float:
    mse = float(np.mean((a.astype(np.float32) - b.astype(np.float32)) ** 2))
    return 99.0 if mse < 1e-6 else 10.0 * math.log10(255.0 * 255.0 / mse)


def _textured_image(seed: int, w: int = 1920, h: int = 1080) -> Image.Image:
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    r = np.clip(45 + 170 * (xx / w) + 25 * np.sin((xx + seed * 17) / 45.0) * np.cos(yy / 45.0), 0, 255)
    g = np.clip(35 + 165 * (yy / h) + 22 * np.cos((yy + seed * 31) / 35.0), 0, 255)
    b = np.clip(85 + 110 * np.sin((xx + yy + seed * 53) / 115.0), 0, 255)
    return Image.fromarray(np.stack([r, g, b], axis=-1).astype(np.uint8))


def _write_test_wav(path: Path, seconds: float = 6.0, sr: int = 48000) -> None:
    t = np.arange(int(seconds * sr), dtype=np.float32) / sr
    sig = 0.25 * np.sin(2.0 * np.pi * 220.0 * t) + 0.15 * np.sin(2.0 * np.pi * 660.0 * t)
    pcm = np.clip(sig * 32767.0, -32768, 32767).astype("<i2")
    stereo = np.stack([pcm, pcm], axis=-1)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(stereo.tobytes())


def test_stage1_motions_and_transitions_parity() -> None:
    ok, info = gpu_render.gpu_available(True)
    assert ok, f"OpenGL 3.3 GPU expected on test host: {info}"
    imgA = _textured_image(1)
    imgB = _textured_image(7)
    arrA = np.asarray(imgA, dtype=np.float32)
    arrB = np.asarray(imgB, dtype=np.float32)

    with gpu_render.GpuFrameSession(1920, 1080) as sess:
        tA = sess.upload_plate("A", imgA)
        tB = sess.upload_plate("B", imgB)
        for kind in motion.MOTION_KEYS:
            c = motion.corners(kind, 1, 0.20, 0.43, True, 1920, 1080)
            ref = np.asarray(motion.warp(imgA, c))
            sess.render_scene_slot(0, tA, sess.t_flat_depth, gpu_render.corners_to_affine(c))
            got = np.frombuffer(sess.composite_frame(dither_amp=0.0), dtype=np.uint8).reshape(1080, 1920, 3)
            assert _psnr(ref, got) >= 40.0, f"Motion {kind} mismatch"

        ident = ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0))
        sess.render_scene_slot(0, tA, sess.t_flat_depth, ident)
        sess.render_scene_slot(1, tB, sess.t_flat_depth, ident)
        for style in core.TRANSITION_KEYS:
            k = gpu_render.TRANSITION_INDEX[style]
            for s in (0.25, 0.5, 0.75):
                ref = np.clip(core.apply_bg_transition(style, arrA, arrB, s) + 0.5, 0, 255).astype(np.uint8)
                got = np.frombuffer(sess.composite_frame(trans_kind=k, trans_s=s, dither_amp=0.0), dtype=np.uint8).reshape(1080, 1920, 3)
                thresh = 30.0 if style == "blur" else 40.0
                assert _psnr(ref, got) >= thresh, f"Transition {style}@{s} mismatch"

        # Verify cinema bonus transitions (warmfade=20, softwipe=21) compile and render finite non-black output
        for extra_k in (20, 21):
            got = np.frombuffer(sess.composite_frame(trans_kind=extra_k, trans_s=0.5, dither_amp=0.0), dtype=np.uint8).reshape(1080, 1920, 3)
            assert float(got.mean()) > 10.0


def test_overlay_karaoke_spectrum_and_720p() -> None:
    imgA = _textured_image(3)
    ov = Image.new("RGBA", (1920, 1080), (0, 0, 0, 0))
    ImageDraw.Draw(ov).rectangle((100, 860, 1820, 960), fill=(255, 255, 255, 220))
    kara = Image.new("RGBA", (1920, 150), (0, 0, 0, 0))
    ImageDraw.Draw(kara).rectangle((200, 20, 600, 100), fill=(255, 215, 0, 255))

    with tempfile.TemporaryDirectory() as td:
        wav = Path(td) / "tone.wav"
        _write_test_wav(wav, seconds=2.0)
        spec = gpu_render.precompute_spectrum(str(wav), 60, 30)
        assert spec.shape == (60, 60)
        assert float(spec.max()) > 0.5

    with gpu_render.GpuFrameSession(1280, 720) as sess:
        tA = sess.upload_plate("A", imgA)
        tOv = sess.upload_overlay("ov", ov)
        tKa = sess.upload_karaoke("ka", kara)
        sess.render_scene_slot(0, tA, sess.t_flat_depth, ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0)))
        raw = sess.composite_frame(
            ov_a_tex=tOv, kara_tex=tKa,
            spec_bars=[0.8] * 60, spec_color_rgb=(0.96, 0.84, 0.53),
            dither_amp=1.0 / 255.0, frame_seed=1.0,
        )
        got = np.frombuffer(raw, dtype=np.uint8).reshape(720, 1280, 3)
        # Check gold karaoke region around y ~ 600 (900 * 720/1080) and spectrum around y ~ 690
        assert got[590, 250, 0] > 200 and got[590, 250, 2] < 80
        assert float(got[680:705, 420:860].mean()) > 60.0


def test_depth_cinema_and_minimalist_safety() -> None:
    assert depth.depth_model_ready(), "depth-v2.onnx should be staged in models/depth/"
    img = _textured_image(11)
    with tempfile.TemporaryDirectory() as td:
        z1 = depth.get_cached_depth(img, cache_dir=td, cache_key="testkey1")
        z2 = depth.get_cached_depth(img, cache_dir=td, cache_key="testkey1")
        assert z1.shape == (depth.DEPTH_H, depth.DEPTH_W)
        assert np.array_equal(z1, z2)
    lk = depth.auto_key_light(img)
    fp = depth.auto_focus_points(z1)
    assert 0.0 <= lk["light_xy"][0] <= 1.0 and 0.0 <= lk["warm"] <= 1.0
    assert 0.0 <= fp["focus_xy"][0] <= 1.0

    flat = Image.new("RGB", (1920, 1080), (20, 50, 110))
    assert depth.is_flat_illustration(flat) is True
    assert micro_expr.analyze_portrait_faces(flat)["faces"] == []
    assert micro_expr.analyze_portrait_faces(img, is_minimalist=True)["skipped_reason"] == "minimalist_style"


def test_focus_is_not_painted_on_the_subject() -> None:
    """At the same depth, moving an eye marker must not move a patch of blur."""
    from app.mvstudio import focus

    affine = ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0))
    z = np.full((depth.DEPTH_H, depth.DEPTH_W), 0.65, dtype=np.float32)
    z[:, z.shape[1] // 2 :] = 0.15
    # Repeat the same texture on both planes. The relative detail must reverse.
    data = np.random.default_rng(47).integers(0, 256, (1080, 960, 3), dtype=np.uint8)
    plate = Image.fromarray(np.tile(data, (1, 2, 1)))
    with gpu_render.GpuFrameSession(1920, 1080) as session:
        img = session.upload_plate("plane", plate)
        dep = session.upload_depth("plane", z)

        def frame(x, u):
            actor = {"eyes": [x, 0.39], "center": [x, 0.43], "size": 0.16, "votes": 5}
            plan = focus.plan([actor], 8, False, [affine], separation=0.5)
            config = dict(
                cinema_on=True,
                bokeh_on=True,
                light_on=False,
                vignette=0.0,
                focal_z=0.65,
                other_z=0.15,
                focus_xy=actor["eyes"],
                auto_focus=plan,
            )
            session.render_scene_slot(0, img, dep, affine, cinema_cfg=config, u=u)
            raw = session.fb_views[0].read(components=3, alignment=1)
            return np.frombuffer(raw, np.uint8).reshape(1080, 1920, 3)

        start, end = frame(0.16, 0.0), frame(0.16, 1.0)
        assert np.array_equal(start, frame(0.39, 0.0))
        assert np.array_equal(frame(0.16, 0.16), frame(0.39, 0.16))
        assert np.array_equal(end, frame(0.39, 1.0))
        assert focus.edge_energy(start[:, :800]) < 0.6 * focus.edge_energy(start[:, 1000:])
        assert focus.edge_energy(end[:, :800]) > 1.5 * focus.edge_energy(end[:, 1000:])


def test_scenery_manual_sweep_and_light() -> None:
    from app.mvstudio import focus, scene_focus

    full = ((0., 0.), (1., 0.), (0., 1.))
    gray = np.random.default_rng(11).integers(30, 200, (360, 640), dtype=np.uint8)
    photo = Image.fromarray(gray).resize((1920, 1080), Image.Resampling.BILINEAR).convert("RGB")
    z = np.full((depth.DEPTH_H, depth.DEPTH_W), .18, np.float32)
    z[:, :340] = .74
    config = {
        "cinema_on": True, "bokeh_on": True, "light_on": False, "parallax_on": False,
        "focus_xy": [.26, .42], "other_xy": [.72, .47], "focal_z": .74, "other_z": .18,
        "aperture": 5.8, "boost": 8.4, "focus_range": .48, "rays": .95, "waterline": .50,
    }
    with gpu_render.GpuFrameSession(1280, 720) as sess:
        plate = sess.upload_plate("details", photo)
        dep = sess.upload_depth("details", z)

        def sample(frame, u, view, rects, cfg):
            sess.render_scene_slot(0, plate, dep, view, cinema_cfg=cfg, u=u, t=frame/30)
            return [focus.edge_energy(np.frombuffer(sess.fb_views[0].read(viewport=r, components=3,
                    alignment=1), np.uint8).reshape(r[3], r[2], 3)) for r in rects]

        def camera(_):
            return full

        pts = scene_focus.candidates(photo, z)
        base = dict(config, auto_focus=focus.plan([], 7., False, [full]))
        for kind in ("zoomin", "zoomout"):
            cfg = scene_focus.choose(pts, [full], base, "verse", kind, .4, .4)
            assert not scene_focus.tune(cfg, (0, 210), camera, sample)
            report = scene_focus.inspect(cfg, (0, 210), camera, sample)
            assert "warning" not in report and report["checks"] == 8

        z[:, 460:] = .74
        dep = sess.upload_depth("two_islands", z)
        cue = dict(config, other_z=.74, rack={"on": .2, "off": .7, "reverse": False})
        report = scene_focus.inspect(cue, (0, 210), camera, sample, manual=True)
        assert report["warning"] == "weak_separation"
        assert scene_focus.separate_targets(z, [full], cue, cue)
        trial = dict(cue, authored_sweep=True)
        assert "warning" not in scene_focus.inspect(trial, (0, 210), camera, sample, manual=True)
        assert cue["rack"] == trial["rack"]

        def read_image(**options):
            sample(45, .5, full, [], dict(config, **options))
            return np.frombuffer(sess.fb_views[0].read(components=3, alignment=1), np.uint8)

        unlit = read_image()
        for day in (False, True):
            lit = read_image(light_on=True, day_style=day)
            assert np.all(lit >= unlit) and np.any(lit > unlit)


def test_cinema_defaults_and_cardprompt_styles() -> None:
    proj: dict = {"cinema_preset": "invalid", "cinema_micro_strength": 9.9}
    cinema.normalize(proj)
    assert proj["cinema_preset"] == "cinematic"
    assert proj["cinema_micro_strength"] == 1.25
    assert cinema.cinema_enabled({}) is False
    assert cinema.micro_expr_enabled({}) is False

    # Verify auto dual-screen echo never slices across a centered portrait face
    tl = [{"type": "lyric", "scene": i + 1, "text": "a"} for i in range(6)]
    sp = [f"p{i}.png" for i in range(6)]
    bds = [(i * 210, i * 210 + 195, (i + 1) * 210) for i in range(6)]
    mds = [{"section": "chorus", "light": "dusk", "weather": "clear", "mood": "sad", "warm": 0.4} for _ in range(6)]
    echoes_center = cinema.plan_auto_echoes(tl, sp, bds, 30, mds, face_centers_by_idx={3: [[0.50, 0.35]], 4: [[0.52, 0.40]], 5: [[0.48, 0.38]]})
    assert echoes_center == {}, f"Centered faces must not receive auto-echo: {echoes_center}"
    echoes_right = cinema.plan_auto_echoes(tl, sp, bds, 30, mds, face_centers_by_idx={3: [[0.72, 0.35]]})
    assert 3 in echoes_right and echoes_right[3]["side"] == -1.0

    # Verify FLUX.2 klein cinema styles preserve default anime style and support new cinema styles
    world = cardworld.make_world(123, "premium")
    spec = "w2|cafe|sunset|clear|solo_sit|hourglass|mid|c|0|sad.1.m"
    p_anime = cardprompt.build(spec, world, "away", "fresh")
    p_real = cardprompt.build(spec, world, "away", "fresh", look_style="cinema_real")
    p_anc = cardprompt.build(spec, world, "away", "fresh", look_style="cinema_ancient")
    assert p_anime and "watercolor anime" in p_anime
    assert p_real and "35mm film still" in p_real
    assert p_anc and "classical Chinese cinematic" in p_anc


def test_director_json_import_and_my_song_adapter() -> None:
    # 1. Test sign2mv.director.v1 prompt-only mode + template export
    sample_prompt = {
        "schema": "sign2mv.director.v1",
        "title": "TestSong",
        "mode": "prompt",
        "ai_style": "cinema_real",
        "cinema": {"cinema_mode": True, "cinema_micro_expr": True},
        "shots": [
            {"scene": 1, "prompt": "Rainy dusk train station platform, empty bench", "people": "none", "camera_intent": "slow_pull", "light_tone": "cool"},
            {"scene": 2, "prompt": "Warm window light in quiet cafe, woman seen from behind", "people": "away", "camera_intent": "slow_push", "light_tone": "warm"},
        ],
    }
    plan = director.normalize_director_payload(sample_prompt)
    assert plan["mode"] == "prompt"
    assert plan["prompt_count"] == 2
    assert plan["shots"][0]["movement"] == [[1.18, 0.5, 0.45, 0.0], [1.0, 0.5, 0.5, 0.0]]
    items = director.build_director_ai_items({"director_plan": plan}, Path(tempfile.gettempdir()))
    assert len(items) == 2 and "35mm film still" in items[0]["prompt"]

    # 2. Test My_song edit-*.json direct adapter
    my_song_edit = {
        "song": "DemoSong",
        "renderer": "RTX",
        "face_animation": False,
        "shots": [
            {
                "id": 1, "start": 0.0, "end": 7.5, "name": "01.png",
                "movement": [[1.17, 0.21, 0.37, 0.0], [1.0, 0.5, 0.5, 0.0]],
                "subject": [0.23, 0.47], "keyLight": [0.78, 0.49], "warm": 0.89,
                "transition": 4, "rack": {"on": 0.14, "off": 0.54, "reverse": False},
            },
            {
                "id": 2, "start": 7.5, "end": 15.0, "name": "02.png",
                "movement": [[1.0, 0.5, 0.5, 0.0], [1.14, 0.6, 0.4, 0.0]],
                "subject": [0.66, 0.32], "keyLight": [0.15, 0.42], "warm": 0.53,
                "transition": 1,
                "echo": {"photo": 1, "start": 8.5, "end": 14.0, "fade": 0.7, "side": -1, "seam": 0.46, "camera": [[0.27, 0.35, 1.08], [0.21, 0.39, 1.24]], "focus": [0.5, 0.36]},
            },
        ],
    }
    adapted = director.normalize_director_payload(my_song_edit)
    assert adapted["cinema"]["cinema_mode"] is True
    assert adapted["shots"][0]["transition"] == "warmfade"
    assert adapted["shots"][1]["transition"] == "softwipe"
    assert adapted["shots"][1]["echo"]["donor_idx"] == 0
    assert abs(adapted["shots"][1]["echo"]["start_rel"] - 1.0) < 1e-4


def test_end_to_end_gpu_vs_cpu_fallback_render() -> None:
    """Render a real 4-second 720p30 MV through core.execute_mv_render_pipeline on GPU,
    then verify SIGN2MV_FORCE_CPU=1 cleanly falls back to the original CPU/FFmpeg path."""
    old_lib = core.LIBRARY_ROOT
    try:
        with tempfile.TemporaryDirectory() as td:
            lib = Path(td)
            slug = "s0000000001_gputest"
            pdir = lib / "songs" / "s0000000001" / "mv" / "gputest"
            sc_dir = pdir / "scenes"
            sc_dir.mkdir(parents=True, exist_ok=True)
            wav = pdir / "audio.wav"
            _write_test_wav(wav, seconds=4.0)
            p1, p2 = sc_dir / "scene_01.png", sc_dir / "scene_02.png"
            _textured_image(2).save(p1)
            _textured_image(9).save(p2)

            core.configure(str(lib), "TestSinger", "TestStudio", "zh")
            core.accept_photo(str(sc_dir), str(p1))
            core.accept_photo(str(sc_dir), str(p2))

            proj = {
                "slug": slug,
                "title": "GPU測試",
                "audio_file": str(wav),
                "render_height": 720,
                "render_fps": 30,
                "motion_enabled": True,
                "motion_mode": "sequence",
                "motion_amount": "strong",
                "motion_ease": True,
                "transition_mode": "fixed",
                "transition_style": "fade",
                "trans_duration": 0.40,
                "spectrum_enabled": True,
                "karaoke_enabled": False,
                "cinema_mode": True,
                "cinema_preset": "cinematic",
                "cinema_micro_expr": True,
                "timeline": [
                    {"scene": 1, "start": 0.0, "end": 2.0, "type": "lyric", "text": "第一句測試畫面"},
                    {"scene": 2, "start": 2.0, "end": 4.0, "type": "lyric", "text": "第二句測試畫面"},
                ],
            }
            proj = core.save_project_dict(proj)

            # 1. GPU + Cinema Mode render
            os.environ.pop("SIGN2MV_FORCE_CPU", None)
            os.environ.pop("SIGN2MV_GPU_RENDER", None)
            res_gpu = core.execute_mv_render_pipeline(proj)
            assert res_gpu["status"] == "ok"
            assert res_gpu.get("gpu_render") is True
            assert res_gpu["gpu_stats"]["cinema_mode"] is True
            assert res_gpu["gpu_stats"]["depth_used"] is True
            probe = core.probe_media_file(res_gpu["output_mv"])
            assert probe["exists"] and probe["width"] == 1280 and probe["height"] == 720
            assert abs(probe["duration"] - 4.0) < 0.25
            # Verify zero CPU transition PNGs were written!
            assert not list((pdir / "frames").glob("mtrans_*.png"))
            assert not list((pdir / "frames").glob("trans_*.png"))

            # 2. Forced CPU fallback render
            os.environ["SIGN2MV_FORCE_CPU"] = "1"
            try:
                res_cpu = core.execute_mv_render_pipeline(proj)
                assert res_cpu["status"] == "ok"
                assert not res_cpu.get("gpu_render")
                probe2 = core.probe_media_file(res_cpu["output_mv"])
                assert probe2["exists"] and probe2["width"] == 1280 and probe2["height"] == 720
            finally:
                os.environ.pop("SIGN2MV_FORCE_CPU", None)
    finally:
        core.configure(str(old_lib), core.BRAND["singer"], core.BRAND["studio"], core.BRAND["lang"])


if __name__ == "__main__":
    tests = [
        test_stage1_motions_and_transitions_parity,
        test_overlay_karaoke_spectrum_and_720p,
        test_depth_cinema_and_minimalist_safety,
        test_focus_is_not_painted_on_the_subject,
        test_scenery_manual_sweep_and_light,
        test_cinema_defaults_and_cardprompt_styles,
        test_director_json_import_and_my_song_adapter,
        test_end_to_end_gpu_vs_cpu_fallback_render,
    ]
    for fn in tests:
        print(f"RUN {fn.__name__}...", flush=True)
        fn()
        print(f"  PASS {fn.__name__}", flush=True)
    print(f"\nALL {len(tests)} GPU/CINEMA/DIRECTOR TESTS PASSED!")
