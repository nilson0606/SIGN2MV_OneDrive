"""MV workspace: a project shows only the photos the user put in through the page.

A file that some other program writes into the project's scenes folder (even under the right name) is never
shown, counted or rendered; it is kept in <project>/not_imported/ and the page is told how many there are.
"""
import io
import json

from PIL import Image

from app.mvstudio import core
from test_lyric_align import CHORUS, VERSE, _song_with_audio, sing


def png(color, size=(1920, 1080)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def project(client, root, secs=30):
    sid, song_dir = _song_with_audio(client, root, secs)
    slug = client.post("/api/mv/project/create", json={"song_id": sid, "slug": "demo", "title": "t", "scene_count": 3}).json()["project"]["slug"]
    return sid, slug, song_dir / "mv" / "demo"


def state(client, slug):
    data = client.get(f"/api/mv/project/{slug}").json()
    return data, sorted(s["scene_id"] for s in data["scenes"] if s.get("exists"))


def test_a_new_project_starts_with_random_transitions(client, root):
    """[2026-11-17] A new project: random transitions, with a seed of its own so the same project renders the same
    way every time; a project made before (no such field) is still one fixed transition."""
    from app.mvstudio import core
    sid, slug, pdir = project(client, root)
    data = client.get(f"/api/mv/project/{slug}").json()["project"]
    assert data["transition_mode"] == "random" and 0 < data["transition_seed"] <= 0x7FFFFFFF
    # the style and tone of the picture cards, as they start (in the language of the app: 極簡清新 in Chinese)
    from app import api_mv
    assert data["style_theme"] in api_mv.STYLE_THEME_DEFAULT.values() and api_mv.STYLE_THEME_DEFAULT["zh"] == "極簡清新"
    plan = core.transition_plan(data, 12)
    assert len(set(plan)) > 3 and plan == core.transition_plan(data, 12)
    assert all(a != b for a, b in zip(plan, plan[1:]))
    old = {k: v for k, v in data.items() if not k.startswith("transition_")}
    assert set(core.transition_plan(old, 12)) == {"fade"}
    # [2026-12-03] New projects start with camera motion enabled (random, strong 20%); old projects without the
    # field keep motion off.
    from app.mvstudio import motion
    assert data["motion_enabled"] is True and data["motion_mode"] == "random" and data["motion_amount"] == "strong"
    assert 0 < data["motion_seed"] <= 0x7FFFFFFF
    assert motion.enabled(data) and motion.amount(data) == 0.20
    assert not motion.enabled({k: v for k, v in data.items() if not k.startswith("motion_")})


def test_intro_keeps_center_clear_and_outro_keeps_card(client, root):
    from app.mvstudio import director

    _, slug, _ = project(client, root)
    proj = core.load_project_dict(slug)
    plan = {"mode": "prompt", "prompt_count": 0, "shots": [
        {"start": 0, "end": 5}, {"start": 5, "end": 25, "lyric": "test"}, {"start": 25, "end": 30},
    ]}
    director.apply_director_plan(proj, plan)
    proj = core.load_project_dict(slug)
    intro, _, outro = proj["timeline"]
    assert intro["display"] == "photo_text" and outro["display"] == "card"
    center = (0, 230, core.FRAME_W, 810)
    assert core.render_overlay_rgba(proj, intro).crop(center).getbbox() is None
    assert core.render_overlay_rgba(proj, outro).crop(center).getbbox() is not None
    intro["display"] = "card"
    director.apply_director_plan(proj, plan)
    assert core.load_project_dict(slug)["timeline"][0]["display"] == "card"


def test_new_intro_display_after_alignment(client, root):
    _, slug, _ = project(client, root)
    timeline = core.build_guaranteed_fallback_timeline([(1, "test")], 30, target_scene_count=1)
    assert timeline[0]["type"] == "intro" and timeline[0]["display"] == "photo_text"
    payload = {"slug": slug, "lyrics_text": "[00:06]test", "mode": "lrc_or_even"}
    assert client.post("/api/mv/paste_lyrics", json=payload).status_code == 200
    proj = core.load_project_dict(slug)
    assert proj["timeline"][0]["display"] == "photo_text"
    proj["timeline"][0]["display"] = "card"
    core.save_project_dict(proj)
    assert client.post("/api/mv/paste_lyrics", json=payload).status_code == 200
    assert core.load_project_dict(slug)["timeline"][0]["display"] == "card"


def test_files_written_by_something_else_are_not_used(client, root):
    sid, slug, pdir = project(client, root)
    scenes = pdir / "scenes"
    assert json.loads((pdir / "photos.json").read_text())["photos"] == []
    # another program drops pictures in, with exactly the names the app uses
    (scenes / "scene_01.png").write_bytes(png("red"))
    (scenes / "scene_02.png").write_bytes(png("green"))
    (scenes / "inst_intro.png").write_bytes(png("blue"))
    data, shown = state(client, slug)
    assert shown == [] and data["instrument_photos"] == {}
    assert data["not_imported"]["waiting"] == 3
    hold = pdir / "not_imported"
    assert sorted(p.name for p in hold.iterdir()) == ["inst_intro.png", "scene_01.png", "scene_02.png"]
    assert (hold / "scene_01.png").read_bytes() == png("red")            # kept as it was, only out of the way
    assert not list(scenes.glob("*.png"))
    assert core.count_existing_scene_images(str(scenes)) == 0
    assert core.seg_photo_path({"illust_dir": str(scenes)}, {"type": "intro", "scene": 1}) == ""
    # the same name again later: kept next to the first one, nothing overwritten
    (scenes / "scene_01.png").write_bytes(png("white"))
    data, shown = state(client, slug)
    assert shown == [] and data["not_imported"]["waiting"] == 4 and (hold / "scene_01 (2).png").read_bytes() == png("white")

    # aligning lyrics does not bring pictures in either, and their number does not count as photos
    lines, starts, words = sing([VERSE, CHORUS], t0=3.0, between=2.0)
    (pdir / "whisper.json").write_text(json.dumps({
        "pipeline": "vocals_v1", "duration": 30.0, "lead_requested": False,
        "audio_file": str(pdir.parent.parent / "source" / "audio.wav"),
        "segments": [{"start": words[0]["start"], "end": words[-1]["end"], "text": "x", "words": words}]}), encoding="utf-8")
    (scenes / "scene_40.png").write_bytes(png("black"))
    res = client.post("/api/mv/paste_lyrics", json={"slug": slug, "lyrics_text": "\n".join(lines), "mode": "whisper_align"}).json()
    assert res["status"] == "ok" and res["project"]["scene_count"] == 8           # the 8 lines; 40 would mean the file counted
    data, shown = state(client, slug)
    assert shown == [] and data["not_imported"]["waiting"] == 5


def test_photos_from_the_page_stay_through_every_move(client, root):
    sid, slug, pdir = project(client, root)
    scenes = pdir / "scenes"
    up = client.post("/api/mv/upload_scene", data={"slug": slug, "scene_id": "1"}, files={"file": ("a.jpg", png("red", (800, 600)), "image/png")}).json()
    assert up["status"] == "ok"
    files = [("files", (f"p{i}.png", png(c, (640, 480)), "image/png")) for i, c in enumerate(["green", "blue"], 1)]
    batch = client.post("/api/mv/upload_scenes_batch", data={"slug": slug, "start_scene": "1", "fill_empty": "1"}, files=files).json()
    assert batch["count"] == 2 and [s["scene_id"] for s in batch["scenes"]] == [2, 3]
    inst = client.post("/api/mv/instrumental/upload_photo", data={"slug": slug, "key": "intro"},
                       files={"file": ("i.png", png("yellow"), "image/png")}).json()
    assert inst["status"] == "ok"
    data, shown = state(client, slug)
    assert shown == [1, 2, 3] and data["not_imported"]["waiting"] == 0
    intro = core.seg_photo_path({"illust_dir": str(scenes)}, {"type": "intro", "scene": 1})
    assert intro.endswith("inst_intro.png") and core.list_instrumental_photos(str(scenes), [{"type": "intro", "scene": 1}])
    assert len(json.loads((pdir / "photos.json").read_text())["photos"]) == 4 and not list(scenes.glob("*.part"))

    def colors():
        out = {}
        for p in sorted(scenes.glob("scene_*.png")):
            with Image.open(p) as im:
                out[int(p.stem[-2:])] = im.getpixel((5, 5))
        return out

    assert colors() == {1: (255, 0, 0), 2: (0, 128, 0), 3: (0, 0, 255)}
    assert client.post("/api/mv/scenes/swap", json={"slug": slug, "a": 1, "b": 3}).json()["status"] == "ok"
    assert state(client, slug)[1] == [1, 2, 3] and colors() == {1: (0, 0, 255), 2: (0, 128, 0), 3: (255, 0, 0)}
    ins = client.post("/api/mv/scenes/insert_photos", data={"slug": slug, "before": "2"},
                      files=[("files", ("n.png", png("white"), "image/png"))]).json()
    assert ins["status"] == "ok", ins
    data, shown = state(client, slug)
    assert shown == [1, 2, 3, 4] and colors()[2] == (255, 255, 255) and data["not_imported"]["waiting"] == 0
    assert not (scenes / "__insert_tmp").exists()

    # something overwrites one of the user's photos: that slot is empty now, the foreign content is not shown
    (scenes / "scene_03.png").write_bytes(png("black"))
    data, shown = state(client, slug)
    assert shown == [1, 2, 4] and data["not_imported"]["waiting"] == 1


def test_project_from_before_the_list_keeps_its_photos(client, root):
    sid, slug, pdir = project(client, root)
    scenes = pdir / "scenes"
    (pdir / "photos.json").unlink()                 # a project made by an earlier version: photos, no list
    (scenes / "scene_01.png").write_bytes(png("red"))
    (scenes / "scene_02_old.jpg").write_bytes(png("green"))
    data, shown = state(client, slug)
    assert shown == [1, 2] and data["not_imported"]["waiting"] == 0
    assert len(json.loads((pdir / "photos.json").read_text())["photos"]) == 2
    (scenes / "scene_03.png").write_bytes(png("blue"))      # from now on only the page adds photos
    data, shown = state(client, slug)
    assert shown == [1, 2] and data["not_imported"]["waiting"] == 1


def test_importing_a_project_brings_its_photos(client, root, tmp_path):
    sid, slug, pdir = project(client, root)
    old = tmp_path / "old_scenes"
    old.mkdir()
    (old / "scene_01.png").write_bytes(png("red"))
    (old / "scene_02.png").write_bytes(png("green"))
    res = client.post("/api/mv/project/import", json={"song_id": sid, "project": {"name": "brought", "title": "t",
                      "illust_dir": str(old), "timeline": []}}).json()
    assert res["status"] == "ok" and res["copied"]["photos"] == 2
    data, shown = state(client, res["project"]["slug"])
    assert shown == [1, 2] and data["not_imported"]["waiting"] == 0


def _aligned_project(client, root, secs=24):
    sid, slug, pdir = project(client, root, secs)
    lines, starts, words = sing([VERSE, CHORUS], t0=2.0, gap=0.3, between=1.0, per_char=0.2)
    (pdir / "whisper.json").write_text(json.dumps({
        "pipeline": "vocals_v1", "duration": float(secs), "lead_requested": False,
        "audio_file": str(pdir.parent.parent / "source" / "audio.wav"),
        "segments": [{"start": words[0]["start"], "end": words[-1]["end"], "text": "x", "words": words}]}), encoding="utf-8")
    res = client.post("/api/mv/paste_lyrics", json={"slug": slug, "lyrics_text": "\n".join(lines), "mode": "whisper_align"}).json()
    assert res["status"] == "ok" and len(res["project"]["timeline"]) == 10
    return sid, slug, pdir


def test_render_without_photos_is_a_lyric_video(client, root, monkeypatch):
    """No photo anywhere: one plain background for every line and no transition frames (they were three
    quarters of the render time); with a single photo the render works as before."""
    from pathlib import Path
    import subprocess
    import time

    import pytest
    font_candidates = [
        *sorted(Path("/usr/share/fonts/opentype/noto").glob("NotoSansCJK-Regular.ttc")),
        Path(r"C:\Windows\Fonts\msjh.ttc"),
        Path(r"C:\Windows\Fonts\msyh.ttc"),
    ]
    cjk_font = next((p for p in font_candidates if p.exists()), None)
    if not cjk_font:
        pytest.skip("no CJK font in this environment")
    monkeypatch.setenv("SIGN2MV_MV_FONT", str(cjk_font))
    core._font.cache_clear()
    monkeypatch.setenv("SIGN2MV_FORCE_CPU", "1")
    sid, slug, pdir = _aligned_project(client, root)
    proj = core.load_project_dict(slug)
    proj["motion_enabled"] = False
    core.save_project_dict(proj)

    def render():
        t0 = time.time()
        out = core.execute_mv_render_pipeline(core.load_project_dict(slug))
        assert out.get("status") == "ok", out
        dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                    out["output_mv"]], capture_output=True, text=True, check=True).stdout)
        return out["output_mv"], dur, time.time() - t0

    def frame(mv, at):
        png_path = pdir / "probe.png"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(at), "-i", mv, "-frames:v", "1", str(png_path)], check=True)
        with Image.open(png_path) as im:
            return im.convert("RGB").copy()

    tl = core.load_project_dict(slug)["timeline"]
    mv, dur, plain_s = render()
    assert abs(dur - 24) < 0.3
    assert not list((pdir / "frames").glob("trans_*.png")) and len(list((pdir / "frames").glob("base_*.png"))) == 10
    # the middle of the picture is the bare gradient on every lyric line: no "Scene 03" label, no leftover text
    mid = [frame(mv, (s["start"] + s["end"]) / 2).crop((560, 440, 1360, 640)) for s in (tl[2], tl[3], tl[7])]
    want = core.create_plain_background(1920, 1080).crop((560, 440, 1360, 640))
    for got in mid:
        diff = max(abs(a - b) for pa, pb in zip(got.getdata(), want.getdata()) for a, b in zip(pa, pb))
        assert diff <= 12, diff
    # the line changes at its start time (a cut): just before it the previous line is still complete
    box = (300, 850, 1620, 1000)
    before, after = frame(mv, tl[3]["start"] - 0.12).crop(box), frame(mv, tl[3]["start"] + 0.12).crop(box)
    held = frame(mv, tl[3]["start"] - 0.6).crop(box)
    def far(a, b):
        return sum(1 for pa, pb in zip(a.getdata(), b.getdata()) if max(abs(x - y) for x, y in zip(pa, pb)) > 60)
    assert far(before, after) > 800 and far(before, held) < far(before, after) / 4

    # one photo: transitions and the placeholder for the other cards are back
    up = client.post("/api/mv/upload_scene", data={"slug": slug, "scene_id": "2"}, files={"file": ("a.png", png("red"), "image/png")}).json()
    assert up["status"] == "ok"
    mv, dur, photo_s = render()
    assert abs(dur - 24) < 0.3 and len(list((pdir / "frames").glob("trans_*.png"))) > 50
    assert plain_s < photo_s


def test_atomic_replace_retries_and_falls_back_on_winerror_5(tmp_path, monkeypatch):
    import os
    from app.mvstudio import core

    def win_err(code=5):
        exc = PermissionError(code, "Access is denied")
        exc.winerror = code
        return exc

    monkeypatch.setattr(core.time, "sleep", lambda _s: None)

    # 1. Transient WinError 5 succeeds on retry and leaves no src behind.
    real_replace = os.replace
    src1, dst1 = tmp_path / "a.tmp", tmp_path / "a.json"
    src1.write_bytes(b"new-retry")
    dst1.write_bytes(b"old")
    calls = []

    def flaky_replace(s, d):
        calls.append((s, d))
        if len(calls) < 3:
            raise win_err(5)
        return real_replace(s, d)

    monkeypatch.setattr(core.os, "replace", flaky_replace)
    core.atomic_replace(src1, dst1, retries=5)
    assert len(calls) == 3 and dst1.read_bytes() == b"new-retry" and not src1.exists()

    # 2. Persistent WinError 5 falls back to in-place copy overwrite and removes src.
    src2, dst2 = tmp_path / "b.tmp", tmp_path / "b.json"
    src2.write_bytes(b"new-fallback")
    dst2.write_bytes(b"old-b")
    attempts = []

    def always_denied(_s, _d):
        attempts.append(1)
        raise win_err(5)

    monkeypatch.setattr(core.os, "replace", always_denied)
    core.atomic_replace(src2, dst2, retries=4)
    assert len(attempts) == 4 and dst2.read_bytes() == b"new-fallback" and not src2.exists()


def test_accept_photos_batches_and_cleans_tmp(tmp_path, monkeypatch):
    import os
    from app.mvstudio import core

    scenes = tmp_path / "scenes"
    scenes.mkdir()
    files = []
    for i in range(5):
        p = scenes / f"scene_{i + 1:02d}.png"
        p.write_bytes(png((i * 40, 100, 150), size=(64, 36)))
        files.append(p)

    # First touch initializes photos.json or empty list; reset to empty explicitly.
    pj = tmp_path / "photos.json"
    pj.write_text(json.dumps({"version": 1, "photos": []}), encoding="utf-8")

    real_replace = os.replace
    replaces = []

    def spy_replace(s, d):
        replaces.append(str(d))
        return real_replace(s, d)

    monkeypatch.setattr(core.os, "replace", spy_replace)
    assert core.accept_photos(str(scenes), files) == 5
    assert replaces == [str(pj)]
    assert len(json.loads(pj.read_text(encoding="utf-8"))["photos"]) == 5

    # Non-retryable OSError removes the temporary file.
    extra = scenes / "scene_06.png"
    extra.write_bytes(png((200, 200, 200), size=(64, 36)))

    def boom(_s, _d):
        raise OSError("disk full")

    monkeypatch.setattr(core.os, "replace", boom)
    try:
        core.accept_photos(str(scenes), [extra])
        assert False, "expected OSError"
    except OSError as exc:
        assert "disk full" in str(exc)
    assert not list(tmp_path.glob("photos.json.*.tmp"))


def test_director_apply_registers_photos_in_one_atomic_write(client, root, tmp_path, monkeypatch):
    import os
    from app.mvstudio import core, director

    _, slug, pdir = project(client, root, secs=20)
    ext_dir = tmp_path / "ext_shots"
    ext_dir.mkdir()
    for i in range(1, 5):
        (ext_dir / f"{i:02d}.png").write_bytes(png((i * 50, 80, 120), size=(320, 180)))

    real_replace = os.replace
    photo_json = str(pdir / "photos.json")
    pj_replaces = []

    def spy_replace(s, d):
        if os.path.normcase(os.path.abspath(str(d))) == os.path.normcase(os.path.abspath(photo_json)):
            pj_replaces.append(str(d))
        return real_replace(s, d)

    monkeypatch.setattr(core.os, "replace", spy_replace)
    proj = core.load_project_dict(slug)
    plan = {
        "mode": "external",
        "prompt_count": 0,
        "photo_count": 4,
        "shots": [
            {"scene": i, "start": (i - 1) * 5.0, "end": i * 5.0, "photo": str(ext_dir / f"{i:02d}.png"), "lyric": f"L{i}"}
            for i in range(1, 5)
        ],
    }
    res = director.apply_director_plan(proj, plan, import_external_photos=True)
    assert res["imported_photos"] == 4
    assert len(pj_replaces) == 1
    assert core.count_existing_scene_images(str(pdir / "scenes")) == 4


def test_director_outro_photo_defaults_to_photo_text_and_respects_user_choice(client, root, tmp_path):
    from app.mvstudio import core, director

    _, slug, pdir = project(client, root, secs=20)
    ext_dir = tmp_path / "ext_outro"
    ext_dir.mkdir()
    for i in (1, 2, 3):
        (ext_dir / f"{i:02d}.png").write_bytes(png((i * 60, 90, 140), size=(320, 180)))

    def make_plan(with_photos=True, outro_scene=3):
        shots = [
            {"scene": 1, "start": 0.0, "end": 5.0, "type": "intro", "text": ""},
            {"scene": 2, "start": 5.0, "end": 15.0, "type": "lyric", "text": "L1"},
            {"scene": outro_scene, "start": 15.0, "end": 20.0, "type": "outro", "text": ""},
        ]
        if with_photos:
            for i, sh in enumerate(shots, 1):
                sh["photo"] = str(ext_dir / f"{i:02d}.png")
        return {
            "mode": "external" if with_photos else "prompt",
            "prompt_count": 0 if with_photos else 3,
            "photo_count": 3 if with_photos else 0,
            "shots": shots,
        }

    # 1. With usable outro photo -> defaults to photo_text and center stays clear of name card.
    proj = core.load_project_dict(slug)
    director.apply_director_plan(proj, make_plan(with_photos=True), import_external_photos=True)
    proj = core.load_project_dict(slug)
    outro = proj["timeline"][-1]
    assert outro["type"] == "outro" and outro["display"] == "photo_text"
    center = (0, 230, core.FRAME_W, 810)
    assert core.render_overlay_rgba(proj, outro).crop(center).getbbox() is None

    # 2. Legacy unflagged outro "card" does NOT mask the photo on re-import.
    proj["timeline"][-1]["display"] = "card"
    proj["timeline"][-1].pop("display_user", None)
    core.save_project_dict(proj)
    director.apply_director_plan(core.load_project_dict(slug), make_plan(with_photos=True), import_external_photos=True)
    assert core.load_project_dict(slug)["timeline"][-1]["display"] == "photo_text"

    # 3. Explicit user choice (display_user=True) IS preserved for the same outro scene.
    proj = core.load_project_dict(slug)
    proj["timeline"][-1]["display"] = "card"
    proj["timeline"][-1]["display_user"] = True
    core.save_project_dict(proj)
    director.apply_director_plan(core.load_project_dict(slug), make_plan(with_photos=True, outro_scene=3), import_external_photos=True)
    reloaded = core.load_project_dict(slug)["timeline"][-1]
    assert reloaded["display"] == "card" and reloaded.get("display_user") is True

    # 4. Template export never emits `display` inside shots[].
    tpl = director.build_director_template(core.load_project_dict(slug))
    assert all("display" not in sh for sh in tpl["shots"])

    # 5. Different outro scene with photo resets to photo_text instead of inheriting old scene's flag.
    (ext_dir / "04.png").write_bytes(png((220, 120, 80), size=(320, 180)))
    plan_new_scene = make_plan(with_photos=True, outro_scene=4)
    plan_new_scene["shots"][-1]["photo"] = str(ext_dir / "04.png")
    director.apply_director_plan(core.load_project_dict(slug), plan_new_scene, import_external_photos=True)
    assert core.load_project_dict(slug)["timeline"][-1]["display"] == "photo_text"

    # 6. Fresh project with no outro photo still defaults to "card".
    sid2, _song_dir2 = _song_with_audio(client, root, 20)
    slug2 = client.post("/api/mv/project/create", json={"song_id": sid2, "slug": "nophoto", "title": "t2", "scene_count": 3}).json()["project"]["slug"]
    director.apply_director_plan(core.load_project_dict(slug2), make_plan(with_photos=False), import_external_photos=False)
    assert core.load_project_dict(slug2)["timeline"][-1]["display"] == "card"


def test_director_arranger_credit_roundtrip_and_render(client, root):
    import numpy as np
    from app.mvstudio import core, director

    _, slug, _ = project(client, root, secs=20)
    proj = core.load_project_dict(slug)
    plan = {
        "mode": "prompt",
        "prompt_count": 0,
        "credits": {"lyricist": "王小明", "composer": "王小明", "arranger": "陳小華"},
        "shots": [
            {"scene": 1, "start": 0.0, "end": 5.0, "type": "intro", "text": ""},
            {"scene": 2, "start": 5.0, "end": 15.0, "type": "lyric", "text": "L1"},
            {"scene": 3, "start": 15.0, "end": 20.0, "type": "outro", "text": ""},
        ],
    }
    res = director.apply_director_plan(proj, plan, import_external_photos=False, import_credits=True)
    assert res["credits_applied"] == 3
    loaded = core.load_project_dict(slug)
    assert loaded["composer"] == "王小明" and loaded["arranger"] == "陳小華"

    # Survives switching boards and back.
    assert director.switch_board(loaded, "simple") is True
    assert loaded["arranger"] == "陳小華"
    assert director.switch_board(loaded, "director") is True
    assert loaded["arranger"] == "陳小華"

    # Exported template preserves independent composer and arranger.
    tpl = director.build_director_template(loaded)
    assert tpl["credits"]["composer"] == "王小明" and tpl["credits"]["arranger"] == "陳小華"

    # Re-importing without credits.arranger preserves confirmed arranger.
    plan_no_arr = dict(plan, credits={"lyricist": "王小明", "composer": "王小明"})
    director.apply_director_plan(loaded, plan_no_arr, import_external_photos=False, import_credits=True)
    assert core.load_project_dict(slug)["arranger"] == "陳小華"

    # import_credits=False preserves existing credits untouched.
    plan_other = dict(plan, credits={"composer": "Other", "arranger": "SomeoneElse"})
    director.apply_director_plan(core.load_project_dict(slug), plan_other, import_external_photos=False, import_credits=False)
    assert core.load_project_dict(slug)["arranger"] == "陳小華"

    # writers_line formatting and overlay pixel change when only arranger changes.
    assert core.writers_line(loaded, "王小明", "王小明", "陳小華") == "作詞：王小明    作曲：王小明    編曲：陳小華"
    assert "編曲" not in core.writers_line(loaded, "王小明", "王小明", "")
    en_proj = dict(loaded, credit_lang="en")
    assert "Arrangement: 陳小華" in core.writers_line(en_proj, "王小明", "王小明", "陳小華")

    ov_with = np.asarray(core.render_overlay_rgba(loaded, {"type": "lyric", "text": "L1"}))
    ov_without = np.asarray(core.render_overlay_rgba(dict(loaded, arranger=""), {"type": "lyric", "text": "L1"}))
    assert not np.array_equal(ov_with, ov_without)
