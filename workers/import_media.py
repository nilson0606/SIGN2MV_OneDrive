"""Import a song: YouTube (audio + video up to 1080p) or a local audio/video file.

Input JSON:
  {"song_dir": "...", "mode": "youtube", "url": "https://..."}
  {"song_dir": "...", "mode": "file", "path": "<uploaded file>", "original_name": "x.mp4"}
  {"song_dir": "...", "mode": "youtube_video"}   only the picture of a YouTube song imported without one
  {"song_dir": "...", "mode": "stems", "files": [{"path": "<file>", "name": "a.wav", "role": "instrumental"|"lead"|"backing", "offset": 0.0}, ...], "fit": false}
                          the song as its tracks (伴奏 / 主唱 / 和聲), same length, mixed here
Output: writes <song_dir>/source/ and returns the "source" record for song.json.
  source/original.<ext>   the file as received (local import only)
  source/audio.wav        44.1 kHz stereo float32, used by every engine
  source/video.mp4|webm   video without audio, browser-playable (if any)
  source/instrumental.wav, vocals.wav, ...   (stems mode) the given tracks summed by role; audio.wav is their
                          mix and separation is never run: app/stems.py uses them as they are
"""
from __future__ import annotations

import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import protocol
from common import ffmpeg, probe, read_json, replace_retry, run, sha256_file, write_json, NO_WINDOW

MAX_SECONDS = 15 * 60
MAX_LOCAL_BYTES = 2 * 1024 ** 3
# tracks given as separate files must be the same length: exported from one project they are, give or
# take an encoder's padding (an mp3 adds up to ~50 ms). Within this the shorter one is padded with silence.
STEMS_LENGTH_TOLERANCE = 0.1


def normalize_youtube(url: str) -> tuple[str, str]:
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise ValueError("invalid_url")
    host = (parsed.hostname or "").lower()
    vid = ""
    if host == "youtu.be":
        vid = parsed.path.strip("/").split("/")[0]
    elif host in ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"):
        if parsed.path == "/watch":
            vid = parse_qs(parsed.query).get("v", [""])[0]
        elif parsed.path.startswith(("/shorts/", "/embed/", "/live/")):
            vid = parsed.path.split("/")[2]
    else:
        raise ValueError("not_youtube")
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid or ""):
        raise ValueError("invalid_youtube_id")
    return vid, f"https://www.youtube.com/watch?v={vid}"


def ipv6_ok(timeout: float = 2.0) -> bool:
    """Bounded IPv6 check (some networks hang on IPv6; then use IPv4 at once)."""
    result: "queue.Queue[bool]" = queue.Queue()
    deadline = time.monotonic() + timeout

    def probe6() -> None:
        try:
            for fam, kind, proto, _, addr in socket.getaddrinfo("www.youtube.com", 443, socket.AF_INET6, socket.SOCK_STREAM):
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                try:
                    with socket.socket(fam, kind, proto) as s:
                        s.settimeout(left)
                        s.connect(addr)
                    result.put(True)
                    return
                except OSError:
                    continue
        except OSError:
            pass
        result.put(False)

    threading.Thread(target=probe6, daemon=True).start()
    try:
        return result.get(timeout=timeout)
    except queue.Empty:
        return False


def is_network_failure(text: str) -> bool:
    low = text.lower()
    if re.search(r"\b(403|429)\b|sign in|private video|not available", low):
        return False
    return bool(re.search(r"timed? out|timeout|unreachable|no route to host|connection (refused|reset|aborted)|"
                          r"failed to establish|unable to resolve|getaddrinfo failed|name or service not known", low))


def ytdlp(args: list[str], family: str, stage: str, lo: float, hi: float) -> str:
    """Run yt-dlp; returns the end of what it said."""
    cmd = [sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-playlist", "--no-cache-dir",
           "--js-runtimes", "deno", "--socket-timeout", "20", "--retries", "3", "--newline",
           "--progress-template", "download:PCT %(progress._percent_str)s", f"--force-{family}"] + args
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    tail: list[str] = []
    assert proc.stdout is not None
    for line in proc.stdout:
        tail.append(line.rstrip())
        del tail[:-30]
        m = re.search(r"PCT\s+([\d.]+)%", line)
        if m:
            protocol.progress(lo + (hi - lo) * float(m.group(1)) / 100, stage, family.upper())
    rc = proc.wait(timeout=60)
    if rc:
        text = re.sub(r"https?://\S+", "[url]", "\n".join(tail[-12:]))
        raise RuntimeError(text)
    return "\n".join(tail)


def to_wav(src: Path, dst: Path) -> None:
    run([ffmpeg(), "-nostdin", "-y", "-v", "error", "-i", src, "-map", "0:a:0", "-vn",
         "-ar", "44100", "-ac", "2", "-c:a", "pcm_f32le", dst], timeout=1800)


def make_playable_video(src: Path, dest_dir: Path, info: dict, audio_wav: Path) -> Path | None:
    """video.mp4 = the video (max 1080p, browser-playable) + the song audio (AAC).

    The audio is muxed in so that the player's clock is the music itself; there is
    nothing to keep in sync. The lossless song audio stays in audio.wav.
    """
    v = info.get("video")
    if not v:
        return None
    out = dest_dir / "video.mp4"
    audio_args = ["-map", "1:a:0", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart"]
    codec = v.get("codec_name", "")
    height = int(v.get("height") or 0)
    if codec in ("h264", "vp9") and height <= 1080:
        try:
            run([ffmpeg(), "-nostdin", "-y", "-v", "error", "-i", src, "-i", audio_wav, "-map", "0:v:0",
                 "-c:v", "copy", *audio_args, out], timeout=1800)
            return out
        except RuntimeError:
            out.unlink(missing_ok=True)
    # Re-encode to H.264 (GPU encoder if present, else CPU), max 1080p.
    scale = "scale='min(1920,iw)':'min(1080,ih)':force_original_aspect_ratio=decrease,scale=trunc(iw/2)*2:trunc(ih/2)*2"
    for codec_args in (["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23"],
                       ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21"]):
        try:
            run([ffmpeg(), "-nostdin", "-y", "-v", "error", "-i", src, "-i", audio_wav, "-map", "0:v:0",
                 "-vf", scale, *codec_args, "-pix_fmt", "yuv420p", *audio_args, out], timeout=3600)
            return out
        except RuntimeError:
            out.unlink(missing_ok=True)
    return None


def import_youtube(song_dir: Path, url: str) -> dict:
    vid, clean = normalize_youtube(url)
    src = song_dir / "source"
    work = song_dir / "source.importing"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    protocol.progress(1, "network", "")
    family = "ipv6" if ipv6_ok() else "ipv4"
    common = ["--match-filter", f"duration <= {MAX_SECONDS} & !is_live & !is_upcoming", "--write-info-json"]

    def attempt(fam: str) -> None:
        said = ytdlp(common + ["-f", "bestaudio/best", "-o", str(work / "audio_dl.%(ext)s"), clean], fam, "download_audio", 2, 45)
        if "does not pass filter" in said:   # yt-dlp skips it and ends without an error
            raise ValueError("youtube_too_long")
        try:
            ytdlp(["--match-filter", f"duration <= {MAX_SECONDS} & !is_live", "-f", VIDEO_FORMAT,
                   "-o", str(work / "video_dl.%(ext)s"), clean], fam, "download_video", 45, 85)
        except RuntimeError as exc:  # video is optional: audio-only songs still work
            protocol.log(f"video download failed: {exc}")

    try:
        attempt(family)
    except RuntimeError as exc:
        if family == "ipv6" and is_network_failure(str(exc)):
            for f in work.glob("*"):
                f.unlink()
            attempt("ipv4")
        else:
            raise
    audio_dl = next((p for p in work.glob("audio_dl.*") if p.suffix not in (".json", ".part")), None)
    if audio_dl is None:
        raise RuntimeError("no audio file was downloaded")
    info_json = next(work.glob("audio_dl*.info.json"), None)
    meta = json.loads(info_json.read_text(encoding="utf-8")) if info_json else {}
    protocol.progress(86, "convert", "")
    to_wav(audio_dl, work / "audio.wav")
    video_dl = next((p for p in work.glob("video_dl.*") if p.suffix not in (".json", ".part")), None)
    video = None
    if video_dl:
        protocol.progress(92, "video", "")
        video = make_playable_video(video_dl, work, probe(video_dl), work / "audio.wav")
        video_dl.unlink(missing_ok=True)
    audio_dl.unlink(missing_ok=True)
    for j in work.glob("*.info.json"):
        j.unlink()
    record = finish(song_dir, work, {
        "source_hash": "yt:" + vid,
        "type": "youtube", "url": clean, "video_id": vid,
        "youtube_title": str(meta.get("title") or "")[:300],
        "uploader": str(meta.get("uploader") or "")[:200],
        "original": None,
        # the audio arrived and the picture did not: the page says so and offers to fetch it again
        **({} if video else {"video_missing": True}),
    }, video)
    return record


VIDEO_FORMAT = "bv*[height<=1080][vcodec^=avc1]/bv*[height<=1080][vcodec^=vp09]/bv*[height<=1080]"


def fetch_youtube_video(song_dir: Path) -> dict:
    """Fetch only the picture of a YouTube song that was imported without one (the download had failed)
    and put it beside the audio it already has. source/audio.wav is not touched, so everything made from
    the song stays valid. While the lyric picture is the song's picture, the fetched one becomes its
    remembered original."""
    src = song_dir / "source"
    rec = read_json(src / "source.json")
    if not isinstance(rec, dict) or rec.get("type") != "youtube" or not rec.get("audio"):
        raise ValueError("video_fetch_not_youtube")
    lyric_on = isinstance(rec.get("lyric_video"), dict)
    have = (rec.get("video_original") or {}).get("video") if lyric_on else rec.get("video")
    if have and (song_dir / have).is_file():
        raise ValueError("video_fetch_has_video")
    _vid, clean = normalize_youtube(str(rec.get("url") or ""))
    audio = song_dir / rec["audio"]
    work = src / "video.fetching"   # inside source/: a leftover does not count as something made from the song
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        protocol.progress(1, "network", "")
        family = "ipv6" if ipv6_ok() else "ipv4"

        def attempt(fam: str) -> None:
            ytdlp(["--match-filter", f"duration <= {MAX_SECONDS} & !is_live", "-f", VIDEO_FORMAT,
                   "-o", str(work / "video_dl.%(ext)s"), clean], fam, "download_video", 2, 85)

        try:
            attempt(family)
        except RuntimeError as exc:
            if family == "ipv6" and is_network_failure(str(exc)):
                for f in work.glob("*"):
                    f.unlink()
                attempt("ipv4")
            else:
                raise
        video_dl = next((p for p in work.glob("video_dl.*") if p.suffix not in (".json", ".part")), None)
        if video_dl is None:
            raise RuntimeError("no video file was downloaded")
        protocol.progress(88, "video", "")
        video = make_playable_video(video_dl, work, probe(video_dl), audio)
        if video is None:
            raise RuntimeError("the downloaded video could not be made playable")
        vinfo = probe(video).get("video") or {}
        size = [vinfo.get("width"), vinfo.get("height")]
        # the song may have changed underneath (the job keeps it busy; this is the last check)
        now = read_json(src / "source.json")
        if not isinstance(now, dict) or now.get("source_hash") != rec.get("source_hash"):
            raise ValueError("video_fetch_source_changed")
        replace_retry(video, src / "video.mp4")
        if isinstance(now.get("lyric_video"), dict):
            now["video_original"] = {"video": "source/video.mp4", "video_size": size}
        else:
            now["video"], now["video_size"] = "source/video.mp4", size
        now.pop("video_missing", None)
        now["video_fetched_at"] = time.time()
        write_json(src / "source.json", now)
        return now
    finally:
        shutil.rmtree(work, ignore_errors=True)


def import_file(song_dir: Path, path: Path, original_name: str) -> dict:
    if not path.is_file():
        raise ValueError("upload_missing")
    if path.stat().st_size > MAX_LOCAL_BYTES:
        raise ValueError("file_too_large")
    info = probe(path)
    if not info["audio"]:
        raise ValueError("no_audio_stream")
    if info["duration"] <= 0 or info["duration"] > MAX_SECONDS + 1:
        raise ValueError("too_long")
    work = song_dir / "source.importing"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    ext = (Path(original_name).suffix or path.suffix or ".bin").lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,5}", ext):
        ext = ".bin"
    original = work / f"original{ext}"
    shutil.move(str(path), original)
    protocol.progress(10, "hash", "")
    digest = sha256_file(original)
    protocol.progress(30, "convert", "")
    to_wav(original, work / "audio.wav")
    video = None
    if info["video"]:
        protocol.progress(60, "video", "")
        video = make_playable_video(original, work, info, work / "audio.wav")
    record = finish(song_dir, work, {
        "source_hash": "sha256:" + digest,
        "type": "video" if video else "audio",
        "original": f"source/{original.name}",
        "original_name": original_name[:260],
    }, video)
    return record


def _clock(seconds: float) -> str:
    m, sec = divmod(max(0.0, seconds), 60)
    return f"{int(m)}:{sec:05.2f}"


def check_stem(path: Path) -> None:
    if not path.is_file():
        raise ValueError("upload_missing")
    if path.stat().st_size > MAX_LOCAL_BYTES:
        raise ValueError("file_too_large")
    info = probe(path)
    if not info["audio"]:
        raise ValueError("no_audio_stream")
    if info["duration"] <= 0 or info["duration"] > MAX_SECONDS + 1:
        raise ValueError("too_long")


STEM_ROLES = ("instrumental", "lead", "backing")   # 伴奏 / 主唱 / 和聲
ROLE_ZH = {"instrumental": "伴奏", "lead": "主唱", "backing": "和聲"}
MAX_STEM_FILES = 16


class StemsMismatch(Exception):
    """The files are not the same length (message: every file's length)."""


def import_stems(song_dir: Path, items: list[dict], fit_to_music: bool = False) -> dict:
    """A song given as its tracks: any number of files, each 伴奏 (instrumental), 主唱 (lead) or 和聲
    (backing vocals). They must all be the same length; each role's files are summed and everything is
    mixed into audio.wav. Separation is never run on such a song (app/stems.plan uses these files):
      source/instrumental_<id>.wav  all 伴奏
      source/vocals_<id>.wav        all 主唱 + 和聲
      source/lead_<id>.wav          all 主唱 (only when 和聲 was given too; else the vocals are the lead)
      source/backing_<id>.wav       all 和聲 (only when given)
      source/silence.wav            silence of the same length (what a missing part, e.g. no 和聲, stands for)
    items: [{"path", "name", "role", "offset"?}]. fit_to_music: lengths may differ; the song is as long as
    the music and the vocals are padded or cut at the end (the page asks first)."""
    import numpy as np
    import soundfile as sf
    try:
        return _import_stems(song_dir, items, fit_to_music, np, sf)
    finally:   # the uploads in tmp/ are only inputs: never left behind, whatever happened
        for it in items:
            Path(it["path"]).unlink(missing_ok=True)


def _import_stems(song_dir: Path, items: list[dict], fit_to_music: bool, np, sf) -> dict:
    if not items or len(items) > MAX_STEM_FILES:
        raise ValueError("stems_count")
    roles = [it.get("role") for it in items]
    if any(r not in STEM_ROLES for r in roles):
        raise ValueError("stems_role")
    if not ({"lead", "backing"} & set(roles)):   # vocals only is fine: the music is then silence
        raise ValueError("stems_need_vocal")
    for it in items:
        check_stem(Path(it["path"]))
    work = song_dir / "source.importing"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    tmp = work / "tracks"
    tmp.mkdir()
    import hashlib
    h = hashlib.sha256()
    arrays: list = []
    for i, it in enumerate(items):
        protocol.progress(5 + 55 * i / len(items), "convert", it.get("name", ""))
        # the offset is part of what the song sounds like: another one is another source
        moved = f"@{round(float(it.get('offset') or 0), 3)}" if it.get("offset") else ""
        h.update(f"{it['role']}:{sha256_file(Path(it['path']))}{moved};".encode())
        wav = tmp / f"{i:02d}.wav"
        to_wav(Path(it["path"]), wav)
        x, sr = sf.read(str(wav), dtype="float32", always_2d=True)
        wav.unlink()
        # offset (s): + = later (silence in front), - = earlier (the start is cut); set on the page by hand or
        # by its auto-align (onset envelopes cross-correlated)
        shift = int(round(float(it.get("offset") or 0) * 44100))
        if shift > 0:
            x = np.concatenate([np.zeros((shift, x.shape[1]), dtype=x.dtype), x])
        elif shift < 0:
            x = x[-shift:]
        arrays.append(x)
    shutil.rmtree(tmp, ignore_errors=True)
    lengths = [x.shape[0] / 44100 for x in arrays]
    for it, sec in zip(items, lengths):
        protocol.log(f"stems: {it['role']} {it.get('name', '')} {sec:.3f}s")
    fit = bool(fit_to_music)
    if not fit and max(lengths) - min(lengths) > STEMS_LENGTH_TOLERANCE:
        raise StemsMismatch("；".join(f"{ROLE_ZH[it['role']]} {it.get('name', '')} {_clock(sec)}"
                                     for it, sec in zip(items, lengths))
                            + f"（最長和最短相差 {max(lengths) - min(lengths):.2f} 秒）")
    protocol.progress(65, "mix", "")
    # the song is as long as the music when fitting to it (vocals padded with silence or cut at the end),
    # else as the longest file (all within the tolerance)
    has_music = "instrumental" in roles
    n = (max(x.shape[0] for it, x in zip(items, arrays) if it["role"] == "instrumental") if fit and has_music
         else max(x.shape[0] for x in arrays))
    sums: dict[str, Any] = {}
    for it, x in zip(items, arrays):
        if x.shape[0] < n:
            x = np.pad(x, ((0, n - x.shape[0]), (0, 0)))
        elif x.shape[0] > n:
            x = x[:n]
        sums[it["role"]] = x if it["role"] not in sums else sums[it["role"]] + x
    arrays.clear()
    # Every import has file names of its own. What is made from a track (key copies, converted vocals) is kept
    # under a name worked out from the track's path: with fixed names a re-import with another vocal file
    # went on using what had been made from the old one.
    if fit:
        h.update(b"fit;")
    mark = h.hexdigest()[:8]
    part = {k: f"{k}_{mark}.wav" for k in ("instrumental", "vocals", "lead", "backing")}
    given = {"instrumental": f"source/{part['instrumental']}", "vocals": f"source/{part['vocals']}",
             "silence": "source/silence.wav"}
    if has_music:
        sf.write(str(work / part["instrumental"]), sums["instrumental"], 44100, subtype="FLOAT")
    else:   # vocals only: the music is the silence file (an AI cover of it is vocals only)
        given["instrumental"] = "source/silence.wav"
    lead, backing = sums.get("lead"), sums.get("backing")
    vocals = lead + backing if lead is not None and backing is not None else (lead if lead is not None else backing)
    sf.write(str(work / part["vocals"]), vocals, 44100, subtype="FLOAT")
    if lead is not None and backing is not None:
        sf.write(str(work / part["lead"]), lead, 44100, subtype="FLOAT")
        given["lead"] = f"source/{part['lead']}"
    if backing is not None:
        sf.write(str(work / part["backing"]), backing, 44100, subtype="FLOAT")
        given["backing"] = f"source/{part['backing']}"
    sf.write(str(work / "silence.wav"), np.zeros((n, 2), dtype="int16"), 44100, subtype="PCM_16")
    sf.write(str(work / "audio.wav"), sums["instrumental"] + vocals if has_music else vocals, 44100, subtype="FLOAT")
    sums.clear()
    return finish(song_dir, work, {
        "source_hash": "stems:" + h.hexdigest(),
        "type": "stems",
        "original": None,
        "original_name": " + ".join(it.get("name", "") for it in items)[:260],
        "stems_provided": given,
        "stems_files": [{"name": str(it.get("name", ""))[:260], "role": it["role"], "length": round(sec, 3),
                         **({"offset": round(float(it["offset"]), 3)} if it.get("offset") else {})}
                        for it, sec in zip(items, lengths)],
        **({"stems_fit_to_music": True} if fit else {}),
        **({} if has_music else {"vocals_only": True}),
    }, None)


def finish(song_dir: Path, work: Path, record: dict, video: Path | None) -> dict:
    audio = work / "audio.wav"
    info = probe(audio)
    if info["duration"] <= 0:
        raise RuntimeError("converted audio is empty")
    record.update({
        "audio": "source/audio.wav",
        "video": f"source/{video.name}" if video else None,
        "duration": round(info["duration"], 3),
        "imported_at": time.time(),
    })
    if video:
        vinfo = probe(video).get("video") or {}
        record["video_size"] = [vinfo.get("width"), vinfo.get("height")]
    record["schema_version"] = 1
    write_json(work / "source.json", record)
    commit_source(song_dir, work)
    return record


def old_sources(song_dir: Path) -> list[Path]:
    """Old sources set aside by re-imports: source.old, or source.old.<id> when a leftover source.old could
    not be removed (Windows: OneDrive or an indexer holding it; moving onto it then fails with WinError 5).
    Newest first."""
    found = [p for p in song_dir.glob("source.old*") if p.is_dir()]
    return sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)


def recover_source(song_dir: Path) -> None:
    """An earlier re-import stopped between moving the old source aside and putting the new one in place:
    put the old one back (if the new one did arrive, the old copies are only left over)."""
    target = song_dir / "source"
    olds = old_sources(song_dir)
    if olds and not target.exists():
        best = next((p for p in olds if (p / "source.json").is_file()), olds[0])
        replace_retry(best, target)
        olds.remove(best)
    for p in olds:
        shutil.rmtree(p, ignore_errors=True)


def commit_source(song_dir: Path, work: Path) -> None:
    """Put the new source in place. The old one is only deleted once the new one is there; if putting it in
    place fails, the old one is put back (re-importing used to delete it first, so a failure lost the song's
    audio). Moves wait for Windows locks (a player still reading the audio, OneDrive syncing the files just
    written); a leftover source.old that cannot be removed is stepped around, not moved onto."""
    target = song_dir / "source"
    recover_source(song_dir)
    old = song_dir / "source.old"
    if old.exists():
        old = song_dir / f"source.old.{uuid.uuid4().hex[:8]}"
    if target.exists():
        replace_retry(target, old, attempts=60)
    try:
        replace_retry(work, target, attempts=60)
    except BaseException:
        if old.is_dir() and not target.exists():
            replace_retry(old, target, attempts=60)
        raise
    for p in old_sources(song_dir):
        shutil.rmtree(p, ignore_errors=True)


def main() -> None:
    data = protocol.read_input()
    song_dir = Path(data["song_dir"])
    try:
        recover_source(song_dir)
        if data.get("mode") == "youtube":
            record = import_youtube(song_dir, data.get("url", ""))
        elif data.get("mode") == "youtube_video":
            record = fetch_youtube_video(song_dir)
        elif data.get("mode") == "stems":
            record = import_stems(song_dir, list(data.get("files") or []), bool(data.get("fit")))
        else:
            record = import_file(song_dir, Path(data["path"]), data.get("original_name", "file"))
    except StemsMismatch as exc:
        shutil.rmtree(song_dir / "source.importing", ignore_errors=True)
        protocol.fail("stems_length_mismatch", str(exc))
    except ValueError as exc:
        shutil.rmtree(song_dir / "source.importing", ignore_errors=True)
        protocol.fail(str(exc))
    except Exception as exc:  # noqa: BLE001
        shutil.rmtree(song_dir / "source.importing", ignore_errors=True)
        protocol.fail("video_fetch_failed" if data.get("mode") == "youtube_video" else "import_failed", str(exc)[-1500:])
    protocol.progress(100, "done", "")
    protocol.result(record)


if __name__ == "__main__":
    main()
