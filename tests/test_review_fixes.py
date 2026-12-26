"""Things the whole-code review of 2026-12-26 found: nothing of the user's may get lost, moved or drawn twice."""
from __future__ import annotations

import json
import os
import threading
import time

import pytest

from conftest import *  # noqa: F401,F403
from app.mvstudio import core
from test_mv_cards import _aligned_project, _post
from test_mv_photos import png, project


def _ai_done(client, slug, limit=20.0):
    until = time.time() + limit
    while time.time() < until:
        ai = _post(client, "/api/mv/cards/ai_state", slug=slug).json()["ai"]
        if not ai["running"]:
            return ai
        time.sleep(0.1)
    raise AssertionError("AI run did not end")


# ---------------------------------------------------------------- timeline gaps
def _seg(start, end, **more):
    return {"scene": 1, "start": start, "end": end, "text": "x", "type": "lyric", **more}


def test_a_gap_is_held_and_an_overlap_cut():
    tl = [_seg(0, 2), _seg(5, 7), _seg(6.5, 10)]
    got = core.held_timeline(tl)
    assert [(s["start"], s["end"]) for s in got] == [(0, 5), (5, 6.5), (6.5, 10)]
    assert tl[0]["end"] == 2                                   # the user's own times are not changed
    assert core.held_timeline([_seg(1.5, 3), _seg(3, 4)])[0]["start"] == 0
    whole = [_seg(0, 2), _seg(2, 4.01), _seg(4.0, 6)]
    assert all(a is b for a, b in zip(core.held_timeline(whole), whole))


def test_render_keeps_the_music_after_a_gap(client, root):
    sid, slug, pdir = project(client, root, 10)
    p = client.get(f"/api/mv/project/{slug}").json()["project"]
    p.update(gpu_render=False, render_height=720, render_fps=30, motion_enabled=False, spectrum_enabled=False,
             karaoke_enabled=False, trans_duration=.1, timeline=[_seg(0, 2), _seg(5, 7), _seg(7, 10)])
    p = client.post("/api/mv/project/save", json=p).json()["project"]
    res = core.execute_mv_render_pipeline(p)
    assert abs(core.probe_media_file(res["output_mv"])["duration"] - 10) < 0.3
    assert p["timeline"][0]["end"] == 2


# ---------------------------------------------------------------- list of photos
def _photos(tmp_path, n=3):
    scenes = tmp_path / "p" / "scenes"
    scenes.mkdir(parents=True)
    for i in range(n):
        (scenes / f"scene_{i + 1:02d}.png").write_bytes(png((i * 60, 90, 120), size=(64, 36)))
    core.accept_photos(str(scenes), sorted(scenes.iterdir()))
    core._photo_lists.clear()
    return scenes, tmp_path / "p" / "photos.json"


def test_locked_photo_list_moves_nothing(tmp_path, monkeypatch):
    scenes, listing = _photos(tmp_path)
    monkeypatch.setattr(core.time, "sleep", lambda _s: None)
    real_open, fails = open, {"n": 99}

    def locked(path, *a, **k):
        if str(path) == str(listing) and fails["n"] > 0:
            fails["n"] -= 1
            raise PermissionError(13, "in use")
        return real_open(path, *a, **k)

    monkeypatch.setattr("builtins.open", locked)
    assert core.set_aside_foreign_photos(str(scenes))["moved"] == 0
    assert core.resolve_scene_image_path(str(scenes), 1)
    before = listing.read_bytes() if fails.update(n=0) is None else b""
    fails["n"] = 99
    with pytest.raises(OSError):                             # must not start a new list with one photo on it
        (scenes / "scene_04.png").write_bytes(png((9, 9, 9), size=(64, 36)))
        core.accept_photo(str(scenes), str(scenes / "scene_04.png"))
    fails["n"] = 0
    assert listing.read_bytes() == before
    core._photo_lists.clear()
    fails["n"] = 3                                           # locked for a moment only
    assert core.set_aside_foreign_photos(str(scenes))["moved"] == 1
    assert len(list(scenes.iterdir())) == 3


def test_damaged_photo_list_keeps_the_photos(tmp_path, monkeypatch):
    scenes, listing = _photos(tmp_path)
    monkeypatch.setattr(core.time, "sleep", lambda _s: None)
    listing.write_text('{"version": 1, "pho', encoding="utf-8")
    assert core.set_aside_foreign_photos(str(scenes))["moved"] == 0
    assert len(json.loads(listing.read_text(encoding="utf-8"))["photos"]) == 3
    assert listing.with_name("photos.json.damaged").is_file()


# ---------------------------------------------------------------- AI pictures
def test_project_with_a_running_job_is_not_deleted(client, root, monkeypatch):
    monkeypatch.setenv("SIGN2MV_CARD_AI", "fake")
    monkeypatch.setenv("SIGN2MV_CARD_AI_WAIT", "0.5")
    sid, slug, pdir = _aligned_project(client, root)
    assert _post(client, "/api/mv/cards/ai", slug=slug, tone="fresh", way="klein").status_code == 200
    got = _post(client, "/api/mv/projects/delete", slugs=[slug]).json()
    assert got["deleted"] == [] and got["busy"] == [slug] and (pdir / "project.json").is_file()
    assert _post(client, "/api/mv/cards/remove", slug=slug).status_code == 409
    _ai_done(client, slug)
    for _ in range(50):
        if _post(client, "/api/mv/projects/delete", slugs=[slug]).json()["deleted"]:
            break
        time.sleep(0.1)
    assert not pdir.exists()


def test_two_requests_at_once_draw_once(client, root, monkeypatch):
    monkeypatch.setenv("SIGN2MV_CARD_AI", "fake")
    monkeypatch.setenv("SIGN2MV_CARD_AI_WAIT", "0.2")
    sid, slug, pdir = _aligned_project(client, root)
    codes = []

    def go():
        codes.append(_post(client, "/api/mv/cards/ai", slug=slug, tone="fresh", way="klein").status_code)

    threads = [threading.Thread(target=go) for _ in range(3)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(codes) == [200, 409, 409]
    ai = _ai_done(client, slug)
    assert ai["done"] == ai["total"] > 0 and not ai["error"]
    assert len([j for j in client.get("/api/jobs").json()["jobs"] if j["kind"] == "card_sana"]) == 1
    assert not [n for n in os.listdir(root / "runtime" / "tmp") if n.startswith(("cards_", "ai_"))]


def test_a_picture_is_placed_again_after_a_lock(client, root, monkeypatch):
    monkeypatch.setenv("SIGN2MV_CARD_AI", "fake")
    sid, slug, pdir = _aligned_project(client, root)
    real, left = core.accept_photo, {"n": 3}

    def flaky(*a):
        if left["n"]:
            left["n"] -= 1
            raise PermissionError(13, "in use")
        return real(*a)

    monkeypatch.setattr(core, "accept_photo", flaky)
    assert _post(client, "/api/mv/cards/ai", slug=slug, tone="fresh", way="klein").status_code == 200
    ai = _ai_done(client, slug)
    assert ai["done"] == ai["total"] and not ai["error"] and left["n"] == 0


# ---------------------------------------------------------------- settings
def test_locked_settings_are_not_reset(root, monkeypatch):
    from app import settings
    from app.paths import Paths
    paths = Paths(root)
    monkeypatch.setattr(settings.time, "sleep", lambda _s: None)
    settings.update(paths, {"studio_name": "My studio"})
    real_open, locked = open, {"on": True}

    def guard(path, *a, **k):
        if locked["on"] and str(path) == str(paths.settings_file):
            raise PermissionError(13, "in use")
        return real_open(path, *a, **k)

    monkeypatch.setattr("builtins.open", guard)
    assert settings.load(paths)["studio_name"] == "My studio"
    with pytest.raises(settings.SettingsError):
        settings.update(paths, {"language": "en"})
    locked["on"] = False
    assert settings.update(paths, {"language": "en"})["studio_name"] == "My studio"


def test_json_is_never_written_in_place(tmp_path, monkeypatch):
    from app import settings
    target = tmp_path / "a.json"
    target.write_text('{"old": 1}', encoding="utf-8")
    monkeypatch.setattr(settings.time, "sleep", lambda _s: None)

    def denied(_s, _d):
        exc = PermissionError(13, "Access is denied")
        exc.winerror = 5
        raise exc

    monkeypatch.setattr(settings.os, "replace", denied)
    with pytest.raises(PermissionError):
        settings.atomic_write_json(target, {"new": 2})
    assert json.loads(target.read_text(encoding="utf-8")) == {"old": 1}
    assert [p.name for p in tmp_path.iterdir()] == ["a.json"]


# ---------------------------------------------------------------- anchors follow their words
def _line(scene, start, end, text, locked=False):
    return {"scene": scene, "start": start, "end": end, "text": text, "type": "lyric", "locked": locked}


def test_anchor_stays_on_its_line_when_a_line_is_put_in():
    from app.mvstudio import align
    old = [_line(1, 0, 4, "第一句歌"), _line(2, 4, 9, "我愛的那個人", True), _line(3, 9, 15, "最後說再見")]
    words = [{"start": 0.5, "end": 3, "text": "第一句歌"}, {"start": 5, "end": 8, "text": "我愛的那個人"},
             {"start": 10, "end": 14, "text": "最後說再見"}]
    pairs = [(1, "第一句歌"), (2, "新加的一句"), (3, "我愛的那個人"), (4, "最後說再見")]
    got = [s for s in align.align_timeline_with_anchors_and_whisper(old, pairs, words, 20.0) if s["type"] == "lyric"]
    held = [s for s in got if s.get("locked")]
    assert [(s["text"], s["start"], s["end"]) for s in held] == [("我愛的那個人", 4, 9)]
    assert [s["text"] for s in got] == [t for _, t in pairs]
    assert all(a["end"] <= b["start"] + 1e-6 for a, b in zip(got, got[1:]))


def test_anchor_matching_by_words_then_number():
    from app.mvstudio.align import match_anchors
    segs = [_line(1, 0, 1, "la la"), _line(2, 1, 2, "啦啦"), _line(3, 2, 3, "Hello world"), _line(4, 3, 4, "啦啦")]
    a, b = _line(4, 3, 4, "啦啦", True), _line(3, 2, 3, "hello, World!", True)
    assert match_anchors(segs, [a, b]) == {3: a, 2: b}                 # equal lines: the number tells which
    edited = _line(2, 1, 2, "完全改寫", True)
    assert match_anchors(segs, [edited]) == {1: edited}                # words edited in place
    assert match_anchors(segs, [_line(9, 1, 2, "不存在", True)]) == {}  # gone: frozen onto nothing


# ---------------------------------------------------------------- project JSON
def _with_photos(pdir, board="", n=2):
    scenes = pdir / board / "scenes"
    scenes.mkdir(parents=True, exist_ok=True)
    for i in range(n):
        (scenes / f"scene_{i + 1:02d}.png").write_bytes(png((i * 90, 40, 77), size=(64, 36)))
    core.accept_photos(str(scenes), sorted(scenes.glob("*.png")))


def test_import_a_project_over_itself(client, root):
    sid, slug, pdir = project(client, root, 12)
    _with_photos(pdir)
    src = client.get(f"/api/mv/project/{slug}").json()["project"]
    (pdir / "whisper.json").write_text('{"segments": []}', encoding="utf-8")
    src["intro_desc"] = "restored"
    assert client.post("/api/mv/project/import", json={"song_id": sid, "project": src}).status_code == 409
    got = client.post("/api/mv/project/import", json={"song_id": sid, "project": src, "replace": True})
    assert got.status_code == 200, got.text
    assert got.json()["project"]["intro_desc"] == "restored"
    assert len(list((pdir / "scenes").glob("scene_*.png"))) == 2 and (pdir / "whisper.json").is_file()
    # a page that still shows the project from before may not save over it
    assert client.post("/api/mv/project/save", json=src).status_code == 409


def test_import_keeps_photos_with_their_board(client, root):
    sid, slug, pdir = project(client, root, 12)
    _with_photos(pdir, "alternate")
    src = client.get(f"/api/mv/project/{slug}").json()["project"]
    src.update(storyboard_alt=True, illust_dir=str(pdir / "alternate" / "scenes"))
    got = client.post("/api/mv/project/import", json={"song_id": sid, "project": src, "replace": False}).json()
    new = got["project"]
    assert got["copied"]["photos"] == 2 and new["slug"] != slug
    seen = client.get(f"/api/mv/project/{new['slug']}").json()
    assert sum(bool(s.get("exists")) for s in seen["scenes"]) == 2


# ---------------------------------------------------------------- replaced audio never uses what was made from the old
def test_reimported_tracks_get_new_caches(tmp_path):
    import sys
    from pathlib import Path
    workers = str(Path(core.__file__).resolve().parents[2] / "workers")
    if workers not in sys.path:
        sys.path.insert(0, workers)
    import import_media
    import numpy as np
    import soundfile as sf
    from app import api_sing, cover
    song = tmp_path / "song"
    song.mkdir()

    def take(freq, offset=0.0):
        items = []
        for i, (role, f) in enumerate((("instrumental", 200), ("lead", freq))):
            p = tmp_path / f"{i}.wav"
            x = (0.2 * np.sin(2 * np.pi * f * np.arange(44100) / 44100)).astype("float32")
            sf.write(str(p), np.stack([x, x], 1), 44100, subtype="FLOAT")
            items.append({"path": str(p), "name": p.name, "role": role, "offset": offset if role == "lead" else 0})
        return import_media.import_stems(song, items, True)

    def made(rec):
        p = cover.plan(song, {"source": rec}, cover.clean_params({"model": "M", "key": 2}),
                       lambda n: {"pth": "x", "index": "", "sig": "S"})
        return [t["output"] for t in p["rvc_tasks"]] + [k["dir"] for k in p["key_jobs"]]

    first, again, other, moved = take(440), take(440), take(880), take(880, 0.25)
    assert made(first) == made(again)                                      # nothing changed: nothing made again
    assert not set(made(first)) & set(made(other)) and not set(made(other)) & set(made(moved))
    ref = {"sourceHash": api_sing.source_mark({"source": other}, 0)}
    assert api_sing.reference_stale(ref, {"source": moved}, 0)
    for rel in moved["stems_provided"].values():
        assert (song / rel).is_file()


def test_heard_words_belong_to_their_audio(client, root):
    sid, slug, pdir = project(client, root, 5)
    song = pdir.parents[1]
    f = song / "quickmv" / "lyrics" / "whisper.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"segments": [{"start": 1, "end": 2, "text": "舊的字"}]}), encoding="utf-8")
    ready = lambda: client.get(f"/api/songs/{sid}/quickmv/lyrics?source=original").json()["whisper_ready"]  # noqa: E731
    assert ready()
    src = song / "source" / "source.json"
    rec = json.loads(src.read_text(encoding="utf-8"))
    rec["shifted_at"] = time.time() + 60
    src.write_text(json.dumps(rec), encoding="utf-8")
    assert not ready()
    f.write_text(json.dumps({"segments": [], "source_mark": rec.get("source_hash") or rec["audio"]}), encoding="utf-8")
    assert ready()
    f.write_text(json.dumps({"segments": [], "source_mark": "sha256:other"}), encoding="utf-8")
    assert not ready()
