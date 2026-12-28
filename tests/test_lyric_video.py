"""Library: a picture with the pasted lyrics as subtitles, used as the song's picture (api_lyricvideo)."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from conftest import REPO, wait_job

sys.path.insert(0, str(REPO / "workers"))

FF = ["ffmpeg", "-y", "-v", "error"]
# made-up lines; the second is long enough to need several rows
LINES = [{"start": 2.0, "end": 4.0, "text": "風吹過了小河"},
         {"start": 4.2, "end": 6.5, "text": "河水帶著落葉慢慢流向遠方的大海 岸邊的燈一盞一盞亮了起來"},
         {"start": 7.0, "end": 9.0, "text": "Paper boats are drifting slowly down the quiet river tonight"}]


def _song(client, root: Path, video: str | None = "320x180", dur: int = 11) -> tuple[str, Path]:
    sid = client.post("/api/songs", json={"title": "河邊 Riverside"}).json()["song_id"]
    sd = next(p for p in root.rglob(sid) if (p / "song.json").is_file())
    src = sd / "source"
    src.mkdir()
    subprocess.run(FF + ["-f", "lavfi", "-i", f"sine=frequency=440:duration={dur}:sample_rate=44100", "-ac", "2",
                         "-c:a", "pcm_f32le", str(src / "audio.wav")], check=True)
    rec = {"type": "audio", "audio": "source/audio.wav", "video": None, "duration": float(dur),
           "source_hash": "sha256:abc", "imported_at": 1.0}
    if video:
        # a dark picture, so that white subtitle pixels can be told from it
        subprocess.run(FF + ["-f", "lavfi", "-i", f"color=c=0x203040:size={video}:rate=25:duration={dur}",
                             "-i", str(src / "audio.wav"), "-map", "0:v", "-map", "1:a", "-c:v", "libx264",
                             "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
                             str(src / "video.mp4")], check=True)
        w, h = video.split("x")
        rec.update(type="video", video="source/video.mp4", video_size=[int(w), int(h)])
    (src / "source.json").write_text(json.dumps(rec), encoding="utf-8")
    return sid, sd


def _rec(sd: Path) -> dict:
    return json.loads((sd / "source" / "source.json").read_text(encoding="utf-8"))


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _stream_hash(path: Path, stream: str) -> str:
    return subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", f"0:{stream}:0", "-c", "copy", "-f", "hash", "-"],
                          capture_output=True, text=True, check=True).stdout


def _white(path: Path, at: float, tmp: Path, box: tuple[float, float, float, float]) -> int:
    """Near-white pixels of the frame at `at` inside box (fractions: left, top, right, bottom)."""
    png = tmp / f"f_{path.stem}_{at}.png"
    subprocess.run(FF + ["-ss", str(at), "-i", str(path), "-frames:v", "1", str(png)], check=True)
    img = Image.open(png).convert("L")
    w, h = img.size
    crop = img.crop((int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h)))
    return sum(1 for v in crop.getdata() if v > 225)


def _dims(path: Path) -> tuple[int, int, str]:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height,sample_aspect_ratio", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True).stdout.strip().split(",")
    return int(out[0]), int(out[1]), out[2]


def _make(client, sid: str, **body) -> dict:
    r = client.post(f"/api/songs/{sid}/lyric-video", json={"lines": LINES, "style": "plain", "lead": 0.7, **body})
    assert r.status_code == 200, r.text
    job = wait_job(client, r.json()["job"]["id"])
    assert job["status"] == "succeeded", job
    return job


MIDDLE, BOTTOM, TOP = (0.05, 0.3, 0.95, 0.7), (0.0, 0.7, 1.0, 1.0), (0.0, 0.0, 1.0, 0.6)


def test_audio_only_song_gets_a_picture_and_can_drop_it_again(client, root, tmp_path):
    sid, sd = _song(client, root, video=None)
    audio_before = _sha(sd / "source" / "audio.wav")
    st = client.get(f"/api/songs/{sid}/lyric-video").json()
    assert st["active"] is False and st["made"] is None and st["has_picture"] is False and st["styles"] == ["plain"]
    assert st["lead_default"] == 0.7
    assert st["title_color_default"] == "#94A3B8" and st["line_color_default"] == "#FFFFFF"
    assert st["font_sizes"] == ["small", "medium", "large", "xlarge"] and st["font_size_default"] == "medium"
    media_id = next(m["id"] for m in client.get("/sr/local-media").json()["media"] if m["songId"] == sid)
    assert client.get(f"/sr/local-media/{media_id}").json()["kind"] == "audio"
    # what cannot be made
    post = lambda **b: client.post(f"/api/songs/{sid}/lyric-video", json={"lines": LINES, "style": "plain", "lead": 0.7, **b})  # noqa: E731
    assert post(style="overlay").json()["error"] == "lyricvideo_no_picture"
    assert post(style="fancy").json()["error"] == "lyricvideo_style"
    assert post(lines=[]).json()["error"] == "lyricvideo_lines"
    assert post(lines=[{"start": 5, "end": 4, "text": "x"}]).json()["error"] == "lyricvideo_lines"
    for bad in (-0.1, 3.5, "1", True, None):
        assert post(lead=bad).json()["error"] == "lyricvideo_lead"
    for bad in ("red", "#FFF", "#GGGGGG", "FFFFFF", "#FFFFFF ", "#FFFFFF00", 123, None, True):
        assert post(title_color=bad).json()["error"] == "lyricvideo_color"
        assert post(line_color=bad).json()["error"] == "lyricvideo_color"
    for bad in ("huge", "", 123, None, True):
        assert post(font_size=bad).json()["error"] == "lyricvideo_font_size"
    assert client.post(f"/api/songs/{sid}/lyric-video/use", json={"on": True}).json()["error"] == "lyricvideo_none"
    assert client.post(f"/api/songs/{sid}/lyric-video/use", json={}).json()["error"] == "lyricvideo_use"
    assert _rec(sd)["video"] is None and not (sd / "lyricvideo").exists()
    other_before = client.get(f"/api/songs/{sid}/storage").json()["categories"]["other"]

    _make(client, sid)
    rec = _rec(sd)
    video = sd / rec["video"]
    assert rec["video"].startswith("lyricvideo/v_") and video.is_file() and rec["video_size"] == [1920, 1080]
    assert rec["video_original"] == {"video": None, "video_size": None}
    assert rec["lyric_video"]["style"] == "plain" and rec["lyric_video"]["lines"] == 3 and rec["lyric_video"]["lead"] == 0.7
    assert rec["lyric_video"]["title_color"] == "#94A3B8" and rec["lyric_video"]["line_color"] == "#FFFFFF"   # none chosen
    assert rec["lyric_video"]["font_size"] == "medium"
    assert _sha(sd / "source" / "audio.wav") == audio_before            # the audio is not touched
    assert not list((sd / "lyricvideo").glob("work*"))                   # scratch removed
    probe = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type",
                                       "-of", "json", str(video)], capture_output=True, text=True, check=True).stdout)
    assert sorted(s["codec_type"] for s in probe["streams"]) == ["audio", "video"]
    assert abs(float(probe["format"]["duration"]) - 11.0) < 0.2
    # one line at a time, 0.7 s before it is sung (line 1 is sung 2.0-4.0)
    assert _white(video, 1.0, tmp_path, MIDDLE) == 0
    assert _white(video, 1.6, tmp_path, MIDDLE) > 500
    assert _white(video, 3.8, tmp_path, MIDDLE) > 500      # line 2 comes at 3.5: line 1 has made room for it
    assert _white(video, 6.8, tmp_path, MIDDLE) > 500      # line 3 (sung at 7.0) is already there
    assert _white(video, 10.0, tmp_path, MIDDLE) == 0
    # sing & record now plays a picture
    info = client.get(f"/sr/local-media/{media_id}").json()
    assert info["kind"] == "video" and info["playbackPath"] == f"/media/{sid}/{rec['video']}"
    assert client.get(info["playbackPath"], headers={"Range": "bytes=0-99"}).status_code in (200, 206)
    st = client.get(f"/api/songs/{sid}/lyric-video").json()
    assert st["active"] is True and st["current"]["style"] == "plain" and st["made"]["file"] == rec["video"]
    cats = client.get(f"/api/songs/{sid}/storage").json()["categories"]
    assert cats["other"] == other_before and cats["source"] > video.stat().st_size   # counted with the song's source

    # drop it (kept on disk), use it again
    st = client.post(f"/api/songs/{sid}/lyric-video/use", json={"on": False}).json()
    assert st["active"] is False and st["made"]["file"] == rec["video"]
    off = _rec(sd)
    assert off["video"] is None and "lyric_video" not in off and "video_original" not in off and "video_size" not in off
    assert video.is_file() and client.get(f"/sr/local-media/{media_id}").json()["kind"] == "audio"
    assert client.post(f"/api/songs/{sid}/lyric-video/use", json={"on": False}).json()["active"] is False   # twice is fine
    st = client.post(f"/api/songs/{sid}/lyric-video/use", json={"on": True}).json()
    assert st["active"] is True and _rec(sd)["video"] == rec["video"] and _rec(sd)["video_size"] == [1920, 1080]
    assert _rec(sd)["video_original"] == {"video": None, "video_size": None}
    assert _rec(sd)["lyric_video"] == rec["lyric_video"]                 # the colours come back with it

    # deleting the song takes the lyric picture along
    assert client.delete(f"/api/songs/{sid}").status_code == 200
    assert not sd.exists()


def test_subtitles_over_the_original_picture_keep_its_shape_and_sound(client, root, tmp_path):
    sid, sd = _song(client, root, video="640x360")
    original = sd / "source" / "video.mp4"
    before, sound = _sha(original), _stream_hash(original, "a")
    assert client.get(f"/api/songs/{sid}/lyric-video").json()["styles"] == ["plain", "overlay"]
    assert client.get(f"/api/songs/{sid}/audio-shift").json()["allowed"] is True

    _make(client, sid, style="overlay", lead=0)
    rec = _rec(sd)
    video = sd / rec["video"]
    # a small picture is enlarged before the lines are drawn, so they are sharp (same shape, square pixels)
    assert rec["video_size"] == [1920, 1080] and rec["video_original"] == {"video": "source/video.mp4", "video_size": [640, 360]}
    assert _dims(video) == (1920, 1080, "1:1")
    assert _sha(original) == before                          # the imported picture is not changed
    assert _stream_hash(video, "a") == sound                 # the same sound, copied
    assert _white(video, 1.9, tmp_path, BOTTOM) == 0         # lead 0: nothing before 2.0
    assert _white(video, 2.3, tmp_path, BOTTOM) > 100
    assert _white(video, 2.3, tmp_path, TOP) == 0            # along the bottom only
    assert _white(video, 5.0, tmp_path, BOTTOM) > _white(video, 2.3, tmp_path, BOTTOM)   # the long line, in rows
    # the audio cannot be shifted against a picture whose lines follow the audio
    shift = client.get(f"/api/songs/{sid}/audio-shift").json()
    assert shift["allowed"] is False and shift["reason"] == "shift_lyric_picture"
    assert client.post(f"/api/songs/{sid}/audio-shift", json={"target": 0.5}).status_code != 200

    # made again as lyrics only: one lyric picture is kept, the original is still the imported one
    _make(client, sid, style="plain")
    rec2 = _rec(sd)
    assert rec2["video"] != rec["video"] and not video.exists() and rec2["video_size"] == [1920, 1080]
    assert rec2["video_original"] == {"video": "source/video.mp4", "video_size": [640, 360]}
    assert len(list((sd / "lyricvideo").glob("v_*.mp4"))) == 1
    # and over the picture again: over the imported one, not over the lyric picture
    _make(client, sid, style="overlay")
    rec3 = _rec(sd)
    assert rec3["video_size"] == [1920, 1080] and _white(sd / rec3["video"], 1.6, tmp_path, MIDDLE) == 0
    assert _white(sd / rec3["video"], 1.6, tmp_path, BOTTOM) > 100

    # back to the original picture
    st = client.post(f"/api/songs/{sid}/lyric-video/use", json={"on": False}).json()
    assert st["active"] is False and st["has_picture"] is True
    back = _rec(sd)
    assert back["video"] == "source/video.mp4" and back["video_size"] == [640, 360] and "lyric_video" not in back
    assert _sha(original) == before
    # something was made from this song's timing by now: still no shifting
    assert client.get(f"/api/songs/{sid}/audio-shift").json()["allowed"] is False


def test_upright_picture_keeps_the_lines_inside(client, root, tmp_path):
    sid, sd = _song(client, root, video="360x640")
    _make(client, sid, style="overlay")
    rec = _rec(sd)
    video = sd / rec["video"]
    assert rec["video_size"] == [608, 1080]
    assert _white(video, 5.0, tmp_path, BOTTOM) > 100
    # nothing runs off the sides: the outermost columns stay dark
    assert _white(video, 5.0, tmp_path, (0.0, 0.0, 0.02, 1.0)) == 0 and _white(video, 5.0, tmp_path, (0.98, 0.0, 1.0, 1.0)) == 0
    assert _white(video, 8.0, tmp_path, (0.0, 0.0, 0.02, 1.0)) == 0 and _white(video, 8.0, tmp_path, (0.98, 0.0, 1.0, 1.0)) == 0


def test_lines_are_drawn_at_hd_size_over_a_small_or_squeezed_picture(client, root, tmp_path):
    """A 320x240 picture used to get 12-pixel lines that blurred with the picture when the player enlarged it.
    Now the picture is enlarged to fit 1920x1080 first; a DVD-style 720x480 with wide pixels comes out as the
    16:9 it is shown as, so the lines are not stretched."""
    sid, sd = _song(client, root, video="320x240")
    _make(client, sid, style="overlay")
    video = sd / _rec(sd)["video"]
    assert _rec(sd)["video_size"] == [1440, 1080] and _dims(video) == (1440, 1080, "1:1")
    assert _white(video, 5.0, tmp_path, BOTTOM) > 1000 and _white(video, 5.0, tmp_path, TOP) == 0
    # the line is crisp: hardly any half-white edge pixels around the white strokes
    png = tmp_path / "crisp.png"
    subprocess.run(FF + ["-ss", "2.5", "-i", str(video), "-frames:v", "1", str(png)], check=True)
    px = list(Image.open(png).convert("L").crop((0, 760, 1440, 1080)).getdata())
    white, middle = sum(v > 225 for v in px), sum(120 < v <= 225 for v in px)
    assert white > 2 * middle, (white, middle)

    sid2, sd2 = _song(client, root, video="720x480")
    wide = sd2 / "source" / "video.mp4"
    squeezed = sd2 / "source" / "wide.mp4"
    subprocess.run(FF + ["-i", str(wide), "-vf", "setsar=32/27", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                         "-c:a", "copy", str(squeezed)], check=True)
    wide.unlink()
    squeezed.rename(wide)
    _make(client, sid2, style="overlay")
    assert _dims(sd2 / _rec(sd2)["video"]) == (1920, 1080, "1:1")


def _near(path: Path, at: float, tmp: Path, box: tuple[float, float, float, float], color: tuple[int, int, int],
          within: int = 60) -> tuple[int, tuple | None]:
    """Pixels of the frame at `at` inside box whose colour is within `within` of `color`, and their bounding box."""
    png = tmp / f"c_{path.stem}_{at}_{color}.png"
    subprocess.run(FF + ["-ss", str(at), "-i", str(path), "-frames:v", "1", str(png)], check=True)
    img = Image.open(png).convert("RGB")
    w, h = img.size
    crop = img.crop((int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h)))
    mask = Image.new("1", crop.size)
    mask.putdata([sum((a - b) ** 2 for a, b in zip(px, color)) <= within ** 2 for px in crop.getdata()])
    return sum(mask.getdata()), mask.getbbox()


TITLE_BOX = (0.0, 0.0, 0.7, 0.25)


def test_chosen_colours_for_the_title_and_the_lines(client, root, tmp_path):
    """[2026-12-07] The title of the lyrics-only picture and the lines each take a chosen colour; the title is
    bigger than before (72 px, was 44); the picture over the original has no title, only coloured lines."""
    sid, sd = _song(client, root, video=None)
    _make(client, sid, title_color="#ff5a5a", line_color="#FFD400")
    rec = _rec(sd)
    assert rec["lyric_video"]["title_color"] == "#FF5A5A" and rec["lyric_video"]["line_color"] == "#FFD400"
    assert client.get(f"/api/songs/{sid}/lyric-video").json()["current"]["line_color"] == "#FFD400"
    video = sd / rec["video"]
    yellow, _ = _near(video, 1.6, tmp_path, MIDDLE, (255, 212, 0))
    assert yellow > 500 and _white(video, 1.6, tmp_path, MIDDLE) < 50      # the line is yellow, not white
    red, box = _near(video, 1.6, tmp_path, TITLE_BOX, (255, 90, 90))
    assert red > 500 and box[0] >= 110 and box[3] - box[1] > 56, (red, box)  # a 44 px title is under 44 px tall
    assert _near(video, 1.6, tmp_path, TITLE_BOX, (148, 163, 184), 30)[0] == 0   # not the default grey-blue

    sid2, sd2 = _song(client, root, video="640x360")
    _make(client, sid2, style="overlay", title_color="#FF0000", line_color="#00E5FF")
    video2 = sd2 / _rec(sd2)["video"]
    assert _near(video2, 2.5, tmp_path, BOTTOM, (0, 229, 255))[0] > 100
    assert _near(video2, 2.5, tmp_path, (0.0, 0.0, 1.0, 1.0), (255, 0, 0), 90)[0] == 0   # no title over the picture


def test_title_size_and_colour_on_the_lyrics_only_card(tmp_path):
    import lyric_video
    font = next((p for p in ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "C:/Windows/Fonts/msjh.ttc",
                             "C:/Windows/Fonts/msyh.ttc") if Path(p).is_file()), None)
    if not font:
        pytest.skip("no CJK font on this machine")

    def title_box(title: str, color=(255, 0, 0)):
        lyric_video.plain_background(tmp_path / "bg.png", font, title, color)
        img = Image.open(tmp_path / "bg.png").convert("RGB")
        mask = Image.new("1", img.size)
        mask.putdata([px == color for px in img.getdata()])
        return mask.getbbox()

    box = title_box("河邊 Riverside")
    assert box[0] >= 120 and 60 <= box[3] - box[1] <= 80, box                # 72 px characters
    long = title_box("河邊 Riverside " * 4)
    assert long[2] <= 1920 - 110 and long[3] - long[1] < box[3] - box[1]     # a long title is made smaller to fit
    assert title_box("河邊", (148, 163, 184)) is not None                     # the default colour, as before
    lyric_video.plain_background(tmp_path / "bg.png", font, "河邊")
    assert (148, 163, 184) in Image.open(tmp_path / "bg.png").convert("RGB").getdata()


def test_colour_values():
    import lyric_video
    from app import api_lyricvideo
    assert lyric_video.rgb("#ff8800", "#FFFFFF") == (255, 136, 0) and lyric_video.hex_color((255, 136, 0)) == "#FF8800"
    for bad in (None, "", "red", "#FFF", "#GGGGGG", 7):
        assert lyric_video.rgb(bad, "#94A3B8") == (148, 163, 184)
    # the worker and the routes agree on the defaults and on what is kept with the picture
    assert (lyric_video.TITLE_COLOR, lyric_video.LINE_COLOR) == (api_lyricvideo.TITLE_COLOR_DEFAULT, api_lyricvideo.LINE_COLOR_DEFAULT)
    assert tuple(lyric_video.FONT_SIZE_SCALES) == api_lyricvideo.FONT_SIZES
    assert lyric_video.FONT_SIZE_DEFAULT == api_lyricvideo.FONT_SIZE_DEFAULT
    assert lyric_video.RECORD_KEYS == api_lyricvideo.RECORD_KEYS
    lines = [(1.0, 2.0, "風吹過了小河")]
    font = next((p for p in ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "C:/Windows/Fonts/msjh.ttc",
                             "C:/Windows/Fonts/msyh.ttc") if Path(p).is_file()), None)
    if not font:
        pytest.skip("no CJK font on this machine")
    style = lambda *c: next(x for x in lyric_video.ass_text(lines, "F", font, 1920, 1080, "plain", *c).splitlines()  # noqa: E731
                            if x.startswith("Style: Lyric,")).split(",")
    assert style()[3:6] == ["&H00FFFFFF", "&H000000FF", "&H000F172A"]     # white with the dark outline, as before
    assert style((255, 212, 0))[3:6] == ["&H0000D4FF", "&H000000FF", "&H000F172A"]   # ASS writes blue, green, red


@pytest.mark.skipif(not shutil.which("node"), reason="node not available")
def test_colour_picker_hue_strip_changes_white_and_grey():
    """[2026-12-07] The browser's colour picker kept white white however its hue strip was dragged, so the white
    subtitle colour could not be changed. web/js/color-pick.js: the hue strip always gives a colour of that hue."""
    script = """
import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';
const m = await import(pathToFileURL(process.argv[1]).href);
const hsl = (h) => m.hexToHsl(h).map((v, i) => i ? Math.round(v * 100) : Math.round(v));
for (const start of ['#FFFFFF', '#000000', '#808080', '#94A3B8']) {
  const seen = new Set();
  for (const hue of [0, 60, 120, 180, 240, 300]) {
    const c = m.withHue(start, hue);
    const [h, s, l] = hsl(c);
    assert.ok(Math.abs(h - hue) <= 2 && s >= 99 && l > 20 && l < 80, `${start} -> ${hue}: ${c} ${h},${s},${l}`);
    seen.add(c);
  }
  assert.equal(seen.size, 6, start);              // every hue is a different colour
}
assert.equal(m.withHue('#FFD400', 120), m.hslToHex(120, ...m.hexToHsl('#FFD400').slice(1)));   // a full colour keeps its look
for (const c of m.PALETTE) assert.equal(m.hslToHex(...m.hexToHsl(c)), c);                      // round trip
assert.equal(m.withLight('#FFFFFF', 0.5), '#808080');
assert.equal(m.withLight('#FFD400', 1), '#FFFFFF');
assert.ok(m.isHex('#ffd400') && !m.isHex('#FFF') && !m.isHex('FFD400') && !m.isHex(null));
"""
    proc = subprocess.run(["node", "--input-type=module", "-e", script, str(REPO / "web" / "js" / "color-pick.js")],
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


def test_hd_size_rule():
    import lyric_video
    o = lyric_video.overlay_size
    assert o(320, 240) == (1440, 1080) and o(640, 360) == (1920, 1080) and o(1280, 720) == (1920, 1080)
    assert o(360, 640) == (608, 1080)                            # upright: as tall as the box
    assert o(720, 480, 32 / 27) == (1920, 1080) and o(720, 480, 8 / 9) == (1440, 1080)
    for big in ((1920, 1080), (1920, 800), (3840, 2160), (1080, 1920)):
        assert o(*big) == big                                    # already big enough: kept as it is
    assert lyric_video._sar("32:27") == 32 / 27 and lyric_video._sar("0:1") == 1.0 and lyric_video._sar(None) == 1.0


def test_lost_or_outdated_lyric_picture_does_not_break_the_song(client, root):
    sid, sd = _song(client, root, video="320x180")
    _make(client, sid)
    rec = _rec(sd)
    # the file is gone (removed by hand): the song shows its imported picture again
    (sd / rec["video"]).unlink()
    song = next(s for s in client.get("/api/songs").json()["songs"] if s["song_id"] == sid)
    assert song["source"]["video"] == "source/video.mp4" and "lyric_video" not in song["source"]
    st = client.get(f"/api/songs/{sid}/lyric-video").json()
    assert st["active"] is False and st["made"] is None and st["has_picture"] is True
    assert client.post(f"/api/songs/{sid}/lyric-video/use", json={"on": True}).json()["error"] == "lyricvideo_none"
    assert _rec(sd)["video"] == "source/video.mp4" and "lyric_video" not in _rec(sd)    # the record on disk too
    assert client.get(f"/api/songs/{sid}/audio-shift").json()["reason"] == "shift_processed"
    # made again, then the song's audio is replaced (imported again): the old lyric picture no longer fits
    _make(client, sid)
    new = {"type": "video", "audio": "source/audio.wav", "video": "source/video.mp4", "video_size": [320, 180],
           "duration": 11.0, "source_hash": "sha256:other", "imported_at": 2.0}
    (sd / "source" / "source.json").write_text(json.dumps(new), encoding="utf-8")
    st = client.get(f"/api/songs/{sid}/lyric-video").json()
    assert st["active"] is False and st["made"] is None
    assert client.post(f"/api/songs/{sid}/lyric-video/use", json={"on": True}).json()["error"] == "lyricvideo_none"
    _make(client, sid)
    assert _rec(sd)["video_original"]["video"] == "source/video.mp4"


def test_one_job_at_a_time(client, root):
    sid, sd = _song(client, root, video=None, dur=40)
    first = client.post(f"/api/songs/{sid}/lyric-video", json={"lines": LINES, "style": "plain", "lead": 0.7}).json()["job"]
    again = client.post(f"/api/songs/{sid}/lyric-video", json={"lines": LINES, "style": "plain", "lead": 1.0})
    assert again.status_code == 409 and again.json()["error"] == "song_busy"
    assert client.post(f"/api/songs/{sid}/lyric-video/use", json={"on": False}).status_code == 409
    assert wait_job(client, first["id"])["status"] == "succeeded"
    assert len(list((sd / "lyricvideo").glob("v_*.mp4"))) == 1


def test_missing_song_and_song_without_audio(client):
    assert client.get("/api/songs/nope/lyric-video").status_code in (400, 404)
    sid = client.post("/api/songs", json={"title": "empty"}).json()["song_id"]
    assert client.get(f"/api/songs/{sid}/lyric-video").json()["error"] == "song_has_no_audio"
    assert client.post(f"/api/songs/{sid}/lyric-video", json={"lines": LINES}).json()["error"] == "song_has_no_audio"
    assert client.post(f"/api/songs/{sid}/lyric-video/use", json={"on": True}).json()["error"] == "song_has_no_audio"


def test_lines_come_early_and_never_overlap():
    import lyric_video
    rows = lyric_video.shown_lines([{"start": 5.0, "end": 8.0, "text": "b"}, {"start": 0.3, "end": 4.9, "text": "a"},
                                    {"start": 8.2, "end": 9.0, "text": " "}, {"start": 20.0, "end": 22.0, "text": "c"}], 0.7)
    assert rows == [(0.0, 4.3, "a"), (4.3, 8.0, "b"), (19.3, 22.0, "c")]
    assert lyric_video.shown_lines([{"start": 1.0, "end": 2.0, "text": "a"}], 0) == [(1.0, 2.0, "a")]
    # two lines at the same moment: the first still shows for a moment
    both = lyric_video.shown_lines([{"start": 3.0, "end": 5.0, "text": "a"}, {"start": 3.0, "end": 5.0, "text": "b"}], 0.5)
    assert both[0][1] - both[0][0] == pytest.approx(lyric_video.MIN_SHOW_S)


def test_long_lines_are_wrapped_in_even_rows():
    import lyric_video
    from PIL import ImageFont
    font = next((p for p in ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "C:/Windows/Fonts/msjh.ttc",
                             "C:/Windows/Fonts/msyh.ttc") if Path(p).is_file()), None)
    if not font:
        pytest.skip("no CJK font on this machine")
    width = lambda rows, em: [ImageFont.truetype(font, em).getlength(r) * 1.06 for r in rows]  # noqa: E731
    rows, em = lyric_video.wrap("短短一句", font, 60, 800)
    assert rows == ["短短一句"] and em == 60
    text = "河水帶著落葉慢慢流向遠方的大海岸邊的燈一盞一盞亮了起來"          # no spaces at all
    rows, em = lyric_video.wrap(text, font, 60, 800)
    assert "".join(rows) == text and len(rows) == 3 and em == 60 and max(width(rows, em)) <= 800
    assert min(len(r) for r in rows) >= 7                                # no last row of one or two characters
    rows, em = lyric_video.wrap("Paper boats are drifting slowly down the quiet river tonight", font, 60, 800)
    assert " ".join(rows) == "Paper boats are drifting slowly down the quiet river tonight" and max(width(rows, em)) <= 800
    rows, em = lyric_video.wrap(text * 4, font, 60, 800)                 # far too long: smaller, never more rows than fit
    assert "".join(rows) == text * 4 and em < 60
    assert lyric_video.line_ratio(font) >= 1.0


def test_quick_mv_subtitles_are_twice_the_old_size_and_wrapped():
    import mv_quick
    font = next((p for p in ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "C:/Windows/Fonts/msjh.ttc",
                             "C:/Windows/Fonts/msyh.ttc") if Path(p).is_file()), None)
    if not font:
        pytest.skip("no CJK font on this machine")
    long_line = "河水帶著落葉慢慢流向遠方的大海岸邊的燈一盞一盞亮了起來今晚的月色很美"
    lines = [{"start": 1, "end": 2, "text": "風吹過了小河"}, {"start": 2, "end": 3, "text": long_line},
             {"start": 3, "end": 4, "text": "a{b}\\c"}]
    big = mv_quick.lyrics_ass(lines, "Some, Font", "1080p", font).splitlines()
    style = next(x for x in big if x.startswith("Style: MV_Lyric,")).split(",")
    assert style[1] == "Some  Font" and style[2] == "92"                     # the old look had 46
    events = [x.split(",,0,0,0,,", 1)[1] for x in big if x.startswith("Dialogue:")]
    assert events[0] == "風吹過了小河" and events[2] == "abc"
    assert "\\N" in events[1] and events[1].replace("\\N", "") == long_line     # rows instead of running off the sides
    small = mv_quick.lyrics_ass(lines, "F", "720p", font).splitlines()
    assert next(x for x in small if x.startswith("Style: MV_Lyric,")).split(",")[2] == "61"


def test_a_line_never_stays_into_the_next_one():
    """[2026-11-16] The shortest time on screen (0.3 s) stops where the next line comes: two lines 0.2 s apart
    stood on top of each other."""
    import lyric_video
    rows = lyric_video.shown_lines([{"start": 10, "end": 10.1, "text": "a"}, {"start": 10.2, "end": 12, "text": "b"},
                                    {"start": 12.0, "end": 12.1, "text": "c"}], 0)
    assert rows == [(10.0, 10.2, "a"), (10.2, 12.0, "b"), (12.0, 12.3, "c")]
    assert all(a[1] <= b[0] for a, b in zip(rows, rows[1:]))


def _white_box(path: Path, at: float, tmp: Path, box: tuple[float, float, float, float]) -> tuple[int, int, int, int] | None:
    png = tmp / f"fb_{path.stem}_{at}.png"
    subprocess.run(FF + ["-ss", str(at), "-i", str(path), "-frames:v", "1", str(png)], check=True)
    img = Image.open(png).convert("L")
    w, h = img.size
    crop = img.crop((int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h)))
    return crop.point(lambda p: 255 if p > 225 else 0).getbbox()


def test_overlay_default_is_larger_and_font_size_scales_both_styles(client, root, tmp_path):
    import lyric_video
    font = next((p for p in ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "C:/Windows/Fonts/msjh.ttc",
                             "C:/Windows/Fonts/msyh.ttc") if Path(p).is_file()), None)
    if not font:
        pytest.skip("no CJK font on this machine")
    ratio = lyric_video.line_ratio(font)
    lines = [(1.0, 2.0, "風吹過了小河")]

    def fs(w: int, h: int, style: str, size: str) -> int:
        row = next(x for x in lyric_video.ass_text(lines, "F", font, w, h, style, (255, 255, 255), size).splitlines()
                   if x.startswith("Style: Lyric,"))
        return int(row.split(",")[2])

    assert fs(1920, 1080, "overlay", "medium") == round(82 * ratio)
    assert fs(1920, 1080, "overlay", "medium") > round(54 * ratio)
    assert fs(608, 1080, "overlay", "medium") == round(44 * ratio)
    assert fs(608, 1080, "overlay", "medium") > round(29 * ratio)
    assert fs(1920, 1080, "plain", "medium") == round(92 * ratio)
    assert fs(1920, 1080, "overlay", "unknown") == fs(1920, 1080, "overlay", "medium")
    sizes = ("small", "medium", "large", "xlarge")
    assert [fs(1920, 1080, "overlay", k) for k in sizes] == sorted({fs(1920, 1080, "overlay", k) for k in sizes})
    assert [fs(1920, 1080, "plain", k) for k in sizes] == sorted({fs(1920, 1080, "plain", k) for k in sizes})

    # End-to-end render on overlay picture: small < medium (default) < xlarge, no side clipping on xlarge
    sid, sd = _song(client, root, video="640x360")
    heights = {}
    for label, payload in [("small", {"font_size": "small"}), ("medium", {}), ("xlarge", {"font_size": "xlarge"})]:
        _make(client, sid, style="overlay", **payload)
        rec = _rec(sd)
        assert rec["lyric_video"]["font_size"] == label
        video = sd / rec["video"]
        box = _white_box(video, 2.5, tmp_path, BOTTOM)
        assert box is not None
        heights[label] = box[3] - box[1]
        if label == "xlarge":
            assert _white(video, 2.5, tmp_path, (0.0, 0.0, 0.02, 1.0)) == 0
            assert _white(video, 2.5, tmp_path, (0.98, 0.0, 1.0, 1.0)) == 0
    assert heights["small"] < heights["medium"] < heights["xlarge"], heights
    assert heights["medium"] >= 72, heights

    # Survives use(on=False) -> use(on=True)
    assert client.post(f"/api/songs/{sid}/lyric-video/use", json={"on": False}).json()["active"] is False
    assert client.post(f"/api/songs/{sid}/lyric-video/use", json={"on": True}).json()["active"] is True
    assert _rec(sd)["lyric_video"]["font_size"] == "xlarge"

    # Backward compatibility: legacy info.json without font_size can still be switched off and back on
    info_path = sd / "lyricvideo" / "info.json"
    info = json.loads(info_path.read_text(encoding="utf-8"))
    info.pop("font_size", None)
    info_path.write_text(json.dumps(info), encoding="utf-8")
    assert client.post(f"/api/songs/{sid}/lyric-video/use", json={"on": False}).json()["active"] is False
    on = client.post(f"/api/songs/{sid}/lyric-video/use", json={"on": True})
    assert on.status_code == 200 and on.json()["active"] is True

    # i18n keys present in both zh-TW and en
    expected_keys = (
        "lv.font_size", "lv.font_size_small", "lv.font_size_medium", "lv.font_size_large",
        "lv.font_size_xlarge", "lv.font_size_hint", "err.lyricvideo_font_size",
    )
    for fname in ("i18n.zh-TW.js", "i18n.en.js"):
        txt = (REPO / "web" / "js" / fname).read_text(encoding="utf-8")
        for key in expected_keys:
            assert f'"{key}":' in txt, (fname, key)


def test_song_media_is_never_served_from_a_kept_copy(client):
    """A re-import or a remade lyric picture changes the file behind a /media path: no cached copy."""
    ctx = client.app.state.ctx
    sid = ctx.library().create("Cache")["song_id"]
    d = ctx.library().song_dir(sid)
    (d / "source").mkdir()
    (d / "source" / "video.mp4").write_bytes(b"\0" * 64)
    (d / "source" / "audio.wav").write_bytes(b"RIFF" + b"\0" * 64)
    for rel in ("source/video.mp4", "source/audio.wav"):
        for h in ({}, {"Range": "bytes=0-9"}):
            r = client.get(f"/media/{sid}/{rel}", headers=h)
            assert r.status_code in (200, 206) and r.headers["cache-control"] == "no-cache"
