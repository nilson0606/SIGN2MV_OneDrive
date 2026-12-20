"""Import as two files, backing track + vocals: same length is checked, the mix is their sum, and
separation uses the given files instead of splitting the mix."""
from __future__ import annotations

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


def _inputs(tmp_path: Path, la: float, lb: float) -> tuple[Path, Path, Path]:
    up = tmp_path / "tmp"
    up.mkdir()
    _tone(up / "inst.wav", la, 220)
    _tone(up / "voc.wav", lb, 440)
    song = tmp_path / "song"
    song.mkdir()
    return song, up / "inst.wav", up / "voc.wav"


def test_same_length_is_mixed_and_kept(tmp_path):
    song, inst, voc = _inputs(tmp_path, 3.0, 3.0)
    rec = import_media.import_stems(song, inst, voc, "伴奏.wav", "人聲.wav")
    assert rec["type"] == "stems" and rec["source_hash"].startswith("stems:")
    assert rec["stems_provided"] == {"instrumental": "source/instrumental.wav", "vocals": "source/vocals.wav"}
    assert rec["stems_names"] == {"instrumental": "伴奏.wav", "vocals": "人聲.wav"}
    a, _ = sf.read(str(song / "source/instrumental.wav"), dtype="float32")
    b, _ = sf.read(str(song / "source/vocals.wav"), dtype="float32")
    m, _ = sf.read(str(song / "source/audio.wav"), dtype="float32")
    assert a.shape == b.shape == m.shape
    assert np.allclose(m, a + b, atol=1e-6)
    assert abs(rec["duration"] - 3.0) < 0.01
    assert not inst.exists() and not voc.exists()          # uploads are not left in tmp/


def test_small_difference_is_padded(tmp_path):
    song, inst, voc = _inputs(tmp_path, 3.0, 2.95)          # an encoder's padding: within the tolerance
    import_media.import_stems(song, inst, voc, "a.wav", "b.wav")
    a, _ = sf.read(str(song / "source/instrumental.wav"), dtype="float32")
    b, _ = sf.read(str(song / "source/vocals.wav"), dtype="float32")
    assert a.shape == b.shape and not b[-100:].any()


def test_different_lengths_are_refused(tmp_path):
    song, inst, voc = _inputs(tmp_path, 3.0, 2.0)
    with pytest.raises(import_media.StemsMismatch) as e:
        import_media.import_stems(song, inst, voc, "a.wav", "b.wav")
    assert "0:03.00" in str(e.value) and "0:02.00" in str(e.value)
    assert not (song / "source").exists() or not (song / "source" / "audio.wav").exists()
    assert not inst.exists() and not voc.exists()


def test_separation_uses_the_given_files(tmp_path):
    song = {"source": {"audio": "source/audio.wav", "source_hash": "stems:x",
                       "stems_provided": {"instrumental": "source/instrumental.wav", "vocals": "source/vocals.wav"}}}
    for model in stems.SEPARATORS:
        layers, tracks = stems.plan(tmp_path, song, {"model": model})
        assert layers == []
        assert tracks["vocals"] == "source/vocals.wav" and tracks["instrumental"] == "source/instrumental.wav"
        assert tracks["voice"] == "source/vocals.wav"
    # later steps still run, from the given files
    layers, tracks = stems.plan(tmp_path, song, {"model": "demucs", "second_pass": True, "lead": True})
    assert [l["kind"] for l in layers] == ["second_pass", "lead"]
    assert layers[0]["input_ref"] == "source/instrumental.wav" and layers[1]["input_ref"] == "source/vocals.wav"
    # a one-file song is split as before
    layers, _ = stems.plan(tmp_path, {"source": {"audio": "source/audio.wav", "source_hash": "sha256:y"}}, {})
    assert [l["kind"] for l in layers] == ["mix"]


def test_upload_two_files_through_the_api(client, root, monkeypatch, tmp_path):
    import json
    from conftest import wait_job
    monkeypatch.setattr(client.app.state.ctx, "python", lambda name: sys.executable)
    _tone(tmp_path / "i.wav", 2.0, 220)
    _tone(tmp_path / "v.wav", 2.0, 440)
    _tone(tmp_path / "short.wav", 1.0, 440)
    sid = client.post("/api/songs", json={"title": "two files"}).json()["song_id"]

    def post(inst: Path, voc: Path) -> dict:
        with open(inst, "rb") as a, open(voc, "rb") as b:
            r = client.post(f"/api/songs/{sid}/import/stems",
                            files={"instrumental": ("伴奏.wav", a, "audio/wav"), "vocals": ("人聲.wav", b, "audio/wav")})
        return wait_job(client, r.json()["id"])

    bad = post(tmp_path / "i.wav", tmp_path / "short.wav")
    assert bad["status"] == "failed" and bad["error_code"] == "stems_length_mismatch", bad
    assert "0:02.00" in bad["error_message"] and "0:01.00" in bad["error_message"]
    song = client.get(f"/api/songs/{sid}").json()
    assert not song.get("source")
    job = post(tmp_path / "i.wav", tmp_path / "v.wav")
    assert job["status"] == "succeeded", job
    src = client.get(f"/api/songs/{sid}").json()["source"]
    assert src["type"] == "stems" and src["stems_names"]["vocals"] == "人聲.wav"
    r = client.post(f"/api/songs/{sid}/stems", json={"recipe": {"model": "demucs"}}).json()
    assert r["ready"] and r["job"] is None and r["tracks"]["vocals"] == "source/vocals.wav"
