"""Import as two files, backing track + vocals: same length is checked, the mix is their sum, and
separation uses the given files instead of splitting the mix."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
sf = pytest.importorskip("soundfile")
if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
    pytest.skip("ffmpeg not installed", allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "workers"))
import import_media  # noqa: E402

from app import stems  # noqa: E402

SR = 44100


def _tone(path: Path, seconds: float, freq: float, amp: float = 0.2) -> None:
    t = np.arange(int(round(seconds * SR))) / SR
    x = (amp * np.sin(2 * np.pi * freq * t)).astype("float32")
    sf.write(str(path), np.stack([x, x], axis=1), SR, subtype="FLOAT")


def _files(tmp_path: Path, spec: list[tuple[str, float, float]]) -> tuple[Path, list[dict]]:
    up = tmp_path / "tmp"
    up.mkdir(parents=True, exist_ok=True)
    items = []
    for i, (role, secs, freq) in enumerate(spec):
        f = up / f"{i}.wav"
        _tone(f, secs, freq)
        items.append({"path": str(f), "name": f"{role}{i}.wav", "role": role})
    song = tmp_path / "song"
    song.mkdir(parents=True)
    return song, items


def _r(song: Path, name: str):
    """The song's own files have a name per import (instrumental_1a2b3c4d.wav)."""
    found = list((song / "source").glob(name)) or list((song / "source").glob(name.replace(".wav", "_????????.wav")))
    return sf.read(str(found[0]), dtype="float32")[0]


def test_music_and_several_vocals_are_mixed(tmp_path):
    song, items = _files(tmp_path, [("instrumental", 3.0, 220), ("lead", 3.0, 440), ("backing", 3.0, 660),
                                    ("backing", 3.0, 880)])
    rec = import_media.import_stems(song, items)
    assert rec["type"] == "stems" and rec["source_hash"].startswith("stems:")
    g = rec["stems_provided"]
    assert set(g) == {"instrumental", "vocals", "lead", "backing", "silence"}
    inst, lead, back, voc, mix = (_r(song, n) for n in ("instrumental.wav", "lead.wav", "backing.wav", "vocals.wav", "audio.wav"))
    assert inst.shape == lead.shape == back.shape == voc.shape == mix.shape
    assert np.allclose(voc, lead + back, atol=1e-6) and np.allclose(mix, inst + voc, atol=1e-6)
    assert not _r(song, "silence.wav").any() and _r(song, "silence.wav").shape == inst.shape
    assert [f["role"] for f in rec["stems_files"]] == ["instrumental", "lead", "backing", "backing"]
    assert not any(Path(it["path"]).exists() for it in items)   # uploads are not left in tmp/


def test_one_music_one_vocal(tmp_path):
    song, items = _files(tmp_path, [("instrumental", 3.0, 220), ("lead", 2.95, 440)])   # within the tolerance
    rec = import_media.import_stems(song, items)
    assert "lead" not in rec["stems_provided"] and "backing" not in rec["stems_provided"]
    inst, voc = _r(song, "instrumental.wav"), _r(song, "vocals.wav")
    assert inst.shape == voc.shape and not voc[-100:].any()


def test_different_lengths_are_refused(tmp_path):
    song, items = _files(tmp_path, [("instrumental", 3.0, 220), ("lead", 3.0, 440), ("backing", 2.0, 660)])
    with pytest.raises(import_media.StemsMismatch) as e:
        import_media.import_stems(song, items)
    assert "0:03.00" in str(e.value) and "0:02.00" in str(e.value) and "和聲" in str(e.value)
    assert not (song / "source" / "audio.wav").exists()
    assert not any(Path(it["path"]).exists() for it in items)


def test_needs_a_vocal(tmp_path):
    song, items = _files(tmp_path, [("instrumental", 3.0, 220)])
    with pytest.raises(ValueError, match="stems_need_vocal"):
        import_media.import_stems(song, items)


def test_vocals_only(tmp_path):
    """Only vocal files: the music is the silence file; the mix is the vocals."""
    song, items = _files(tmp_path, [("lead", 3.0, 440), ("backing", 3.0, 660)])
    rec = import_media.import_stems(song, items)
    g = rec["stems_provided"]
    assert rec["vocals_only"] and g["instrumental"] == "source/silence.wav" == g["silence"]
    assert not list((song / "source").glob("instrumental*"))
    assert np.allclose(_r(song, "audio.wav"), _r(song, "vocals.wav"), atol=1e-6)
    _, t = stems.plan(song, {"source": rec}, {"model": "demucs", "lead": True})
    assert t["instrumental"] == "source/silence.wav" and t["lead"] == g["lead"]
    song2, one = _files(tmp_path / "one", [("lead", 2.0, 440)])   # one vocal file alone
    assert import_media.import_stems(song2, one)["vocals_only"]


GIVEN = {"audio": "source/audio.wav", "source_hash": "stems:x",
         "stems_provided": {"instrumental": "source/instrumental.wav", "vocals": "source/vocals.wav",
                            "lead": "source/lead.wav", "backing": "source/backing.wav", "silence": "source/silence.wav"}}


def test_a_song_given_as_tracks_is_never_separated(tmp_path):
    recipes = [{"model": m, "second_pass": sp, "lead": ld, "lead_from": lf, "lead_passes": lp, "male_female": mf}
               for m in stems.SEPARATORS for sp in (False, True) for ld in (False, True)
               for lf in ("vocals", "residual") for lp in (1, 2) for mf in (None, "aufr33")]
    for r in recipes:
        layers, tracks = stems.plan(tmp_path, {"source": GIVEN}, r)
        assert layers == [], r
        assert all(v.startswith("source/") for v in tracks.values()), (r, tracks)
    _, t = stems.plan(tmp_path, {"source": GIVEN}, {"model": "demucs", "lead": True, "second_pass": True})
    assert t["lead"] == "source/lead.wav" and t["backing"] == "source/backing.wav" and t["voice"] == "source/lead.wav"
    assert t["instrumental"] == "source/instrumental.wav" and t["residual_vocals"] == "source/vocals.wav"
    _, t = stems.plan(tmp_path, {"source": GIVEN}, {"male_female": "aufr33"})
    assert t["male"] == "source/vocals.wav" and t["female"] == "source/silence.wav"
    # only 主唱 given: the lead is all the vocals and 和聲 is silent
    only = {**GIVEN, "stems_provided": {k: GIVEN["stems_provided"][k] for k in ("instrumental", "vocals", "silence")}}
    _, t = stems.plan(tmp_path, {"source": only}, {"lead": True})
    assert t["lead"] == "source/vocals.wav" and t["backing"] == "source/silence.wav"
    # a one-file song is split as before
    layers, _ = stems.plan(tmp_path, {"source": {"audio": "source/audio.wav", "source_hash": "sha256:y"}}, {})
    assert [l["kind"] for l in layers] == ["mix"]


def test_upload_several_files_through_the_api(client, root, monkeypatch, tmp_path):
    from conftest import wait_job
    monkeypatch.setattr(client.app.state.ctx, "python", lambda name: sys.executable)
    _tone(tmp_path / "m.wav", 2.0, 220)
    _tone(tmp_path / "v1.wav", 2.0, 440)
    _tone(tmp_path / "v2.wav", 2.0, 660)
    _tone(tmp_path / "short.wav", 1.0, 440)
    sid = client.post("/api/songs", json={"title": "tracks"}).json()["song_id"]

    def post(spec: list[tuple[str, str]]):
        handles = [open(tmp_path / f, "rb") for f, _ in spec]
        try:
            return client.post(f"/api/songs/{sid}/import/stems",
                               files=[("files", (f"{r}_{f}", h, "audio/wav")) for (f, r), h in zip(spec, handles)],
                               data={"roles": json.dumps([r for _, r in spec])})
        finally:
            for h in handles:
                h.close()

    assert post([("m.wav", "instrumental")]).json()["error"] == "stems_need_vocal"
    bad = wait_job(client, post([("m.wav", "instrumental"), ("short.wav", "lead")]).json()["id"])
    assert bad["status"] == "failed" and bad["error_code"] == "stems_length_mismatch", bad
    assert "0:02.00" in bad["error_message"] and "0:01.00" in bad["error_message"]
    assert not client.get(f"/api/songs/{sid}").json().get("source")
    job = wait_job(client, post([("m.wav", "instrumental"), ("v1.wav", "lead"), ("v2.wav", "backing")]).json()["id"])
    assert job["status"] == "succeeded", job
    src = client.get(f"/api/songs/{sid}").json()["source"]
    assert src["type"] == "stems" and len(src["stems_files"]) == 3
    r = client.post(f"/api/songs/{sid}/stems", json={"recipe": {"model": "mel_roformer", "second_pass": True,
                                                                "lead": True, "male_female": "sucial"}}).json()
    assert r["ready"] and r["job"] is None and r["tracks"]["lead"] == src["stems_provided"]["lead"]


def test_ai_cover_of_a_song_given_as_tracks(tmp_path):
    """AI cover: no separation at all; 主唱 is converted, 和聲 kept or converted, 伴奏 is the backing,
    a re-converted section is cut from the given vocals instead of separating the mix."""
    from app import cover
    resolve = lambda name: {"pth": f"/m/{name}.pth", "index": "", "sig": name}  # noqa: E731
    song = {"source": GIVEN}
    p = cover.clean_params({"model": "A", "pitch": 2, "masks": [
        {"start": 5, "end": 6, "mode": "rvc", "sep": {"sep_model": "bs_roformer", "vocal_mode": "lead_keep_backing"}}]})
    pl = cover.plan(tmp_path, song, p, resolve)
    assert pl["layers"] == [] and pl["seg_jobs"] == []
    main = next(t for t in pl["rvc_tasks"] if t["label"] == "main")
    assert main["input"] == "source/lead.wav"
    assert pl["bgm"] == "source/instrumental.wav" and pl["backings"] == ["source/backing.wav"]
    plb = cover.plan(tmp_path, song, cover.clean_params({"model": "A", "backing_rvc": True,
                                                         "vocal_mode": "lead_keep_backing_x2"}), resolve)
    assert sorted(t["input"] for t in plb["rvc_tasks"]) == ["source/backing.wav", "source/lead.wav"]
    full = cover.plan(tmp_path, song, cover.clean_params({"model": "A", "vocal_mode": "full"}), resolve)
    assert [t["input"] for t in full["rvc_tasks"]] == ["source/vocals.wav"] and full["layers"] == []


def test_offsets_and_fit_to_music(tmp_path):
    """Offsets from the page (+ later, - earlier); with fit the song is as long as the music."""
    song, items = _files(tmp_path, [("instrumental", 3.0, 220), ("lead", 2.2, 440)])
    items[1]["offset"] = 0.5
    with pytest.raises(import_media.StemsMismatch):           # 2.7 s against 3.0 s: still refused without fit
        import_media.import_stems(song, [dict(i) for i in items])
    song, items = _files(tmp_path / "b", [("instrumental", 3.0, 220), ("lead", 2.2, 440)])
    items[1]["offset"] = 0.5
    rec = import_media.import_stems(song, items, fit_to_music=True)
    lead = _r(song, "vocals.wav")
    assert lead.shape[0] == 3 * SR and rec["stems_fit_to_music"] and rec["stems_files"][1]["offset"] == 0.5
    assert not lead[: int(0.49 * SR)].any() and lead[int(0.51 * SR)].any() and not lead[-int(0.29 * SR):].any()
    song, items = _files(tmp_path / "c", [("instrumental", 3.0, 220), ("lead", 3.5, 440)])
    items[1]["offset"] = -0.5                                    # the start is cut: 3.0 s, the same
    import_media.import_stems(song, items)
    assert _r(song, "vocals.wav").shape[0] == 3 * SR


def test_ai_cover_of_vocals_only(tmp_path):
    """Vocals only: the cover converts the vocals and its backing is silence (never key-shifted)."""
    from app import cover
    resolve = lambda name: {"pth": f"/m/{name}.pth", "index": "", "sig": name}  # noqa: E731
    only = {**GIVEN, "vocals_only": True,
            "stems_provided": {"instrumental": "source/silence.wav", "vocals": "source/vocals.wav", "silence": "source/silence.wav"}}
    for mode in ("lead_keep_backing", "full"):
        pl = cover.plan(tmp_path, {"source": only}, cover.clean_params({"model": "A", "key": 2, "vocal_mode": mode}), resolve)
        assert pl["layers"] == [] and pl["bgm"] == "source/silence.wav"
        assert [t["input"] for t in pl["rvc_tasks"]] == ["source/vocals.wav"]
        assert all(b == "source/silence.wav" for b in pl["backings"])
