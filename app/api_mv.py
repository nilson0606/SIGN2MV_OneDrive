"""MV workspace API (/api/mv/*), used by the MV page (web/mv/index.html).

Port of the MV Studio server of AI_COVER_MV (mv_studio_server.py, 2026-10-27).
The routes, request and response shapes are the ones the MV page already uses.
Differences for SIGN2MV:
  * projects belong to songs of the library ("<song id>_<name>", see core.py);
  * the MV audio is the song's original audio, a sing & record take or a cover
    result of that song (renders), or a file uploaded into the project;
  * Whisper and the render run as queue jobs on the GPU lane (one GPU job at a
    time across SIGN2MV); /api/mv/progress reports the running MV job;
  * Whisper listens to vocals from the song's stem cache (app/stems.py);
  * "reset everything" is not offered (it would delete every MV project).
"""
from __future__ import annotations

import asyncio
import copy
import functools
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import uuid
from collections import OrderedDict
from contextlib import suppress
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response

from . import quick_lyrics, relisten
from . import settings as settings_mod
from . import stems as stems_mod
from .context import Context
from .library import LibraryError
from .mvstudio import align, cardprompt, cards, cardstory, cardworld, cinema, cloud_image, core, director, lyric_style, subtitles
from .mvstudio import transitions_more
from .mvstudio.align import (align_timeline_with_anchors_and_whisper, apply_anchor_locks, unsung_sections,
                             auto_generate_timeline_from_whisper_only, build_guaranteed_fallback_timeline,
                             enforce_anchor_invariants, WHISPER_PIPELINE)
from .mvstudio.core import (Image, MAX_SCENES, FRAME_W, FRAME_H, INST_KEY_RE,
                            ProjectNotFound, _is_plain_lyric, count_existing_scene_images, detect_interlude_candidates,
                            instrumental_photo_path, is_kept_instrumental_line, is_user_interlude,
                            list_instrumental_photos, list_scene_images,
                            load_project_dict, load_whisper_words, normalize_instrumental_fields, normalize_tilde,
                            probe_media_file, render_single_styled_frame, renumber_scene_files, resolve_scene_image_path,
                            restore_instrumentals, sanitize_no_ai, save_project_dict, splice_interlude, _scene_files,
                            _scene_payload, TRANSITION_STYLES, BLINDS_N, BLUR_MAX_PX, execute_mv_verification)
from .renders import list_renders, render_for_take, saved_takes, take_for_path
from .util import media_response

# [2026-11-17] asked for by the user: the field says the style and the tone of the picture cards (the page writes
# them in when they are chosen); a new project starts with the default of both. It was a fixed sentence
# ("電影級寫實敘事畫風（人物故事線＋純風景空鏡穿插）"), which the page still knows and replaces.
STYLE_THEME_DEFAULT = {"zh": "極簡清新", "en": "Simple · Fresh"}
AUDIO_EXT = (".wav", ".mp3", ".m4a", ".flac", ".webm", ".ogg", ".aac")
MEDIA_TYPES = {".mp4": "video/mp4", ".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4",
               ".webm": "audio/webm", ".flac": "audio/flac", ".ogg": "audio/ogg", ".png": "image/png",
               ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
MAX_UPLOAD = 2 * 1024 ** 3
MAX_PHOTO = 200 * 1024 ** 2


def jerr(status: int, detail: str, **extra: Any) -> JSONResponse:
    return JSONResponse(status_code=status, content={"status": "error", "detail": detail, **extra})


def router(ctx: Context) -> APIRouter:
    r = APIRouter()
    local_progress: Dict[str, Any] = {"active": False, "task_type": "idle", "percent": 0, "stage": "待命中",
                                      "detail": "", "started_at": 0.0, "elapsed_sec": 0.0}
    current: Dict[str, Any] = {"job": None, "kind": "idle", "started": 0.0, "slug": ""}

    def local_update(active: bool, task_type: str, percent: int, stage: str, detail: str = ""):
        now = time.time()
        if active and not local_progress["active"]:
            local_progress["started_at"] = now
        local_progress.update({"active": active, "task_type": task_type, "percent": max(0, min(100, int(percent))),
                               "stage": stage, "detail": detail})
        if local_progress["started_at"] > 0:
            local_progress["elapsed_sec"] = round(now - local_progress["started_at"], 1)
        if not active:
            local_progress["started_at"] = now

    def configure() -> Dict[str, Any]:
        cfg = ctx.settings()
        lang = "en" if settings_mod.effective_language(cfg) == "en" else "zh"
        core.configure(cfg["library_dir"], cfg.get("cover_singer_name") or "", cfg.get("studio_name") or "", lang,
                       progress=local_update)
        return cfg

    def brand() -> Dict[str, str]:
        return {"singer": core.BRAND["singer"], "studio": core.BRAND["studio"], "lang": core.BRAND["lang"],
                "outro": core.default_outro(), "intro": core.default_intro()}

    def songs_root() -> Path:
        return core.LIBRARY_ROOT / "songs"

    def client_project(body: Dict[str, Any], slug: str) -> Dict[str, Any]:
        """A project sent back by the page: keep the edits, but paths always come from the slug."""
        if isinstance(body.get("project"), dict):
            proj = dict(body["project"])
            proj["slug"] = slug or str(proj.get("slug", ""))
            core.parse_slug(proj["slug"])
            disk = load_project_dict(proj["slug"])
            if disk.get("storyboard_rev") != proj.get("storyboard_rev"):
                raise HTTPException(409, "分鏡已切換，請重新載入專案再編輯。")
            for key in ("storyboard_alt", "storyboard_other", "director_plan"):
                if key in disk:
                    proj[key] = disk[key]
                else:
                    proj.pop(key, None)
            audio = str(proj.get("audio_file") or "")
            return core._resolve(dict(proj, audio_file=core._rel_audio(core.parse_slug(proj["slug"])[0], audio)))
        return load_project_dict(slug)

    # ------------------------------------------------------------------ jobs
    def job_state() -> Optional[Dict[str, Any]]:
        jid = current["job"]
        if not jid:
            return None
        job = ctx.jobs.get(jid)
        if not job or job["status"] not in ("queued", "running"):
            return None
        return job

    async def wait_job(job_id: str) -> Dict[str, Any]:
        while True:
            job = ctx.jobs.get(job_id)
            if not job or job["status"] not in ("queued", "running"):
                return job or {"status": "failed", "error_code": "job_not_found", "error_message": ""}
            await asyncio.sleep(0.4)

    def start_job(kind: str, script: str, payload: Dict[str, Any], title: str, song_id: str, timeout: float) -> str:
        lane = "mv" if kind == "mv_render" else "gpu"   # renders do not wait behind training (old MV studio)
        job = ctx.submit(kind=kind, lane=lane, script=script, input=payload, title=title, song_id=song_id,
                         timeout_s=timeout, dedupe=f"{kind}:{payload.get('slug') or payload.get('w_json')}")
        # [SIGN2MV] slug: a page opened (or reloaded) during a render finds the project and locks again
        current.update({"job": job["id"], "kind": "render" if kind == "mv_render" else "whisper",
                        "started": time.time(), "slug": str(payload.get("slug") or "")})
        return job["id"]

    def whisper_payload(proj: Dict[str, Any], lead_only: bool) -> Dict[str, Any]:
        sid = proj["song_id"]
        lib = ctx.library()
        song = lib.get(sid)
        sdir = lib.song_dir(sid)
        audio = Path(proj["audio_file"])
        src = song.get("source") or {}
        convert = None
        if src.get("audio") and audio.resolve() == (sdir / src["audio"]).resolve():
            pseudo = song
        else:
            st = audio.stat()
            h = hashlib.sha1(f"{audio.resolve()}|{int(st.st_mtime)}|{st.st_size}".encode("utf-8")).hexdigest()[:16]
            rel = f"mv/_audio_cache/{h}.wav"
            convert = {"src": str(audio), "dst": str(sdir / rel)}
            pseudo = {"source": {"audio": rel, "source_hash": "file:" + h}}
        layers, tracks = stems_mod.plan(sdir, pseudo, {"model": "demucs", "lead": bool(lead_only)})
        return {"song_dir": str(sdir), "layers": layers, "convert": convert,
                "voice": str(sdir / tracks["voice"]), "vocals": str(sdir / tracks["vocals"]),
                "used": "lead" if lead_only else "vocals", "audio_file": str(audio), "w_json": proj["whisper_json"],
                "prompt": str(proj.get("title", ""))[:220], "lead_requested": bool(lead_only)}

    async def run_whisper(proj: Dict[str, Any], force: bool) -> tuple:
        audio = proj.get("audio_file", "")
        lead_only = bool(proj.get("whisper_lead_only", False))
        w_json = proj["whisper_json"]
        if not force and align.is_whisper_cache_valid(w_json, audio, lead_only):
            local_update(True, "whisper", 60, "🎙️ 已載入 Whisper 逐字聲學定位快取", os.path.basename(w_json))
            with open(w_json, "r", encoding="utf-8") as f:
                data = json.load(f)
            return (data.get("segments", data) if isinstance(data, dict) else data), "cache"
        payload = whisper_payload(proj, lead_only)
        relisten.forget(w_json)      # what was heard again belongs to the result that is about to be replaced
        jid = start_job("mv_whisper", "mv_whisper.py", payload, f"Whisper: {proj.get('title') or proj['name']}",
                        proj["song_id"], 3600)
        job = await wait_job(jid)
        if job["status"] == "cancelled":
            raise RuntimeError("已由使用者取消 Whisper 語音辨識")
        if job["status"] == "timeout":
            raise RuntimeError("Whisper 語音辨識逾時")
        if job["status"] != "succeeded":
            code = job.get("error_code") or ""
            if code == "model_missing":
                raise RuntimeError("找不到 Whisper 模型，請重新執行 install.bat")
            raise RuntimeError(job.get("error_message") or code or "Whisper 子程序異常結束")
        with open(w_json, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("segments", []), (job.get("result") or {}).get("source", "faster-whisper")

    async def relisten_gaps(proj: Dict[str, Any], w_segs: List[Dict[str, Any]], anchors: List[Dict[str, Any]],
                            lines: List[str], total_dur: float) -> tuple:
        """Only with anchors (app/relisten.py): the Whisper words with what was heard again put in, after
        Whisper listened again to the stretches between placed lines where lines were not heard at all.
        Returns (segments, note for the page or "")."""
        w_json = proj["whisper_json"]
        relisten.collect(w_json)
        segs = relisten.merged({"segments": w_segs}, w_json)
        rep = quick_lyrics.anchored_report(lines, segs, anchors, total_dur)
        wins = relisten.windows(rep["gaps"], w_json)
        if not wins:
            return segs, ""
        pl = whisper_payload(proj, bool(proj.get("whisper_lead_only", False)))
        if not os.path.exists(pl["voice"]):
            return segs, ""
        local_update(True, "whisper", 70, f"🎙️ 空檔重聽：Whisper 只重聽 {len(wins)} 段兩個錨之間沒聽到的地方…",
                     "、".join(f"{int(w['start']) // 60}:{int(w['start']) % 60:02d}–{int(w['end']) // 60}:{int(w['end']) % 60:02d}" for w in wins))
        jid = start_job("mv_relisten", "mv_whisper.py", relisten.payload(wins, pl["voice"], w_json),
                        f"Whisper（空檔重聽）: {proj.get('title') or proj['name']}", proj["song_id"], 1800)
        job = await wait_job(jid)
        if job["status"] != "succeeded":
            return segs, "⚠️ 空檔重聽沒有完成，先照原本聽到的字對齊。"
        relisten.collect(w_json)
        heard = int((job.get("result") or {}).get("words") or 0)
        return (relisten.merged({"segments": w_segs}, w_json),
                f"🎙️ 空檔重聽：Whisper 只重聽了 {len(wins)} 段兩個錨之間沒聽到的地方，聽到 {heard} 個字。")

    # ------------------------------------------------------------------ progress / cancel / busy
    @r.get("/api/mv/transitions")
    def api_list_transitions():
        return {"styles": [{"key": k, "label": lab} for k, lab in TRANSITION_STYLES], "blinds": BLINDS_N,
                "blur_max_px": BLUR_MAX_PX,
                "extra": [{"key": "warmfade", "label": "暖光淡化"}, {"key": "softwipe", "label": "柔邊擦除"}],
                "limits": {
                    "duration": [core.TRANSITION_DUR_MIN, core.TRANSITION_DUR_MAX],
                    "strength": [core.TRANSITION_STRENGTH_MIN, core.TRANSITION_STRENGTH_MAX],
                    "softness": [core.TRANSITION_SOFTNESS_MIN, core.TRANSITION_SOFTNESS_MAX],
                },
                # the live preview draws these with the render's own shader (web/mv/transitions-gl.js)
                "more": transitions_more.KEYS, "first_kind": transitions_more.FIRST_KIND,
                "glsl": transitions_more.GLSL_FILE.read_text(encoding="utf-8")}

    @r.get("/api/mv/progress")
    def api_get_progress():
        job = job_state()
        if job:
            started = job.get("started_at") or job.get("created_at") or current["started"]
            if job["status"] == "queued":
                stage = f"⏳ 排隊中：GPU 正在處理其他工作（第 {job.get('position') or 1} 個）"
                return {"active": True, "task_type": current["kind"], "percent": 0, "stage": stage,
                        "detail": "可以到「工作佇列」查看", "started_at": started,
                        "elapsed_sec": round(time.time() - current["started"], 1), "slug": current["slug"],
                        "job_id": job["id"]}
            return {"active": True, "task_type": current["kind"], "percent": int(job.get("percent") or 0),
                    "stage": job.get("stage") or "處理中…", "detail": job.get("message") or "",
                    "started_at": started, "elapsed_sec": round(time.time() - started, 1), "slug": current["slug"],
                    "job_id": job["id"]}
        if local_progress["active"] and local_progress["started_at"] > 0:
            local_progress["elapsed_sec"] = round(time.time() - local_progress["started_at"], 1)
        # [SIGN2MV] how the last MV job ended, straight from the job queue: local_progress is written by the
        # request that started the job, a moment later (or not at all when the page was reloaded meanwhile)
        last = ctx.jobs.get(current["job"]) if current["job"] else None
        last_job = ({"id": last["id"], "kind": current["kind"], "status": last["status"], "slug": current["slug"],
                     "error": last.get("error_message") or last.get("error_code") or ""}
                    if last and last["status"] not in ("queued", "running") else None)
        return {**local_progress, "last_job": last_job}

    @r.post("/api/mv/cancel_task")
    def api_cancel_task():
        job = job_state()
        if job:
            ctx.jobs.cancel(job["id"])
        local_update(False, "idle", 0, "⏹️ 已由使用者手動終止", "")
        return {"status": "ok"}

    @r.get("/api/mv/busy")
    def api_mv_busy():
        job = job_state()
        tasks = [current["kind"]] if job else []
        return {"busy": bool(tasks), "tasks": tasks}

    @r.post("/api/mv/reset_clean")
    def api_reset_clean():
        return jerr(410, "SIGN2MV 不提供「清空全部專案」；請勾選要刪除的專案再刪除。")

    # ------------------------------------------------------------------ projects
    def take_label(song_title: str, take: Dict[str, Any]) -> str:
        """「後處理：11-22 15:28 · 降 1 Key · 分段合成」: the time first, as it tells apart takes with the same title
        and the closed menu is narrow; the song's name is left out (the list is one song's)."""
        t = str(take["title"] or "").strip()
        if t == song_title:
            t = ""
        elif t.startswith(song_title + " · "):
            t = t[len(song_title) + 3:].strip()
        en = core.BRAND.get("lang") == "en"
        parts = [time.strftime("%m-%d %H:%M", time.localtime(take["created"] / 1000)), t or ("whole song" if en else "整首")]
        if take["mode"] == "voice":   # recorded without the backing: the file is the voice only
            parts.append("vocals only" if en else "純人聲")
        return "後處理：" + " · ".join(parts)

    def available_audios(cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
        out = []
        try:
            songs = ctx.library().list()
        except OSError:
            return out
        from .api_sing import video_id_for
        takes_by_video: Dict[str, List[Dict[str, Any]]] = {}
        for take in saved_takes(ctx):
            takes_by_video.setdefault(take["video_id"], []).append(take)
        for s in songs:
            src = s.get("source") or {}
            sid = s["song_id"]
            sdir = ctx.library().song_dir(sid)
            if src.get("audio") and (sdir / src["audio"]).is_file():
                p = sdir / src["audio"]
                out.append({"name": "原曲音訊", "folder": s["title"], "path": str(p), "song_id": sid, "kind": "mix",
                            "size_mb": round(p.stat().st_size / 1048576, 2)})
            renders = list_renders(ctx, sid)
            takes = takes_by_video.get(video_id_for(sid), [])
            # a take already copied for an MV (「完整 MV」 on the sing page, or picked here before) is shown once,
            # as the take, and the copy is what is used
            copied: Dict[str, Dict[str, Any]] = {}
            for take in takes:
                rd = next((rd for rd in renders if rd.get("kind") == "sing" and rd.get("recording_id") == take["id"]
                           and rd.get("bytes") == take["bytes"]), None)
                if rd:
                    copied[take["id"]] = rd
            merged = {rd["id"] for rd in copied.values()}
            for rd in renders:
                if rd["id"] in merged:
                    continue
                p = sdir / rd["path"]
                label = {"sing": "唱錄", "cover": "翻唱"}.get(rd["kind"], rd["kind"])
                out.append({"name": f"{label}：{rd['title']}", "folder": s["title"], "path": str(p), "song_id": sid,
                            "kind": rd["kind"], "render_id": rd["id"], "size_mb": round(p.stat().st_size / 1048576, 2)})
            for take in takes:
                rd = copied.get(take["id"])
                p = (sdir / rd["path"]) if rd else Path(take["path"])
                out.append({"name": take_label(s["title"], take), "folder": s["title"], "path": str(p), "song_id": sid,
                            "kind": "take", "recording_id": take["id"], "render_id": rd["id"] if rd else "",
                            "size_mb": round(take["bytes"] / 1048576, 2)})
            mvd = sdir / "mv"
            if mvd.is_dir():
                for pd in sorted(mvd.iterdir()):
                    if not core.NAME_RE.match(pd.name):
                        continue
                    # [2026-12-21] the other storyboard keeps its own master in alternate/audio (each board restores its own
                    # recording): list it too, or a file put in on that board was missing from the menu
                    for ad, tag in ((pd / "audio", "上傳"), (pd / "alternate" / "audio", "上傳（另一套分鏡）")):
                        if not ad.is_dir():
                            continue
                        for f in sorted(ad.iterdir()):
                            if f.suffix.lower() in AUDIO_EXT and f.is_file():
                                out.append({"name": f"{tag}：{f.name}", "folder": s["title"], "path": str(f),
                                            "song_id": sid, "kind": "upload",
                                            "size_mb": round(f.stat().st_size / 1048576, 2)})
        return out

    @r.get("/api/mv/projects")
    def api_list_projects():
        cfg = configure()
        titles = {}
        try:
            titles = {s["song_id"]: s["title"] for s in ctx.library().list()}
        except OSError:
            pass
        projects = []
        for slug in core.list_project_slugs():
            try:
                p = load_project_dict(slug)
            except Exception:  # noqa: BLE001
                continue
            projects.append({"slug": slug, "title": p.get("title") or "（全新空白專案）",
                             "original_singer": p.get("original_singer", ""), "cover_singer": p.get("cover_singer", ""),
                             "timeline_count": len(p.get("timeline", [])), "audio_exists": os.path.exists(p.get("audio_file", "")),
                             "mv_exists": os.path.exists(p.get("output_mv", "")), "song_id": p["song_id"],
                             "song_title": titles.get(p["song_id"], ""),
                             "board": "director" if p.get("director_plan") else "simple",
                             "has_other_board": isinstance(p.get("storyboard_other"), dict),
                             "mtime": os.path.getmtime(Path(core.project_dir(slug)) / "project.json")})
        projects.sort(key=lambda x: x.get("mtime", 0), reverse=True)
        songs = [{"song_id": sid, "title": t} for sid, t in titles.items()]
        return {"projects": projects, "available_audios": available_audios(cfg), "songs": songs, "brand": brand()}

    @r.get("/api/mv/project/{slug}")
    def api_get_project(slug: str):
        configure()
        try:
            proj = load_project_dict(slug)
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        audio_probe = probe_media_file(proj.get("audio_file", ""))
        mv_probe = probe_media_file(proj.get("output_mv", ""))
        corrected = director.reconcile_scenes(proj)
        existing_img_max = count_existing_scene_images(proj.get("illust_dir", ""))
        tl_max = max([int(s.get("scene", 1)) for s in proj.get("timeline", [])] + [0])
        saved_sc_count = core.scene_count_of(proj)
        max_sc = max(tl_max, existing_img_max, saved_sc_count, core.slot_floor(proj))
        scenes = list_scene_images(proj.get("illust_dir", ""), max_scene=max_sc)
        whisper_segments = []
        w_path = proj.get("whisper_json", "")
        if w_path and os.path.exists(w_path):
            try:
                with open(w_path, "r", encoding="utf-8") as f:
                    w_raw = json.load(f)
                if isinstance(w_raw, dict) and "segments" in w_raw:
                    whisper_segments = w_raw["segments"]
                elif isinstance(w_raw, list):
                    whisper_segments = w_raw
            except Exception:  # noqa: BLE001
                pass
        verify_info = {"exists": False, "frames": []}
        if mv_probe.get("exists"):
            report_json = os.path.join(core.project_dir(slug), "verify", "verify_report.json")
            if os.path.exists(report_json):
                try:
                    with open(report_json, "r", encoding="utf-8") as f:
                        verify_info = json.load(f)
                except Exception:  # noqa: BLE001
                    pass
        if normalize_instrumental_fields(proj.get("timeline", [])):
            proj = save_project_dict(proj)
        active_photos = sum(1 for s in scenes if s.get("exists"))
        other_board_mode = ""
        other_photos = 0
        if isinstance(proj.get("storyboard_other"), dict):
            other_board_mode = "director" if proj["storyboard_other"].get("director_plan") else "simple"
            pdir = Path(core.project_dir(slug))
            other_dir = (pdir if proj.get("storyboard_alt") else pdir / "alternate") / "scenes"
            if other_dir.is_dir():
                omax = count_existing_scene_images(str(other_dir))
                if omax > 0:
                    other_photos = sum(
                        1 for s in list_scene_images(str(other_dir), max_scene=omax) if s.get("exists")
                    )
        board_guard = {
            "active_board": "director" if proj.get("director_plan") else "simple",
            "active_photos": active_photos,
            "other_board": other_board_mode,
            "other_photos": other_photos,
            "rendered_board": verify_info.get("storyboard") or "",
        }
        return {"project": proj, "instrument_photos": list_instrumental_photos(proj.get("illust_dir", ""), proj.get("timeline", [])),
                "audio_probe": audio_probe, "mv_probe": mv_probe, "scenes": scenes, "whisper_segments": whisper_segments,
                "verification": verify_info, "brand": brand(), "scene_corrections": corrected,
                "board_guard": board_guard,
                # image files in the project that did not come in through this page: not used, kept in that folder
                "not_imported": core.set_aside_foreign_photos(proj.get("illust_dir", ""))}

    @r.post("/api/mv/project/save")
    async def api_save_project(request: Request):
        configure()
        body = await request.json()
        try:
            proj = client_project({"project": body}, str(body.get("slug", "")))
            if not (Path(core.project_dir(proj["slug"])) / "project.json").is_file():
                return jerr(404, "找不到這個專案，請重新整理")
            return {"status": "ok", "project": save_project_dict(proj)}
        except core.StoryboardConflict as exc:
            return jerr(409, str(exc))
        except ProjectNotFound as exc:
            return jerr(404, str(exc))

    @r.post("/api/mv/projects/delete")
    async def api_delete_projects(request: Request):
        configure()
        body = await request.json()
        deleted, busy = [], []
        for s in body.get("slugs", []):
            try:
                sid, name = core.parse_slug(str(s))
            except ProjectNotFound:
                continue
            # any job of the song (a render, AI pictures, Whisper), or pictures still being put in
            if ctx.song_busy(sid) or (ai_live() and ai_run["slug"] == str(s)):
                busy.append(str(s))
                continue
            pdir = Path(core.project_dir(str(s)))
            if pdir.is_dir() and pdir.parent == core.song_dir(sid) / "mv" and core.NAME_RE.match(pdir.name):
                shutil.rmtree(pdir, ignore_errors=True)
                deleted.append(str(s))
        return {"status": "ok", "deleted": deleted, "busy": busy, "remaining": core.list_project_slugs()}

    @r.post("/api/mv/project/create")
    async def api_create_project(request: Request):
        cfg = configure()
        body = await request.json()
        sid = str(body.get("song_id", ""))
        try:
            song = ctx.library().get(sid)
        except LibraryError:
            return jerr(400, "請先選擇這個 MV 用的歌曲")
        name = re.sub(r"[^a-z0-9_-]", "_", str(body.get("slug", "")).lower()).strip("_-")[:40]
        if not name or not core.NAME_RE.match(name):
            name = f"mv_{int(time.time())}"
        slug = f"{sid}_{name}"
        if (Path(core.project_dir(slug)) / "project.json").exists():
            return jerr(409, f"這首歌已經有叫「{name}」的專案，請換一個代碼")
        title = sanitize_no_ai(body.get("title") or song["title"], song["title"])[:120]
        audio_file = str(body.get("audio_file", "")).strip()
        if not audio_file:
            src = song.get("source") or {}
            audio_file = str(ctx.library().song_dir(sid) / src["audio"]) if src.get("audio") else ""
        if audio_file and not os.path.exists(audio_file):
            audio_file = ""
        probe = probe_media_file(audio_file)
        try:   # 0＝先不開照片槽位（對齊歌詞後跟著句數出現）
            scene_count = max(0, min(MAX_SCENES, int(body.get("scene_count", 12))))
        except (TypeError, ValueError):
            scene_count = 12
        lang = "en" if settings_mod.effective_language(cfg) == "en" else "zh"
        proj = {"slug": slug, "title": title, "title_spaced": core.default_title_spaced(title),
                "lyricist": sanitize_no_ai(body.get("lyricist", ""), ""), "composer": sanitize_no_ai(body.get("composer", ""), ""),
                "arranger": sanitize_no_ai(body.get("arranger", ""), ""),
                "original_singer": sanitize_no_ai(body.get("original_singer", ""), ""),
                "cover_singer": core.BRAND["singer"], "studio": core.BRAND["studio"], "credit_lang": lang,
                "intro_desc": core.default_intro(lang), "outro_desc": "",
                # old MV Studio started new projects with this picture style filled in
                "style_theme": body.get("style_theme") or STYLE_THEME_DEFAULT[lang], "audio_file": audio_file,
                "output_mv": f"{core.safe_file_title(title, name)}_MV.mp4", "scene_count": scene_count, "slots_follow_lines": scene_count == 0,
                "early_lead_sec": -0.70, "tail_extend_sec": 2.50, "timeline": [],
                # [2026-11-17] asked for by the user: a new project starts with random transitions (a project
                # made before keeps what it has; one without the field is still one fixed cross-fade)
                "transition_mode": "random",
                "transition_pool": len(core.TRANSITION_KEYS),
                "transition_seed": (int(hashlib.sha256(slug.encode("utf-8")).hexdigest()[:8], 16) & 0x7FFFFFFF) or 1,
                # [2026-12-03] asked for by the user: a new project starts with camera motion on (random, strong 20%)
                # (a project made before keeps what it has)
                "motion_enabled": True,
                "motion_mode": "random",
                "motion_amount": "strong",
                "motion_seed": (int(hashlib.sha256(f"{slug}:motion".encode("utf-8")).hexdigest()[:8], 16) & 0x7FFFFFFF) or 1}
        proj["outro_desc"] = core.default_outro(proj)
        (Path(core.project_dir(slug)) / "scenes").mkdir(parents=True, exist_ok=True)
        core.accepted_photos(str(Path(core.project_dir(slug)) / "scenes"))    # starts the (empty) list of photos
        saved = save_project_dict(proj)
        return {"status": "ok", "project": saved, "audio_probe": probe}

    @r.post("/api/mv/project/import")
    async def api_import_project(request: Request):
        """A project JSON (exported here or by the old MV Studio) becomes a new project of a song.
        Timeline, texts and settings are kept. Old JSONs carry full paths: the photos, Whisper result and
        finished MV found there are copied in, and audio outside the library is copied into the project.
        If the project already exists the page is asked first (replace: true overwrites, false makes a copy)."""
        configure()
        return await asyncio.to_thread(import_project, await request.json())      # copies photos and an MV: takes a while

    def import_project(body: Dict[str, Any]):
        sid = str(body.get("song_id", ""))
        src = body.get("project")
        if not isinstance(src, dict):
            return jerr(400, "JSON 格式無效")
        try:
            song = ctx.library().get(sid)
        except LibraryError:
            return jerr(400, "請先選一個專案（決定要匯入到哪一首歌），再匯入")
        base = re.sub(r"[^a-z0-9_-]", "_", str(src.get("name") or src.get("slug") or "imported").lower()).strip("_-")[:30] or "imported"
        if base.startswith(sid + "_"):
            base = base[len(sid) + 1:] or "imported"
        name, n = base, 2
        replace = body.get("replace") is True   # old MV Studio: importing over the same project restored it
        if "replace" not in body and (Path(core.project_dir(f"{sid}_{name}")) / "project.json").exists():
            return JSONResponse({"status": "exists", "name": name}, status_code=409)
        while not replace and (Path(core.project_dir(f"{sid}_{name}")) / "project.json").exists():
            name, n = f"{base}_{n}", n + 1
        proj = {k: v for k, v in src.items() if k not in ("slug", "song_id", "name", "illust_dir", "whisper_json", "output_mv")}
        proj["slug"] = f"{sid}_{name}"
        pdir = Path(core.project_dir(proj["slug"]))
        # the board the JSON was exported from: the second board keeps its photos and Whisper result in alternate/
        board = core._resolve(dict(proj, output_mv="", audio_file=""))
        scenes, w_dst = Path(board["illust_dir"]), Path(board["whisper_json"])
        old = pdir / "project.json"
        if replace and old.is_file():
            if ctx.song_busy(sid):
                return jerr(409, "這首歌還有工作在進行（輸出、AI 繪圖或辨識），等它完成再覆蓋專案。")
            # other open pages still show the project as it was: they may not save it back over this one
            proj["storyboard_rev"] = load_project_dict(proj["slug"]).get("storyboard_rev")
            if proj["storyboard_rev"] is None:
                proj.pop("storyboard_rev")
        scenes.mkdir(parents=True, exist_ok=True)

        def copy_in(a: Path, b: Path) -> bool:
            """False when it is the same file (a JSON put back over the project it came from)."""
            if b.exists() and os.path.samefile(a, b):
                return False
            tmp = b.with_name(b.name + ".part")
            try:
                shutil.copy2(a, tmp)
                core.atomic_replace(tmp, b)
            finally:
                with suppress(OSError):
                    tmp.unlink(missing_ok=True)
            return True

        copied = {"photos": 0, "whisper": False, "mv": False, "audio": False}
        audio = str(src.get("audio_file") or "")
        if audio and os.path.isfile(audio):
            try:
                Path(audio).resolve().relative_to(songs_root().resolve())
            except (ValueError, OSError):
                # outside the library (e.g. the old AI_COVER_MV output): copy it into the project so the
                # page can play it (only library files are served)
                if Path(audio).suffix.lower() in AUDIO_EXT:
                    (pdir / "audio").mkdir(exist_ok=True)
                    dst = pdir / "audio" / Path(audio).name
                    copy_in(Path(audio), dst)
                    audio = str(dst)
                    copied["audio"] = True
        else:
            s_src = song.get("source") or {}
            audio = str(ctx.library().song_dir(sid) / s_src["audio"]) if s_src.get("audio") else ""
        proj["audio_file"] = audio
        # photos, the Whisper result and the finished MV the old project pointed to (old JSONs keep full paths)
        old_dir = str(src.get("illust_dir") or "")
        if old_dir and os.path.isdir(old_dir):
            to_copy = []
            for f in sorted(Path(old_dir).iterdir()):
                if f.is_file() and f.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"):
                    dst = scenes / f.name
                    if replace or not dst.exists():
                        to_copy.append((f, dst))
            if to_copy:
                core.accept_photos(str(scenes), [f for f, _ in to_copy])     # the user chose to import this project
                for f, dst in to_copy:
                    copied["photos"] += copy_in(f, dst)
        old_w = str(src.get("whisper_json") or "")
        if old_w and os.path.isfile(old_w):
            copied["whisper"] = copy_in(Path(old_w), w_dst)
        out_name = f"{core.safe_file_title(proj.get('title', ''), name)}_MV.mp4"
        old_mv = str(src.get("output_mv") or "")
        if old_mv and os.path.isfile(old_mv):
            (pdir / "output").mkdir(exist_ok=True)
            copied["mv"] = copy_in(Path(old_mv), pdir / "output" / out_name)
        proj["output_mv"] = out_name
        return {"status": "ok", "project": save_project_dict(proj, new_storyboard=bool(replace and old.is_file())),
                "copied": copied}

    def _fit_timeline_to_audio(proj: Dict[str, Any], probe: Dict[str, Any], min_dur: float) -> None:
        if proj.get("director_plan"):
            # Selecting a master after import must not rewrite the last shots.
            if probe.get("duration"):
                proj["audio_duration"] = float(probe["duration"])
            return
        if probe.get("exists") and probe.get("duration", 0) > min_dur and proj.get("timeline"):
            dur = round(float(probe["duration"]), 2)
            tl = proj["timeline"]
            if len(tl) == 3 and "請貼入歌詞" in str(tl[1].get("text", "")):
                intro_e = min(18.0, round(dur * 0.1, 2))
                outro_s = max(intro_e + 10.0, round(dur - min(18.0, dur * 0.1), 2))
                tl[0]["start"], tl[0]["end"] = 0.0, intro_e
                tl[1]["start"], tl[1]["end"] = intro_e, outro_s
                tl[2]["start"], tl[2]["end"] = outro_s, dur
            else:
                tl[-1]["end"] = dur
                if float(tl[-1].get("start", 0)) >= dur:
                    tl[-1]["start"] = max(0.0, round(dur - 12.0, 2))
                    if len(tl) >= 2:
                        tl[-2]["end"] = tl[-1]["start"]

    def _drop_whisper_if_audio_changed(proj: Dict[str, Any], old_audio: str, new_audio: str) -> None:
        if old_audio and new_audio and os.path.abspath(old_audio) != os.path.abspath(new_audio):
            w_p = proj.get("whisper_json", "")
            if w_p and os.path.exists(w_p):
                try:
                    os.remove(w_p)
                except OSError:
                    pass

    @r.post("/api/mv/select_audio")
    async def api_select_audio(request: Request):
        configure()
        body = await request.json()
        slug = str(body.get("slug", ""))
        try:
            proj = client_project(body, slug)
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        audio_file = str(body.get("audio_file", "")).strip()
        old_audio = load_project_dict(slug).get("audio_file", "")
        sdir = core.song_dir(proj["song_id"]).resolve()
        if audio_file and os.path.isfile(audio_file):
            # a saved take of this song (picked from the list, or its file chosen by hand): use the song's copy of
            # it, made once, as the sing page's 「完整 MV」 does
            take = take_for_path(ctx, audio_file)
            from .api_sing import video_id_for
            if take and take["video_id"] == video_id_for(proj["song_id"]):
                try:
                    rd = await asyncio.to_thread(render_for_take, ctx, proj["song_id"], take)
                except (OSError, ValueError) as exc:
                    return jerr(400, f"無法使用這筆錄音：{exc}")
                audio_file = str(ctx.library().song_dir(proj["song_id"]) / rd["path"])
            inside = True
            try:
                Path(audio_file).resolve().relative_to(sdir)
            except ValueError:
                inside = False
            if not inside:   # a file outside this song: keep a copy in the project (the old MV Studio did the same)
                ext = os.path.splitext(audio_file)[1].lower() or ".wav"
                if ext not in AUDIO_EXT:
                    return jerr(400, "這不是支援的音檔格式")
                target_dir = Path(proj["illust_dir"]).parent / "audio"
                target_dir.mkdir(parents=True, exist_ok=True)
                target = target_dir / f"{core.safe_file_title(proj.get('title', ''), proj['name'])}_master{ext}"
                shutil.copy2(audio_file, target)
                audio_file = str(target)
        elif audio_file:
            return jerr(400, f"找不到音檔：{audio_file}")
        proj["audio_file"] = audio_file
        probe = probe_media_file(audio_file)
        _fit_timeline_to_audio(proj, probe, 5)
        _drop_whisper_if_audio_changed(proj, old_audio, audio_file)
        saved = save_project_dict(proj)
        return {"status": "ok", "project": saved, "audio_probe": probe}

    @r.post("/api/mv/add_scene_slot")
    async def api_add_scene_slot(request: Request):
        configure()
        body = await request.json()
        try:
            proj = client_project(body, str(body.get("slug", "")))
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        existing_img_max = count_existing_scene_images(proj.get("illust_dir", ""))
        tl_max = max([int(s.get("scene", 1)) for s in proj.get("timeline", [])] + [0])
        cur_sc = max(tl_max, existing_img_max, core.scene_count_of(proj), core.scene_count_of({"scene_count": body.get("current_count", 12)}))
        new_sc = min(MAX_SCENES, cur_sc + 1)
        proj["scene_count"] = new_sc
        saved = save_project_dict(proj)
        scenes = list_scene_images(saved.get("illust_dir", ""), max_scene=new_sc)
        return {"status": "ok", "new_scene_id": new_sc, "scenes": scenes, "project": saved}

    # ------------------------------------------------------------------ lyrics / alignment
    @r.post("/api/mv/paste_lyrics")
    async def api_paste_lyrics(request: Request):
        configure()
        body = await request.json()
        slug = str(body.get("slug", ""))
        raw_text = str(body.get("lyrics_text", "")).strip()
        mode = body.get("mode", "whisper_align")
        early_lead = float(body.get("early_lead", -0.70))
        tail_ext = float(body.get("tail_extend", 2.50))
        apply_lead_lrc = bool(body.get("apply_lead_lrc", True))
        force_whisper = bool(body.get("force_whisper", False))
        warning_notes: List[str] = []
        try:
            proj = load_project_dict(slug)
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        if isinstance(body.get("project"), dict):
            inc = body["project"]
            if inc.get("storyboard_rev") != proj.get("storyboard_rev"):
                return jerr(409, "分鏡已切換，請重新載入專案再對齊。")
            for k in ("title", "title_spaced", "lyricist", "composer", "arranger", "original_singer", "cover_singer", "studio",
                      "style_theme", "intro_desc", "outro_desc", "trans_duration", "scene_count", "transition_mode",
                      "transition_style", "transition_seed", "transition_pool", "spectrum_enabled", "karaoke_enabled", "spectrum_color",
                      "whisper_lead_only", "karaoke_timing", "karaoke_advance", *lyric_style.FIELDS, "credit_lang",
                      "cinema_scene_focus", "cinema_rack_focus", "cinema_mode", "cinema_mood_auto"):
                if inc.get(k) is not None and str(inc.get(k)) != "":
                    proj[k] = inc[k]
            if inc.get("audio_file"):
                proj["audio_file"] = core._abs_audio(proj["song_id"], core._rel_audio(proj["song_id"], str(inc["audio_file"])))

        audio_file_path = str(proj.get("audio_file", "")).strip()
        probe = probe_media_file(audio_file_path)
        total_dur = probe.get("duration", 240.0) if probe.get("exists") else 240.0
        raw_lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
        scene_tag_re = re.compile(r"^\[Scene\s*(\d+)\]\s*(.*)$", re.IGNORECASE)

        def extract_scene_tag(line_str: str, default_sc: int):
            m_sc = scene_tag_re.match(line_str.strip())
            if m_sc:
                return int(m_sc.group(1)), normalize_tilde(m_sc.group(2).strip())
            return default_sc, normalize_tilde(line_str.strip())

        lrc_pattern = re.compile(r"^\[(\d+):(\d+(?:\.\d+)?)\]\s*(.*)$")
        parsed_lrc = []
        tagged = set()
        for i, ln in enumerate(raw_lines):
            m = lrc_pattern.match(ln)
            if m:
                sec = round(int(m.group(1)) * 60 + float(m.group(2)), 2)
                sc_num, rem_txt = extract_scene_tag(m.group(3).strip(), min(MAX_SCENES, i + 1))
                txt = sanitize_no_ai(rem_txt, rem_txt)
                if txt:
                    if scene_tag_re.match(m.group(3).strip()):
                        tagged.add(len(parsed_lrc))
                    parsed_lrc.append((sec, sc_num, txt))

        def check_scenes(timeline):
            if tagged or any(scene_tag_re.match(line) for line in raw_lines):
                # Preserve the user's explicit [Scene] choices across reloads.
                for s in timeline:
                    if s.get("type", "lyric") == "lyric":
                        s["manual_scene"] = True
            fixed = director.reconcile_scenes(proj)
            if fixed:
                warning_notes.append(f"已依導演劇本校正 {fixed} 段配圖，保留字幕時間。")

        if parsed_lrc and mode in ("lrc_or_even", "whisper_align"):
            new_tl = []
            first_st = parsed_lrc[0][0]
            if first_st > 3.0:
                new_tl.append({"scene": 1, "start": 0.00, "end": first_st, "text": f"～ 前奏 · {proj.get('title', '')} ～",
                               "type": "intro", "display": "photo_text", "note": "前奏"})
            for i, (st, sc_num, txt) in enumerate(parsed_lrc):
                tp = "interlude" if txt.startswith("～") and "間奏" in txt else ("outro" if txt.startswith("～") and "尾奏" in txt else ("intro" if i == 0 and txt.startswith("～") else "lyric"))
                adj_st = max(0.0, round(st + early_lead, 2)) if (apply_lead_lrc and tp == "lyric") else st
                if new_tl:
                    new_tl[-1]["end"] = adj_st
                nxt_raw = parsed_lrc[i + 1][0] if i + 1 < len(parsed_lrc) else max(adj_st + 6.0, total_dur - 15.0)
                et = max(adj_st + 0.5, round(nxt_raw + (early_lead if apply_lead_lrc else 0.0), 2))
                if et > total_dur > adj_st + 0.5:   # [Claude 2026-11-15] 最後一句不超過歌曲長度（不然尾奏卡會是負的）
                    et = round(total_dur, 2)
                new_tl.append({"scene": sc_num, "start": adj_st, "end": et, "text": txt, "type": tp,
                               "note": f"LRC 匯入 (已套用 {early_lead}s 提前進字)" if (apply_lead_lrc and tp == "lyric") else "LRC 時間碼匯入"})
            if new_tl[-1]["type"] != "outro" and new_tl[-1]["end"] < total_dur:
                new_tl.append({"scene": min(MAX_SCENES, new_tl[-1]["scene"]), "start": new_tl[-1]["end"], "end": total_dur,
                               "text": f"～ 尾奏 · {proj.get('title', '')} 感謝聆聽 ～", "type": "outro", "note": "片尾名牌卡"})
            existing_full = (body.get("project", {}).get("timeline") if isinstance(body.get("project"), dict) else None) or proj.get("timeline", [])
            user_ivs = [s for s in existing_full if is_user_interlude(s)]
            existing_tl = [s for s in existing_full if not is_user_interlude(s)]
            if existing_tl:
                new_tl = apply_anchor_locks(new_tl, existing_tl, total_dur)
                locked_cnt = sum(1 for s in new_tl if s.get("locked"))
                if locked_cnt > 0:
                    warning_notes.append(f"🔒 定錨保護生效：已為您精準凍結 {locked_cnt} 個定錨段落（時間 100% 不變），其餘段落已完成 Whisper 重新對齊！")
            new_tl, iv_notes = restore_instrumentals(new_tl, existing_full, user_ivs, total_dur)
            warning_notes.extend(iv_notes)
            proj["timeline"] = new_tl
            proj["early_lead_applied"] = early_lead if apply_lead_lrc else 0.0
            check_scenes(new_tl)
            saved = save_project_dict(proj)
            return {"status": "ok", "mode_used": "lrc", "count": len(new_tl), "project": saved,
                    "warning": " ".join(warning_notes) if warning_notes else ""}

        filtered_pairs = []
        role_scene: Dict[str, int] = {}
        line_pos: List[int] = []
        pos = 0
        for ln in raw_lines:
            sc_t, rem_t = extract_scene_tag(ln, -1)
            if not rem_t or "請貼入歌詞或執行 Whisper" in rem_t:
                continue
            pos += 1
            if rem_t.startswith("～") and ("前奏" in rem_t or "尾奏" in rem_t or "感謝聆聽" in rem_t):
                role_scene["intro" if "前奏" in rem_t else "outro"] = sc_t if sc_t > 0 else min(MAX_SCENES, pos)
                continue
            filtered_pairs.append((sc_t, sanitize_no_ai(rem_t, rem_t)))
            line_pos.append(min(MAX_SCENES, pos))

        existing_sc_count = count_existing_scene_images(proj.get("illust_dir", "")) or core.scene_count_of(proj)

        if mode == "replace_text_only":
            if not filtered_pairs:
                return JSONResponse(status_code=400, content={"status": "error", "detail": "貼上的字幕內容不能為空！請先在字幕框輸入或貼上歌詞。"})
            tl = proj.get("timeline", [])
            lyric_indices = [i for i, s in enumerate(tl) if s.get("type", "lyric") == "lyric" and not str(s.get("text", "")).startswith("～")]
            if not lyric_indices:
                line_pairs = [(p[0] if p[0] > 0 else line_pos[idx], p[1]) for idx, p in enumerate(filtered_pairs)]
                target_sc_max = max(existing_sc_count, len(line_pairs))
                proj["scene_count"] = target_sc_max
                proj["timeline"] = build_guaranteed_fallback_timeline(line_pairs=line_pairs, total_dur=total_dur, early_lead=early_lead,
                                                                      title=proj.get("title", ""), target_scene_count=target_sc_max)
                proj["early_lead_applied"] = early_lead
                check_scenes(proj["timeline"])
                saved = save_project_dict(proj)
                return {"status": "ok", "mode_used": "replace_text_only_init", "count": len(proj["timeline"]),
                        "lyric_count": len(line_pairs),
                        "warning": "💡 提醒：因原本尚未建立時間軸，系統已自動為您貼上的歌詞配置連續時間軸並填入右側照片卡片！",
                        "project": saved}
            replaced = 0
            for idx_pos, (sc_num, line_txt) in zip(lyric_indices, filtered_pairs):
                tl[idx_pos]["text"] = line_txt
                if sc_num > 0:
                    tl[idx_pos]["scene"] = sc_num
                    tl[idx_pos]["manual_scene"] = True
                replaced += 1
            saved = save_project_dict(proj)
            return {"status": "ok", "mode_used": "replace_text_only", "count": replaced, "lyric_count": replaced, "project": saved}

        clean_lines = [p[1] for p in filtered_pairs]
        scene_nums = [p[0] if p[0] > 0 else line_pos[idx] for idx, p in enumerate(filtered_pairs)]
        line_pairs = list(zip(scene_nums, clean_lines))
        target_sc_max = max([existing_sc_count, len(line_pairs) or 12] + scene_nums + list(role_scene.values()))
        proj["scene_count"] = target_sc_max

        existing_full = (body.get("project", {}).get("timeline") if isinstance(body.get("project"), dict) else None) or proj.get("timeline", [])
        user_ivs = [s for s in existing_full if is_user_interlude(s)]
        existing_tl = [s for s in existing_full if not is_user_interlude(s)]
        align_kwargs: Dict[str, Any] = {}

        def _align(**kw):
            align_kwargs.clear()
            align_kwargs.update(kw)
            return align_timeline_with_anchors_and_whisper(**kw)

        if not clean_lines and existing_tl:
            existing_lyrics = [(int(s.get("scene", 1)), sanitize_no_ai(s.get("text", ""))) for s in existing_tl
                               if (s.get("type", "lyric") == "lyric" and not str(s.get("text", "")).startswith("～")) or is_kept_instrumental_line(s)]
            if existing_lyrics:
                line_pairs = existing_lyrics
                clean_lines = [p[1] for p in line_pairs]
                target_sc_max = max(existing_sc_count, len(line_pairs) or 12)
                proj["scene_count"] = target_sc_max

        fallback_used = False
        whisper_src = "none"
        has_existing_lyrics = any(s.get("type", "lyric") == "lyric" and not str(s.get("text", "")).startswith("～") for s in (existing_tl or []))

        def _keep_timeline(reason: str, status_code: int = 409):
            local_update(False, "whisper", 0, "⚠️ 時間軸沒有變更", reason)
            return JSONResponse(status_code=status_code, content={"status": "error", "keep_timeline": True,
                                                                  "detail": f"{reason}（目前的時間軸沒有變更）"})

        try:
            if mode == "whisper_align":
                if not audio_file_path or not os.path.exists(audio_file_path):
                    if has_existing_lyrics:
                        return _keep_timeline("還沒有選擇母帶音檔，無法用 Whisper 對齊；請先在「🎵 母帶音源」選音檔", 400)
                    fallback_used = True
                    warning_notes.append("⚠️ 提醒：您尚未在上方「🎵 母帶音源」選擇母帶音檔！系統已先幫右側照片自動分配預設連續時間軸（您可先微調秒數）；"
                                         "若要使用 Whisper 語音辨識對齊，請先在「🎵 母帶音源」的下拉選單挑選音檔後再按一次！")
                    new_tl = _align(existing_timeline=existing_tl, line_pairs=line_pairs, w_segs=[], total_dur=total_dur,
                                    early_lead=early_lead, tail_ext=tail_ext, title=proj.get("title", ""), target_scene_count=target_sc_max)
                else:
                    w_path = proj["whisper_json"]
                    w_segs = []
                    cache_valid = False
                    if not force_whisper and os.path.exists(w_path):
                        try:
                            with open(w_path, "r", encoding="utf-8") as f:
                                w_data = json.load(f)
                            if isinstance(w_data, dict):
                                cached_dur = float(w_data.get("duration", 0.0))
                                cached_segs = w_data.get("segments", [])
                                cached_au = str(w_data.get("audio_file", ""))
                                same_au = (not cached_au) or (os.path.abspath(cached_au).lower() == os.path.abspath(audio_file_path).lower())
                                same_lead = bool(w_data.get("lead_requested", False)) == bool(proj.get("whisper_lead_only", False))
                                same_version = not w_data.get("audio_mtime") or int(w_data["audio_mtime"]) == int(os.path.getmtime(audio_file_path))
                                if cached_segs and same_au and same_version and same_lead and w_data.get("pipeline") == WHISPER_PIPELINE and (cached_dur <= 0 or abs(cached_dur - total_dur) < 2.5):
                                    w_segs = cached_segs
                                    cache_valid = True
                                    whisper_src = "cache"
                        except Exception:  # noqa: BLE001
                            w_segs = []
                    if cache_valid and w_segs:
                        local_update(True, "whisper", 45, "🎙️ 正在讀取 Whisper 逐字聲學定位快取...", os.path.basename(w_path))
                    else:
                        try:
                            w_segs, whisper_src = await run_whisper(proj, True)
                        except Exception as w_err:  # noqa: BLE001
                            if has_existing_lyrics:
                                return _keep_timeline(f"Whisper 沒有完成：{w_err}")
                            fallback_used = True
                            warning_notes.append(f"⚠️ Whisper 語音分析中途發生異常（{w_err}），系統已自動啟動容錯保底機制，為您填滿全部 {target_sc_max} 張照片的連續時間軸，您可直接微調秒數！")
                            w_segs = []
                    lyric_anchors = [s for s in (existing_tl or []) if s.get("locked") and s.get("type", "lyric") == "lyric"
                                     and not str(s.get("text", "")).startswith("～")]
                    if w_segs and lyric_anchors and clean_lines:
                        # only with anchors: what Whisper heard again between them (without anchors: as before)
                        w_segs, heard_note = await relisten_gaps(
                            proj, w_segs, lyric_anchors, [t for t in clean_lines if not str(t).startswith("～")], total_dur)
                        if heard_note:
                            warning_notes.append(heard_note)
                    if w_segs:
                        if not clean_lines:
                            local_update(True, "whisper", 85, f"⚡ [階段 3/3] 正在依 Whisper 聲學自動切分並配對右側 {target_sc_max} 張分鏡圖...",
                                         f"套用 {early_lead}s 提前進字與無縫轉場銜接")
                            warning_notes.append(f"💡 提醒：因左側字幕框尚未貼入自訂歌詞，系統已自動用 Whisper 聽音辨識出的詞句填滿右側 {target_sc_max} 張照片的時間與字幕！"
                                                 "若台語/國語同音字有誤差，您可直接在卡片上改字，或貼上正確歌詞後點「✏️ 僅替換歌詞文字（保留時間）」。")
                            new_tl = auto_generate_timeline_from_whisper_only(w_segs=w_segs, total_dur=total_dur, early_lead=early_lead,
                                                                              tail_ext=tail_ext, title=proj.get("title", ""), target_scene_count=target_sc_max)
                            if existing_tl:
                                new_tl = apply_anchor_locks(new_tl, existing_tl, total_dur, w_segs, early_lead, tail_ext, proj.get("title", ""))
                        else:
                            local_update(True, "whisper", 85, f"⚡ [階段 3/3] 正在執行全局字詞流 DP 對齊 ({len(clean_lines)} 句歌詞 ↔ 右側分鏡)...",
                                         f"套用 {early_lead}s 提前進字與 +{tail_ext}s 尾韻延展（嚴格定錨約束）")
                            new_tl = _align(existing_timeline=existing_tl, line_pairs=line_pairs, w_segs=w_segs, total_dur=total_dur,
                                            early_lead=early_lead, tail_ext=tail_ext, title=proj.get("title", ""), target_scene_count=target_sc_max)
                            missing = unsung_sections(line_pairs, w_segs)
                            if missing:
                                def _mmss(sec: float) -> str:
                                    return f"{int(sec) // 60}:{int(sec) % 60:02d}"
                                spots = "、".join(f"{_mmss(u['start'])}–{_mmss(u['end'])}「{u['text'][:10]}…」" for u in missing[:6])
                                warning_notes.append(f"⚠️ 有 {len(missing)} 段聽得到歌聲、但貼上的歌詞沒有對應的句子：{spots}。"
                                                     "可能是歌詞少貼了重複的段落；補上後再按一次對齊。")
                    else:
                        if has_existing_lyrics:
                            return _keep_timeline("Whisper 沒有偵測到人聲")
                        fallback_used = True
                        if not warning_notes:
                            warning_notes.append(f"⚠️ Whisper 未偵測到有效人聲片段，系統已自動啟動保底機制，幫右側 {target_sc_max} 張照片分配連續時間軸，您可直接微調秒數！")
                        new_tl = _align(existing_timeline=existing_tl, line_pairs=line_pairs, w_segs=[], total_dur=total_dur,
                                        early_lead=early_lead, tail_ext=tail_ext, title=proj.get("title", ""), target_scene_count=target_sc_max)
            else:
                if not clean_lines:
                    warning_notes.append(f"💡 提醒：您尚未貼入歌詞，系統已先為右側 {target_sc_max} 張照片平均分配連續時間軸，您可直接微調時間或輸入歌詞！")
                new_tl = _align(existing_timeline=existing_tl, line_pairs=line_pairs, w_segs=[], total_dur=total_dur,
                                early_lead=early_lead, tail_ext=tail_ext, title=proj.get("title", ""), target_scene_count=target_sc_max)

            new_tl = enforce_anchor_invariants(new_tl, existing_tl, total_dur)
            for _role, _sc in role_scene.items():
                _segs = [x for x in new_tl if x.get("type") == _role]
                if _segs:
                    (_segs[0] if _role == "intro" else _segs[-1])["scene"] = _sc
            locked_cnt = sum(1 for s in new_tl if s.get("locked"))
            if locked_cnt > 0:
                warning_notes.append(f"🔒 定錨保護生效：已為您精準凍結 {locked_cnt} 個定錨段落（時間 100% 不變），其餘段落已完成 Whisper 重新對齊！")
            realign = None
            if align_kwargs:
                def _realign(anchors, _kw=dict(align_kwargs)):
                    return enforce_anchor_invariants(align_timeline_with_anchors_and_whisper(**_kw, interlude_anchors=anchors), existing_tl, total_dur)
                realign = _realign
            new_tl, iv_notes = restore_instrumentals(new_tl, existing_full, user_ivs, total_dur, realign)
            warning_notes.extend(iv_notes)
            proj["timeline"] = new_tl
            proj["early_lead_sec"] = early_lead
            proj["early_lead_applied"] = early_lead
            proj["tail_extend_sec"] = tail_ext
            check_scenes(new_tl)
            saved = save_project_dict(proj)
            lyric_cnt = sum(1 for s in new_tl if s.get("type") == "lyric")
            local_update(False, "whisper", 100, f"✔ 時間軸自動配置完成！(共 {lyric_cnt} 段分鏡，已套用 {early_lead}s 提前進字)", "")
            return {"status": "ok", "mode_used": "fallback_even" if fallback_used else mode, "fallback_used": fallback_used,
                    "warning": " ".join(warning_notes) if warning_notes else "", "whisper_source": whisper_src,
                    "lyric_count": lyric_cnt, "count": len(new_tl), "project": saved}
        except Exception as unexpected_err:  # noqa: BLE001
            if has_existing_lyrics:
                return _keep_timeline(f"對齊時發生錯誤：{unexpected_err}", 500)
            new_tl = build_guaranteed_fallback_timeline(line_pairs=line_pairs, total_dur=total_dur, early_lead=early_lead,
                                                        title=proj.get("title", ""), target_scene_count=target_sc_max)
            if existing_tl:
                new_tl = apply_anchor_locks(new_tl, existing_tl, total_dur)
                locked_cnt = sum(1 for s in new_tl if s.get("locked"))
                if locked_cnt > 0:
                    warning_notes.append(f"🔒 定錨保護生效：已為您精準凍結 {locked_cnt} 個定錨段落（時間 100% 不變），其餘段落已完成 Whisper 重新對齊！")
            new_tl, _ = restore_instrumentals(new_tl, existing_full, user_ivs, total_dur)
            proj["timeline"] = new_tl
            proj["early_lead_applied"] = early_lead
            check_scenes(new_tl)
            saved = save_project_dict(proj)
            lyric_cnt = sum(1 for s in new_tl if s.get("type") == "lyric")
            w_msg = f"⚠️ 對齊過程發生例外（{unexpected_err}），系統已自動切換保底機制填滿全部 {lyric_cnt} 張照片的時間軸，您現在可直接微調秒數！"
            local_update(False, "whisper", 100, "✔ 已啟動保底時間軸配置完成", w_msg)
            return {"status": "ok", "mode_used": "fallback_even", "fallback_used": True, "warning": w_msg,
                    "whisper_source": "fallback", "lyric_count": lyric_cnt, "count": len(new_tl), "project": saved}
        finally:
            local_progress["active"] = False

    @r.post("/api/mv/apply_early_lead")
    async def api_apply_early_lead(request: Request):
        """The input box is the total lead; only the difference to what the timeline already has is applied."""
        configure()
        body = await request.json()
        try:
            proj = client_project(body, str(body.get("slug", "")))
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        target = round(float(body.get("shift_sec", -0.70)), 2)
        tl = proj.get("timeline", [])
        applied = proj.get("early_lead_applied")
        applied = round(float(applied), 2) if applied is not None else -0.70
        delta = round(target - applied, 2)
        if abs(delta) < 0.005 or not tl:
            proj["early_lead_sec"] = target
            proj["early_lead_applied"] = applied if tl else target
            saved = save_project_dict(proj)
            return {"status": "ok", "shifted_count": 0, "shift_sec": target, "delta": 0.0, "applied": saved.get("early_lead_applied"),
                    "project": saved, "message": f"目前時間軸已經是提前 {target}s，不需要再移動"}
        orig_tl = json.loads(json.dumps(tl))
        total_dur = float(proj.get("audio_duration") or (tl[-1]["end"] if tl else 240.0))
        shifted_count = 0

        def _shifts(seg) -> bool:
            return (not seg.get("locked")) and seg.get("type", "lyric") == "lyric" \
                and not str(seg.get("text", "")).strip().startswith(("～", "~"))

        for i, seg in enumerate(tl):
            if not _shifts(seg):
                continue
            prev_locked = (i > 0 and tl[i - 1].get("locked"))
            min_st = (tl[i - 1]["end"] if prev_locked else (float(tl[i - 1]["start"]) + 0.40 if i > 0 else 0.0))
            new_st = round(float(seg["start"]) + delta, 2)
            if i + 1 < len(tl):
                nxt = tl[i + 1]
                nxt_st = float(nxt["start"]) + (delta if _shifts(nxt) else 0.0)
                new_st = min(new_st, round(nxt_st - 0.40, 2))
            new_st = max(round(min_st, 2), new_st)
            seg["start"] = new_st
            if i > 0 and not prev_locked:
                tl[i - 1]["end"] = new_st
            shifted_count += 1
        proj["timeline"] = enforce_anchor_invariants(tl, orig_tl, total_dur)
        proj["early_lead_sec"] = target
        proj["early_lead_applied"] = target
        saved = save_project_dict(proj)
        return {"status": "ok", "shifted_count": shifted_count, "shift_sec": target, "delta": delta, "applied": target,
                "project": saved, "message": f"已從提前 {applied}s 調整成提前 {target}s（移動 {delta:+.2f}s）"}

    # ------------------------------------------------------------------ preview / render / verify / whisper
    @r.post("/api/mv/preview_frame")
    async def api_preview_frame(request: Request):
        configure()
        body = await request.json()
        slug = str(body.get("slug", ""))
        seg_idx = int(body.get("seg_idx", 0))
        try:
            proj = client_project(body, slug)
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        tl = proj.get("timeline", [])
        if not tl:
            seg = {"scene": max(1, seg_idx if seg_idx > 0 else 1), "start": 0.0, "end": 10.0,
                   "text": proj.get("title") or "分鏡畫面預覽", "type": "lyric"}
        else:
            if seg_idx < 0 or seg_idx >= len(tl):
                seg_idx = 0
            seg = tl[seg_idx]
        if tl and lyric_style.animation(proj) != "off" and core.karaoke_enabled_for(seg):
            frame = await asyncio.to_thread(lambda: subtitles.Track(proj).preview(seg_idx))
        else:
            frame = await asyncio.to_thread(render_single_styled_frame, proj, seg)
        prev_dir = Path(core.project_dir(proj["slug"])) / "previews"
        prev_dir.mkdir(parents=True, exist_ok=True)
        for old in sorted(prev_dir.glob("preview_*.png"), key=lambda f: int(f.stem.rsplit("_", 1)[-1])
                          if f.stem.rsplit("_", 1)[-1].isdigit() else 0)[:-20]:   # keep the last 20 made
            try:
                old.unlink(missing_ok=True)
            except OSError:   # shown somewhere right now; the next preview tries again
                pass
        out_p = prev_dir / f"preview_{seg_idx}_{int(time.time() * 1000)}.png"
        await asyncio.to_thread(frame.save, out_p, compress_level=1)
        return {"status": "ok", "preview_path": str(out_p), "segment": seg}

    @r.post("/api/mv/render")
    async def api_render_mv(request: Request):
        cfg = configure()
        body = await request.json()
        try:
            if "project" in body:
                proj = client_project(body, str(body["project"].get("slug", "")))
            else:
                proj = load_project_dict(str(body.get("slug", "")))
            corrected = director.reconcile_scenes(proj)
            if corrected or "project" in body:
                proj = save_project_dict(proj)
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        if not os.path.exists(proj.get("audio_file", "")):
            return jerr(500, f"MV 合成失敗：找不到指定的音源檔案：{proj.get('audio_file', '')}")
        payload = {"slug": proj["slug"], "library_root": str(cfg["library_dir"]),
                   "brand": {"singer": core.BRAND["singer"], "studio": core.BRAND["studio"], "lang": core.BRAND["lang"]}}
        jid = start_job("mv_render", "mv_render.py", payload, f"MV: {proj.get('title') or proj['name']}",
                        proj["song_id"], 4 * 3600)
        job = await wait_job(jid)
        if job["status"] == "cancelled":
            local_update(False, "render", 0, "⏹️ 已取消 MV 合成", "")
            return JSONResponse(status_code=409, content={"status": "cancelled", "detail": "已取消 MV 合成"})
        if job["status"] != "succeeded":
            msg = job.get("error_message") or job.get("error_code") or "未知錯誤"
            local_update(False, "render", 0, "❌ MV 合成失敗", str(msg)[:300])
            return JSONResponse(status_code=500, content={"status": "error", "detail": f"MV 合成失敗：{msg}"})
        res = job.get("result") or {}
        if corrected:
            res.update(scene_corrections=corrected, timeline=proj["timeline"])
        local_update(False, "render", 100, f"🎉《{proj.get('title', '')}》{core.render_label(proj)} MV 合成渲染與驗收完成！(耗時 {res.get('elapsed_sec', '?')}s)",
                     f"編碼器：{res.get('encoder', '')} | 輸出：{res.get('output_mv', '')}")
        return res

    @r.post("/api/mv/swap_audio")
    async def api_swap_audio(request: Request):
        """[2026-11-19] 「只換音軌」: the rendered MV with the song's audio as it is chosen now, picture as it is.
        "check": true only says the lengths (the page asks first); otherwise it swaps."""
        configure()
        body = await request.json()
        try:
            proj = load_project_dict(str(body.get("slug", "")))
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        job = job_state()
        if job and current["kind"] == "render":
            return jerr(409, "MV 正在渲染，等它完成再換音軌")
        output_mv = proj.get("output_mv") or core.default_output_mv(proj)
        try:
            if body.get("check"):
                return {"status": "ok", **(await asyncio.to_thread(core.audio_swap_check, output_mv, proj.get("audio_file", "")))}
            local_update(True, "swap_audio", 30, "🔁 正在換 MV 的音軌（畫面不重新渲染）…", os.path.basename(proj.get("audio_file", "")))
            res = await asyncio.to_thread(core.swap_mv_audio, output_mv, proj.get("audio_file", ""))
        except FileNotFoundError as e:
            local_update(False, "swap_audio", 0, "", "")
            return jerr(409, str(e))
        except Exception as e:  # noqa: BLE001
            local_update(False, "swap_audio", 0, "❌ 換音軌失敗", str(e)[:300])
            return jerr(500, str(e))
        local_update(False, "swap_audio", 100, f"🔁 已換好音軌（{res['elapsed_sec']}s）", res["audio_name"])
        return {"status": "ok", **res}

    @r.post("/api/mv/verify")
    async def api_verify_mv(request: Request):
        configure()
        body = await request.json()
        try:
            proj = load_project_dict(str(body.get("slug", "")))
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        return await asyncio.to_thread(execute_mv_verification, proj, body.get("timestamps"))

    @r.post("/api/mv/whisper_analyze")
    async def api_whisper_analyze(request: Request):
        configure()
        body = await request.json()
        force_rerun = bool(body.get("force_rerun", False))
        try:
            proj = load_project_dict(str(body.get("slug", "")))
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        audio_file = proj.get("audio_file", "")
        if not os.path.exists(audio_file):
            return jerr(400, f"音源檔案不存在: {audio_file}")
        w_json = proj["whisper_json"]
        if os.path.exists(w_json) and not force_rerun:
            local_update(False, "whisper", 100, "✔ 已載入 Whisper 逐字聲學快取", os.path.basename(w_json))
            with open(w_json, "r", encoding="utf-8") as f:
                data = json.load(f)
            segs = data.get("segments", data) if isinstance(data, dict) else data
            return {"status": "ok", "source": "cache", "whisper_json": w_json, "segments": segs}
        try:
            out_segs, src_lbl = await run_whisper(proj, force_rerun)
            local_update(False, "whisper", 100, f"✔ Whisper 逐字聲學剖析完成！(共 {len(out_segs)} 句)", os.path.basename(w_json))
            return {"status": "ok", "source": src_lbl, "whisper_json": w_json, "segments": out_segs}
        except RuntimeError as e:
            local_update(False, "whisper", 0, "Whisper 聲學分析中止", str(e))
            return jerr(409, str(e))
        except Exception as e:  # noqa: BLE001
            local_update(False, "whisper", 0, "Whisper 聲學分析失敗", str(e))
            return jerr(500, f"Whisper 分析失敗：{e}")

    # ------------------------------------------------------------------ uploads
    async def save_upload(file: UploadFile, target: Path, limit: int = MAX_UPLOAD) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".part")
        size = 0
        try:
            with open(tmp, "wb") as fh:
                while True:
                    chunk = await file.read(1 << 20)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > limit:
                        raise ValueError("檔案太大")
                    fh.write(chunk)
            core.atomic_replace(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)

    async def read_photo(file: UploadFile) -> bytes:
        """A picture is read into memory: a film picked by mistake must not fill it."""
        raw = await file.read(MAX_PHOTO + 1)
        if len(raw) > MAX_PHOTO:
            raise ValueError(f"檔案超過 {MAX_PHOTO >> 20} MB")
        return raw

    def to_scene_png(raw: bytes, out_path: Path) -> None:
        """A photo the user sent, as the project's 1920x1080 PNG. It is put on the project's list of photos
        (core.accept_photo) before it gets its name, so it is never taken for a file from somewhere else."""
        with Image.open(BytesIO(raw)) as im:
            rgb = im.convert("RGB").resize((FRAME_W, FRAME_H), Image.Resampling.LANCZOS)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        illust_dir = out_path.parent.parent if out_path.parent.name == "__insert_tmp" else out_path.parent
        part = out_path.with_name(out_path.name + ".part")
        try:
            rgb.save(part, format="PNG", compress_level=1)
            core.accept_photo(str(illust_dir), str(part))
            core.atomic_replace(part, out_path)
        finally:
            if part.exists():
                part.unlink()

    @r.post("/api/mv/upload_audio")
    async def api_upload_audio(slug: str = Form(...), file: UploadFile = File(...)):
        configure()
        try:
            proj = load_project_dict(slug)
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        ext = os.path.splitext(file.filename or "")[1].lower() or ".wav"
        # old MV Studio took any file; formats the browser cannot play (AIFF, WMA, Opus, APE…) are converted
        # to FLAC (lossless) so the page can still play them
        convert = ext not in AUDIO_EXT
        if convert and not re.fullmatch(r"\.[a-z0-9]{1,8}", ext):
            return jerr(400, "讀不到這個音檔，請選擇 WAV／MP3／M4A／FLAC 音檔")
        out_ext = ".flac" if convert else ext
        out_filename = f"{core.safe_file_title(proj.get('title', ''), proj['name'])}_master{out_ext}"
        out_path = Path(proj["illust_dir"]).parent / "audio" / out_filename
        raw_path = out_path.with_name(f"upload_{uuid.uuid4().hex[:8]}{ext}") if convert else out_path
        try:
            await save_upload(file, raw_path)
        except ValueError as exc:
            return jerr(400, str(exc))
        if convert:
            tmp_out = out_path.with_name(out_path.stem + ".part.flac")
            res = await asyncio.to_thread(subprocess.run, [core.FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                                                           "-i", str(raw_path), "-map", "0:a:0", "-vn", "-c:a", "flac",
                                                           str(tmp_out)], capture_output=True, text=True,
                                          encoding="utf-8", errors="replace", creationflags=core.NO_WINDOW)
            raw_path.unlink(missing_ok=True)
            if res.returncode != 0 or not tmp_out.is_file():
                tmp_out.unlink(missing_ok=True)
                return jerr(400, "讀不到這個音檔，請選擇 WAV／MP3／M4A／FLAC 音檔")
            core.atomic_replace(tmp_out, out_path)
        probe = probe_media_file(str(out_path))
        old_audio = proj.get("audio_file", "")
        proj["audio_file"] = str(out_path)
        _fit_timeline_to_audio(proj, probe, 10)
        _drop_whisper_if_audio_changed(proj, old_audio, str(out_path))
        save_project_dict(proj)
        return {"status": "ok", "audio_file": str(out_path), "filename": out_filename, "probe": probe}

    @r.post("/api/mv/upload_scene")
    async def api_upload_scene(slug: str = Form(...), scene_id: int = Form(...), file: UploadFile = File(...)):
        configure()
        try:
            proj = load_project_dict(slug)
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        sid = int(scene_id)
        if not 1 <= sid <= MAX_SCENES:
            return jerr(400, f"照片最多 {MAX_SCENES} 張")
        illust_dir = proj["illust_dir"]
        out_path = Path(illust_dir) / f"scene_{sid:02d}.png"
        try:
            await asyncio.to_thread(to_scene_png, await read_photo(file), out_path)
        except Exception as e:  # noqa: BLE001
            return jerr(400, f"讀不到這張圖片：{e}")
        for fn in _scene_files(illust_dir, sid):   # an old jpg/webp of the same slot would shadow nothing, but keep one file
            if fn != out_path.name:
                os.remove(os.path.join(illust_dir, fn))
        if sid > core.scene_count_of(proj):
            proj["scene_count"] = sid
            save_project_dict(proj)
        return {"status": "ok", "scene_id": sid, "path": str(out_path), "scenes": _scene_payload(proj)}

    @r.post("/api/mv/upload_scenes_batch")
    async def api_upload_scenes_batch(slug: str = Form(...), start_scene: int = Form(1), files: List[UploadFile] = File(...),
                                      fill_empty: int = Form(0)):
        configure()
        try:
            proj = load_project_dict(slug)
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        illust_dir = proj["illust_dir"]
        os.makedirs(illust_dir, exist_ok=True)

        def _nat_key(uf: UploadFile):
            parts = re.split(r"(\d+)", os.path.basename(uf.filename or ""))
            return [int(p) if p.isdigit() else p.lower() for p in parts]

        saved_scenes, skipped = [], []
        cur_sc = max(1, int(start_scene))
        for uf in sorted(files, key=_nat_key):
            if fill_empty:   # the batch button only fills empty slots after the last photo; never overwrites
                while cur_sc <= MAX_SCENES and resolve_scene_image_path(illust_dir, cur_sc):
                    cur_sc += 1
            if cur_sc > MAX_SCENES:
                skipped.append(uf.filename)
                continue
            out_path = Path(illust_dir) / f"scene_{cur_sc:02d}.png"
            try:
                await asyncio.to_thread(to_scene_png, await read_photo(uf), out_path)
            except Exception:  # noqa: BLE001
                skipped.append(uf.filename)
                continue
            saved_scenes.append({"scene_id": cur_sc, "path": str(out_path), "source_name": uf.filename})
            cur_sc += 1
        proj["scene_count"] = max(core.scene_count_of(proj), cur_sc - 1)
        save_project_dict(proj)
        return {"status": "ok", "count": len(saved_scenes), "scenes": saved_scenes, "all_scenes": _scene_payload(proj),
                "skipped": skipped}

    @r.post("/api/mv/scenes/delete")
    async def api_delete_scenes(request: Request):
        configure()
        body = await request.json()
        try:
            proj = load_project_dict(str(body.get("slug", "")))
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        illust_dir = proj["illust_dir"]
        deleted_files = []
        if "storyboard_rev" in body and body["storyboard_rev"] != proj.get("storyboard_rev"):
            return jerr(409, "分鏡已切換，未刪除任何照片。")
        clear_all = bool(body.get("clear_all", False))
        if os.path.exists(illust_dir):
            if clear_all:
                for fn in os.listdir(illust_dir):
                    if fn.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                        os.remove(os.path.join(illust_dir, fn))
                        deleted_files.append(fn)
            else:
                for sid in body.get("scene_ids", []):
                    try:
                        s_int = int(sid)
                    except (ValueError, TypeError):
                        continue
                    for fn in _scene_files(illust_dir, s_int):
                        os.remove(os.path.join(illust_dir, fn))
                        deleted_files.append(fn)
        if (deleted_files or clear_all) and not proj.get("director_plan"):
            proj["timeline"] = []
            save_project_dict(proj)
        return {"status": "ok", "deleted_count": len(deleted_files), "deleted_files": deleted_files,
                "all_scenes": _scene_payload(proj), "project": proj}

    @r.post("/api/mv/interlude/add")
    async def api_add_interlude(request: Request):
        configure()
        body = await request.json()
        try:
            proj = client_project(body, str(body.get("slug", "")))
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        tl = proj.get("timeline") or []
        if not tl:
            return jerr(400, "還沒有時間軸：請先貼歌詞對齊，再加間奏")
        probe = probe_media_file(str(proj.get("audio_file", "")))
        total_dur = float(probe.get("duration") or 0) if probe.get("exists") else 0.0
        total_dur = max(total_dur, float(tl[-1]["end"]))
        try:
            st = round(max(0.0, float(body.get("start"))), 2)
            et = round(min(total_dur, float(body.get("end"))), 2)
        except (TypeError, ValueError):
            return jerr(400, "間奏的開始／結束時間不正確")
        if et - st < 1.0:
            return jerr(400, "間奏至少要 1 秒")
        for x in tl:
            if x.get("locked") and min(et, float(x["end"])) - max(st, float(x["start"])) > 0.01:
                return jerr(409, f"這段時間跟已鎖定的 Scene {int(x.get('scene', 1)):02d}（{x['start']}~{x['end']}s）重疊；請先解鎖或換個時間")
        before = {id(x): (float(x["start"]), float(x["end"])) for x in tl}
        sc = next((int(x.get("scene", 1)) for x in tl if float(x["start"]) <= st < float(x["end"])), int(tl[-1].get("scene", 1)))
        iv = {"scene": sc, "start": st, "end": et, "text": str(body.get("text") or "～ 間奏 ～"), "type": "interlude",
              "note": "使用者新增的間奏", "locked": False, "user": True}
        if not splice_interlude(tl, iv, total_dur):
            return jerr(409, "這段時間放不下間奏（前後都是鎖定段）")
        squeezed = [x["text"] for x in tl if id(x) in before and _is_plain_lyric(x)
                    and (float(x["end"]) - float(x["start"])) < 0.5 * (before[id(x)][1] - before[id(x)][0])]
        new_iv = next(x for x in tl if id(x) not in before)
        normalize_instrumental_fields(tl)
        proj["timeline"] = tl
        saved = save_project_dict(proj)
        warn = ("⚠️ 這段間奏蓋到歌詞，下列歌詞被壓短了一半以上：" + "、".join(f"「{t}」" for t in squeezed[:5])) if squeezed else ""
        return {"status": "ok", "project": saved, "interlude_id": new_iv.get("id"), "warning": warn}

    @r.post("/api/mv/interlude/detect")
    async def api_detect_interludes(request: Request):
        configure()
        body = await request.json()
        try:
            proj = client_project(body, str(body.get("slug", "")))
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        words = load_whisper_words(proj)
        if not words:
            return jerr(409, "還沒有 Whisper 辨識結果：請先在左側按「⚡ 貼上並依 Whisper 自動對齊」跑一次，再來找間奏")
        try:
            min_gap = max(2.0, min(60.0, float(body.get("min_gap", 8.0))))
        except (TypeError, ValueError):
            min_gap = 8.0
        tail = float(proj.get("tail_extend_sec", 2.5) if proj.get("tail_extend_sec") is not None else 2.5)
        lead = float(proj.get("early_lead_applied", -0.7) if proj.get("early_lead_applied") is not None else -0.7)
        cands = detect_interlude_candidates(words, proj.get("timeline") or [], min_gap, tail, lead)
        return {"status": "ok", "min_gap": min_gap, "candidates": cands,
                "first_voice": round(words[0]["start"], 2), "last_voice": round(words[-1]["end"], 2)}

    @r.post("/api/mv/karaoke_times")
    async def api_karaoke_times(request: Request):
        configure()
        body = await request.json()
        try:
            proj = client_project(body, str(body.get("slug", "")))
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        words = load_whisper_words(proj, 0.0)
        out = subtitles.cues(proj, words)
        # Compute camera timing alongside the existing preview clock, without
        # loading any GPU models or moving lyric timestamps.
        tl = proj.get("timeline") or []
        lyric_lines = 0
        char_times_lines = 0
        for i, seg in enumerate(tl):
            if core.karaoke_enabled_for(seg) and core._is_plain_lyric(seg):
                lyric_lines += 1
                raw = str(seg["text"])
                text = core.sanitize_no_ai(raw, raw)
                if subtitles.authored_times(
                    cinema.director_shot_override(proj, i, seg), text, float(seg["start"]), float(seg["end"])
                ) is not None:
                    char_times_lines += 1
        hints = {}
        if tl and cinema.cinema_enabled(proj) and proj.get("cinema_mood_auto", True):
            _, fps = core.render_spec(proj)
            tr_durs = [sp["duration"] for sp in core.transition_specs(proj, tl)]
            bounds = core.frame_bounds([max(.1, float(s["end"])-float(s["start"])) for s in tl],
                                       tr_durs, fps)
            first = []
            previous = None
            for i, s in enumerate(tl):
                key = core.seg_photo_path(proj, s) or int(s.get("scene", 1))
                if key != previous:
                    first.append(i)
                previous = key
            for r, i in enumerate(first):
                last = (first[r+1] if r+1 < len(first) else len(tl)) - 1
                mood = cinema.infer_segment_mood(proj, tl[i], i, len(tl))
                hints[i] = cinema.phrase_camera(mood, r, bounds, i, last, fps)
        return {
            "status": "ok",
            "has_whisper": bool(words),
            "has_char_times": char_times_lines > 0,
            "char_times_lines": char_times_lines,
            "lyric_lines": lyric_lines,
            "segments": out,
            "camera_hints": hints,
        }

    @r.post("/api/mv/instrumental/upload_photo")
    async def api_upload_instrumental_photo(slug: str = Form(...), key: str = Form(...), file: UploadFile = File(...)):
        configure()
        if not INST_KEY_RE.fullmatch(key or ""):
            return jerr(400, f"照片代號不正確：{key}")
        try:
            proj = load_project_dict(slug)
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        out_path = Path(instrumental_photo_path(proj["illust_dir"], key))
        try:
            await asyncio.to_thread(to_scene_png, await read_photo(file), out_path)
        except Exception as e:  # noqa: BLE001
            return jerr(400, f"讀不到這張圖片：{e}")
        return {"status": "ok", "key": key, "path": str(out_path),
                "instrument_photos": list_instrumental_photos(proj["illust_dir"], proj.get("timeline", []))}

    @r.post("/api/mv/instrumental/delete_photo")
    async def api_delete_instrumental_photo(request: Request):
        configure()
        body = await request.json()
        key = str(body.get("key", ""))
        if not INST_KEY_RE.fullmatch(key):
            return jerr(400, f"照片代號不正確：{key}")
        try:
            proj = load_project_dict(str(body.get("slug", "")))
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        fp = instrumental_photo_path(proj["illust_dir"], key)
        deleted = False
        if os.path.exists(fp):
            os.remove(fp)
            deleted = True
        return {"status": "ok", "deleted": deleted,
                "instrument_photos": list_instrumental_photos(proj["illust_dir"], proj.get("timeline", []))}

    # ---- simple picture cards (app/mvstudio/cards.py): drawn here for the parts that have no photo ----
    CARD_SLOT_RE = re.compile(r"^(?:scene:([1-9][0-9]?)|inst:(intro|outro|interlude_[0-9a-f]{6}))$")

    def card_slot_path(illust_dir: str, slot: str) -> Optional[Path]:
        m = CARD_SLOT_RE.fullmatch(slot or "")
        if not m:
            return None
        if m.group(1):
            return Path(illust_dir) / f"scene_{int(m.group(1)):02d}.png"
        return Path(instrumental_photo_path(illust_dir, m.group(2)))

    def card_grade(body: Dict[str, Any]) -> str:
        return body.get("grade") if body.get("grade") in ("standard", "premium") else "simple"

    card_plans: "OrderedDict[str, Tuple[Any, List[Any]]]" = OrderedDict()
    card_plan_lock = threading.Lock()

    def card_follow(body: Dict[str, Any]) -> bool:
        """[2026-11-19] The page's 排法: True = 照歌詞 (the words' own time and place; the default), False = 故事線."""
        return body.get("follow") is not False

    def card_state(proj: Dict[str, Any], grade: str = "simple", follow: bool = False) -> Dict[str, Any]:
        """What the cards button would do now. "empty": the parts of the timeline that show no photo, each with
        the card chosen for it (the choice goes over the whole timeline, so a card drawn later still differs
        from its neighbours). "cards": the photos in the project that are cards, with what each one is."""
        illust_dir = proj.get("illust_dir", "")
        tl = proj.get("timeline") or []

        def kind(seg: Dict[str, Any]) -> str:
            tp = str(seg.get("type", "lyric"))
            return tp if tp in ("intro", "outro") else ("interlude" if tp in core.INTERLUDE_TYPES else "lyric")

        rec = cards.read_record(illust_dir)
        known: Dict[str, Any] = rec["cards"]  # type: ignore[assignment]
        have: List[Dict[str, Any]] = []
        if known and os.path.isdir(illust_dir):
            for fn in sorted(os.listdir(illust_dir)):
                m = re.fullmatch(r"scene_(\d{2})\.png", fn)
                mi = re.fullmatch(r"inst_((?:intro|outro|interlude_[0-9a-f]{6}))\.png", fn)
                if not (m or mi):
                    continue
                fp = os.path.join(illust_dir, fn)
                pr = core._photo_print(fp) or ""
                info = known.get(pr)
                if info and core.photo_ok(illust_dir, fp):
                    st_val = str(info.get("style") or "")
                    have.append({"slot": f"scene:{int(m.group(1))}" if m else f"inst:{mi.group(1)}", "card": info["card"],
                                 "look": int(info.get("look", 0) or 0), "tone": info["tone"], "file": fn, "print": pr,
                                 "style": st_val if (st_val == "ai" or st_val in cards.KEPT_STYLES) else "",
                                 "aiseed": int(info.get("aiseed", 0) or 0),
                                 "aiway": str(info.get("aiway") or ""),
                                 "aipeople": str(info.get("aipeople") or "")})
        # The song's look. While cards are there it is theirs, so that cards added later match: a world of
        # its own (cardworld), or for cards from before songs had worlds the scenes of the first cards.
        # With no card left the song gets a new world, away from what the songs before it used, and another
        # one each time its cards were taken out.
        slug = str(proj.get("slug") or "")
        rnd = int(rec["round"] or 0)
        parts = [(kind(seg), str(seg.get("text", ""))) for seg in tl]
        if have:
            seed, world = int(rec["seed"] or 0), rec["world"]
        else:
            seed = cards.song_seed(f"{slug}#{rnd}" if rnd else slug)
            # (the song's own last world is among them too, so cards made again do not look like the ones taken out)
            world = cardworld.choose_world(seed, [h["world"] for h in cards.read_history(core.LIBRARY_ROOT)], grade)
            if world and follow:
                # the song keeps the way its cards were planned while it has cards (cards.json), so cards added
                # later and single redraws are planned the same way
                world = dict(world, follow=True)
        # [2026-11-16] The plan of a song is kept while its lines, its seed and its world stay what they are: the
        # page asks for one card at a time, and every one of those calls planned the whole song again (a
        # hundred cards: a hundred plans).
        title = str(proj.get("title") or "")
        plan_key = json.dumps([parts, seed, world, title], ensure_ascii=False, sort_keys=True, default=str)
        with card_plan_lock:
            kept = card_plans.get(plan_key)
            if kept:
                card_plans.move_to_end(plan_key)
        if kept:
            world, picks = copy.deepcopy(kept[0]), list(kept[1])
        else:
            if world and world.get("grade") == "premium":
                # the whole song as one story; what stays the same through it (its thing) goes into the world
                world = cardstory.prepare(world, parts, title)
                picks = [(spec, 0) for spec in cardstory.plan_premium(parts, seed, world, title)[0]]
            elif world and world.get("grade") == "standard":
                picks = [(spec, 0) for spec in cardworld.plan_standard(parts, seed, world, title)]
            elif world:
                picks = [(spec, 0) for spec in cardworld.plan(parts, seed, world)]
            else:
                picks = cards.pick(parts, seed)
            with card_plan_lock:
                card_plans[plan_key] = (copy.deepcopy(world), list(picks))
                while len(card_plans) > 8:
                    card_plans.popitem(last=False)
        empty: List[Dict[str, Any]] = []
        seen = set()
        for seg, (name, look) in zip(tl, picks):
            key = core.instrumental_key(seg)
            if key:
                # an intro, interlude or outro without a photo of its own shows the photo of the line it
                # borrows. A photo of the user's there stays what it shows; a card there (or nothing) means
                # it gets a card of its own, so it never repeats the card of the line beside it.
                shown = core.seg_photo_path(proj, seg)
                if shown and (core._photo_print(shown) or "") not in known:
                    continue
                if shown and os.path.basename(shown).startswith("inst_"):
                    continue                            # its own card is there already
                slot = f"inst:{key}"
            else:
                try:
                    sid = int(seg.get("scene", 1))
                except (TypeError, ValueError):
                    continue
                if not 1 <= sid <= MAX_SCENES or resolve_scene_image_path(illust_dir, sid):
                    continue
                slot = f"scene:{sid}"
            if slot not in seen:
                seen.add(slot)
                empty.append({"slot": slot, "card": name, "look": look})
        return {"empty": empty, "cards": have, "tone": rec["tone"] or "fresh", "tones": list(cards.TONES),
                "timeline": len(tl), "seed": seed, "world": world, "round": rnd,
                "grade": (world or {}).get("grade", "simple"), "follow": bool((world or {}).get("follow")),
                "ai": ai_info(slug), "svg": cards.svg_status()}

    def card_keep(state: Dict[str, Any]) -> Dict[str, Any]:
        """The record of the cards that are there, as it is written back with a new card."""
        out: Dict[str, Any] = {}
        for c in state["cards"]:
            out[c["print"]] = {"card": c["card"], "look": c["look"], "tone": c["tone"], "seed": state["seed"]}
            if c.get("style") == "ai":
                out[c["print"]].update(style="ai", aiseed=c.get("aiseed", 0))
                if c.get("aiway"):
                    out[c["print"]]["aiway"] = c["aiway"]
                if c.get("aipeople"):
                    out[c["print"]]["aipeople"] = c["aipeople"]
            elif c.get("style") in cards.KEPT_STYLES:
                out[c["print"]]["style"] = c["style"]
        return out

    def card_placed(proj: Dict[str, Any], slot: str, out_path: Path) -> None:
        """After a card was written into a scene slot: no other file of that slot, and the project knows the slot."""
        m = CARD_SLOT_RE.fullmatch(slot)
        if m and m.group(1):
            sid = int(m.group(1))
            for fn in _scene_files(proj["illust_dir"], sid):
                if fn != out_path.name:
                    os.remove(os.path.join(proj["illust_dir"], fn))
            if sid > core.scene_count_of(proj):
                proj["scene_count"] = sid
                save_project_dict(proj)

    def card_save(illust_dir: str, out_path: Path, name: str, look: int, tone: str, state: Dict[str, Any],
                  keep: Dict[str, Any], replace_print: str, slug: str, img: Any = None,
                  extra: Optional[Dict[str, Any]] = None, style: str = "simple") -> None:
        """img: the picture when it was not drawn here (an AI card); extra: what the record says besides."""
        seed, world = state["seed"], state["world"]
        if img is None:
            img = cards.draw(name, look, tone, seed, world, style=style)
        os.makedirs(illust_dir, exist_ok=True)
        part = out_path.with_name(out_path.name + ".part")
        try:
            img.save(part, format="PNG", compress_level=1)
            pr = core._photo_print(str(part)) or ""
            core.accept_photo(illust_dir, str(part))
            core.atomic_replace(part, out_path)
        finally:
            if part.exists():
                part.unlink()
        # the cards that were there a moment ago, and any drawn by another request since
        known: Dict[str, Any] = dict(cards.read_record(illust_dir)["cards"])  # type: ignore[arg-type]
        known = {k: v for k, v in known.items() if k in keep or v.get("seed") == seed}
        known.update(keep)
        known.pop(replace_print, None)
        if pr:
            rec_extra = dict(extra or {})
            if style in cards.KEPT_STYLES and "style" not in rec_extra:
                rec_extra["style"] = style
            known[pr] = dict({"card": name, "look": look, "tone": tone, "seed": seed}, **rec_extra)
        cards.write_record(illust_dir, tone, known, seed, world, state["round"])
        if world:
            cards.note_history(core.LIBRARY_ROOT, slug, world)

    @r.post("/api/mv/cards/plan")
    async def api_cards_plan(request: Request):
        configure()
        body = await request.json()
        try:
            proj = load_project_dict(str(body.get("slug", "")))
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        return {"status": "ok", **(await asyncio.to_thread(card_state, proj, card_grade(body), card_follow(body)))}

    @r.post("/api/mv/cards/draw")
    async def api_cards_draw(request: Request):
        """Draw one card: into a part that shows no photo ("slot" from the plan), or, with "redraw", over a
        card that is there (to give every card of the song the same tone). A photo is never written over."""
        configure()
        body = await request.json()
        try:
            proj = load_project_dict(str(body.get("slug", "")))
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        if "storyboard_rev" in body and body["storyboard_rev"] != proj.get("storyboard_rev"):
            return jerr(409, "分鏡已切換，已停止舊版圖卡作業。")
        slot, tone = str(body.get("slot", "")), str(body.get("tone", "fresh"))
        req_style = str(body.get("style") or "").strip()
        illust_dir = proj["illust_dir"]
        out_path = card_slot_path(illust_dir, slot)
        if out_path is None or tone not in cards.TONES or (req_style and req_style not in cards.STYLES):
            return jerr(400, "簡易圖卡的資料不正確")
        state = await asyncio.to_thread(card_state, proj, card_grade(body), card_follow(body))
        old_print = ""
        if body.get("redraw"):
            hit = next((c for c in state["cards"] if c["slot"] == slot), None)
            if not hit:
                return jerr(409, "這一格已經不是簡易圖卡（換成照片了），沒有重畫")
            if hit.get("style") == "ai":
                return jerr(409, "這一張是 AI 圖卡，請用它自己的「重畫」")
            name, look = hit["card"], hit["look"]
            hit_style = str(hit.get("style") or "")
            draw_style = req_style or (hit_style if hit_style in cards.KEPT_STYLES else "simple")
            old_print = core._photo_print(str(out_path)) or ""
        else:
            hit = next((c for c in state["empty"] if c["slot"] == slot), None)
            if not hit:
                return jerr(409, "這一格已經有照片，沒有畫簡易圖卡")
            name, look = hit["card"], hit["look"]
            draw_style = req_style or "simple"
        if draw_style in cards.SVG_STYLES:
            svg_st = cards.svg_status()
            if not svg_st["available"]:
                return jerr(503, svg_st["reason"])
        try:
            await asyncio.to_thread(card_save, illust_dir, out_path, name, look, tone, state, card_keep(state),
                                    old_print, str(proj.get("slug") or ""), None, None, draw_style)
        except Exception as e:  # noqa: BLE001
            return jerr(500, f"簡易圖卡畫不出來：{e}")
        card_placed(proj, slot, out_path)
        return {"status": "ok", "slot": slot, "card": name, "look": look, "tone": tone, "style": draw_style}

    # ---- AI picture cards (Sana) ------------------------------------------------------------------------
    # [2026-11-17] The same plan as the simple cards (where, in what light, who does what), drawn by an image
    # model on the graphics card instead of by the app's own painter. One job draws the cards of a run one
    # after the other (the model is loaded once); each finished card is put into its slot while the job
    # runs, so the page sees them come in. The model and its libraries are fetched the first time only.
    # [2026-11-18] One AI painter: FLUX.2 klein 4B. Sana was the first one (2026-11-17, two ways of drawing, "pag"
    # and "steps"); after a night of trials on the user's card against eight models
    # (claude/model_trials_2026-11-18.md) the user had it taken out: klein is faster (8.9 s a picture against
    # 13.1 s), takes less of the card, and draws the same two people on every card. The folders and the worker
    # keep the name they had (runtime/sana, models/sana, card_sana.py): what is installed stays where it is.
    AI_REPO = "black-forest-labs/FLUX.2-klein-4B"
    AI_REVISION = "e7b7dc27f91deacad38e78976d1f2b499d76a294"
    AI_MIN_VRAM_MB = 6000
    # The ways of drawing: one. A card drawn the old ways ("pag", "steps") is drawn again this way.
    AI_WAYS: Dict[str, Dict[str, Any]] = {"klein": {"steps": 4, "guidance": 1.0}}
    ai_run: Dict[str, Any] = {"job": "", "slug": "", "items": [], "placed": [], "skipped": [], "total": 0, "error": "",
                              "tone": "fresh", "dir": "", "task": None, "ended": 0.0, "way": "", "starting": False}
    ai_gpu: Dict[str, Any] = {}
    AI_PLACE_TRIES = 25                     # 0.4 s apart, on top of the retries of every single file operation

    def ai_paths() -> Dict[str, Path]:
        return {"pkgs": ctx.paths.runtime / "sana" / "pkgs", "home": ctx.paths.models / "sana",
                "lock": ctx.paths.root / "installer" / "requirements" / "sana.lock.txt"}

    def ai_card_gpu() -> Dict[str, Any]:
        """{"ok", "reason", "name", "mb"}: asked once (nvidia-smi), then remembered."""
        if ai_gpu:
            return ai_gpu
        out: Dict[str, Any] = {"ok": False, "reason": "這台電腦沒有 NVIDIA 顯示卡，AI 繪圖用不了", "name": "", "mb": 0}
        try:
            got = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=8,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            line = (got.stdout or "").strip().splitlines()[0]
            name, mb = [x.strip() for x in line.rsplit(",", 1)]
            out.update(name=name, mb=int(float(mb)))
            if out["mb"] >= AI_MIN_VRAM_MB:
                out.update(ok=True, reason="")
            else:
                out["reason"] = f"顯示卡記憶體 {out['mb'] // 1024} GB 不夠（AI 繪圖要 6 GB 以上）"
        except Exception:  # noqa: BLE001 - no nvidia-smi: what the installer found
            try:
                rep = json.loads((ctx.paths.runtime / "install_report.json").read_text(encoding="utf-8"))
                if rep.get("device") == "cuda":
                    out.update(ok=True, reason="", name=str(rep.get("gpu_name") or "NVIDIA"))
            except (OSError, ValueError):
                pass
        ai_gpu.update(out)
        return ai_gpu

    def ai_have() -> Dict[str, bool]:
        """What AI drawing needs and is on the disk already: its libraries, its model."""
        p = ai_paths()
        snap = p["home"] / "hub" / ("models--" + AI_REPO.replace("/", "--")) / "snapshots" / AI_REVISION
        return {"libs": any(p["pkgs"].glob(".installed-*")), "model": (snap / "model_index.json").exists()}

    def ai_installed() -> bool:
        return all(ai_have().values())

    def ai_job() -> Optional[Dict[str, Any]]:
        job = ctx.jobs.get(ai_run["job"]) if ai_run["job"] else None
        return job if job and job["status"] in ("queued", "running") else None

    def ai_live() -> bool:
        """Pictures are being drawn, or the last of them are still being put in."""
        task = ai_run.get("task")
        return bool(ai_job()) or bool(task and task.is_alive())

    def one_ai_run(handler):
        """For the requests that start a run. The check and the claim happen together, before anything is awaited:
        two requests at the same moment (two windows, a double click) would both find nothing running, and the
        same pictures would be drawn, and in the cloud paid for, twice."""
        @functools.wraps(handler)
        async def guarded(request: Request):
            if ai_run["starting"] or ai_live():
                return jerr(409, "AI 繪圖正在畫另一批圖卡，等它畫完再試")
            ai_run["starting"] = True
            try:
                return await handler(request)
            finally:
                ai_run["starting"] = False
        return guarded

    def ai_info(slug: str) -> Dict[str, Any]:
        fake = os.environ.get("SIGN2MV_CARD_AI") == "fake"
        gpu = {"ok": True, "reason": "", "name": "fake", "mb": 0} if fake else ai_card_gpu()
        job = ai_job()
        live = ai_live()
        mine = live and ai_run["slug"] == slug
        have = {"libs": True, "model": True} if fake else ai_have()
        out = {"available": bool(gpu["ok"]), "reason": gpu["reason"], "gpu": gpu["name"],
               "installed": all(have.values()), "libs": have["libs"], "model": have["model"],
               "running": mine, "busy": live and not mine,
               "done": len(ai_run["placed"]) if ai_run["slug"] == slug else 0,
               "total": ai_run["total"] if ai_run["slug"] == slug else 0,
               "error": ai_run["error"] if ai_run["slug"] == slug else "",
               "way": ai_run.get("way", "") if ai_run["slug"] == slug else "",
               "percent": None, "message": "", "stage": ""}
        if mine and job:
            out.update(percent=job.get("percent"), message=str(job.get("message") or ""), stage=str(job.get("stage") or ""),
                       queued=job["status"] == "queued", waiting_for=str(job.get("waiting_for") or ""))
        return out

    def director_print(proj: Dict[str, Any], item: Dict[str, Any]) -> str:
        """Fingerprint of the picture in a director shot's place now ("" = none)."""
        path = resolve_scene_image_path(proj["illust_dir"], int(item["slot"][6:]))
        if not path:
            return ""
        got = core._photo_print(path)
        if got is None:
            raise OSError(f"讀不到 {os.path.basename(path)}")
        return got

    def ai_place(slug: str, item: Dict[str, Any], tone: str) -> bool:
        """Put a finished AI card into its slot, if the slot is still what it was when the run began."""
        try:
            proj = load_project_dict(slug)
        except ProjectNotFound:
            return False
        illust_dir = proj["illust_dir"]
        out_path = card_slot_path(illust_dir, item["slot"])
        if out_path is None:
            return False
        state = card_state(proj, "premium", bool(item.get("follow")))
        is_director = str(item.get("card") or "").startswith("director:")
        old_print = ""
        if is_director:
            # over the picture that was there when the run began; one the user put in since then stays
            hit = {"slot": item["slot"]} if director_print(proj, item) == item["was"] else None
        elif item.get("redraw"):
            hit = next((c for c in state["cards"] if c["slot"] == item["slot"] and c["print"] == item["print"]), None)
            old_print = item["print"]
        else:
            hit = next((c for c in state["empty"] if c["slot"] == item["slot"]), None)
        if not hit:
            return False                    # a photo was put there in the meantime: it stays
        from PIL import Image
        with Image.open(item["out"]) as im:
            img = im.convert("RGB")
        if img.size != (1920, 1080):
            img = img.resize((1920, 1080), Image.LANCZOS)
        img = cards.toned(img, tone)            # the tone of the cards: the same change of colours as a simple card
        if is_director:
            os.makedirs(illust_dir, exist_ok=True)
            part = out_path.with_name(out_path.name + ".part")
            try:
                img.save(part, format="PNG", compress_level=1)
                core.accept_photo(illust_dir, str(part))      # on the list before it has its name
                core.atomic_replace(part, out_path, allow_copy_fallback=False)
            finally:
                with suppress(OSError):
                    part.unlink(missing_ok=True)
            card_placed(proj, item["slot"], out_path)
            return True
        extra_meta = {"style": "ai", "aiseed": int(item["seed"]), "aiway": item["way"]}
        if item.get("people"):
            extra_meta["aipeople"] = item["people"]
        if item.get("look_style"):
            extra_meta["ailook"] = item["look_style"]
        if item.get("provider"):
            extra_meta["aiprovider"] = item["provider"]
        if item.get("model"):
            extra_meta["aimodel"] = item["model"]
        card_save(illust_dir, out_path, item["card"], int(item.get("look", 0)), tone, state, card_keep(state),
                  old_print, slug, img=img, extra=extra_meta)
        card_placed(proj, item["slot"], out_path)
        return True

    def slot_label(slot: str) -> str:
        if slot.startswith("scene:"):
            return f"第 {slot[6:]} 張"
        return {"inst:intro": "前奏", "inst:outro": "尾奏"}.get(slot, "間奏")

    def ai_keep(slug: str, item: Dict[str, Any]) -> str:
        """A cloud picture is paid for: one that could not be put in its place is kept in the project
        (not_placed/). Returns the file's path, "" when it could not be kept."""
        pdir = Path(core.project_dir(slug))
        if item.get("way") != "cloud" or not pdir.is_dir() or not os.path.exists(item["out"]):
            return ""
        hold = pdir / "not_placed"
        name = re.sub(r"[^0-9A-Za-z_-]+", "_", item["slot"]) + time.strftime("_%Y%m%d_%H%M%S") + ".png"
        try:
            hold.mkdir(exist_ok=True)
            shutil.copyfile(item["out"], hold / name)
            return str(hold / name)
        except OSError:
            return ""

    def ai_watch(job_id: str) -> None:
        """(a thread of its own: the cards come in whether or not a page is asking)"""
        run = ai_run
        slug, tone, work, items = run["slug"], run["tone"], run["dir"], list(run["items"])
        placed, skipped = run["placed"], run["skipped"]
        tries: Dict[str, int] = {}
        kept: List[str] = []
        lost = False
        try:
            while True:
                job = ctx.jobs.get(job_id)
                live = bool(job) and job["status"] in ("queued", "running")
                waiting = False
                for item in items:
                    slot = item["slot"]
                    if slot in placed or slot in skipped or not os.path.exists(item["out"]):
                        continue
                    try:
                        ok = ai_place(slug, item, tone)
                    except Exception as e:  # noqa: BLE001
                        # OneDrive or a viewer holds a file for a moment: the picture is drawn, so try again
                        tries[slot] = tries.get(slot, 0) + 1
                        if tries[slot] < AI_PLACE_TRIES:
                            waiting = True
                            continue
                        ok, run["error"] = False, f"圖卡放不進去：{e}"
                    if not ok:
                        got = ai_keep(slug, item)
                        kept.extend([got] if got else [])
                        lost = lost or (item.get("way") == "cloud" and not got)
                    (placed if ok else skipped).append(slot)
                if not live and not waiting:
                    if job and job["status"] != "succeeded" and not run["error"]:
                        run["error"] = ("已停止" if job["status"] == "cancelled"
                                        else str(job.get("error_message") or job.get("error_code") or job["status"]))
                    failed = ((job or {}).get("result") or {}).get("failed") or []
                    if failed and not run["error"]:      # the cloud refused some; the others are in
                        run["error"] = "；".join(f"{slot_label(f['slot'])}：{f['message']}" for f in failed[:3])
                        if len(failed) > 3:
                            run["error"] += f"；另外還有 {len(failed) - 3} 張"
                    if kept:
                        run["error"] = (run["error"] + "；" if run["error"] else "") + \
                            f"有 {len(kept)} 張雲端圖沒有放進分鏡（那一格已經換了照片，或檔案被鎖住），留在 {os.path.dirname(kept[0])}"
                    break
                time.sleep(0.4)
        finally:
            if not lost:                    # a paid picture that is nowhere else stays in the work folder
                shutil.rmtree(work, ignore_errors=True)
            run["ended"] = time.time()

    @r.post("/api/mv/cards/ai")
    @one_ai_run
    async def api_cards_ai(request: Request):
        """Draw with the image model: every part that shows no photo, or ("slot") one AI card again."""
        configure()
        body = await request.json()
        try:
            proj = load_project_dict(str(body.get("slug", "")))
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        slug, tone = str(proj.get("slug") or ""), str(body.get("tone", "fresh"))
        if tone not in cards.TONES:
            return jerr(400, "圖卡的資料不正確")
        info = ai_info(slug)
        if not info["available"]:
            return jerr(409, info["reason"] or "這台電腦不能用 AI 繪圖")
        if info["running"] or info["busy"]:
            return jerr(409, "AI 繪圖正在畫另一批圖卡，等它畫完再試")
        state = await asyncio.to_thread(card_state, proj, "premium", card_follow(body))
        one = str(body.get("slot") or "")
        way = str(body.get("way") or "")
        if way and way not in AI_WAYS:
            return jerr(400, "圖卡的資料不正確")
        if one:
            hit = next((c for c in state["cards"] if c["slot"] == one and c.get("style") == "ai"), None)
            if not hit:
                return jerr(409, "這一格不是 AI 圖卡，沒有重畫")
            picked = [dict(hit, redraw=True, seed=int(hit.get("aiseed", 0)) + 1)]
            if not way:                                     # as the card was drawn
                way = hit.get("aiway") if hit.get("aiway") in AI_WAYS else ""
            if "people" not in body:
                body = dict(body, people=hit.get("aipeople"))
            if "look_style" not in body:
                body = dict(body, look_style=hit.get("ailook", ""))
        else:
            base = int(state["seed"] or 0) % 1000003
            picked = [dict(c, redraw=False, **{"print": ""}, seed=base * 1000 + i * 7 + 1)
                      for i, c in enumerate(state["empty"])]
        way = way or "klein"
        how = AI_WAYS[way]
        # who is shown: "" as planned, "away" no face (cardprompt.AWAY), "none" scenery only, "small" the scenery
        # with the people of the card as small figures far away
        people = str(body.get("people") or "")
        if people not in ("", "away", "none", "small"):
            return jerr(400, "圖卡的資料不正確")
        look_style = str(body.get("look_style") or "")
        if look_style and look_style not in cardprompt.CINEMA_STYLES:
            return jerr(400, "圖卡的資料不正確")
        use_refs = bool(body.get("use_refs", False))
        ref_list = cloud_image.ref_paths_for(core.project_dir(slug)) if (use_refs and people != "none") else []
        items = []
        work = ctx.paths.tmp / f"sana_{secrets.token_hex(6)}"
        for c in picked:
            prompt = cardprompt.build(c["card"], state["world"], people, tone, look_style=look_style)
            if not prompt:
                return jerr(409, "這首歌的圖卡是舊版的畫法，請先按「🎲 圖卡抽抽樂」清掉重抽，再用 AI 繪圖")
            items.append({"slot": c["slot"], "card": c["card"], "look": c.get("look", 0), "print": c.get("print", ""),
                          "negative": cardprompt.negative(c["card"], people, tone),
                          "redraw": c["redraw"], "seed": c["seed"], "prompt": prompt, "way": way, "people": people,
                          "look_style": look_style, "ref_images": list(ref_list),
                          "follow": bool(state["world"] and state["world"].get("follow")),
                          "out": str(work / (c["slot"].replace(":", "_") + ".png"))})
        if not items:
            return {"status": "ok", "total": 0, "ai": ai_info(slug)}
        p = ai_paths()
        fake = os.environ.get("SIGN2MV_CARD_AI") == "fake"
        payload = {"items": [{k: i[k] for k in ("slot", "prompt", "negative", "seed", "out", "ref_images")} for i in items],
                   "negative": cardprompt.NEGATIVE + {"away": cardprompt.NEGATIVE_AWAY, "none": cardprompt.NEGATIVE_SCENERY, "small": cardprompt.NEGATIVE_SCENERY}.get(people, ""), "width": 1280, "height": 720, "steps": int(how["steps"]),
                   "guidance": how["guidance"],
                   "size": [1920, 1080], "pkgs": str(p["pkgs"]), "lock": str(p["lock"]),
                   "repo": AI_REPO, "revision": AI_REVISION, "fake": fake,
                   "fake_wait": float(os.environ.get("SIGN2MV_CARD_AI_WAIT", "0") or 0)}
        env = {"HF_HOME": str(p["home"]), "HF_HUB_DISABLE_SYMLINKS_WARNING": "1"}
        job = ctx.submit(kind="card_sana", lane="gpu", script="card_sana.py", input=payload,
                         title=f"AI 圖卡: {proj.get('title') or proj.get('name') or slug}", song_id=proj["song_id"],
                         timeout_s=4 * 3600, extra_env=env, env_name="server" if fake else "engine")
        ai_run.update(job=job["id"], slug=slug, items=items, placed=[], skipped=[], total=len(items), error="",
                      tone=tone, dir=str(work), ended=0.0, way="local")
        ai_run["task"] = threading.Thread(target=ai_watch, args=(job["id"],), name="ai-cards", daemon=True)
        ai_run["task"].start()
        return {"status": "ok", "total": len(items), "ai": ai_info(slug)}

    @r.post("/api/mv/cards/ai_state")
    async def api_cards_ai_state(request: Request):
        configure()
        body = await request.json()
        return {"status": "ok", "ai": ai_info(str(body.get("slug", "")))}

    @r.post("/api/mv/cards/ai_stop")
    async def api_cards_ai_stop(request: Request):
        configure()
        body = await request.json()
        if ai_job() and ai_run["slug"] == str(body.get("slug", "")):
            ctx.jobs.cancel(ai_run["job"])
        return {"status": "ok", "ai": ai_info(str(body.get("slug", "")))}

    @r.post("/api/mv/cards/remove")
    async def api_cards_remove(request: Request):
        """Take the cards out again (only the cards: photos stay, and so does the timeline)."""
        configure()
        body = await request.json()
        try:
            proj = load_project_dict(str(body.get("slug", "")))
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        if "storyboard_rev" in body and body["storyboard_rev"] != proj.get("storyboard_rev"):
            return jerr(409, "分鏡已切換，未移除任何圖卡。")
        if ai_run["starting"] or (ai_live() and ai_run["slug"] == str(proj.get("slug") or "")):
            return jerr(409, "AI 繪圖還在畫這個專案的圖卡，請先按「停止」或等它畫完再移除。")
        illust_dir = proj["illust_dir"]
        removed = 0
        for c in card_state(proj)["cards"]:
            try:
                os.remove(os.path.join(illust_dir, c["file"]))
                removed += 1
            except OSError:
                pass
        rec = cards.read_record(illust_dir)
        if rec["cards"] or removed:
            # no cards, so no look either: the next ones are another set
            cards.write_record(illust_dir, str(rec["tone"]), {}, rnd=int(rec["round"] or 0) + (1 if removed else 0))
        return {"status": "ok", "removed": removed, "all_scenes": _scene_payload(proj),
                "instrument_photos": list_instrumental_photos(illust_dir, proj.get("timeline", []))}

    @r.post("/api/mv/cards/done")
    async def api_cards_done(request: Request):
        """The page's refresh after a run: the photo slots as they are now."""
        configure()
        body = await request.json()
        try:
            proj = load_project_dict(str(body.get("slug", "")))
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        return {"status": "ok", "all_scenes": _scene_payload(proj),
                "instrument_photos": list_instrumental_photos(proj["illust_dir"], proj.get("timeline", [])),
                **(await asyncio.to_thread(card_state, proj, card_grade(body), card_follow(body)))}

    @r.post("/api/mv/scenes/delete_shift")
    async def api_delete_scenes_shift(request: Request):
        """Delete photos; later photos move up one number; segments that used a deleted photo take the previous line's photo."""
        configure()
        body = await request.json()
        try:
            proj = client_project(body, str(body.get("slug", "")))
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        illust_dir = proj["illust_dir"]
        try:
            ids = sorted({int(x) for x in (body.get("scene_ids") or [])}, reverse=True)
        except (TypeError, ValueError):
            return jerr(400, "照片編號不正確")
        ids = [x for x in ids if 1 <= x <= MAX_SCENES]
        if not ids:
            return jerr(400, "沒有指定要刪的照片")
        tl = proj.get("timeline") or []
        total_count = max(core.scene_count_of(proj), count_existing_scene_images(illust_dir),
                          max([int(s.get("scene", 1)) for s in tl] + [0]))
        deleted, moved = [], 0
        for sid in ids:
            for fn in _scene_files(illust_dir, sid):
                os.remove(os.path.join(illust_dir, fn))
                deleted.append(fn)
            moved += renumber_scene_files(illust_dir, {k: k - 1 for k in range(sid + 1, MAX_SCENES + 1)})
            orphan = []
            for seg in tl:
                sc = int(seg.get("scene", 1))
                if sc == sid:
                    orphan.append(seg)
                elif sc > sid:
                    seg["scene"] = sc - 1
            for seg in orphan:
                i = tl.index(seg)
                prev = next((tl[j] for j in range(i - 1, -1, -1) if tl[j] not in orphan), None)
                seg["scene"] = int(prev["scene"]) if prev else max(1, sid - 1)
            total_count -= 1
        proj["scene_count"] = max(1, total_count)
        proj["timeline"] = tl
        saved = save_project_dict(proj)
        return {"status": "ok", "deleted_files": deleted, "renamed": moved, "project": saved, "all_scenes": _scene_payload(saved)}

    @r.post("/api/mv/scenes/swap")
    async def api_swap_scenes(request: Request):
        configure()
        body = await request.json()
        try:
            proj = load_project_dict(str(body.get("slug", "")))
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        illust_dir = proj["illust_dir"]
        try:
            a, b = int(body.get("a")), int(body.get("b"))
        except (TypeError, ValueError):
            return jerr(400, "照片編號不正確")
        if a == b or not (1 <= a <= MAX_SCENES and 1 <= b <= MAX_SCENES):
            return jerr(400, "照片編號不正確")
        if not _scene_files(illust_dir, a) and not _scene_files(illust_dir, b):
            return jerr(400, "兩格都沒有照片")
        os.makedirs(illust_dir, exist_ok=True)
        renumber_scene_files(illust_dir, {a: b, b: a})
        proj["scene_count"] = max(core.scene_count_of(proj), a, b)
        saved = save_project_dict(proj)
        return {"status": "ok", "project": saved, "all_scenes": _scene_payload(saved)}

    @r.post("/api/mv/scenes/move")
    async def api_move_scene(request: Request):
        """Drag a photo to another position: it moves there and the photos in between shift by one
        (like pressing ◀ / ▶ repeatedly). Lyrics and timing stay with their positions."""
        configure()
        body = await request.json()
        try:
            proj = load_project_dict(str(body.get("slug", "")))
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        illust_dir = proj["illust_dir"]
        try:
            a, b = int(body.get("a")), int(body.get("b"))
        except (TypeError, ValueError):
            return jerr(400, "照片編號不正確")
        if a == b or not (1 <= a <= MAX_SCENES and 1 <= b <= MAX_SCENES):
            return jerr(400, "照片編號不正確")
        if not _scene_files(illust_dir, a):
            return jerr(400, "這一格沒有照片可以移動")
        if a < b:
            mapping = {a: b, **{k: k - 1 for k in range(a + 1, b + 1)}}
        else:
            mapping = {a: b, **{k: k + 1 for k in range(b, a)}}
        os.makedirs(illust_dir, exist_ok=True)
        renumber_scene_files(illust_dir, mapping)
        proj["scene_count"] = max(core.scene_count_of(proj), a, b)
        saved = save_project_dict(proj)
        return {"status": "ok", "project": saved, "all_scenes": _scene_payload(saved)}

    @r.post("/api/mv/scenes/insert_slot")
    async def api_insert_scene_slot(request: Request):
        configure()
        body = await request.json()
        try:
            proj = client_project(body, str(body.get("slug", "")))
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        illust_dir = proj["illust_dir"]
        try:
            before = int(body.get("before"))
        except (TypeError, ValueError):
            return jerr(400, "位置不正確")
        tl = proj.get("timeline") or []
        total_count = max(core.scene_count_of(proj), count_existing_scene_images(illust_dir),
                          max([int(s.get("scene", 1)) for s in tl] + [0]))
        if not 1 <= before <= total_count:
            return jerr(400, "位置不正確")
        if total_count >= MAX_SCENES:
            return jerr(409, f"照片最多 {MAX_SCENES} 張，已經滿了")
        moved = renumber_scene_files(illust_dir, {k: k + 1 for k in range(before, MAX_SCENES)})
        for seg in tl:
            sc = int(seg.get("scene", 1))
            if sc >= before:
                seg["scene"] = sc + 1
        proj["scene_count"] = total_count + 1
        proj["timeline"] = tl
        saved = save_project_dict(proj)
        return {"status": "ok", "new_scene_id": before, "renamed": moved, "project": saved, "all_scenes": _scene_payload(saved)}

    @r.post("/api/mv/scenes/insert_photos")
    async def api_insert_scene_photos(slug: str = Form(...), before: int = Form(...), project: str = Form(""),
                                      files: List[UploadFile] = File(...)):
        """Insert N photo cards in front of card `before`, filled with the chosen photos (in file-name order).
        The cards from `before` on move back N places together with their lyrics (like N x 「＋ 前面插一張」)."""
        configure()
        try:
            body = {"project": json.loads(project)} if project else {}
            proj = client_project(body, slug)
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        except ValueError:
            return jerr(400, "專案資料不正確")
        illust_dir = proj["illust_dir"]
        tl = proj.get("timeline") or []
        total_count = max(core.scene_count_of(proj), count_existing_scene_images(illust_dir),
                          max([int(s.get("scene", 1)) for s in tl] + [0]))
        n = len(files)
        if not n:
            return jerr(400, "請選照片")
        if not 1 <= int(before) <= total_count + 1:
            return jerr(400, "位置不正確")
        if total_count + n > MAX_SCENES:
            return jerr(409, f"照片最多 {MAX_SCENES} 張：目前 {total_count} 張，最多還能插 {MAX_SCENES - total_count} 張")
        before = int(before)

        def _nat_key(uf: UploadFile):
            parts = re.split(r"(\d+)", os.path.basename(uf.filename or ""))
            return [int(p) if p.isdigit() else p.lower() for p in parts]

        # convert every photo first: nothing moves if one of them cannot be read
        tmp_dir = Path(illust_dir) / "__insert_tmp"
        shutil.rmtree(tmp_dir, ignore_errors=True)
        tmp_dir.mkdir(parents=True, exist_ok=True)
        try:
            ready = []
            for i, uf in enumerate(sorted(files, key=_nat_key)):
                out = tmp_dir / f"{i:03d}.png"
                try:
                    await asyncio.to_thread(to_scene_png, await read_photo(uf), out)
                except Exception as e:  # noqa: BLE001
                    return jerr(400, f"讀不到這張圖片：{uf.filename}（{e}）")
                ready.append((out, uf.filename))
            moved = renumber_scene_files(illust_dir, {k: k + n for k in range(before, total_count + 1)})
            for i, (out, _name) in enumerate(ready):
                core.atomic_replace(out, Path(illust_dir) / f"scene_{before + i:02d}.png")
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        for seg in tl:
            sc = int(seg.get("scene", 1))
            if sc >= before:
                seg["scene"] = sc + n
        proj["scene_count"] = total_count + n
        proj["timeline"] = tl
        saved = save_project_dict(proj)
        return {"status": "ok", "count": n, "first": before, "last": before + n - 1, "renamed": moved,
                "project": saved, "all_scenes": _scene_payload(saved)}

    # ------------------------------------------------------------------ media
    # [2026-11-16] Small pictures for the photo wall and the timeline table. They showed every photo as it is
    # (1920x1080 PNG, some tens of them at once), and decoding those kept the page busy for a second or two.
    thumbs: "OrderedDict[Tuple[str, int, int, int], bytes]" = OrderedDict()
    thumb_lock = threading.Lock()

    def thumb_bytes(p: Path, width: int) -> bytes:
        st = p.stat()
        key = (str(p), st.st_mtime_ns, st.st_size, width)
        with thumb_lock:
            hit = thumbs.get(key)
            if hit is not None:
                thumbs.move_to_end(key)
                return hit
        from PIL import Image
        with Image.open(p) as im:
            im = im.convert("RGB")
            im.thumbnail((width, width * 4), Image.LANCZOS)
            buf = BytesIO()
            im.save(buf, "JPEG", quality=82)
        data = buf.getvalue()
        with thumb_lock:
            thumbs[key] = data
            while len(thumbs) > 400:
                thumbs.popitem(last=False)
        return data

    @r.get("/api/mv/media")
    def serve_media_file(request: Request, path: str, download: bool = False, filename: Optional[str] = None,
                         thumb: int = 0):
        configure()
        try:
            p = Path(path).resolve()
            p.relative_to(songs_root().resolve())
        except (ValueError, OSError):
            return jerr(403, "只能開啟歌曲庫裡的檔案")
        ext = p.suffix.lower()
        if ext not in MEDIA_TYPES or not p.is_file():
            return jerr(404, "找不到檔案")
        if download:
            return FileResponse(p, filename=filename or p.name, media_type="application/octet-stream")
        if thumb and MEDIA_TYPES[ext].startswith("image/"):
            try:        # the address carries the photo's time (t=), so a changed photo is another address
                return Response(thumb_bytes(p, max(80, min(960, int(thumb)))), media_type="image/jpeg",
                                headers={"Cache-Control": "private, max-age=86400"})
            except Exception:  # noqa: BLE001  (a picture PIL cannot read: the file as it is)
                pass
        return media_response(p, request, MEDIA_TYPES[ext], {"Cache-Control": "no-cache"})

    # ------------------------------------------------------------------ GPU Cinema & Director JSON
    @r.get("/api/mv/cinema/status")
    def api_cinema_status():
        models = ctx.paths.models
        depth_ok = (models / "depth/depth-v2.onnx").is_file()
        face_ok = (models / "face/face_landmarker.task").is_file()
        person_ok = (models / "face/selfie_multiclass_256x256.tflite").is_file()
        gpu_ok = False
        gl_name = ""
        try:
            rep = json.loads((ctx.paths.runtime / "install_report.json").read_text(encoding="utf-8"))
            gpu_ok = bool(rep.get("gpu_mv_render") or rep.get("device") == "cuda")
            gl_name = str(rep.get("opengl_renderer") or rep.get("gpu_name") or "")
        except (OSError, ValueError):
            pass
        if not gpu_ok:
            g = ai_card_gpu()
            gpu_ok = bool(g.get("ok"))
            gl_name = gl_name or str(g.get("name") or "")
        return {
            "status": "ok",
            "gpu_available": gpu_ok,
            "gpu_name": gl_name,
            "depth_model_ready": depth_ok,
            "face_model_ready": face_ok,
            "person_model_ready": person_ok,
            "all_ready": bool(depth_ok and face_ok and person_ok),
        }

    @r.post("/api/mv/cinema/download_models")
    async def api_cinema_download_models():
        """Install the optional depth, landmarks and segmentation models."""
        script = ctx.paths.root / "installer" / "fetch_models.py"
        if not script.is_file():
            return jerr(500, "找不到模型下載腳本 fetch_models.py")
        cmd = [ctx.python("engine"), "-u", str(script), "--only-cinema"]
        job = ctx.submit(
            kind="cinema_models", lane="cpu", script="fetch_models.py", input={},
            title="下載電影光影與微表情模型", timeout_s=1800.0, env_name="engine", args=cmd,
        )
        done = await wait_job(job["id"])
        if done["status"] != "succeeded":
            return jerr(500, f"模型下載失敗：{done.get('error_message') or done.get('status')}")
        return api_cinema_status()

    @r.get("/api/mv/director/template/{slug}")
    def api_director_template(slug: str):
        configure()
        try:
            proj = load_project_dict(slug)
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        return {"status": "ok", "template": director.build_director_template(proj)}

    @r.get("/api/mv/director/rule")
    def api_director_rule(download: int = 0):
        """Return the standalone AI storyboard + sign2mv.director.v1 Rule document (.md)."""
        spec_file = ctx.paths.root / "DIRECTOR_JSON_SPEC.md"
        if not spec_file.is_file():
            return jerr(404, "找不到規範檔 DIRECTOR_JSON_SPEC.md")
        text = spec_file.read_text(encoding="utf-8")
        fname = "SIGN2MV_DIRECTOR_RULE.md"
        if download:
            return Response(
                content=text.encode("utf-8"),
                media_type="text/markdown; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="{fname}"'},
            )
        return {"status": "ok", "filename": fname, "rule": text}

    @r.post("/api/mv/director/pick_folder")
    async def api_director_pick_folder(request: Request):
        if os.name != "nt":
            return jerr(400, "僅支援 Windows 資料夾選取視窗")
        script = Path(__file__).with_name("select_folder.ps1")
        initial_dir = ""
        try:
            raw_body = await request.body()
            if raw_body:
                body = json.loads(raw_body.decode("utf-8", "replace"))
                if isinstance(body, dict):
                    initial_dir = str(body.get("initial_dir") or "").strip()
        except Exception:
            initial_dir = ""
        if initial_dir and os.path.isdir(initial_dir):
            init_dir = initial_dir
        elif initial_dir and os.path.isdir(os.path.dirname(initial_dir)):
            init_dir = os.path.dirname(initial_dir)
        elif (ctx.paths.root.parent / "My_song").is_dir():
            init_dir = str(ctx.paths.root.parent / "My_song")
        else:
            init_dir = str(ctx.paths.root.parent)

        def _pick() -> Dict[str, Any]:
            proc = subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", str(script), "-InitialPath", init_dir],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            )
            try:
                out, _ = proc.communicate(timeout=300)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
                return {"cancelled": True}
            try:
                return json.loads(out.decode("utf-8", "replace").lstrip("\ufeff").strip().splitlines()[-1])
            except (ValueError, IndexError):
                return {"cancelled": True}

        return await asyncio.to_thread(_pick)

    @r.post("/api/mv/storyboard/switch")
    async def api_storyboard_switch(request: Request):
        configure()
        body = await request.json()
        slug = str(body.get("slug") or "")
        target = str(body.get("target") or "")
        try:
            proj = client_project(body, slug)
            if job_state() or ai_info(slug)["running"]:
                return jerr(409, "請等目前的渲染或繪圖完成再切換分鏡。")
            if target == "director" and not (proj.get("director_plan") or
                    (proj.get("storyboard_other") or {}).get("director_plan")):
                return jerr(400, "請先匯入導演劇本。")
            changed = director.switch_board(proj, target)
            director.reconcile_scenes(proj)
            saved = save_project_dict(proj, new_storyboard=changed)
            return {"status": "ok", "project": saved}
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        except core.StoryboardConflict as exc:
            return jerr(409, str(exc))
        except ValueError as exc:
            return jerr(400, str(exc))

    @r.post("/api/mv/director/import")
    async def api_director_import(request: Request):
        configure()
        body = await request.json()
        slug = str(body.get("slug") or "")
        try:
            proj = client_project(body, slug)
            if job_state() or ai_info(slug)["running"]:
                return jerr(409, "請等目前的渲染或繪圖完成再匯入劇本。")
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        return await asyncio.to_thread(import_director, proj, body)      # reads and copies every photo

    def import_director(proj: Dict[str, Any], body: Dict[str, Any]):
        raw = body.get("plan")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except ValueError as exc:
                return jerr(400, f"JSON 格式無效：{exc}")
        source_dir = str(body.get("source_dir") or "").strip() or None
        try:
            sync_timeline = bool(body.get("sync_timeline", True))
            plan = director.normalize_director_payload(
                raw, source_dir=source_dir, fallback_title=str(proj.get("title") or ""),
                sync_timeline=sync_timeline,
            )
            res = director.apply_director_plan(
                proj, plan,
                import_external_photos=bool(body.get("import_photos", True)),
                sync_timeline=sync_timeline,
                import_credits=bool(body.get("import_credits", True)),
                import_audio=bool(body.get("import_audio", True)),
            )
        except core.StoryboardConflict as exc:
            return jerr(409, str(exc))
        except ValueError as exc:
            return jerr(400, str(exc))
        except Exception as exc:  # noqa: BLE001
            return jerr(500, f"匯入導演劇本失敗：{exc}")
        return {
            "status": "ok",
            "mode": res["mode"],
            "shot_count": res["shot_count"],
            "prompt_count": res["prompt_count"],
            "imported_photos": res["imported_photos"],
            "expected_photo_count": res["expected_photo_count"],
            "resolved_source_dir": res["resolved_source_dir"],
            "timeline_synced": res["timeline_synced"],
            "credits_applied": res["credits_applied"],
            "audio_imported": res["audio_imported"],
            "project": res["project"],
            "scenes": core._scene_payload(res["project"]),
        }

    @r.post("/api/mv/director/draw_ai")
    @one_ai_run
    async def api_director_draw_ai(request: Request):
        """Draw images locally with FLUX.2 klein 4B from the project's imported director.json prompts."""
        configure()
        body = await request.json()
        slug = str(body.get("slug") or "")
        try:
            proj = load_project_dict(slug)
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        info = ai_info(slug)
        if not info["available"]:
            return jerr(409, info["reason"] or "這台電腦不能用 AI 繪圖")
        if info["running"] or info["busy"]:
            return jerr(409, "AI 繪圖正在畫另一批圖卡，等它畫完再試")
        work = ctx.paths.tmp / f"dir_ai_{secrets.token_hex(6)}"
        items = director.build_director_ai_items(proj, work)
        for it in items:
            it["was"] = director_print(proj, it)
        if not items:
            return jerr(400, "目前的導演劇本內沒有任何英文分鏡 Prompt 可繪製")
        tone = str(body.get("tone") or (proj.get("director_plan") or {}).get("tone") or "fresh")
        if tone not in cards.TONES:
            tone = "fresh"
        use_refs = bool(body.get("use_refs", False))
        proj_refs = cloud_image.ref_paths_for(core.project_dir(slug)) if use_refs else []
        for it in items:
            it["ref_images"] = list(proj_refs) if (proj_refs and it.get("people") != "none") else []
        how = AI_WAYS["klein"]
        p = ai_paths()
        fake = os.environ.get("SIGN2MV_CARD_AI") == "fake"
        payload = {
            "items": [{k: i[k] for k in ("slot", "prompt", "negative", "seed", "out", "ref_images")} for i in items],
            "negative": cardprompt.NEGATIVE,
            "width": 1280, "height": 720,
            "steps": int(how["steps"]), "guidance": how["guidance"],
            "size": [1920, 1080], "pkgs": str(p["pkgs"]), "lock": str(p["lock"]),
            "repo": AI_REPO, "revision": AI_REVISION, "fake": fake,
            "fake_wait": float(os.environ.get("SIGN2MV_CARD_AI_WAIT", "0") or 0),
        }
        env = {"HF_HOME": str(p["home"]), "HF_HUB_DISABLE_SYMLINKS_WARNING": "1"}
        job = ctx.submit(
            kind="card_sana", lane="gpu", script="card_sana.py", input=payload,
            title=f"導演劇本 AI 繪圖: {proj.get('title') or proj.get('name') or slug}",
            song_id=proj["song_id"], timeout_s=4 * 3600, extra_env=env,
            env_name="server" if fake else "engine",
        )
        ai_run.update(
            job=job["id"], slug=slug, items=items, placed=[], skipped=[], total=len(items),
            error="", tone=tone, dir=str(work), ended=0.0, way="local",
        )
        ai_run["task"] = threading.Thread(target=ai_watch, args=(job["id"],), name="ai-director-cards", daemon=True)
        ai_run["task"].start()
        return {"status": "ok", "total": len(items), "ai": ai_info(slug)}

    # ------------------------------------------------------------------ Route A: Cloud API Keys & Generation
    @r.get("/api/mv/ai/keys")
    def api_ai_keys_get():
        return {"status": "ok", "config": cloud_image.public_config(ctx.paths)}

    @r.post("/api/mv/ai/keys")
    async def api_ai_keys_save(request: Request):
        body = await request.json()
        try:
            cfg = cloud_image.save_config(ctx.paths, body if isinstance(body, dict) else {})
        except cloud_image.CloudImageError as exc:
            return jerr(exc.status or 400, str(exc))
        return {"status": "ok", "config": cfg}

    @r.post("/api/mv/ai/test")
    async def api_ai_keys_test(request: Request):
        body = await request.json()
        provider = str(body.get("provider") or "gemini").strip().lower()
        model = str(body.get("model") or "").strip()
        base_url = str(body.get("base_url") or "").strip()
        api_key = str(body.get("api_key") or "").strip()
        try:
            res = await asyncio.to_thread(
                cloud_image.test_connection,
                ctx.paths,
                provider=provider,
                model=model,
                base_url=base_url,
                api_key_override=api_key,
            )
        except cloud_image.CloudImageError as exc:
            return jerr(exc.status or 400, str(exc))
        return {"status": "ok", **res}

    # ------------------------------------------------------------------ Shared (Route A + B): Character Reference Photos
    def _refs_payload(slug: str) -> List[Dict[str, Any]]:
        pdir = core.project_dir(slug)
        out = []
        for item in cloud_image.list_refs(pdir):
            out.append({
                "name": item["name"],
                "size": item["size"],
                "mtime": item["mtime"],
                "url": f"/api/mv/refs/file/{slug}/{item['name']}?t={item['mtime']}",
            })
        return out

    @r.get("/api/mv/refs/{slug}")
    def api_refs_list(slug: str):
        configure()
        try:
            load_project_dict(slug)
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        return {"status": "ok", "max_refs": cloud_image.MAX_REFS, "refs": _refs_payload(slug)}

    @r.get("/api/mv/refs/file/{slug}/{name}")
    def api_refs_file(slug: str, name: str):
        configure()
        try:
            load_project_dict(slug)
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        if not cloud_image._SAFE_REF_NAME.match(str(name or "")):
            return jerr(400, "不正確的定妝照檔名")
        fp = cloud_image.refs_dir_for(core.project_dir(slug)) / name
        if not fp.is_file():
            return jerr(404, "找不到定妝照")
        return FileResponse(fp, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})

    @r.post("/api/mv/refs/upload")
    async def api_refs_upload(slug: str = Form(...), file: UploadFile = File(...), label: str = Form("")):
        configure()
        try:
            load_project_dict(slug)
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        raw = await file.read(25 * 1024 * 1024 + 1)
        if len(raw) > 25 * 1024 * 1024:
            return jerr(400, "檔案太大（上限 25 MB）")
        try:
            saved = await asyncio.to_thread(cloud_image.save_ref_image, core.project_dir(slug), raw, label)
        except cloud_image.CloudImageError as exc:
            return jerr(exc.status or 400, str(exc))
        return {"status": "ok", "saved": saved["name"], "max_refs": cloud_image.MAX_REFS, "refs": _refs_payload(slug)}

    @r.delete("/api/mv/refs/{slug}/{name}")
    def api_refs_delete(slug: str, name: str):
        configure()
        try:
            load_project_dict(slug)
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        try:
            ok = cloud_image.delete_ref_image(core.project_dir(slug), name)
        except cloud_image.CloudImageError as exc:
            return jerr(exc.status or 400, str(exc))
        if not ok:
            return jerr(404, "找不到定妝照")
        return {"status": "ok", "max_refs": cloud_image.MAX_REFS, "refs": _refs_payload(slug)}

    @r.post("/api/mv/refs/generate")
    async def api_refs_generate(request: Request):
        """Generate a 1:1 studio character casting reference photo via Cloud AI (Route A) or Local GPU (Route B)."""
        configure()
        body = await request.json()
        slug = str(body.get("slug") or "")
        try:
            proj = load_project_dict(slug)
        except ProjectNotFound as exc:
            return jerr(404, str(exc))

        pdir = core.project_dir(slug)
        if len(cloud_image.list_refs(pdir)) >= cloud_image.MAX_REFS:
            return jerr(400, f"每個專案最多放 {cloud_image.MAX_REFS} 張定妝照，請先刪除一張再生成")

        engine = str(body.get("engine") or "cloud").strip().lower()
        role = str(body.get("role") or "female").strip().lower()
        if role not in ("female", "male", "couple", "custom"):
            role = "female"
        look_style = str(body.get("look_style") or "cinema_real").strip().lower()
        desc = str(body.get("desc") or "").strip()[:240]
        prompt = cloud_image.build_casting_prompt(role=role, look_style=look_style, desc=desc)

        if engine == "cloud":
            cfg = cloud_image.load_raw_config(ctx.paths)
            provider = str(body.get("provider") or cfg["default_provider"] or "gemini").strip().lower()
            if provider not in ("gemini", "openai"):
                return jerr(400, "不支援的雲端供應商")
            api_key, _src = cloud_image.resolve_api_key(ctx.paths, provider)
            if not api_key:
                return jerr(401, f"尚未設定 {provider.upper()} API Key，請先填入並儲存 Key")
            model = str(body.get("model") or cfg.get(f"{provider}_model") or "").strip()
            try:
                base_url = cloud_image.resolve_base_url(ctx.paths, provider, str(body.get("base_url") or ""))
            except cloud_image.CloudImageError as exc:
                return jerr(exc.status or 400, str(exc))
            quality = str(body.get("quality") or "medium").strip().lower()
            if quality not in ("low", "medium", "high"):
                quality = "medium"
            try:
                img = await asyncio.to_thread(
                    cloud_image.generate_image,
                    provider=provider,
                    api_key=api_key,
                    model=model,
                    prompt=prompt,
                    ref_images=(),
                    base_url=base_url,
                    quality=quality,
                    size=(1024, 1024),
                    aspect_ratio="1:1",
                    include_safe_zone=False,
                )
                buf = BytesIO()
                img.save(buf, format="PNG")
                saved = await asyncio.to_thread(cloud_image.save_ref_image, pdir, buf.getvalue(), role)
            except cloud_image.CloudImageError as exc:
                return jerr(exc.status or 400, str(exc))
            except Exception as exc:  # noqa: BLE001
                return jerr(500, f"雲端生成定妝照失敗：{exc}")
            return {
                "status": "ok",
                "engine": "cloud",
                "provider": provider,
                "saved": saved["name"],
                "max_refs": cloud_image.MAX_REFS,
                "refs": _refs_payload(slug),
            }

        if engine == "local":
            info = ai_info(slug)
            if not info["available"]:
                return jerr(409, info["reason"] or "這台電腦不能用本機 AI 繪圖")
            if info["running"] or info["busy"]:
                return jerr(409, "AI 繪圖正在畫另一批圖卡，等它畫完再試")
            work = ctx.paths.tmp / f"ref_sana_{secrets.token_hex(6)}"
            out_png = work / f"cast_{role}.png"
            how = AI_WAYS["klein"]
            p = ai_paths()
            fake = os.environ.get("SIGN2MV_CARD_AI") == "fake"
            seed = secrets.randbelow(2_000_000_000) + 1
            payload = {
                "items": [{
                    "slot": f"ref:{role}",
                    "prompt": prompt,
                    "negative": cardprompt.NEGATIVE,
                    "seed": seed,
                    "out": str(out_png),
                    "ref_images": [],
                }],
                "negative": cardprompt.NEGATIVE,
                "width": 1024,
                "height": 1024,
                "steps": int(how["steps"]),
                "guidance": how["guidance"],
                "size": [1024, 1024],
                "pkgs": str(p["pkgs"]),
                "lock": str(p["lock"]),
                "repo": AI_REPO,
                "revision": AI_REVISION,
                "fake": fake,
                "fake_wait": float(os.environ.get("SIGN2MV_CARD_AI_WAIT", "0") or 0),
            }
            env = {"HF_HOME": str(p["home"]), "HF_HUB_DISABLE_SYMLINKS_WARNING": "1"}
            job = ctx.submit(
                kind="card_sana",
                lane="gpu",
                script="card_sana.py",
                input=payload,
                title=f"AI 定妝照 ({role}): {proj.get('title') or proj.get('name') or slug}",
                song_id=proj["song_id"],
                timeout_s=1800.0,
                extra_env=env,
                env_name="server" if fake else "engine",
            )
            try:
                done = await wait_job(job["id"])
                if done["status"] != "succeeded" or not out_png.is_file():
                    return jerr(500, f"本機生成定妝照失敗：{done.get('error_message') or done.get('status')}")
                saved = await asyncio.to_thread(cloud_image.save_ref_image, pdir, out_png.read_bytes(), role)
            except cloud_image.CloudImageError as exc:
                return jerr(exc.status or 400, str(exc))
            finally:
                shutil.rmtree(work, ignore_errors=True)
            return {
                "status": "ok",
                "engine": "local",
                "saved": saved["name"],
                "max_refs": cloud_image.MAX_REFS,
                "refs": _refs_payload(slug),
            }

        return jerr(400, f"不支援的定妝照生成引擎：{engine}")

    # ------------------------------------------------------------------ Route A: Cloud Image Generation
    @r.post("/api/mv/cards/cloud")
    @one_ai_run
    async def api_cards_cloud(request: Request):
        """Draw storyboard scenes via user-configured cloud API (Gemini Nano Banana / OpenAI GPT-Image).

        Every picture costs money, so a batch draws only the shots without a picture ("redraw_all": all of a
        director script). "plan_only" says how many that would be and starts nothing."""
        configure()
        body = await request.json()
        slug = str(body.get("slug") or "")
        try:
            proj = load_project_dict(slug)
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        info = ai_info(slug)
        if info["running"] or info["busy"]:
            return jerr(409, "AI 繪圖正在畫另一批圖卡，等它畫完再試")

        cfg = cloud_image.load_raw_config(ctx.paths)
        provider = str(body.get("provider") or cfg["default_provider"] or "gemini").strip().lower()
        if provider not in ("gemini", "openai"):
            return jerr(400, "不支援的雲端供應商")
        api_key, _src = cloud_image.resolve_api_key(ctx.paths, provider)
        if not api_key:
            return jerr(401, f"尚未設定 {provider.upper()} API Key，請先在「☁️ 雲端旗艦 AI」分頁填入並儲存 Key")

        model = str(body.get("model") or cfg.get(f"{provider}_model") or "").strip()
        base_url = str(body.get("base_url") or "").strip()
        quality = str(body.get("quality") or "medium").strip().lower()
        if quality not in ("low", "medium", "high"):
            quality = "medium"
        tone = str(body.get("tone") or "fresh")
        if tone not in cards.TONES:
            tone = "fresh"
        look_style = str(body.get("look_style") or "cinema_real")
        if look_style and look_style not in cardprompt.CINEMA_STYLES:
            look_style = "cinema_real"
        people = str(body.get("people") or "")
        if people not in ("", "away", "none", "small"):
            people = ""
        use_refs = bool(body.get("use_refs", True))
        source = str(body.get("source") or "auto").strip().lower()
        one = str(body.get("slot") or "").strip()

        proj_refs = cloud_image.ref_paths_for(core.project_dir(slug)) if use_refs else []
        work = ctx.paths.tmp / f"cloud_{secrets.token_hex(6)}"
        items: List[Dict[str, Any]] = []
        have = 0                            # shots left out because they have a picture

        dir_items_all = director.build_director_ai_items(proj, work)
        for it in dir_items_all:
            it["was"] = director_print(proj, it)
        state = await asyncio.to_thread(card_state, proj, "premium", card_follow(body))

        if one:
            def _norm_slot(s: str) -> str:
                m = re.fullmatch(r"scene:0*(\d+)", str(s or ""))
                return f"scene:{int(m.group(1))}" if m else str(s or "")

            one_norm = _norm_slot(one)
            hit_card = next((c for c in state["cards"] if _norm_slot(c["slot"]) == one_norm), None)
            hit_empty = next((c for c in state["empty"] if _norm_slot(c["slot"]) == one_norm), None)
            hit_dir = next((d for d in dir_items_all if _norm_slot(d["slot"]) == one_norm), None)
            if hit_dir and source != "lyrics":
                item = dict(hit_dir, way="cloud", provider=provider, model=model, redraw=True)
                if people:
                    item["people"] = people
                item["ref_images"] = list(proj_refs) if (proj_refs and item.get("people") != "none") else []
                items = [item]
            elif hit_card or hit_empty:
                target_c = hit_card or hit_empty
                eff_people = people if "people" in body else str((hit_card or {}).get("aipeople") or "")
                eff_look = look_style if "look_style" in body else str((hit_card or {}).get("ailook") or "cinema_real")
                prompt = cardprompt.build(target_c["card"], state["world"], eff_people, tone, look_style=eff_look)
                if not prompt:
                    return jerr(409, "這首歌的圖卡是舊版的畫法，請先重新產生時間軸或匯入導演劇本")
                items = [{
                    "slot": target_c["slot"],
                    "card": target_c["card"],
                    "look": target_c.get("look", 0),
                    "print": target_c.get("print", "") if hit_card else "",
                    "redraw": bool(hit_card),
                    "seed": int((hit_card or {}).get("aiseed", 0)) + 1,
                    "prompt": prompt,
                    "way": "cloud",
                    "provider": provider,
                    "model": model,
                    "people": eff_people,
                    "look_style": eff_look,
                    "ref_images": list(proj_refs) if (proj_refs and eff_people != "none") else [],
                    "follow": bool(state["world"] and state["world"].get("follow")),
                    "out": str(work / (target_c["slot"].replace(":", "_") + ".png")),
                }]
            else:
                return jerr(409, "找不到這個槽位的繪圖計畫")
        elif source == "director" or (source == "auto" and dir_items_all):
            if not dir_items_all:
                return jerr(400, "目前的導演劇本內沒有任何英文分鏡 Prompt 可繪製")
            for it in dir_items_all:
                if not body.get("redraw_all") and resolve_scene_image_path(proj["illust_dir"], int(it["slot"][6:])):
                    have += 1
                    continue
                c_it = dict(it, way="cloud", provider=provider, model=model)
                c_it["ref_images"] = list(proj_refs) if (proj_refs and c_it.get("people") != "none") else []
                items.append(c_it)
        else:
            if not state["timeline"]:
                return jerr(400, "還沒有時間軸：請先貼上歌詞對齊，或匯入導演劇本")
            base = int(state["seed"] or 0) % 1000003
            for i, c in enumerate(state["empty"]):
                prompt = cardprompt.build(c["card"], state["world"], people, tone, look_style=look_style)
                if not prompt:
                    return jerr(409, "這首歌的圖卡是舊版的畫法，請先清除重抽後再試")
                items.append({
                    "slot": c["slot"],
                    "card": c["card"],
                    "look": c.get("look", 0),
                    "print": "",
                    "redraw": False,
                    "seed": base * 1000 + i * 7 + 1,
                    "prompt": prompt,
                    "way": "cloud",
                    "provider": provider,
                    "model": model,
                    "people": people,
                    "look_style": look_style,
                    "ref_images": list(proj_refs) if (proj_refs and people != "none") else [],
                    "follow": bool(state["world"] and state["world"].get("follow")),
                    "out": str(work / (c["slot"].replace(":", "_") + ".png")),
                })

        if body.get("plan_only") or not items:
            return {"status": "ok", "total": len(items), "have": have, "provider": provider, "model": model,
                    "ai": ai_info(slug)}

        payload = {
            "provider": provider,
            "model": model,
            "base_url": base_url,
            "quality": quality,
            "size": [1920, 1080],
            "items": [{k: i[k] for k in ("slot", "prompt", "out", "ref_images")} for i in items],
        }
        job = ctx.submit(
            kind="card_cloud",
            lane="cpu",
            script="card_cloud.py",
            input=payload,
            title=f"雲端 AI 生圖 ({provider}): {proj.get('title') or proj.get('name') or slug}",
            song_id=proj["song_id"],
            timeout_s=4 * 3600,
            env_name="server",
        )
        ai_run.update(
            job=job["id"], slug=slug, items=items, placed=[], skipped=[], total=len(items),
            error="", tone=tone, dir=str(work), ended=0.0, way="cloud",
        )
        ai_run["task"] = threading.Thread(target=ai_watch, args=(job["id"],), name="ai-cloud-cards", daemon=True)
        ai_run["task"].start()
        return {"status": "ok", "total": len(items), "provider": provider, "model": model, "ai": ai_info(slug)}

    # ------------------------------------------------------------------ Route C: External Photo Hot-Sync
    @r.post("/api/mv/director/resync_photos")
    async def api_director_resync_photos(request: Request):
        configure()
        body = await request.json()
        slug = str(body.get("slug") or "")
        try:
            proj = load_project_dict(slug)
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        source_dir = str(body.get("source_dir") or "").strip() or None
        try:
            res = await asyncio.to_thread(director.resync_external_photos, proj, source_dir)
        except ValueError as exc:
            return jerr(400, str(exc))
        except Exception as exc:  # noqa: BLE001
            return jerr(500, f"熱同步外部照片失敗：{exc}")
        proj = load_project_dict(slug)
        return {
            "status": "ok",
            **res,
            "project": proj,
            "scenes": core._scene_payload(proj),
        }

    @r.post("/api/mv/director/clear")
    async def api_director_clear(request: Request):
        configure()
        body = await request.json()
        slug = str(body.get("slug") or "")
        try:
            proj = load_project_dict(slug)
        except ProjectNotFound as exc:
            return jerr(404, str(exc))
        if proj.get("director_plan") and proj.get("storyboard_other") is not None:
            director.switch_board(proj, "simple")
            proj["storyboard_other"].pop("director_plan", None)
        proj.pop("director_plan", None)
        saved = save_project_dict(proj, new_storyboard=True)
        return {"status": "ok", "project": saved}

    return r
