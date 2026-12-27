"""Quick MV: an audio-reactive title card made straight from a song's audio (no lyrics, no photos).

Two looks: sign_record's "製作 MV" card (default) and AI_COVER_MV's dynamic MV ("studio":
subtitle, badge, credits line, 60 fps). Both in 1080p or 720p. Any of the song's audio can be used: the original,
an AI cover version or a sing & record take (both are renders of the song).
Videos live in songs/<id>/quickmv/<qid>/{video.mp4, info.json}; deleting the song deletes them.

Routes:
  GET    /api/songs/{id}/quickmv            sources, defaults and the song's quick MVs
  POST   /api/songs/{id}/quickmv            {"source": "original"|<render id>, "title", "artist",
                                             "style": "card"|"studio", "resolution": "1080p"|"720p",
                                             "subtitle", "badge", "credits" (studio)} -> job
  DELETE /api/songs/{id}/quickmv/{qid}
  GET    /api/songs/{id}/quickmv/{qid}/download   the MP4 as a download with a readable name
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import uuid
from contextlib import suppress
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse

from . import relisten, quick_lyrics
from . import renders as renders_mod
from . import stems as stems_mod
from . import settings as settings_mod
from .context import Context
from .library import LibraryError
from .util import body_json, err

QID = re.compile(r"^q[a-f0-9]{12}$")
FONTS = ["C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/msjh.ttc", "C:/Windows/Fonts/msyhbd.ttc",
         "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "/System/Library/Fonts/PingFang.ttc"]
HEADING = "C O V E R   S E S S I O N"
FOOTER = "AUDIO REACTIVE  /  {res}  /  30 fps"
BOLD_FONTS = ["C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/msjhbd.ttc",
              "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"]
# defaults of the studio look (AI_COVER_MV parse_track_metadata, without "AI")
STUDIO_TEXT = {
    "zh": {"cover_sub": "翻唱 · {0}", "sing_sub": "唱錄", "orig_sub": "原曲", "cover_badge": "翻唱版", "sing_badge": "唱錄版",
           "orig_badge": "原曲", "credits": "Model: {0} | Pitch: {1} (半音)", "credits_mf": "Male: {0} | Female: {1}",
           "original": "原唱", "key": " | Key: {0}"},
    "en": {"cover_sub": "Cover · {0}", "sing_sub": "Sing & Record", "orig_sub": "Original", "cover_badge": "Cover",
           "sing_badge": "Sing & Record", "orig_badge": "Original", "credits": "Model: {0} | Pitch: {1} (semitones)",
           "credits_mf": "Male: {0} | Female: {1}", "original": "Original", "key": " | Key: {0}"},
}
LABEL = {"zh": "翻唱｜", "en": "Cover｜"}


def no_ai(text: str, singer: str) -> str:
    """The MV never shows "AI" (same rule as the MV workspace)."""
    cover_word = f"{singer} 翻唱" if singer else "翻唱"
    t = re.sub(r"(?i)AI\s*翻唱", cover_word, str(text or ""))
    t = re.sub(r"(?i)AI\s*Cover", cover_word, t)
    t = re.sub(r"(?i)(?<![a-zA-Z])AI(?![a-zA-Z])", singer, t)
    return re.sub(r"\s{2,}", " ", t).strip()


def clean_label(value: Any, max_len: int) -> str | None:
    v = str(value or "").strip()
    if not v or len(v) > max_len or re.search(r"[\x00-\x1f\x7f]", v):
        return None
    return v


def pick_font() -> str:
    override = os.environ.get("SIGN2MV_MV_FONT")
    for p in ([override] if override else []) + FONTS:
        if p and os.path.isfile(p):
            return p
    return ""


def pick_bold_font() -> str:
    for p in BOLD_FONTS:
        if os.path.isfile(p):
            return p
    return pick_font()


def studio_defaults(kind: str, version: dict | None, singer: str, lang: str) -> dict:
    tx = STUDIO_TEXT[lang]
    if kind == "cover":
        p = (version or {}).get("params") or {}
        label = (version or {}).get("label") or p.get("model") or ""
        if p.get("mf"):
            side = lambda sd: tx["original"] if sd.get("keep") else "%s %+d" % (sd.get("model") or "", int(sd.get("pitch") or 0))
            credits = tx["credits_mf"].format(side(p["mf"].get("male") or {}), side(p["mf"].get("female") or {}))
        elif p.get("model"):
            credits = tx["credits"].format(p["model"], format(int(p.get("pitch") or 0), "+d"))
        else:
            credits = ""
        if credits and p.get("key"):
            credits += tx["key"].format(format(int(p["key"]), "+d"))
        badge = (f"{singer} " if singer else "") + tx["cover_badge"]
        out = {"subtitle": tx["cover_sub"].format(label).strip(" ·"), "badge": badge, "credits": credits}
    elif kind == "sing":
        out = {"subtitle": tx["sing_sub"], "badge": tx["sing_badge"], "credits": ""}
    else:
        out = {"subtitle": tx["orig_sub"], "badge": tx["orig_badge"], "credits": ""}
    return {k: no_ai(v, singer)[:limit] for (k, v), limit in zip(out.items(), (80, 30, 120))}


def quick_dir(song_dir: Path) -> Path:
    return song_dir / "quickmv"


def list_quick(song_dir: Path) -> list[dict]:
    base = quick_dir(song_dir)
    out = []
    if base.is_dir():
        for d in base.iterdir():
            if not QID.match(d.name) or not (d / "video.mp4").is_file():
                continue
            try:
                info = json.loads((d / "info.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                info = {}
            out.append({**info, "id": d.name, "path": f"quickmv/{d.name}/video.mp4"})
    out.sort(key=lambda x: x.get("created_at", 0), reverse=True)
    return out


def router(ctx: Context) -> APIRouter:
    r = APIRouter()

    def song_ctx(song_id: str):
        lib = ctx.library()
        song = lib.get(song_id)
        return song, lib.song_dir(song_id)

    def brand() -> tuple[str, str]:
        cfg = ctx.settings()
        lang = "en" if settings_mod.effective_language(cfg) == "en" else "zh"
        return (cfg.get("cover_singer_name") or "").strip(), lang

    def sources(song: dict, song_id: str) -> list[dict]:
        out = []
        src = song.get("source") or {}
        if src.get("audio"):
            out.append({"id": "original", "kind": "original", "title": song["title"], "path": src["audio"],
                        "duration": src.get("duration")})
        singer, lang = brand()
        sdir = ctx.library().song_dir(song_id)
        for item in out:
            item["studio"] = studio_defaults("original", None, singer, lang)
        for rd in renders_mod.list_renders(ctx, song_id):
            if rd.get("kind") in ("cover", "sing"):
                version = None
                if rd.get("kind") == "cover" and rd.get("cover_version"):
                    try:
                        version = json.loads((sdir / "cover" / "versions" / str(rd["cover_version"]) / "version.json")
                                             .read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        version = None
                out.append({"id": rd["id"], "kind": rd["kind"], "title": rd.get("title") or rd["id"],
                            "path": rd["path"], "duration": rd.get("duration"), "created_at": rd.get("created_at"),
                            "studio": studio_defaults(rd["kind"], version, singer, lang)})
        return out

    @r.get("/api/songs/{song_id}/quickmv")
    def get_quick(song_id: str):
        try:
            song, sdir = song_ctx(song_id)
        except LibraryError as exc:
            return err(exc.code, exc.status)
        singer, lang = brand()
        return {"sources": sources(song, song_id), "items": list_quick(sdir),
                "defaults": {"title": no_ai(song["title"], singer)[:60], "artist": singer, "label": LABEL[lang]},
                "font_ok": bool(pick_font())}

    @r.post("/api/songs/{song_id}/quickmv")
    async def make_quick(song_id: str, request: Request):
        body = await body_json(request)
        try:
            song, sdir = song_ctx(song_id)
        except LibraryError as exc:
            return err(exc.code, exc.status)
        singer, lang = brand()
        title = clean_label(no_ai(body.get("title"), singer), 60)
        artist = clean_label(no_ai(body.get("artist"), singer), 50)
        if not title:
            return err("quickmv_title")
        if not artist:
            return err("quickmv_artist")
        src = next((s for s in sources(song, song_id) if s["id"] == body.get("source")), None)
        if not src:
            return err("quickmv_source")
        lyrics: list[dict] = []
        if body.get("lyrics") and body.get("style") == "studio":
            lyrics = quick_lyrics.clean_lines(body.get("lyrics"), float(src.get("duration") or 0) or None)
            if lyrics is None:
                return err("quickmv_lyrics")
        style = body.get("style", "card")
        resolution = body.get("resolution", "1080p")
        if style not in ("card", "studio") or resolution not in ("1080p", "720p"):
            return err("quickmv_style")
        extra: dict[str, str] = {}
        if style == "studio":
            # the studio look's own lines (old 副標／樂器徽章／版權列); empty subtitle/credits are left out
            for key, limit in (("subtitle", 80), ("badge", 30), ("credits", 120)):
                raw = no_ai(body.get(key), singer)
                val = clean_label(raw, limit) if raw else ""
                if val is None:
                    return err("quickmv_text")
                extra[key] = val
            if not extra["badge"]:
                extra["badge"] = STUDIO_TEXT[lang]["cover_badge"]
        font = pick_font()
        if not font:
            return err("quickmv_font_missing")
        qid = "q" + uuid.uuid4().hex[:12]
        info = {"source": src["id"], "source_kind": src["kind"], "source_title": src["title"], "artist": artist}
        job = ctx.submit(kind="quickmv", lane="cpu", script="mv_quick.py",
                         input={"audio": str(sdir / src["path"]), "out_dir": str(quick_dir(sdir) / qid), "font": font,
                                "bold_font": pick_bold_font(), "style": style, "resolution": resolution,
                                "title": title, "artist_line": LABEL[lang] + artist, "heading": HEADING,
                                "footer": FOOTER.format(res=resolution), "info": info, "lyrics": lyrics, **extra},
                         title=f"quick MV: {song['title']}", song_id=song_id, timeout_s=3600,
                         dedupe=f"quickmv:{src['id']}:{title}:{artist}:{style}:{resolution}:{json.dumps([extra, lyrics], sort_keys=True)}")
        return {"job": job, "id": qid}

    # ---------------- lyric subtitles for the studio look (old dynamic lyric MV + per-line timing panel)
    def lyrics_file(sdir: Path, source: str) -> Path | None:
        if source != "original" and not renders_mod.RENDER_ID.match(source or ""):
            return None
        return quick_dir(sdir) / "lyrics" / f"{source}.json"

    def whisper_file(sdir: Path) -> Path:
        return quick_dir(sdir) / "lyrics" / "whisper.json"

    def source_mark(song: dict) -> str:
        src = song.get("source") or {}
        return str(src.get("source_hash") or src.get("audio") or "")

    def heard(song: dict, sdir: Path) -> dict | None:
        """What Whisper heard in the song's present audio; None when there is nothing, or when the song's audio was
        replaced or moved since (the words and times are then those of the old audio)."""
        wf = whisper_file(sdir)
        try:
            data = json.loads(wf.read_text(encoding="utf-8"))
            made = wf.stat().st_mtime
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            data = {"segments": data if isinstance(data, list) else []}
        if data.get("source_mark"):
            return data if data["source_mark"] == source_mark(song) else None
        # a result from before the mark was kept: older than the audio = of another audio
        src = song.get("source") or {}
        changed = max((float(src[k]) for k in ("imported_at", "shifted_at") if isinstance(src.get(k), (int, float))),
                      default=0.0)
        return data if made >= changed - 1 else None

    @r.get("/api/songs/{song_id}/quickmv/lyrics")
    def get_lyrics(song_id: str, source: str = ""):
        try:
            song, sdir = song_ctx(song_id)
        except LibraryError as exc:
            return err(exc.code, exc.status)
        f = lyrics_file(sdir, source)
        if f is None:
            return err("quickmv_source")
        data: dict = {}
        if f.is_file():
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
        return {"text": data.get("text") or "", "lines": data.get("lines") or [],
                "whisper_ready": heard(song, sdir) is not None}

    @r.put("/api/songs/{song_id}/quickmv/lyrics")
    async def put_lyrics(song_id: str, request: Request):
        body = await body_json(request)
        try:
            _song, sdir = song_ctx(song_id)
        except LibraryError as exc:
            return err(exc.code, exc.status)
        f = lyrics_file(sdir, str(body.get("source") or ""))
        lines = quick_lyrics.clean_lines(body.get("lines") or [])
        if f is None:
            return err("quickmv_source")
        if lines is None:
            return err("quickmv_lyrics")
        text = str(body.get("text") or "")[:20000]
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f"{f.name}.{secrets.token_hex(4)}.tmp")
        try:
            tmp.write_text(json.dumps({"text": text, "lines": lines}, ensure_ascii=False, indent=1), encoding="utf-8")
            settings_mod.replace_json(tmp, f)
        except BaseException:
            with suppress(OSError):
                tmp.unlink(missing_ok=True)
            raise
        return {"ok": True, "lines": lines}

    @r.post("/api/songs/{song_id}/quickmv/lyrics/align")
    async def align_lyrics(song_id: str, request: Request):
        """Lyrics -> timed lines. LRC timestamps are used as they are; plain lines are matched to the
        song's Whisper result (run once per song on the original's separated vocals: a cover or a take
        keeps the song's timing). Returns {"job"} while Whisper has to run; post again when it is done.
        "even": true spreads the lines evenly instead (old fallback)."""
        body = await body_json(request)
        try:
            song, sdir = song_ctx(song_id)
        except LibraryError as exc:
            return err(exc.code, exc.status)
        text = str(body.get("text") or "")[:20000]
        total = float((song.get("source") or {}).get("duration") or 240.0)
        lrc = quick_lyrics.lrc_lines(text, total)
        if lrc:
            return {"lines": lrc[:quick_lyrics.MAX_LINES], "mode": "lrc"}
        plain = quick_lyrics.plain_lines(text)[:quick_lyrics.MAX_LINES]
        if not plain:
            return err("quickmv_lyrics_empty")
        if body.get("even") is True:
            return {"lines": quick_lyrics.spread(plain, total), "mode": "even"}
        wf = whisper_file(sdir)
        layers, tracks = separation(song, sdir)
        data = heard(song, sdir) if body.get("refresh") is not True else None
        if data is not None:
            anchors = [x for x in (quick_lyrics.clean_lines(body.get("lines") or [], total) or []) if x.get("locked")]
            # [2026-11-18] Lines that were not heard are listened to again without anchors too (it took locked
            # lines before). The user had a Taiwanese song with 15 of 24 lines placed, changed the line breaks and
            # pressed again: nothing changed, because Whisper listens once (with only the title as a hint) and a
            # second press only matched the same words again. Now each stretch between placed lines whose lines
            # were not heard is listened to again with those lines as the hint, and again when its lines change
            # (app/relisten.py). Lines the user locked stay, as before, and bound what is matched between them.
            relisten.collect(wf)
            rep = quick_lyrics.anchored_report(plain, relisten.merged(data, wf), anchors, total)
            wins = relisten.windows(rep["gaps"], wf) if body.get("relisten") is not False and not layers else []
            if wins:
                job = ctx.submit(kind="quickmv_relisten", lane="gpu", script="mv_whisper.py",
                                 input=relisten.payload(wins, sdir / tracks["vocals"], wf),
                                 title=f"lyrics timing (listen again): {song['title']}", song_id=song_id,
                                 timeout_s=1800, dedupe="quickmv_whisper")
                return {"job": job, "relisten": len(wins)}
            if anchors:
                return {"lines": rep["lines"], "mode": "anchored", "matched": rep["placed"], "total": len(plain),
                        "anchors": sum(1 for x in rep["lines"] if x.get("locked")), "unsung": rep["unsung"][:8],
                        "missing": [{"start": g["start"], "end": g["end"], "lines": len(g["lines"])} for g in rep["gaps"]][:8],
                        "relistened": len(relisten.done(wf))}
            if rep["placed"] >= 1:
                return {"lines": rep["lines"], "mode": "whisper", "matched": rep["placed"], "total": len(plain),
                        "unsung": rep["unsung"][:8], "relistened": len(relisten.done(wf))}
            return {"lines": quick_lyrics.spread(plain, total), "mode": "even", "whisper_empty": True}
        return listen(song_id, song, sdir, layers, tracks, "lyrics timing")

    def separation(song: dict, sdir: Path) -> tuple[list, dict]:
        """The stem layers still missing and the stem files for Whisper: a separation the song already has
        (any model), else Demucs like the MV workspace. (["?"], {}) for a song without audio."""
        layers, tracks = ["?"], {}
        if (song.get("source") or {}).get("audio"):
            layers, tracks = stems_mod.plan(sdir, song, {"model": "demucs"})
            for m in stems_mod.SEPARATORS:
                ly, tr = stems_mod.plan(sdir, song, {"model": m})
                if not ly:
                    layers, tracks = ly, tr
                    break
        return layers, tracks

    def listen(song_id: str, song: dict, sdir: Path, layers: list, tracks: dict, what: str):
        """Whisper on the separated vocals of the original, once per song (whisper.json): {"job"}."""
        src = song.get("source") or {}
        if not src.get("audio"):
            return err("song_has_no_audio")
        wf = whisper_file(sdir)
        payload = {"song_dir": str(sdir), "layers": layers, "convert": None, "voice": str(sdir / tracks["voice"]),
                   "vocals": str(sdir / tracks["vocals"]), "used": "vocals", "audio_file": str(sdir / src["audio"]),
                   "w_json": str(wf), "prompt": str(song.get("title") or "")[:220], "lead_requested": False,
                   "source_mark": source_mark(song)}
        wf.parent.mkdir(parents=True, exist_ok=True)
        relisten.forget(wf)          # what was heard again belongs to the result that is about to be replaced
        job = ctx.submit(kind="quickmv_whisper", lane="gpu", script="mv_whisper.py", input=payload,
                         title=f"{what}: {song['title']}", song_id=song_id, timeout_s=3600,
                         dedupe="quickmv_whisper")
        return {"job": job}

    @r.post("/api/songs/{song_id}/quickmv/lyrics/heard")
    async def heard_lyrics(song_id: str):
        """[2026-12-12] 「自動聽寫歌詞」: what Whisper heard in the song, one line each, in Traditional Chinese, as a
        draft for the lyrics box (the user corrects it, then times the lines as usual). It is the same Whisper
        result the timing uses (whisper.json); when the song has none yet, it is made first: {"job"}, post
        again when the job is done. {"text", "lines": n}; n = 0 when no singing was heard."""
        try:
            song, sdir = song_ctx(song_id)
        except LibraryError as exc:
            return err(exc.code, exc.status)
        data = heard(song, sdir)
        if data is not None:
            segs = data.get("segments") or []
            lines = quick_lyrics.heard_lines(segs if isinstance(segs, list) else [])
            return {"text": "\n".join(lines), "lines": len(lines)}
        layers, tracks = separation(song, sdir)
        return listen(song_id, song, sdir, layers, tracks, "lyrics dictation")

    @r.delete("/api/songs/{song_id}/quickmv/{qid}")
    def delete_quick(song_id: str, qid: str):
        if not QID.match(qid or ""):
            return err("file_not_found", 404)
        try:
            _song, sdir = song_ctx(song_id)
        except LibraryError as exc:
            return err(exc.code, exc.status)
        d = quick_dir(sdir) / qid
        if not d.is_dir():
            return err("file_not_found", 404)
        try:
            shutil.rmtree(d)
        except OSError:
            return err("file_in_use", 409)
        return {"ok": True}

    # ---------------- all songs (sign_record's "saved MVs" panel: list, search, select, delete, clear all)
    @r.get("/api/quickmv")
    def list_all():
        lib = ctx.library()
        out = []
        for song in lib.list():
            for it in list_quick(lib.song_dir(song["song_id"])):
                out.append({**it, "song_id": song["song_id"], "song_title": song["title"]})
        out.sort(key=lambda x: x.get("created_at", 0), reverse=True)
        return {"items": out, "folder": str(lib.root / "songs"), "bytes": sum(int(i.get("bytes") or 0) for i in out)}

    @r.post("/api/quickmv/delete")
    async def delete_many(request: Request):
        """Body: {"items": [{"song_id", "id"}]} or {"all": true}. Busy songs are skipped."""
        body = await body_json(request)
        lib = ctx.library()
        if body.get("all") is True:
            targets = [(s["song_id"], it["id"]) for s in lib.list() for it in list_quick(lib.song_dir(s["song_id"]))]
        else:
            raw = body.get("items")
            if not isinstance(raw, list) or not 1 <= len(raw) <= 500:
                return err("quickmv_selection")
            targets = [(str(x.get("song_id") or ""), str(x.get("id") or "")) for x in raw if isinstance(x, dict)]
        deleted, skipped = 0, 0
        for sid, qid in targets:
            if not QID.match(qid):
                skipped += 1
                continue
            try:
                d = quick_dir(lib.song_dir(sid)) / qid
            except LibraryError:
                skipped += 1
                continue
            if not d.is_dir():   # a quick MV appears only when finished (renamed in at the end)
                skipped += 1
                continue
            try:
                shutil.rmtree(d)
                deleted += 1
            except OSError:
                skipped += 1
        return {"deleted": deleted, "skipped": skipped}

    @r.get("/api/songs/{song_id}/quickmv/{qid}/download")
    def download_quick(song_id: str, qid: str):
        if not QID.match(qid or ""):
            return err("file_not_found", 404)
        try:
            _song, sdir = song_ctx(song_id)
        except LibraryError as exc:
            return err(exc.code, exc.status)
        f = quick_dir(sdir) / qid / "video.mp4"
        if not f.is_file():
            return err("file_not_found", 404)
        try:
            info = json.loads((f.parent / "info.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            info = {}
        safe = lambda v: re.sub(r'[\\/:*?"<>|.\x00-\x1f]', "_", str(v or ""))[:65]  # noqa: E731
        name = f"MV_{safe(info.get('title'))}_{safe(info.get('artist'))}_{qid[1:9]}.mp4"
        return FileResponse(f, media_type="video/mp4", filename=name)

    return r
