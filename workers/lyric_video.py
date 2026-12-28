"""Lyric picture for a library song: the song's own audio with the pasted lyrics as subtitles.

For songs whose picture has no lyrics (or that have no picture at all), so that sing & record shows
the words. Only the picture is new: source/audio.wav is not touched, so stems, key versions, covers
and takes stay valid.

Input: {"song_dir": "<abs>", "style": "plain"|"overlay", "lines": [{"start", "end", "text"}],
        "lead": seconds a line shows before it is sung, "font": "<abs font file>", "title": str,
        "title_color": "#RRGGBB", "line_color": "#RRGGBB", "font_size": "small"|"medium"|"large"|"xlarge",
        "source_hash": str}
Two pictures:
- "plain": a dark 1920x1080 card with the title at the top left, the line in the middle, 10 fps; the audio is
  encoded from source/audio.wav (AAC 192k, as the import does for a song with a picture).
- "overlay": the song's original picture with the line along the bottom, same frame rate; the audio
  stream of the original picture file is copied (bit-identical to what was played before). A picture
  smaller than 1920x1080 is first enlarged to fit it (aspect kept, square pixels), so the lines are drawn
  sharp: the words were blurred along with a 320x240 picture when the player enlarged both.
Output: <song_dir>/lyricvideo/v_<id>.mp4 + info.json, then source/source.json points "video" at it
and remembers the original picture in "video_original" (nothing of the original is changed or removed).
"""
from __future__ import annotations

import os
import re
import shutil
import time
import uuid
from pathlib import Path

import protocol
from common import probe, read_json, replace_retry, write_json
from mv_quick import ENCODERS, GPU_LABELS, font_family, run_ffmpeg
from sub_wrap import line_ratio, wrap

MIN_SHOW_S = 0.3
PLAIN_SIZE = (1920, 1080)
PLAIN_FPS = 10       # one still line at a time: more frames only cost encoding time
KEYFRAME_S = 2       # a keyframe every 2 s, so that jumping around in sing & record is quick
HD_BOX = (1920, 1080)   # [2026-12-05] the lines over a small picture are drawn at this size, not the picture's
OVERLAY_EM_H = 0.076     # default overlay subtitle height fraction (82 px at 1080p, was 54 px / 0.05)
OVERLAY_EM_W = 0.072     # portrait cap (44 px at 608x1080, was 29 px / 0.048)
FONT_SIZE_SCALES = {"small": 0.8, "medium": 1.0, "large": 1.2, "xlarge": 1.4}
FONT_SIZE_DEFAULT = "medium"
RECORD_KEYS = ("file", "style", "lead", "lines", "title_color", "line_color", "font_size", "made_at")   # kept in source.json
TITLE_SIZE = 72         # [2026-12-07] the title of the lyrics-only picture (was 44; the lines are 92)
TITLE_COLOR = "#94A3B8"   # the colours used when none is chosen (the look before they could be chosen)
LINE_COLOR = "#FFFFFF"


def font_size_key(value: object) -> str:
    """One of FONT_SIZE_SCALES keys; FONT_SIZE_DEFAULT when missing or unknown."""
    return value if isinstance(value, str) and value in FONT_SIZE_SCALES else FONT_SIZE_DEFAULT


def rgb(text: object, default: str) -> tuple[int, int, int]:
    """A colour written as #RRGGBB, as (r, g, b); `default` when `text` is not one."""
    value = text if isinstance(text, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", text) else default
    return int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16)


def hex_color(c: tuple[int, int, int]) -> str:
    return "#%02X%02X%02X" % c


def shown_lines(lines: list, lead: float) -> list[tuple[float, float, str]]:
    """When each line is on screen: `lead` seconds before it is sung until its end, never into the
    next line's time (the next line also comes early)."""
    rows = []
    for x in sorted(lines, key=lambda v: float(v["start"])):
        text = str(x.get("text") or "").strip()
        if text:
            rows.append([max(0.0, float(x["start"]) - lead), float(x["end"]), text])
    for a, b in zip(rows, rows[1:]):
        a[1] = min(a[1], b[0])
    out = []
    for n, (st, en, tx) in enumerate(rows):
        en = max(en, st + MIN_SHOW_S)
        if n + 1 < len(rows) and rows[n + 1][0] > st:     # [2026-11-16] the shortest time too stops where the next line comes
            en = min(en, rows[n + 1][0])                  # (two lines 0.2 s apart stood on top of each other)
        out.append((st, en, tx))
    return out


def ass_text(lines: list[tuple[float, float, str]], family: str, font_path: str, w: int, h: int, style: str,
             color: tuple[int, int, int] = (255, 255, 255), font_size: str = FONT_SIZE_DEFAULT) -> str:
    def ts(sec: float) -> str:
        return f"{int(sec // 3600)}:{int(sec % 3600 // 60):02d}:{sec % 60:05.2f}"

    scale = FONT_SIZE_SCALES[font_size_key(font_size)]
    if style == "plain":
        em, align, margin_v, max_w = max(12, round(h * 0.085 * scale)), 5, 0, int(w * 0.84)
    else:
        em, align, margin_v, max_w = max(12, round(min(h * OVERLAY_EM_H, w * OVERLAY_EM_W) * scale)), 2, round(h * 0.06), int(w * 0.9)
    ratio = line_ratio(font_path)
    outline, shadow = round(em * 0.09, 1), round(em * 0.04, 1)
    side = int((w - max_w) / 2)
    primary = "&H00%02X%02X%02X" % (color[2], color[1], color[0])    # ASS colours are &HAABBGGRR
    head = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {w}", f"PlayResY: {h}", "WrapStyle: 2",
            "ScaledBorderAndShadow: yes", "",
            "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
            "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
            "MarginR, MarginV, Encoding",
            f"Style: Lyric,{family.replace(',', ' ')},{round(em * ratio)},{primary},&H000000FF,&H000F172A,&H80000000,"
            f"-1,0,0,0,100,100,1,0,1,{outline},{shadow},{align},{side},{side},{margin_v},1",
            "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    body = []
    for st, en, text in lines:
        clean = text.replace("{", "").replace("}", "").replace("\\", "").replace("\n", " ")
        rows, used = wrap(clean, font_path, em, max_w)
        body.append(f"Dialogue: 0,{ts(st)},{ts(en)},Lyric,,0,0,0,,"
                    + (f"{{\\fs{round(used * ratio)}}}" if used != em else "") + "\\N".join(rows))
    return "\n".join(head + body) + "\n"


def plain_background(path: Path, font_path: str, title: str, color: tuple[int, int, int] = (148, 163, 184)) -> None:
    from PIL import Image, ImageDraw, ImageFont
    w, h = PLAIN_SIZE
    img = Image.new("RGB", (w, h))
    draw = ImageDraw.Draw(img)
    top_c, mid_c, bot_c = (15, 23, 42), (20, 45, 60), (45, 25, 45)
    for y in range(h):
        ratio = y / h
        a, b, f = (top_c, mid_c, ratio / 0.6) if ratio < 0.6 else (mid_c, bot_c, (ratio - 0.6) / 0.4)
        draw.line([(0, y), (w, y)], fill=tuple(int(a[i] + (b[i] - a[i]) * f) for i in range(3)))
    if title:
        size = TITLE_SIZE
        font = ImageFont.truetype(font_path, size)
        while font.getlength(title) > w - 240 and size > 24:
            size -= 4
            font = ImageFont.truetype(font_path, size)
        draw.text((120, 84), title, font=font, fill=color)
    img.save(path)


def _sar(text: object) -> float:
    """ffprobe's sample_aspect_ratio ("32:27") as a number; 1 when it says nothing usable."""
    try:
        num, _, den = str(text or "").partition(":")
        value = float(num) / float(den)
    except (ValueError, ZeroDivisionError):
        return 1.0
    return value if 0.2 <= value <= 5 else 1.0


def overlay_size(w: int, h: int, sar: float = 1.0) -> tuple[int, int]:
    """Size of the picture with lines: the original as it is shown (square pixels), enlarged to fit
    HD_BOX when it is smaller. A picture that already fills the box keeps its size."""
    shown_w = w * sar
    f = max(1.0, min(HD_BOX[0] / shown_w, HD_BOX[1] / h))
    return max(2, round(shown_w * f / 2) * 2), max(2, round(h * f / 2) * 2)


def _fps(rate: object) -> float:
    """ffprobe's r_frame_rate ("30000/1001") as a number; 30 when it says nothing usable."""
    try:
        num, _, den = str(rate or "").partition("/")
        value = float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        return 30.0
    return value if 1 <= value <= 120 else 30.0


def encode(inputs: list, graph: str, tail: list, work: Path, seconds: float) -> tuple[str, list[str]]:
    """Graphics card encoders first, then the CPU (same order and settings as the quick MV)."""
    order = list(ENCODERS) if not os.environ.get("SIGN2MV_FORCE_CPU") else ["libx264"]
    gpu_errors: list[str] = []
    err = ""
    for enc in order:
        args = ["-hide_banner", "-loglevel", "error", "-nostdin", "-y", *inputs, "-filter_complex", graph,
                "-map", "[v]", *tail, *ENCODERS[enc], "-movflags", "+faststart", "-progress", "pipe:1", "result.mp4"]
        rc, err = run_ffmpeg(args, work, seconds, 3, 96)
        if rc == 0 and (work / "result.mp4").is_file():
            return enc, gpu_errors
        (work / "result.mp4").unlink(missing_ok=True)
        protocol.log(f"{enc} failed, trying the next encoder: {err[-300:]}")
        if enc in GPU_LABELS:
            gpu_errors.append(f"{GPU_LABELS[enc]}: {err.strip()[-200:]}")
            nxt = order[order.index(enc) + 1] if order.index(enc) + 1 < len(order) else ""
            protocol.progress(3, "encode", f"{GPU_LABELS[enc]} 顯示卡編碼失敗，改用 "
                              + (f"{GPU_LABELS[nxt]} 顯示卡" if nxt in GPU_LABELS else "CPU 編碼，會比較慢"))
    protocol.fail("lyricvideo_failed", err)
    raise SystemExit(1)


def main() -> None:
    data = protocol.read_input()
    song_dir = Path(data["song_dir"])
    out_dir = song_dir / "lyricvideo"
    work = out_dir / f"work{os.getpid()}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    started = time.time()
    try:
        protocol.progress(0, "quickmv_prepare", "")
        src_json = song_dir / "source" / "source.json"
        rec = read_json(src_json)
        if not isinstance(rec, dict) or not rec.get("audio"):
            protocol.fail("song_has_no_audio", "")
        audio = song_dir / rec["audio"]
        active = isinstance(rec.get("lyric_video"), dict)
        orig = (rec.get("video_original") or {}) if active else {"video": rec.get("video"), "video_size": rec.get("video_size")}
        picture = song_dir / orig["video"] if orig.get("video") else None
        style = "overlay" if data.get("style") == "overlay" else "plain"
        if style == "overlay" and not (picture and picture.is_file()):
            protocol.fail("lyricvideo_no_picture", "")
        lead = max(0.0, min(3.0, float(data.get("lead") or 0)))
        title_c, line_c = rgb(data.get("title_color"), TITLE_COLOR), rgb(data.get("line_color"), LINE_COLOR)
        font_size = font_size_key(data.get("font_size"))
        lines = shown_lines([x for x in (data.get("lines") or []) if isinstance(x, dict)], lead)
        if not lines:
            protocol.fail("lyricvideo_lines", "")
        font = Path(data.get("font") or "")
        if not font.is_file():
            protocol.fail("quickmv_font_missing", str(font))
        shutil.copyfile(font, work / "font.ttc")
        family = font_family(str(work / "font.ttc"))

        if style == "overlay":
            info = probe(picture)
            v = info.get("video") or {}
            w, h, seconds = int(v.get("width") or 0), int(v.get("height") or 0), float(info.get("duration") or 0)
            if w < 16 or h < 16 or seconds <= 0:
                protocol.fail("lyricvideo_no_picture", f"{w}x{h} {seconds}s")
            inputs = ["-i", str(picture)]
            sar = _sar(v.get("sample_aspect_ratio"))
            ow, oh = overlay_size(w, h, sar)
            if sar == 1.0 and ow - w in (0, -1) and oh - h in (0, -1):   # big enough: drawn at its own size, as before
                graph = "[0:v]subtitles=filename=lyrics.ass:fontsdir=.,scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p[v]"
            else:
                graph = (f"[0:v]scale={ow}:{oh}:flags=lanczos,setsar=1,"
                         "subtitles=filename=lyrics.ass:fontsdir=.,format=yuv420p[v]")
                w, h = ow, oh
            fps = _fps(v.get("r_frame_rate"))
            if info.get("audio"):
                tail = ["-map", "0:a:0", "-c:a", "copy"]
            else:   # a picture file without sound (not made by the import): use the song audio
                inputs += ["-i", str(audio)]
                tail = ["-map", "1:a:0", "-c:a", "aac", "-b:a", "192k", "-shortest"]
        else:
            w, h = PLAIN_SIZE
            seconds = float(probe(audio).get("duration") or 0)
            if seconds <= 0:
                protocol.fail("song_has_no_audio", "")
            plain_background(work / "background.png", str(work / "font.ttc"), str(data.get("title") or ""), title_c)
            inputs = ["-framerate", str(PLAIN_FPS), "-i", "background.png", "-i", str(audio)]
            graph = "[0:v]loop=loop=-1:size=1,subtitles=filename=lyrics.ass:fontsdir=.,format=yuv420p[v]"
            tail = ["-map", "1:a:0", "-t", f"{seconds:.3f}", "-r", str(PLAIN_FPS), "-c:a", "aac", "-b:a", "192k"]
            fps = float(PLAIN_FPS)
        tail += ["-g", str(max(2, round(fps * KEYFRAME_S)))]
        (work / "lyrics.ass").write_text(ass_text(lines, family, str(work / "font.ttc"), w, h, style, line_c, font_size), encoding="utf-8")

        protocol.progress(3, "quickmv_render", "")
        used, gpu_errors = encode(inputs, graph, tail, work, seconds)
        made = probe(work / "result.mp4")
        mv, ma = made.get("video") or {}, made.get("audio")
        if not mv or not ma or abs(float(made.get("duration") or 0) - seconds) > 1.5:
            protocol.fail("lyricvideo_failed", f"result: video={bool(mv)} audio={bool(ma)} "
                          f"{made.get('duration')}s, expected {seconds:.2f}s")

        protocol.progress(98, "save", "")
        # the song may not have changed underneath (the job keeps the song busy; this is the last check)
        now = read_json(src_json)
        if not isinstance(now, dict) or now.get("source_hash") != rec.get("source_hash") or now.get("audio") != rec.get("audio"):
            protocol.fail("lyricvideo_source_changed", "")
        name = f"v_{uuid.uuid4().hex[:10]}.mp4"
        replace_retry(work / "result.mp4", out_dir / name)
        rel = f"lyricvideo/{name}"
        size = [int(mv.get("width") or w), int(mv.get("height") or h)]
        info_out = {"schema_version": 1, "file": rel, "style": style, "lead": round(lead, 2), "lines": len(lines),
                    "title_color": hex_color(title_c), "line_color": hex_color(line_c), "font_size": font_size,
                    "video_size": size, "duration": round(float(made.get("duration") or seconds), 2),
                    "bytes": (out_dir / name).stat().st_size, "encoder": used,
                    **({"gpu_error": " | ".join(gpu_errors)} if gpu_errors and used == "libx264" else {}),
                    "source_hash": rec.get("source_hash"), "render_s": round(time.time() - started, 1),
                    "made_at": time.time()}
        write_json(out_dir / "info.json", info_out)
        if not active:
            now["video_original"] = {"video": now.get("video"), "video_size": now.get("video_size")}
        now["video"], now["video_size"] = rel, size
        now["lyric_video"] = {k: info_out[k] for k in RECORD_KEYS}
        write_json(src_json, now)
        for old in out_dir.glob("v_*.mp4"):   # earlier lyric pictures of this song (a player may still hold one)
            if old.name != name:
                try:
                    old.unlink()
                except OSError:
                    pass
        shutil.rmtree(work, ignore_errors=True)
        protocol.progress(100, "done", "")
        protocol.result(info_out)
    except SystemExit:
        shutil.rmtree(work, ignore_errors=True)
        raise
    except Exception as exc:  # noqa: BLE001
        shutil.rmtree(work, ignore_errors=True)
        protocol.fail("lyricvideo_failed", f"{type(exc).__name__}: {exc}")


if __name__ == "__main__":
    main()
