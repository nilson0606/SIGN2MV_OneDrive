"""Sing & record workspace backend.

The sing & record page is the proven sign_record front end (web/sing/). This
module provides the local-helper API that page expects, under /sr, backed by
the SIGN2MV song library, separation cache and job queue:

  /sr/session, /sr/health, /sr/busy, /sr/playback-trace
  /sr/local-media[/<videoId>]          songs of the library as playable media
  /sr/library/location                 always the SIGN2MV library
  /sr/library, /sr/library/<cacheId>[/reference|vocals|accompaniment|lead|backing|masks]
  /sr/jobs, /sr/jobs/<id>[/reference]  "prepare song" = stems + melody reference (+ key)
  /sr/recordings...                    recording archive (WAV/WebM + metadata)
  /sr/microphone/...                   native (WASAPI) capture, see native_mic.py
  /sr/diagnostics...                   optional recording diagnostics
Song ids map to sign_record media ids "local_<64 hex>" (sha256 of the song id).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import threading
import time
import uuid
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.concurrency import run_in_threadpool

from .settings import replace_json

from . import stems as stems_mod
from .context import Context
from .sing_live import LivePitch

TOKEN = secrets.token_hex(32)
FEATURES = ['local-media', 'local-audio', 'library', 'stem-preview', 'library-location', 'separation-progress',
            'rebuild-song', 'lead-vocals', 'separation-models', 'score-masks', 'pitch-methods',
            'residual-separation', 'mel-roformer', 'recording-mp3', 'recording-library', 'recording-raw-mime',
            'recording-patch',
            'playback-trace', 'native-microphone', 'native-speaker-output', 'song-key-versions',
            'open-mic-permissions']
SEP_MODELS = {"demucs": "demucs", "bs-roformer": "bs_roformer", "mel-roformer": "mel_roformer"}
CACHE_RE = re.compile(r"^(local_[a-f0-9]{64})_(0|15|30|60)(_lead)?(?:_(bs-roformer|mel-roformer))?(_rmvpe)?(_residual)?_v1"
                      r"(?:_key_([mp])([1-9]|1[0-2])(_[tf])?)?$")
REC_ID = re.compile(r"^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$")
MAX_AUDIO = 384 * 1024 * 1024
MAX_META = 16 * 1024 * 1024


def video_id_for(song_id: str) -> str:
    return "local_" + hashlib.sha256(("sign2mv:" + song_id).encode()).hexdigest()


def cache_key(video_id: str, seconds: int, vocal_mode: str, model: str, pitch: str, method: str, shift: int = 0,
              formant: bool = False, legacy: bool = False) -> str:
    """legacy: a "keep the singer's timbre" version made with the older R2 engine (suffix _f, 2026-11-07);
    recordings made on it still need it, so it can be loaded but is never made again (new ones are _t)."""
    key = (f"{video_id}_{seconds}{'_lead' if vocal_mode == 'lead' else ''}"
           f"{'_' + model if model != 'demucs' else ''}{'_rmvpe' if pitch == 'rmvpe' else ''}"
           f"{'_residual' if method == 'residual' else ''}_v1")
    if shift:
        key += f"_key_{'m' if shift < 0 else 'p'}{abs(shift)}{('_f' if legacy else '_t') if formant else ''}"
    return key


def parse_cache_key(cache_id: str) -> dict[str, Any] | None:
    m = CACHE_RE.match(cache_id or "")
    if not m:
        return None
    vid, secs, lead, model, rmvpe, residual, sign, mag, fmt = m.groups()
    shift = 0 if not sign else (int(mag) * (-1 if sign == "m" else 1))
    return {"videoId": vid, "seconds": int(secs), "vocalMode": "lead" if lead else "all",
            "separationModel": model or "demucs", "pitchMethod": "rmvpe" if rmvpe else "yin",
            "separationMethod": "residual" if residual else "single", "pitchShift": shift, "keyFormant": bool(fmt),
            "keyLegacy": fmt == "_f"}


def source_mark(song: dict[str, Any], seconds: int) -> str:
    """Which audio a sing reference was made from: the song's source fingerprint (plus the clip length)."""
    src = song.get("source") or {}
    mark = str(src.get("source_hash") or src.get("audio") or "")
    return f"{mark}#clip{seconds}" if seconds else mark


def reference_stale(ref: dict[str, Any], song: dict[str, Any], seconds: int) -> bool:
    """True when the song's source was replaced ("re-import") after this reference was made: its pitch,
    beats and backing belong to the old audio. References made before 2026-11-08 carry no fingerprint;
    for them the save time is compared with the import time."""
    if ref.get("sourceHash"):
        return ref["sourceHash"] != source_mark(song, seconds)
    imported = (song.get("source") or {}).get("imported_at")
    saved = ref.get("savedAt")
    if not isinstance(imported, (int, float)) or not isinstance(saved, str):
        return False
    try:
        return datetime.fromisoformat(saved.replace("Z", "+00:00")).timestamp() < imported - 1
    except ValueError:
        return False


def needs_lead_gate(ref: dict[str, Any]) -> bool:
    """A lead/backing reference made before 2026-11-09 still scores backing vocals that leaked into the lead
    track (workers/sing_reference.drop_backing_leaks); it is made again (pitch analysis only, the tracks stay)."""
    return ref.get("vocalMode") == "lead" and not ref.get("leadGate")


def clip_name(song: dict[str, Any], seconds: int) -> str:
    """The "first N seconds" clip of the current source; a new source gets a new clip (the clip used to keep
    its name and was only made when missing, so a re-imported song kept the old clip)."""
    h = hashlib.sha1(source_mark(song, 0).encode("utf-8")).hexdigest()[:10]
    return f"sing/clips/clip_{seconds}s_{h}.wav"


def recipe_for(p: dict[str, Any]) -> dict[str, Any]:
    residual = p["separationMethod"] == "residual"
    return {"model": SEP_MODELS[p["separationModel"]], "second_pass": residual,
            "lead": p["vocalMode"] == "lead", "lead_from": "residual" if residual else "vocals"}


def stem_rel_map(tracks: dict[str, str], p: dict[str, Any]) -> dict[str, str]:
    residual = p["separationMethod"] == "residual"
    m = {"vocals": tracks["residual_vocals"] if residual else tracks["vocals"],
         "accompaniment": tracks["instrumental"]}
    if p["vocalMode"] == "lead":
        m["lead"] = tracks["lead"]
        m["backing"] = tracks["backing"]
    return m


def json_err(code: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=code)


def _rmtree(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


def _atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
        replace_json(tmp, path)
    except BaseException:
        with suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise


# ===================================================================== masks
def normalize_masks(masks: Any, duration: float) -> list[dict[str, float]]:
    """Port of scoring.mjs normalizeMasks: validate (0 <= start < end <= duration, max 100),
    sort and merge overlapping/adjacent ranges."""
    if not isinstance(masks, list) or len(masks) > 100 or not (duration == duration) or duration <= 0:
        raise ValueError("遮罩資料無效，最多 100 段。")
    rows = []
    for m in masks:
        try:
            start, end = float(m.get("start")), float(m.get("end"))
        except (AttributeError, TypeError, ValueError):
            raise ValueError("遮罩需符合 0 ≤ 起點 < 終點 ≤ 歌曲基準長度。")
        if not (start == start and end == end) or start < 0 or end <= start or end > duration:
            raise ValueError("遮罩需符合 0 ≤ 起點 < 終點 ≤ 歌曲基準長度。")
        rows.append((start, min(duration, end)))
    rows.sort()
    merged: list[list[float]] = []
    for s_, e in rows:
        if merged and s_ <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s_, e])
    return [{"start": s_, "end": e} for s_, e in merged]


# ===================================================================== router
def router(ctx: Context) -> APIRouter:
    r = APIRouter()
    lock = threading.Lock()
    prep_jobs: dict[str, dict[str, Any]] = {}   # compat job id -> info
    editing_masks: set[str] = set()

    def library_root() -> Path:
        return Path(ctx.settings()["library_dir"])

    def song_index() -> dict[str, dict[str, Any]]:
        """videoId -> song (only songs with imported audio)."""
        out = {}
        try:
            for s in ctx.library().list():
                if s.get("source") and s["source"].get("audio"):
                    out[video_id_for(s["song_id"])] = s
        except OSError:
            pass
        return out

    def song_for_video(video_id: str) -> dict[str, Any] | None:
        return song_index().get(video_id)

    def sing_dir(song_id: str) -> Path:
        return ctx.library().song_dir(song_id) / "sing"

    def auth(request: Request) -> bool:
        return request.headers.get("x-karaoke-token") == TOKEN

    async def read_json_body(request: Request, limit: int = 65536) -> dict[str, Any]:
        raw = await request.body()
        if len(raw) > limit:
            raise ValueError("Request too large")
        value = json.loads(raw.decode("utf-8") or "{}")
        if not isinstance(value, dict):
            raise ValueError("invalid body")
        return value

    # ------------------------------------------------------------ session / health
    def trace_file() -> Path:
        return ctx.paths.runtime / "playback-trace.enabled"

    def trace_active() -> bool:
        # like sign_record: a flag file (runtime/playback-trace.enabled) or ?tracePlayback=1 on the page
        return trace_file().is_file() or bool(os.environ.get("SIGN2MV_PLAYBACK_TRACE"))

    @r.get("/sr/session")
    def session():
        return {"token": TOKEN, "playbackTraceActive": trace_active(), "features": FEATURES}

    health_cache: dict[str, Any] = {"t": 0.0, "value": None}

    def run_checks() -> dict[str, bool]:
        """What sign_record's helper checked, for SIGN2MV's own environments (cached 10 min)."""
        import subprocess
        from .childenv import child_env
        env = child_env(ctx.paths)
        exe = lambda name: shutil.which(name, path=env.get("PATH")) is not None  # noqa: E731
        py = ctx.python("engine")
        checks = {"python": Path(py).is_file(), "node": True, "ffmpeg": exe("ffmpeg"), "ffprobe": exe("ffprobe")}
        mods = {"ytDlp": "yt_dlp", "demucs": "demucs", "torch": "torch", "torchaudio": "torchaudio",
                "soundfile": "soundfile"}
        code = ("import importlib.util,json;print(json.dumps({k: importlib.util.find_spec(m) is not None "
                "for k, m in %r.items()}))" % mods)
        try:
            res = subprocess.run([py, "-c", code], capture_output=True, text=True, timeout=60, env=env,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            found = json.loads(res.stdout.strip().splitlines()[-1]) if res.returncode == 0 else {}
        except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
            found = {}
        for k in mods:
            checks[k] = bool(found.get(k))
        return checks

    @r.get("/sr/health")
    def health():
        report = {}
        try:
            report = json.loads(ctx.paths.install_report.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        if health_cache["value"] is None or time.time() - health_cache["t"] > 600 or not all(health_cache["value"].values()):
            health_cache.update(t=time.time(), value=run_checks())
        checks = dict(health_cache["value"])
        return {"app": "karaoke-local-helper", "version": 1, "features": FEATURES, "ready": all(checks.values()),
                "checks": checks, "audioUpload": False, "sign2mv": True, "install": report.get("completed", False)}

    @r.get("/sr/busy")
    def busy():
        active = any(ctx.jobs.get(j.get("queue_id") or "") and ctx.jobs.get(j["queue_id"])["status"] in ("queued", "running")
                     for j in prep_jobs.values() if j.get("queue_id"))
        mic = native_state["active"] is not None
        return {"preparing": active, "mv": False, "localMedia": False, "microphone": mic, "library": bool(editing_masks),
                "busy": active or mic or bool(editing_masks)}

    def busy_reasons() -> list[str]:
        out = []
        if native_state["active"] is not None:
            out.append("microphone")
        if editing_masks:
            out.append("masks")
        return out
    ctx.busy_hooks.append(busy_reasons)

    @r.post("/sr/playback-trace")
    async def playback_trace(request: Request):
        if not auth(request):
            return json_err(403, "Session token required")
        if not trace_active():
            return {"saved": False}
        try:
            data = await read_json_body(request, limit=262144)
        except ValueError:
            return json_err(400, "Invalid trace")
        log_dir = ctx.paths.logs
        log_dir.mkdir(parents=True, exist_ok=True)
        with open(log_dir / "playback-trace.log", "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"t": time.time(), **(data if isinstance(data, dict) else {"data": data})},
                                ensure_ascii=False) + "\n")
        return {"saved": True}

    # ------------------------------------------------------------ local media (songs)
    @r.get("/sr/local-media")
    def local_media_list(request: Request):
        rows = []
        for vid, s in song_index().items():
            rows.append({"id": vid, "title": s["title"], "kind": "video" if s["source"].get("video") else "audio",
                         "songId": s["song_id"]})
        rows.sort(key=lambda x: x["title"])
        return {"media": rows}

    @r.get("/sr/local-media/{video_id}")
    def local_media_get(video_id: str):
        s = song_for_video(video_id)
        if not s:
            return json_err(404, "找不到這首歌，請到「歌曲庫」匯入。")
        src = s["source"]
        rel = src.get("video") or src["audio"]
        return {"id": video_id, "title": s["title"], "kind": "video" if src.get("video") else "audio",
                "songId": s["song_id"], "duration": src.get("duration"),
                "playbackPath": f"/media/{s['song_id']}/{rel}"}

    # ------------------------------------------------------------ library location
    @r.get("/sr/library/location")
    def location_get():
        root = str(library_root())
        return {"configured": True, "path": root, "suggestedPath": root, "existingLibrary": True, "selectionPending": False}

    @r.post("/sr/library/location")
    @r.post("/sr/library/location/pick")
    @r.post("/sr/library/location/cancel")
    def location_set():
        return json_err(400, "歌曲庫位置請到 SIGN2MV 的「設定」修改。")

    # ------------------------------------------------------------ references
    ref_meta_lock = threading.Lock()
    ref_meta_cache: dict[str, tuple[tuple[int, int], dict[str, Any]]] = {}
    _REF_SUMMARY_KEYS = (
        "stems", "title", "baseTitle", "pitchShift", "keyFormant", "sourceCacheId",
        "duration", "vocalMode", "separationModel", "pitchMethod", "separationMethod",
        "savedAt", "sourceHash", "leadGate",
    )

    def _read_ref_summary(ref_file: Path) -> dict[str, Any] | None:
        key = str(ref_file)
        try:
            st = ref_file.stat()
        except OSError:
            with ref_meta_lock:
                ref_meta_cache.pop(key, None)
            return None
        stamp = (st.st_mtime_ns, st.st_size)
        with ref_meta_lock:
            hit = ref_meta_cache.get(key)
            if hit is not None and hit[0] == stamp:
                return dict(hit[1])
        try:
            raw = json.loads(ref_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(raw, dict):
            return None
        summary = {k: raw[k] for k in _REF_SUMMARY_KEYS if k in raw}
        with ref_meta_lock:
            ref_meta_cache[key] = (stamp, summary)
        return dict(summary)

    def ref_dir(cache_id: str, song: dict[str, Any] | None = None) -> tuple[Path, dict[str, Any], dict[str, Any]] | None:
        p = parse_cache_key(cache_id)
        if not p:
            return None
        s = song if song is not None else song_for_video(p["videoId"])
        if not s:
            return None
        return sing_dir(s["song_id"]) / cache_id, p, s

    def mask_file(song_id: str, video_id: str, seconds: int) -> Path:
        return sing_dir(song_id) / ".masks" / f"{video_id}_{seconds}.json"

    def shared_masks(song_id: str, p: dict[str, Any], duration: float) -> list[dict[str, float]]:
        try:
            masks = json.loads(mask_file(song_id, p["videoId"], p["seconds"]).read_text(encoding="utf-8")).get("masks", [])
            masks = normalize_masks(masks, 905)
        except (OSError, ValueError):
            masks = []
        return [{"start": m["start"], "end": min(m["end"], duration)} for m in masks if m["start"] < min(m["end"], duration)]

    def load_reference(cache_id: str, *, song: dict[str, Any] | None = None) -> dict[str, Any] | None:
        found = ref_dir(cache_id, song=song)
        if not found:
            return None
        d, p, s = found
        try:
            value = json.loads((d / "reference.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        song_dir = ctx.library().song_dir(s["song_id"])
        stems = value.get("stems") or {}
        has = all((song_dir / rel).is_file() for rel in stems.values()) and bool(stems)
        value.update({"cacheId": cache_id, "hasPreview": has, "title": value.get("title") or s["title"],
                      "masks": shared_masks(s["song_id"], p, float(value.get("duration") or 905)),
                      "rangeSeconds": p["seconds"], "songId": s["song_id"], "keyLegacy": p["keyLegacy"]})
        return value

    @r.get("/sr/library")
    def library_list(request: Request):
        if not auth(request):
            return json_err(403, "Session token required")
        rows = []
        seen_files: set[str] = set()
        for vid, s in song_index().items():
            song_dir = ctx.library().song_dir(s["song_id"])
            base = song_dir / "sing"
            if not base.is_dir():
                continue
            for d in base.iterdir():
                if not d.is_dir() or not CACHE_RE.match(d.name):
                    continue
                p = parse_cache_key(d.name)
                if not p:
                    continue
                ref_file = d / "reference.json"
                seen_files.add(str(ref_file))
                ref = _read_ref_summary(ref_file)
                if not ref:
                    continue
                stems = ref.get("stems") or {}
                size = 0
                has_preview = bool(stems)
                for rel in stems.values():
                    sp = song_dir / rel
                    try:
                        size += sp.stat().st_size
                    except OSError:
                        has_preview = False
                range_seconds = p["seconds"]
                rows.append({"id": d.name, "videoId": vid, "title": ref.get("title") or s["title"],
                             "baseTitle": ref.get("baseTitle") or ref.get("title") or s["title"],
                             "pitchShift": ref.get("pitchShift", 0), "keyFormant": bool(ref.get("keyFormant")),
                             "keyLegacy": d.name.endswith("_f"), "stale": reference_stale(ref, s, range_seconds),
                             "sourceCacheId": ref.get("sourceCacheId"),
                             "seconds": range_seconds, "duration": ref.get("duration"), "hasPreview": has_preview,
                             "vocalMode": ref.get("vocalMode", "all"), "separationModel": ref.get("separationModel", "demucs"),
                             "pitchMethod": ref.get("pitchMethod", "yin"), "separationMethod": ref.get("separationMethod", "single"),
                             "savedAt": ref.get("savedAt", ""), "bytes": size})
        with ref_meta_lock:
            for k in [k for k in ref_meta_cache if k not in seen_files]:
                ref_meta_cache.pop(k, None)
        rows.sort(key=lambda x: x["savedAt"], reverse=True)
        return {"songs": rows}

    @r.get("/sr/library/{cache_id}/{asset}")
    def library_asset(cache_id: str, asset: str, request: Request):
        if not auth(request):
            return json_err(403, "Session token required")
        ref = load_reference(cache_id)
        if not ref:
            return json_err(404, "本機基準已刪除，請重新準備。")
        if asset == "reference":
            ref.pop("stems", None)
            return ref
        if asset == "original":
            found = ref_dir(cache_id)
            if not found:
                return json_err(404, "本機基準已刪除，請重新準備。")
            _, p, s = found
            if p["pitchShift"] != 0:
                return json_err(404, "升降 Key 版本請由分離音軌合成原音檔。")
            song_dir = ctx.library().song_dir(ref["songId"])
            clip_path = song_dir / clip_name(s, p["seconds"]) if p["seconds"] else None
            if clip_path and clip_path.is_file():
                path = clip_path
            else:
                rel = (s.get("source") or {}).get("audio") or ""
                path = song_dir / rel if rel else None
            if not path or not path.is_file():
                return json_err(404, "找不到歌曲原始音檔，請到「歌曲庫」確認。")
            return FileResponse(path, headers={"X-Content-Type-Options": "nosniff"})
        if asset in ("vocals", "accompaniment", "lead", "backing"):
            rel = (ref.get("stems") or {}).get(asset)
            path = ctx.library().song_dir(ref["songId"]) / rel if rel else None
            if not path or not path.is_file():
                return json_err(404, "尚未保留試聽音軌，請重新準備。")
            return FileResponse(path, media_type="audio/wav", headers={"X-Content-Type-Options": "nosniff"})
        return json_err(405, "Unsupported method")

    @r.post("/sr/library/{cache_id}/masks")
    async def library_masks(cache_id: str, request: Request):
        if not auth(request):
            return json_err(403, "Session token required")
        ref = load_reference(cache_id)
        if not ref:
            return json_err(400, "歌曲基準不存在，請重新載入歌曲。")
        p = parse_cache_key(cache_id)
        f = mask_file(ref["songId"], p["videoId"], p["seconds"])
        with lock:
            if str(f) in editing_masks:
                return json_err(409, "這筆歌曲正在處理或保存，請稍後再修改遮罩。")
            editing_masks.add(str(f))
        try:
            data = await read_json_body(request)
            masks = normalize_masks(data.get("masks"), float(ref.get("duration") or 905))
            f.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write(f, json.dumps({"version": 1, "masks": masks}).encode("utf-8"))
            return {"masks": masks}
        except ValueError as exc:
            return json_err(400, str(exc))
        finally:
            editing_masks.discard(str(f))

    @r.delete("/sr/library/{cache_id}")
    def library_delete(cache_id: str, request: Request):
        if not auth(request):
            return json_err(403, "Session token required")
        found = ref_dir(cache_id)
        if not found:
            return json_err(400, "無效的本機歌曲。")
        d, p, s = found
        if str(mask_file(s["song_id"], p["videoId"], p["seconds"])) in editing_masks:
            return json_err(409, "遮罩保存中，請稍後刪除。")
        for info in prep_jobs.values():   # a key version is being built from this one (sign_record: 409)
            j = ctx.jobs.get(info.get("queue_id") or "")
            if j and j["status"] in ("queued", "running") and info.get("cacheId") != cache_id \
                    and info["cacheId"].startswith(cache_id + "_key_"):
                return json_err(409, "此音軌正在建立另一個基準，請完成或取消後再刪除。")
        try:
            ref = json.loads((d / "reference.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            ref = {}
        for info in prep_jobs.values():
            if info.get("cacheId") == cache_id and info.get("queue_id"):
                ctx.jobs.cancel(info["queue_id"])
        _rmtree(d)
        # sign_record deleted the preview tracks with the reference. Here they are the song's shared
        # stems: free the ones nothing else (AI cover versions, other prepared songs) uses any more.
        freed = 0
        if not ctx.song_busy(s["song_id"]):
            from .api_songs import stored_copies_of
            song_dir = ctx.library().song_dir(s["song_id"])
            mine = stems_mod.refs_in(ref.get("stems") or {}, set())
            for it in stored_copies_of(ctx, s["song_id"], song_dir)["items"]:
                if it["dir"] in mine and not it["used_by"]:
                    _rmtree(song_dir / it["dir"])
                    freed += it["bytes"]
        return {"deleted": True, "freedBytes": freed}

    # ------------------------------------------------------------ prepare jobs
    def summary(job_id: str) -> dict[str, Any] | None:
        info = prep_jobs.get(job_id)
        if not info:
            return None
        info["updated"] = time.time()
        base = {"id": job_id, "cacheId": info["cacheId"], "vocalMode": info["p"]["vocalMode"],
                "separationModel": info["p"]["separationModel"], "pitchMethod": info["p"]["pitchMethod"],
                "separationMethod": info["p"]["separationMethod"], "cached": info.get("cached", False),
                "networkFamily": None, "failedStage": None, "progressStage": None, "fallback": False}
        if info.get("cached"):
            ref = load_reference(info["cacheId"])
            return {**base, "stage": "ready", "message": "已從本機載入基準，不需重新分析。", "progress": 100, "ready": True,
                    "device": None, "deviceName": None, "title": ref and ref["title"], "duration": ref and ref.get("duration"),
                    "bpm": ref and ref.get("bpm"), "voicedSeconds": ref and ref.get("voicedSeconds"), "hasPreview": True,
                    "audioCleared": False}
        job = ctx.jobs.get(info["queue_id"])
        if not job:
            return {**base, "stage": "failed", "message": "工作已清除，請重新準備歌曲。", "progress": None, "ready": False}
        st = job["status"]
        device = "cuda" if (job.get("message") or "").upper() == "CUDA" else ("cpu" if (job.get("message") or "").upper() == "CPU" else None)
        if st == "queued":
            ahead = job.get("waiting_for") or ""
            message = (f"排隊中：等待「{ahead}」完成（第 {job['position']} 個）。" if ahead
                       else f"排隊中：前面還有工作（第 {job['position']} 個）。")
            return {**base, "stage": "download", "message": message, "progress": None,
                    "ready": False, "device": None, "deviceName": None}
        if st == "running":
            # a stage may name a step without a percentage: "lead_separating:load", "reference:beats"
            stage, _, sub = (job.get("stage") or "separating").partition(":")
            stage = "reference" if stage == "ready" else stage
            msgs = {"separating": "人聲與伴奏", "accompaniment_separating": "第二輪伴奏中的殘留人聲", "lead_separating": "主唱與和音"}
            pitch = info['p']['pitchMethod'].upper()
            if stage in msgs:
                message = f"使用 {'GPU' if device == 'cuda' else 'CPU'} 在本機分離{msgs[stage]}…"
                if sub == "read":
                    message += "讀取音檔中"
                elif sub == "load":
                    message += "載入分離模型中"
                elif sub == "save":
                    message += "寫入音軌中"
            elif stage == "transposing":
                message = "重用原調音軌，建立 Key 版本（速度不變）…"
            elif sub == "load":
                message = f"載入 {pitch} 音高模型並讀取人聲…"
            elif sub == "beats":
                message = "分析節拍…"
            else:
                message = f"建立 {pitch} 音高與節拍基準…"
            return {**base, "stage": stage, "progressStage": stage, "message": message, "progress": job.get("percent"),
                    "ready": False, "device": device, "deviceName": "NVIDIA CUDA" if device == "cuda" else ("CPU" if device else None)}
        if st == "succeeded":
            ref = load_reference(info["cacheId"])
            if not ref:
                return {**base, "stage": "failed", "message": "基準讀取失敗，請重新準備歌曲。", "progress": None, "ready": False}
            return {**base, "stage": "ready", "message": "基準與試聽音軌已保存到歌曲庫。", "progress": 100, "ready": True,
                    "device": device, "title": ref["title"], "duration": ref.get("duration"), "bpm": ref.get("bpm"),
                    "voicedSeconds": ref.get("voicedSeconds"), "hasPreview": True, "audioCleared": False}
        code = job.get("error_code") or ""
        text = {"melody_too_short": "辨識到的主旋律不足 3 秒；請換一首有清楚主唱的歌曲。",
                "model_missing": "找不到模型檔，請重新執行 install.bat。",
                "timeout": "本機處理超過時間上限，已停止。"}.get(code)
        if st == "cancelled":
            text = "已取消。"
        message = text or f"處理失敗：{(job.get('error_message') or code)[-600:]}"
        return {**base, "stage": "failed", "failedStage": "separating", "message": message, "progress": None, "ready": False}

    @r.post("/sr/jobs")
    async def create_job(request: Request):
        if not auth(request):
            return json_err(403, "Session token required")
        try:
            data = await read_json_body(request)
        except ValueError:
            return json_err(400, "本機工作請求無效。")
        vid = data.get("videoId", "")
        seconds = data.get("seconds", 0)
        shift = data.get("pitchShift", 0) or 0
        formant = data.get("keyFormant", False)
        if not isinstance(formant, bool):
            return json_err(400, "影片網址或片段長度無效。")
        formant = formant and bool(shift)   # "keep the singer's timbre" only matters for a key version
        legacy = data.get("keyLegacy", False) is True and formant   # load an old R2 version (never made again)
        if not isinstance(seconds, int) or seconds not in (0, 15, 30, 60) or not isinstance(shift, int) or not -12 <= shift <= 12:
            return json_err(400, "影片網址或片段長度無效。")
        p = {"videoId": vid, "seconds": seconds, "vocalMode": data.get("vocalMode") or "all",
             "separationModel": data.get("separationModel") or "demucs", "pitchMethod": data.get("pitchMethod") or "yin",
             "separationMethod": data.get("separationMethod") or "single", "pitchShift": shift}
        if p["vocalMode"] not in ("all", "lead") or p["separationModel"] not in SEP_MODELS or \
                p["pitchMethod"] not in ("yin", "rmvpe") or p["separationMethod"] not in ("single", "residual"):
            return json_err(400, "無效的分離設定。")
        s = song_for_video(vid)
        if not s:
            return json_err(400, "找不到這首歌，請到「歌曲庫」匯入。")
        sid = s["song_id"]
        if seconds and ((s.get("source") or {}).get("stems_provided")):
            # a song imported as its tracks needs no separation: "try the first N s" would only separate a
            # clip, so the whole song is used at once
            seconds = p["seconds"] = 0
        for info in prep_jobs.values():
            if info.get("queue_id"):
                j = ctx.jobs.get(info["queue_id"])
                if j and j["status"] in ("queued", "running"):
                    return json_err(409, "已有音訊正在處理，請先取消或等待完成。")
        base_key = cache_key(vid, seconds, p["vocalMode"], p["separationModel"], p["pitchMethod"], p["separationMethod"])
        key_id = cache_key(vid, seconds, p["vocalMode"], p["separationModel"], p["pitchMethod"], p["separationMethod"], shift,
                           formant, legacy)
        force = bool(data.get("force"))
        job_id = uuid.uuid4().hex
        preview = data.get("preview", True) is not False
        cached_ref = load_reference(key_id, song=s)
        base_ref = load_reference(base_key, song=s) if shift else cached_ref
        base_stale = bool(base_ref) and (reference_stale(base_ref, s, seconds) or (needs_lead_gate(base_ref) and not legacy))
        if cached_ref and (reference_stale(cached_ref, s, seconds) or (needs_lead_gate(cached_ref) and not legacy)):
            cached_ref = None   # the song's audio was replaced since, or the melody still has leaked backing vocals
        if not force and cached_ref and (not preview or cached_ref["hasPreview"]):
            prep_jobs[job_id] = {"cacheId": key_id, "p": p, "cached": True, "updated": time.time()}
            return JSONResponse(summary(job_id), status_code=202)
        if legacy:
            return json_err(400, "這是舊做法的「保留原唱音色」版本，只能載入，不能重新建立；請改建立新的版本。")
        lib = ctx.library()
        song_dir = lib.song_dir(sid)
        song = lib.get(sid)
        recipe = recipe_for(p)
        clip = None
        if seconds:
            # "Try the first 15/30/60 s": separate and analyse only a clip (fast), kept apart from the
            # whole-song stems every workspace shares; it shows as its own copy in "Saved stems".
            src = song.get("source") or {}
            if not src.get("audio"):
                return json_err(400, "這首歌沒有音訊，請到「歌曲庫」重新匯入。")
            clip_rel = clip_name(s, seconds)
            clip = {"src": str(song_dir / src["audio"]), "dst": str(song_dir / clip_rel), "seconds": seconds}
            song = {**song, "source": {"audio": clip_rel,
                                       "source_hash": f"{src.get('source_hash') or src['audio']}#clip{seconds}"}}
        if force:
            if ctx.song_busy(sid):
                return json_err(409, "這首歌有其他工作正在進行，請稍後。")
            _, tracks0 = stems_mod.plan(song_dir, song, recipe)
            for rel in set(stem_rel_map(tracks0, p).values()):
                layer_dir = (song_dir / rel).parent
                if layer_dir.parent.name == "stems":
                    _rmtree(layer_dir)
            if shift:
                _rmtree(sing_dir(sid) / key_id)
            else:
                _rmtree(sing_dir(sid) / base_key)
        layers, tracks = stems_mod.plan(song_dir, song, recipe)
        base_rel = stem_rel_map(tracks, p)
        pitch_rel = base_rel["lead"] if p["vocalMode"] == "lead" else base_rel["vocals"]
        meta = {"videoId": vid, "title": s["title"][:300], "vocalMode": p["vocalMode"],
                "separationModel": p["separationModel"], "pitchMethod": p["pitchMethod"],
                "separationMethod": p["separationMethod"], "rangeSeconds": seconds, "cacheId": base_key, "pitchShift": 0,
                "sourceHash": source_mark(s, seconds)}
        payload: dict[str, Any] = {
            "song_dir": str(song_dir), "layers": layers, "clip": clip,
            # "keep separated tracks" off: drop the stems this job had to make once the reference is saved
            "drop_new": not preview,
            "base": {"dir": str(sing_dir(sid) / base_key), "stems_rel": base_rel,
                     "pitch_input": str(song_dir / pitch_rel), "beat_input": str(song_dir / base_rel["accompaniment"]),
                     **({"backing_input": str(song_dir / base_rel["backing"])} if p["vocalMode"] == "lead" else {}),
                     "meta": meta},
            "force_reference": (force and not shift) or base_stale, "key": None,
        }
        if shift:
            names = list(base_rel.keys())
            # one shared key copy per track (also used by the library page and AI cover); with "keep the
            # singer's timbre" the vocal tracks get their own copy, the accompaniment is shifted as usual
            fm = {n: formant and n != "accompaniment" for n in names}
            items = {(base_rel[n], fm[n]): stems_mod.key_item(song_dir, base_rel[n], shift, fm[n]) for n in names}
            payload["key"] = {"semitones": shift, "dir": str(sing_dir(sid) / key_id),
                              "items": [items[k] for k in sorted(items)],
                              "stems_rel": {n: stems_mod.key_track(base_rel[n], shift, fm[n])[1] for n in names},
                              "meta": {"cacheId": key_id, "keyFormant": formant}}
        job = ctx.submit(kind="sing_prepare", lane="gpu", script="sing_prepare.py", input=payload,
                         title=f"準備唱錄：{s['title']}", song_id=sid, timeout_s=3600 * max(1, len(layers) + 1),
                         dedupe="sing:" + key_id)
        prep_jobs[job_id] = {"cacheId": key_id, "p": p, "queue_id": job["id"], "updated": time.time()}
        return JSONResponse(summary(job_id), status_code=202)

    @r.get("/sr/jobs/{job_id}")
    def get_job(job_id: str, request: Request):
        if not auth(request):
            return json_err(403, "Session token required")
        s = summary(job_id)
        return s if s else json_err(404, "工作已清除或不存在，請重新準備歌曲。")

    @r.get("/sr/jobs/{job_id}/reference")
    def get_job_reference(job_id: str, request: Request):
        if not auth(request):
            return json_err(403, "Session token required")
        info = prep_jobs.get(job_id)
        if not info:
            return json_err(404, "工作已清除或不存在，請重新準備歌曲。")
        ref = load_reference(info["cacheId"])
        if not ref:
            return json_err(409, "基準尚未就緒。")
        ref.pop("stems", None)
        return ref

    @r.delete("/sr/jobs/{job_id}")
    def delete_job(job_id: str, request: Request):
        if not auth(request):
            return json_err(403, "Session token required")
        info = prep_jobs.pop(job_id, None)
        if not info:
            return json_err(404, "工作已清除或不存在。")
        if info.get("queue_id"):
            ctx.jobs.cancel(info["queue_id"])
        return {"cleared": True}

    # ------------------------------------------------------------ recordings archive
    from .sing_archive import RecordingArchive, ArchiveError, archive_rev, export_mp3
    archive_lock = threading.Lock()
    mp3_lock = threading.Lock()
    list_cache: dict[tuple[str, str], tuple[Any, ...]] = {}

    def archive_etag(arc: RecordingArchive) -> str:
        arc.ready()
        try:
            root_mtime = arc.root.stat().st_mtime_ns
        except OSError:
            root_mtime = 0
        del_file = arc.root / ".deleted.json"
        try:
            dst = del_file.stat()
            del_mtime, del_size = dst.st_mtime_ns, dst.st_size
        except OSError:
            del_mtime, del_size = 0, 0
        rev = archive_rev(arc.root)
        raw = f"{arc.root}|{root_mtime}|{del_mtime}|{del_size}|{rev}".encode("utf-8")
        return f'"{hashlib.sha1(raw).hexdigest()[:20]}"'

    def locked(fn, *args):
        with archive_lock:
            return fn(*args)

    def invalidate_cache(arc: RecordingArchive, rec_id: str) -> None:
        list_cache.pop((str(arc.root), rec_id), None)

    def archive() -> RecordingArchive:
        return RecordingArchive(library_root() / "recordings")

    def check_root(request: Request, arc: RecordingArchive) -> None:
        root = request.query_params.get("root")
        if root is not None and root != str(arc.root):
            raise ArchiveError("歌曲庫位置已變更，請重新整理錄音清單。")

    @r.get("/sr/recordings")
    async def rec_list(request: Request):
        if not auth(request):
            return json_err(403, "Session token required")
        try:
            arc = archive()
            check_root(request, arc)

            inm = (request.headers.get("if-none-match") or "").strip()

            def build() -> tuple[str, bytes | None, list[bytes] | None, bytes | None]:
                with archive_lock:
                    etag = archive_etag(arc)
                    if inm and inm == etag:
                        return etag, None, None, None
                    head, items, tail = arc.list_encoded(list_cache)
                    return etag, head, items, tail

            etag, head, items, tail = await run_in_threadpool(build)
            if items is None:
                return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "no-cache"})

            async def stream_listing():
                buf = bytearray(head)
                for idx, item in enumerate(items):
                    if idx:
                        buf.extend(b",")
                    buf.extend(item)
                    if len(buf) >= 262144:
                        yield bytes(buf)
                        buf.clear()
                buf.extend(tail)
                if buf:
                    yield bytes(buf)

            return StreamingResponse(
                stream_listing(),
                media_type="application/json",
                headers={"ETag": etag, "Cache-Control": "no-cache"},
            )
        except ArchiveError as exc:
            return json_err(400, str(exc))

    async def body_to_file(request: Request, limit: int) -> Path:
        ctx.paths.tmp.mkdir(parents=True, exist_ok=True)
        tmp = ctx.paths.tmp / ("upload-" + uuid.uuid4().hex)
        size = 0
        try:
            with open(tmp, "wb") as fh:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > limit:
                        raise ArchiveError("錄音太大。")
                    fh.write(chunk)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        return tmp

    @r.post("/sr/recordings/mp3")
    async def rec_mp3_convert(request: Request):
        if not auth(request):
            return json_err(403, "Session token required")
        tmp = None
        try:
            tmp = await body_to_file(request, MAX_AUDIO)
            if not mp3_lock.acquire(blocking=False):
                return json_err(409, "另一筆錄音正在轉檔，請稍後再試。")
            cancel = threading.Event()

            async def watch() -> None:   # the page went away: stop ffmpeg (sign_record did the same)
                import asyncio
                while not cancel.is_set():
                    if await request.is_disconnected():
                        cancel.set()
                        return
                    await asyncio.sleep(0.5)
            import asyncio
            watcher = asyncio.ensure_future(watch())
            try:
                data = await run_in_threadpool(export_mp3, tmp, ctx.paths.tmp / "exports", cancel)
            finally:
                mp3_lock.release()
                if not watcher.done():
                    watcher.cancel()
        except ArchiveError as exc:
            return json_err(400, str(exc))
        finally:
            if tmp:
                tmp.unlink(missing_ok=True)
        return Response(data, media_type="audio/mpeg", headers={"X-Content-Type-Options": "nosniff"})

    @r.api_route("/sr/recordings/{rec_id}", methods=["POST", "DELETE"])
    async def rec_item(rec_id: str, request: Request):
        if not auth(request):
            return json_err(403, "Session token required")
        if not REC_ID.match(rec_id):
            return json_err(400, "錄音網址無效。")
        tmp = None
        try:
            arc = archive()
            check_root(request, arc)
            if request.method == "DELETE":
                def delete_one() -> tuple[str, str]:
                    with archive_lock:
                        prev = archive_etag(arc)
                        invalidate_cache(arc, rec_id)
                        arc.delete(rec_id)
                        nxt = archive_etag(arc)
                        return prev, nxt
                prev, nxt = await run_in_threadpool(delete_one)
                return JSONResponse({"deleted": True}, headers={"X-Archive-Prev-ETag": prev, "X-Archive-ETag": nxt})
            tmp = await body_to_file(request, 2 * MAX_AUDIO + MAX_META + 4)
            def import_one() -> tuple[dict[str, Any], str, str]:
                with archive_lock:
                    prev = archive_etag(arc)
                    invalidate_cache(arc, rec_id)
                    stored = arc.import_bundle(rec_id, tmp)
                    nxt = archive_etag(arc)
                    return stored, prev, nxt
            stored, prev, nxt = await run_in_threadpool(import_one)
            return JSONResponse(stored, headers={"X-Archive-Prev-ETag": prev, "X-Archive-ETag": nxt})
        except ArchiveError as exc:
            return json_err(400, str(exc))
        finally:
            if tmp:
                tmp.unlink(missing_ok=True)

    @r.api_route("/sr/recordings/{rec_id}/{asset}", methods=["GET", "POST"])
    async def rec_asset(rec_id: str, asset: str, request: Request):
        if not auth(request):
            return json_err(403, "Session token required")
        if not REC_ID.match(rec_id) or asset not in ("metadata", "patch", "mix", "voice", "mp3"):
            return json_err(400, "錄音網址無效。")
        tmp = None
        try:
            arc = archive()
            check_root(request, arc)
            if request.method == "POST" and asset == "metadata":
                body = await request.body()
                if len(body) > MAX_META:
                    raise ArchiveError("錄音資料太大。")
                def update_meta() -> tuple[dict[str, Any], str, str]:
                    with archive_lock:
                        prev = archive_etag(arc)
                        invalidate_cache(arc, rec_id)
                        stored = arc.update(rec_id, json.loads(body.decode("utf-8")))
                        nxt = archive_etag(arc)
                        return stored, prev, nxt
                stored, prev, nxt = await run_in_threadpool(update_meta)
                return JSONResponse(stored, headers={"X-Archive-Prev-ETag": prev, "X-Archive-ETag": nxt})
            if request.method == "POST" and asset == "patch":
                body = await request.body()
                if len(body) > MAX_META:
                    raise ArchiveError("錄音資料太大。")

                def patch() -> tuple[bytes, str, str]:   # parse, merge and encode in the worker thread, not on the event loop
                    with archive_lock:
                        prev = archive_etag(arc)
                        invalidate_cache(arc, rec_id)
                        stored = arc.patch(rec_id, json.loads(body.decode("utf-8")))
                        nxt = archive_etag(arc)
                    return json.dumps(stored, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), prev, nxt
                encoded, prev, nxt = await run_in_threadpool(patch)
                return Response(
                    encoded,
                    media_type="application/json",
                    headers={"X-Archive-Prev-ETag": prev, "X-Archive-ETag": nxt},
                )
            if request.method == "POST" and asset == "mp3":
                tmp = await body_to_file(request, MAX_AUDIO)
                return await run_in_threadpool(locked, arc.save_mp3, rec_id, tmp)
            if request.method == "GET" and asset in ("mix", "voice", "mp3"):
                file, mime = arc.audio(rec_id, asset)
                return FileResponse(file, media_type=mime, headers={"X-Content-Type-Options": "nosniff"})
            return json_err(405, "不支援此操作。")
        except (ArchiveError, ValueError) as exc:
            return json_err(400, str(exc))
        finally:
            if tmp:
                tmp.unlink(missing_ok=True)

    # ------------------------------------------------------------ native microphone
    from .native_mic import NativeMicrophone
    native = NativeMicrophone(ctx)
    native_state = native.state

    # ---------- RMVPE pitch for scoring (the reference is RMVPE; score the take with it too) ----------
    live_pitch = LivePitch(ctx)

    @r.post("/sr/live-pitch/warm")
    def live_pitch_warm(request: Request):
        if not auth(request):
            return json_err(403, "Session token required")
        return live_pitch.warm()

    @r.post("/sr/live-pitch")
    async def live_pitch_run(request: Request, rate: int = 16000):
        if not auth(request):
            return json_err(403, "Session token required")
        if not 8000 <= rate <= 192000:
            return json_err(400, "Invalid sample rate")
        body = await request.body()
        if not body or len(body) % 2 or len(body) > 8 * 1024 * 1024:
            return json_err(400, "Invalid audio piece")
        result = await run_in_threadpool(live_pitch.pitch, body, rate)
        if result.get("error"):
            return JSONResponse({"error": result["error"]}, status_code=503)
        return result

    @r.get("/sr/microphone/devices")
    def mic_devices(request: Request):
        if not auth(request):
            return json_err(403, "Session token required")
        return native.list_devices("--list")

    @r.get("/sr/microphone/outputs")
    def mic_outputs(request: Request):
        if not auth(request):
            return json_err(403, "Session token required")
        return native.list_devices("--outputs")

    @r.post("/sr/microphone/stream")
    async def mic_stream(request: Request):
        if not auth(request):
            return json_err(403, "Session token required")
        data = await read_json_body(request)
        return await native.stream(str(data.get("deviceId") or ""))

    # [SIGN2MV] the page reports why a native capture failed on its side (written to native-capture.jsonl)
    @r.post("/sr/microphone/log")
    async def mic_log(request: Request):
        if not auth(request):
            return json_err(403, "Session token required")
        try:
            data = await read_json_body(request, limit=8192)
        except ValueError:
            return json_err(400, "Invalid log entry")
        capture_id, detail = data.get("captureId"), data.get("detail")
        if not isinstance(capture_id, str) or len(capture_id) > 64 or not isinstance(detail, dict):
            return json_err(400, "Invalid log entry")
        clean = {str(k)[:40]: (v[:300] if isinstance(v, str) else v) for k, v in list(detail.items())[:40]
                 if isinstance(v, (str, int, float, bool)) or v is None}
        native._log(capture_id, {"event": "page-failure", **clean})
        return {"ok": True}

    @r.post("/sr/microphone/monitor")
    async def mic_monitor(request: Request):
        if not auth(request):
            return json_err(403, "Session token required")
        data = await read_json_body(request)
        # monitor() waits up to 5 s for the audio device; keep the event loop (and the PCM stream) running
        return await run_in_threadpool(native.monitor, data)

    @r.post("/sr/microphone/permissions")
    def mic_open_permissions(request: Request):
        if not auth(request):
            return json_err(403, "Session token required")
        host = request.url.hostname or "127.0.0.1"
        if host not in ("127.0.0.1", "localhost"):
            return json_err(400, "Invalid origin")
        port = request.url.port
        origin = f"{request.url.scheme}://{host}:{port}" if port else f"{request.url.scheme}://{host}"
        from .browser import open_mic_permissions
        return {"opened": open_mic_permissions(ctx.paths, origin), "origin": origin}

    # ------------------------------------------------------------ diagnostics
    from .sing_diagnostics import DiagnosticsStore
    diag = DiagnosticsStore(ctx.paths.runtime / "recording-diagnostics")

    @r.get("/sr/diagnostics/session")
    def diag_session():
        return {"token": diag.token, "version": 1}

    @r.api_route("/sr/diagnostics", methods=["GET", "DELETE"])
    def diag_root(request: Request):
        if request.headers.get("x-diagnostic-token") != diag.token:
            return json_err(403, "Token required")
        try:
            return diag.inventory_summary() if request.method == "GET" else diag.clear()
        except ValueError as exc:
            return json_err(400, str(exc))

    @r.post("/sr/diagnostics/{diag_id}")
    @r.post("/sr/diagnostics/{diag_id}/{action}")
    async def diag_post(diag_id: str, request: Request, action: str | None = None):
        if request.headers.get("x-diagnostic-token") != diag.token:
            return json_err(403, "Token required")
        try:
            body = await request.body()
            if len(body) > 8 * 1024 * 1024:
                raise ValueError("診斷單筆資料過大")
            return diag.post(diag_id, action, json.loads(body.decode("utf-8") or "{}"))
        except ValueError as exc:
            return json_err(400, str(exc))

    # ------------------------------------------------------------ renders (send to MV)
    @r.post("/sr/renders")
    async def send_render(request: Request):
        """Save a finished recording as a 'render' of its song (used by the MV workspace)."""
        if not auth(request):
            return json_err(403, "Session token required")
        vid = request.query_params.get("videoId", "")
        title = request.query_params.get("title", "")[:200]
        s = song_for_video(vid)
        if not s:
            return json_err(400, "找不到這首歌。")
        from .renders import save_render_file
        try:
            tmp = await body_to_file(request, MAX_AUDIO)
        except ArchiveError:
            return json_err(400, "音檔太大。")
        try:
            if not tmp.stat().st_size:
                return json_err(400, "音檔為空。")
            rec_id = request.query_params.get("recordingId", "")[:64]
            digest = hashlib.sha1(tmp.read_bytes()).hexdigest()
            if rec_id:   # the same saved take sent again (quick MV, then full MV): reuse its render
                from .renders import list_renders
                song_dir = ctx.library().song_dir(s["song_id"])
                for rd in list_renders(ctx, s["song_id"]):
                    if rd.get("kind") != "sing" or rd.get("recording_id") != rec_id:
                        continue
                    old = rd.get("sha1")
                    if not old:
                        try:
                            old = hashlib.sha1((song_dir / rd["path"]).read_bytes()).hexdigest()
                        except OSError:
                            continue
                    if old == digest:
                        return {**rd, "reused": True}
            return save_render_file(ctx, s["song_id"], tmp, title=title or s["title"], kind="sing",
                                    extra={"recording_id": rec_id, "sha1": digest})
        except ValueError:
            return json_err(400, "不支援的音檔格式。")
        finally:
            tmp.unlink(missing_ok=True)

    def cleanup_loop() -> None:
        while True:
            time.sleep(60)
            cutoff = time.time() - 15 * 60
            for jid, info in list(prep_jobs.items()):
                if info.get("updated", 0) < cutoff:
                    j = ctx.jobs.get(info.get("queue_id") or "")
                    if not j or j["status"] not in ("queued", "running"):
                        prep_jobs.pop(jid, None)

    threading.Thread(target=cleanup_loop, daemon=True).start()
    return r
