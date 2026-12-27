"""Finished audio of a song ("renders"): sing & record takes and AI cover results.

The MV workspace offers a song's original mix plus every render as the MV
audio. Layout: songs/<id>/renders/<render id>/{audio.<ext>, render.json}
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .context import Context
from .settings import atomic_replace, replace_json
from .sing_archive import ID as RECORDING_ID
from .sing_archive import ArchiveError, RecordingArchive, archive_rev
from .sing_archive import ext as recording_ext

RENDER_ID = re.compile(r"^r[a-f0-9]{12}$")
KINDS = ("sing", "cover")


def _sniff(path: Path) -> str | None:
    with open(path, "rb") as fh:
        head = fh.read(16)
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "wav"
    if head[:4] == bytes([0x1A, 0x45, 0xDF, 0xA3]):
        return "webm"
    if head[4:8] == b"ftyp":
        return "m4a"
    if head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0):
        return "mp3"
    if head[:4] == b"fLaC":
        return "flac"
    return None


def renders_dir(ctx: Context, song_id: str) -> Path:
    return ctx.library().song_dir(song_id) / "renders"


def save_render_file(ctx: Context, song_id: str, source: Path, *, title: str, kind: str,
                     extra: dict[str, Any] | None = None, move: bool = False) -> dict[str, Any]:
    if kind not in KINDS:
        raise ValueError("invalid_kind")
    fmt = _sniff(source)
    if not fmt:
        raise ValueError("unsupported_audio")
    base = renders_dir(ctx, song_id)
    base.mkdir(parents=True, exist_ok=True)
    rid = "r" + uuid.uuid4().hex[:12]
    tmp = base / (rid + ".tmp")
    tmp.mkdir()
    try:
        target = tmp / f"audio.{fmt}"
        if move:
            shutil.move(str(source), target)
        else:
            shutil.copyfile(source, target)
        info = {"schema_version": 1, "id": rid, "kind": kind, "title": (title or "")[:200], "audio": f"audio.{fmt}",
                "bytes": target.stat().st_size, "created_at": time.time(), **(extra or {})}
        (tmp / "render.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
        atomic_replace(tmp, base / rid, retries=20, allow_copy_fallback=False)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return {**info, "song_id": song_id, "path": f"renders/{rid}/audio.{fmt}"}


def save_render(ctx: Context, song_id: str, data: bytes, *, title: str, kind: str,
                extra: dict[str, Any] | None = None) -> dict[str, Any]:
    ctx.paths.tmp.mkdir(parents=True, exist_ok=True)
    tmp = ctx.paths.tmp / ("render-" + uuid.uuid4().hex)
    tmp.write_bytes(data)
    try:
        return save_render_file(ctx, song_id, tmp, title=title, kind=kind, extra=extra, move=True)
    finally:
        tmp.unlink(missing_ok=True)


def list_renders(ctx: Context, song_id: str) -> list[dict[str, Any]]:
    base = renders_dir(ctx, song_id)
    out = []
    if base.is_dir():
        for d in base.iterdir():
            if not RENDER_ID.match(d.name):
                continue
            try:
                info = json.loads((d / "render.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if (d / info.get("audio", "")).is_file():
                out.append({**info, "song_id": song_id, "path": f"renders/{d.name}/{info['audio']}"})
    out.sort(key=lambda r: r.get("created_at", 0), reverse=True)
    return out


def rename_render(ctx: Context, song_id: str, rid: str, title: str) -> dict[str, Any]:
    if not RENDER_ID.match(rid or ""):
        raise ValueError("invalid_render")
    f = renders_dir(ctx, song_id) / rid / "render.json"
    info = json.loads(f.read_text(encoding="utf-8"))
    info["title"] = str(title or "").strip()[:200] or info["title"]
    tmp = f.with_name(f"render.{uuid.uuid4().hex[:8]}.tmp")
    tmp.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    replace_json(tmp, f)
    return info


def delete_render(ctx: Context, song_id: str, rid: str) -> None:
    if not RENDER_ID.match(rid or ""):
        raise ValueError("invalid_render")
    shutil.rmtree(renders_dir(ctx, song_id) / rid, ignore_errors=True)


# ---------------------------------------------------------------- saved sing & record takes
# [2026-11-22] The sing page's saved results (the list of its 「錄音後處理」: whole takes, segment mixes and the
# versions saved from post-production) are offered as MV audio too. A take is found by the song's videoId, the same
# link the sing page uses. The archive's metadata is large (about 15 MB for 240 takes, mostly pitch analyses), so a
# file is read again only when it changed.
_TAKES_CACHE_LOCK = threading.Lock()
_TAKES: dict[str, tuple[tuple[int, int], dict[str, Any] | None]] = {}
_TAKES_INDEX_NAME = ".takes_index.json"
_TAKES_INDEX_VERSION = 1
_TAKES_SNAPSHOT_TTL = 5.0
_TAKES_SNAPSHOT: dict[str, tuple[int, tuple[int, int] | None, int, float, list[dict[str, Any]]]] = {}
_TAKES_DISK_LOADED: set[str] = set()
_TAKE_LOCK = threading.Lock()   # one find-or-copy at a time: two quick picks of the same take make one copy


def invalidate_takes_cache() -> None:
    with _TAKES_CACHE_LOCK:
        _TAKES.clear()
        _TAKES_SNAPSHOT.clear()
        _TAKES_DISK_LOADED.clear()
        _DELETED.clear()


def _load_takes_disk_index(root: Path) -> bool:
    """Load persisted summary index into _TAKES (caller holds _TAKES_CACHE_LOCK). Returns True if file existed."""
    idx_file = root / _TAKES_INDEX_NAME
    if not idx_file.is_file():
        return False
    try:
        raw = json.loads(idx_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(raw, dict) or raw.get("version") != _TAKES_INDEX_VERSION:
        return False
    entries = raw.get("entries")
    if not isinstance(entries, dict):
        return False
    for rec_id, item in entries.items():
        if not isinstance(rec_id, str) or not RECORDING_ID.match(rec_id) or not isinstance(item, dict):
            continue
        mtime_ns = item.get("mtime_ns")
        size = item.get("size")
        if not isinstance(mtime_ns, int) or not isinstance(size, int):
            continue
        take_data = item.get("take")
        row: dict[str, Any] | None = None
        if isinstance(take_data, dict):
            rel = take_data.get("rel")
            if (isinstance(rel, str) and rel and "/" not in rel and "\\" not in rel
                    and isinstance(take_data.get("id"), str)
                    and isinstance(take_data.get("video_id"), str)
                    and isinstance(take_data.get("title"), str)
                    and isinstance(take_data.get("created"), (int, float))
                    and isinstance(take_data.get("bytes"), int)):
                row = {
                    "id": take_data["id"],
                    "video_id": take_data["video_id"],
                    "title": take_data["title"],
                    "created": float(take_data["created"]),
                    "mode": str(take_data.get("mode") or ""),
                    "bytes": take_data["bytes"],
                    "path": str(root / rec_id / rel),
                }
        _TAKES[str(root / rec_id / "metadata.json")] = ((mtime_ns, size), row)
    return True


def _save_takes_disk_index(root: Path, entries_map: dict[str, tuple[tuple[int, int], dict[str, Any] | None]]) -> None:
    """Persist lightweight summary index atomically (best-effort; OneDrive locks never fail callers)."""
    idx_file = root / _TAKES_INDEX_NAME
    payload_entries: dict[str, dict[str, Any]] = {}
    for rec_id, ((mtime_ns, size), row) in entries_map.items():
        compact: dict[str, Any] | None = None
        if row is not None:
            compact = {
                "id": row["id"],
                "video_id": row["video_id"],
                "title": row["title"],
                "created": row["created"],
                "mode": row.get("mode") or "",
                "bytes": row["bytes"],
                "rel": Path(row["path"]).name,
            }
        payload_entries[rec_id] = {"mtime_ns": mtime_ns, "size": size, "take": compact}
    tmp = idx_file.with_name(f"{_TAKES_INDEX_NAME}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(
            json.dumps({"version": _TAKES_INDEX_VERSION, "entries": payload_entries}, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        replace_json(tmp, idx_file)
    except OSError:
        pass
    finally:
        tmp.unlink(missing_ok=True)


def recordings_root(ctx: Context) -> Path:
    return Path(ctx.settings()["library_dir"]) / "recordings"


def _take(arc: RecordingArchive, rec_id: str) -> dict[str, Any] | None:
    """A take of the post-production list that can make an MV: complete, not one segment of a segmented
    take, not waiting in 「待確認」 (the same rule as the sing page's list and its 「完整 MV」 button)."""
    try:
        m = arc.get(rec_id)
    except ArchiveError:
        return None
    if not m.get("complete") or m.get("segmentTake") or m.get("postPending") or not isinstance(m.get("videoId"), str):
        return None
    return {"id": rec_id, "video_id": m["videoId"], "title": m["title"], "created": float(m["created"]),
            "mode": m.get("mode") or "", "bytes": m["bytes"], "path": str(arc.dir(rec_id) / f"mix.{recording_ext(m['mime'])}")}


_DELETED: dict[str, tuple[tuple[int, int], set[str]]] = {}


def _deleted(arc: RecordingArchive) -> set[str]:
    f = arc.root / ".deleted.json"
    try:
        st = f.stat()
    except OSError:
        return set()
    stamp = (st.st_mtime_ns, st.st_size)
    cached = _DELETED.get(str(f))
    if cached and cached[0] == stamp:
        return cached[1]
    try:
        ids = set(arc.deleted())
    except ArchiveError:
        ids = set()
    _DELETED[str(f)] = (stamp, ids)
    return ids


def saved_takes(ctx: Context) -> list[dict[str, Any]]:
    """Every take of the post-production list, newest first. Uses a short-lived in-memory snapshot
    keyed by archive revision + folder/deleted mtime, backed by a compact .takes_index.json on disk
    so unchanged recordings never re-parse large metadata.json files."""
    raw_root = recordings_root(ctx)
    if not raw_root.is_dir():
        return []
    root = raw_root.resolve()
    root_str = str(root)
    try:
        root_mtime_ns = root.stat().st_mtime_ns
    except OSError:
        root_mtime_ns = 0
    del_file = root / ".deleted.json"
    try:
        dst = del_file.stat()
        del_stamp: tuple[int, int] | None = (dst.st_mtime_ns, dst.st_size)
    except OSError:
        del_stamp = None
    rev = archive_rev(root)
    now = time.monotonic()

    with _TAKES_CACHE_LOCK:
        snap = _TAKES_SNAPSHOT.get(root_str)
        if snap is not None:
            r_mtime, d_stamp, r_rev, ts, cached_rows = snap
            if r_mtime == root_mtime_ns and d_stamp == del_stamp and r_rev == rev and (now - ts) < _TAKES_SNAPSHOT_TTL:
                return [dict(r) for r in cached_rows]
        idx_existed = True
        if root_str not in _TAKES_DISK_LOADED:
            idx_existed = _load_takes_disk_index(root)
            _TAKES_DISK_LOADED.add(root_str)

    arc = RecordingArchive(root)
    with _TAKES_CACHE_LOCK:
        deleted = _deleted(arc)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    entries_map: dict[str, tuple[tuple[int, int], dict[str, Any] | None]] = {}
    dirty = False

    for d in root.iterdir():
        if not RECORDING_ID.match(d.name) or d.name in deleted:
            continue
        meta = d / "metadata.json"
        try:
            st = meta.stat()
        except OSError:
            continue
        key, stamp = str(meta), (st.st_mtime_ns, st.st_size)
        seen.add(key)
        with _TAKES_CACHE_LOCK:
            cached = _TAKES.get(key)
        if cached is not None and cached[0] == stamp:
            row = cached[1]
        else:
            row = None if d.is_symlink() else _take(arc, d.name)   # _take checks the folder and its files
            with _TAKES_CACHE_LOCK:
                _TAKES[key] = (stamp, row)
            dirty = True
        entries_map[d.name] = (stamp, row)
        if row is not None:
            out.append(dict(row))   # a copy: the caller may add to it

    prefix = root_str + os.sep
    with _TAKES_CACHE_LOCK:
        stale = [k for k in _TAKES if k.startswith(prefix) and k not in seen]
        if stale:
            for key in stale:
                _TAKES.pop(key, None)
            dirty = True
        out.sort(key=lambda r: r["created"], reverse=True)
        _TAKES_SNAPSHOT[root_str] = (root_mtime_ns, del_stamp, rev, time.monotonic(), [dict(r) for r in out])

    if dirty or (not idx_existed and entries_map):
        _save_takes_disk_index(root, entries_map)
    return out


def take_for_path(ctx: Context, path: str) -> dict[str, Any] | None:
    """The saved take whose finished mix is this file, or None (any other file, a deleted take, a segment)."""
    try:
        root = recordings_root(ctx).resolve()
        target = Path(path).resolve()
        rel = target.relative_to(root)
    except (OSError, ValueError):
        return None
    if len(rel.parts) != 2 or not RECORDING_ID.match(rel.parts[0]) or not rel.parts[1].startswith("mix."):
        return None
    arc = RecordingArchive(root)
    if rel.parts[0] in _deleted(arc):
        return None
    row = _take(arc, rel.parts[0])
    return row if row and Path(row["path"]).resolve() == target else None


def _sha1(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def render_for_take(ctx: Context, song_id: str, take: dict[str, Any]) -> dict[str, Any]:
    """The song's render of a saved take: the one made before (by the sing page's 「完整 MV」 or an earlier pick)
    or a new copy, the same as the sing page does. A copy keeps the MV's sound when the take is deleted later."""
    src = Path(take["path"])
    with _TAKE_LOCK:
        digest = _sha1(src)
        song_dir = ctx.library().song_dir(song_id)
        for rd in list_renders(ctx, song_id):
            if rd.get("kind") != "sing" or rd.get("recording_id") != take["id"]:
                continue
            old = rd.get("sha1")
            if not old:
                try:
                    old = _sha1(song_dir / rd["path"])
                except OSError:
                    continue
            if old == digest:
                return {**rd, "reused": True}
        return save_render_file(ctx, song_id, src, title=take["title"], kind="sing",
                                extra={"recording_id": take["id"], "sha1": digest})
