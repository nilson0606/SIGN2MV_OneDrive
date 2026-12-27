"""MV workspace engine: projects, timeline helpers, frame rendering and the
render pipeline (1080p or 720p, 60 or 30 fps).

Ported from the MV Studio of AI_COVER_MV (mv_studio_server.py, 2026-10-27).
Rendering logic, transitions, karaoke timing and timeline rules are unchanged.
What changed for SIGN2MV:
  * projects live in the song library: songs/<song id>/mv/<name>/
      project.json, scenes/ (photos), whisper.json, frames/ (render cache),
      verify/ (check frames), previews/, audio/ (uploaded audio), output/ (MP4)
    and the project "slug" is "<song id>_<name>";
  * the name card defaults come from the settings (cover singer name,
    studio name) instead of fixed names, and credits can be English;
  * fonts are looked up (Microsoft YaHei / JhengHei on Windows, Noto CJK elsewhere);
  * progress goes through PROGRESS_HOOK (the render runs as a queue worker).
Imported by the server (numpy + Pillow are in the server environment) and by
workers/mv_render.py (engine environment).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple, Union

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from ..settings import atomic_replace, replace_json
from . import cinema, lyric_style, motion
from . import transitions_more
from .concat import concat_path
from .align import TRAD_TO_SIMP, build_guaranteed_fallback_timeline

NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"

SONG_ID = r"s[0-9a-z]{10}"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
SLUG_RE = re.compile(rf"^({SONG_ID})_([a-z0-9][a-z0-9_-]{{0,39}})$")

# ---------------------------------------------------------------------------
# configuration (set by the server / the render worker)
# ---------------------------------------------------------------------------
LIBRARY_ROOT: Path = Path(".")
BRAND: Dict[str, str] = {"singer": "", "studio": "", "lang": "zh"}
PROGRESS_HOOK: Callable[[bool, str, int, str, str], None] = lambda *a: None
CANCEL_REQUESTED = False
ACTIVE_RENDER_PROC: Optional[Any] = None
_CACHE_LOCK = threading.Lock()
# A Windows reader can prevent another thread from replacing project.json.
# Use the same lock for reads and commits, with a bounded pool across projects.
_PROJECT_LOCKS = tuple(threading.Lock() for _ in range(32))
_PHOTO_LOCKS = tuple(threading.RLock() for _ in range(32))


def _photo_lock(fp: str):
    return _PHOTO_LOCKS[hash(os.path.normcase(os.path.abspath(fp))) % len(_PHOTO_LOCKS)]
_VIGNETTE_LAYER: Optional[Image.Image] = None


def _render_workers() -> int:
    """Thread count for Stage 1/2 CPU frame & transition generation (safe across low/high-core PCs)."""
    raw = os.environ.get("SIGN2MV_RENDER_WORKERS", "").strip()
    if raw:
        try:
            return max(1, min(16, int(raw)))
        except ValueError:
            pass
    cpus = os.cpu_count() or 2
    return max(1, min(cpus // 2, 8))


def configure(library_root: Any, singer: str = "", studio: str = "", lang: str = "zh",
              progress: Optional[Callable[[bool, str, int, str, str], None]] = None) -> None:
    global LIBRARY_ROOT, FFMPEG, FFPROBE, PROGRESS_HOOK
    LIBRARY_ROOT = Path(library_root)
    BRAND.update({"singer": str(singer or "").strip(), "studio": str(studio or "").strip(),
                  "lang": "en" if lang == "en" else "zh"})
    FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
    FFPROBE = shutil.which("ffprobe") or "ffprobe"
    if progress is not None:
        PROGRESS_HOOK = progress


class RenderCancelled(Exception):
    pass


class ProjectNotFound(LookupError):
    pass


def _check_cancel():
    if CANCEL_REQUESTED:
        raise RenderCancelled("已由使用者取消")


def update_progress(active: bool, task_type: str, percent: int, stage: str, detail: str = ""):
    try:
        PROGRESS_HOOK(active, task_type, int(percent), stage, detail)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# branding: no "AI" on screen; names come from the settings
# ---------------------------------------------------------------------------
LABELS = {
    "zh": {"lyricist": "作詞：", "composer": "作曲：", "arranger": "編曲：", "original": "原唱：", "cover": "翻唱者：", "studio": "錄音混音："},
    "en": {"lyricist": "Lyrics: ", "composer": "Music: ", "arranger": "Arrangement: ", "original": "Original: ", "cover": "Cover: ",
           "studio": "Recording & Mix: "},
}


def credit_lang(proj: Optional[Dict[str, Any]] = None) -> str:
    lang = (proj or {}).get("credit_lang") or BRAND["lang"]
    return "en" if lang == "en" else "zh"


def L(proj: Dict[str, Any], key: str) -> str:
    return LABELS[credit_lang(proj)][key]


def default_outro(proj: Optional[Dict[str, Any]] = None) -> str:
    studio = sanitize_no_ai((proj or {}).get("studio") or BRAND["studio"], "")
    if credit_lang(proj) == "en":
        return f"Presented by {studio} · Thank you for listening" if studio else "Thank you for listening"
    return f"{studio} 榮譽呈獻 · 感謝聆聽" if studio else "感謝聆聽"


def default_intro(lang: Optional[str] = None) -> str:
    if (lang or BRAND["lang"]) == "en":
        return "Narrative storyboard · Stereo master"
    return "高畫質敘事分鏡與空鏡美學 · 立體聲珍藏母帶"


def writers_line(proj: Dict[str, Any], lyricist: str, composer: str, arranger: str = "", sep: str = "    ") -> str:
    parts = [f"{L(proj, 'lyricist')}{lyricist}", f"{L(proj, 'composer')}{composer}"]
    if arranger:
        parts.append(f"{L(proj, 'arranger')}{arranger}")
    return sep.join(parts)


def credits_line(proj: Dict[str, Any], orig: str, cover: str, studio: str) -> str:
    parts = [f"{L(proj, 'original')}{orig}"]
    if cover:
        parts.append(f"{L(proj, 'cover')}{cover}")
    if studio:
        parts.append(f"{L(proj, 'studio')}{studio}")
    return "  |  ".join(parts)


def card_singers_line(proj: Dict[str, Any], orig: str, cover: str) -> str:
    line = f"{L(proj, 'original')}{orig}"
    return f"{line}        {L(proj, 'cover')}{cover}" if cover else line


AI_STYLE_WORDS = ("AI 繪圖", "AI drawing")


def sanitize_no_ai(text: str, default_val: str = "") -> str:
    """Golden rule #1 of the MV workspace: the video never shows "AI" / "AI 翻唱" / "AI Cover"."""
    if not text:
        return default_val
    singer = BRAND["singer"]
    cover_word = f"{singer} 翻唱" if singer else "翻唱"
    # [2026-11-18] One thing may say AI: the style of the picture cards ("AI 繪圖" / "AI drawing"), which the user
    # asked to have on the first name card with the tone. The rule is about the singing (no "AI 翻唱"), and
    # without this the line came out as "<singer> 繪圖".
    text = str(text)
    for n, keep in enumerate(AI_STYLE_WORDS):
        text = text.replace(keep, f"\x00{n}\x00")
    cleaned = re.sub(r'(?i)AI\s*翻唱', cover_word, text)
    cleaned = re.sub(r'(?i)AI\s*Cover', cover_word, cleaned)
    cleaned = re.sub(r'(?i)(?<![a-zA-Z])AI(?![a-zA-Z])', singer, cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned) if not singer else cleaned
    for n, keep in enumerate(AI_STYLE_WORDS):
        cleaned = cleaned.replace(f"\x00{n}\x00", keep)
    return cleaned.strip() or default_val


# ---------------------------------------------------------------------------
# fonts
# ---------------------------------------------------------------------------
_FONT_CANDIDATES = {
    True: ["C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/msjhbd.ttc", "C:/Windows/Fonts/msyh.ttc",
           "C:/Windows/Fonts/msjh.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
           "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "/System/Library/Fonts/PingFang.ttc"],
    False: ["C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/msjh.ttc", "C:/Windows/Fonts/msyhbd.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "/System/Library/Fonts/PingFang.ttc"],
}


@lru_cache(maxsize=64)
def _font(bold: bool, size: int):
    override = os.environ.get("SIGN2MV_MV_FONT_BOLD" if bold else "SIGN2MV_MV_FONT")
    for path in ([override] if override else []) + _FONT_CANDIDATES[bool(bold)]:
        if path and os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default(size=size)


def default_title_spaced(title: str) -> str:
    """Space out short pure-CJK titles for the intro/outro card; keep English/long titles natural."""
    t = str(title or "").strip()
    if t and not re.search(r"[A-Za-z]", t) and len(t) <= 8:
        return "  ".join(list(t))
    return t


def _fit_font(draw: ImageDraw.ImageDraw, text: str, bold: bool, max_size: int, max_width: int, min_size: int = 18):
    """Return (font, bbox) scaled down to fit within max_width without clipping."""
    f = _font(bold, max_size)
    bbox = draw.textbbox((0, 0), text, font=f)
    tw = bbox[2] - bbox[0]
    if not text or tw <= max_width:
        return f, bbox
    sz = max(min_size, min(max_size - 2, int(max_size * max_width / max(1, tw))))
    while True:
        f = _font(bold, sz)
        bbox = draw.textbbox((0, 0), text, font=f)
        if (bbox[2] - bbox[0]) <= max_width or sz <= min_size:
            return f, bbox
        sz = max(min_size, sz - 2)


# ---------------------------------------------------------------------------
# projects in the song library
# ---------------------------------------------------------------------------
def parse_slug(slug: str) -> Tuple[str, str]:
    m = SLUG_RE.match(str(slug or ""))
    if not m:
        raise ProjectNotFound(f"Project '{slug}' not found")
    return m.group(1), m.group(2)


def song_dir(song_id: str) -> Path:
    return LIBRARY_ROOT / "songs" / song_id


def project_dir(slug: str) -> str:
    sid, name = parse_slug(slug)
    return str(song_dir(sid) / "mv" / name)


def safe_file_title(title: str, fallback: str) -> str:
    t = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '_', str(title or "")).strip().strip(".")
    return t[:80] or fallback


def default_output_mv(proj: Dict[str, Any]) -> str:
    title = safe_file_title(proj.get("title", ""), parse_slug(proj["slug"])[1])
    return os.path.join(project_dir(proj["slug"]), "output", f"{title}_MV.mp4")


def _abs_audio(sid: str, value: str) -> str:
    if not value:
        return ""
    p = Path(value)
    return str(p if p.is_absolute() else song_dir(sid) / p)


def _rel_audio(sid: str, value: str) -> str:
    if not value:
        return ""
    try:
        return Path(value).resolve().relative_to(song_dir(sid).resolve()).as_posix()
    except (ValueError, OSError):
        return str(value)


def _resolve(proj: Dict[str, Any]) -> Dict[str, Any]:
    sid, name = parse_slug(proj["slug"])
    pdir = Path(project_dir(proj["slug"]))
    proj["song_id"], proj["name"] = sid, name
    # The original board always keeps its files where they are. The other
    # board has its own photos.json, cards.json and instrumental images.
    board_dir = pdir / "alternate" if proj.get("storyboard_alt") else pdir
    proj["illust_dir"] = str(board_dir / "scenes")
    proj["whisper_json"] = str(board_dir / "whisper.json")
    proj["audio_file"] = _abs_audio(sid, str(proj.get("audio_file") or ""))
    out = str(proj.get("output_mv") or "")
    proj["output_mv"] = str(pdir / "output" / os.path.basename(out)) if out else default_output_mv(proj)
    return proj


def _apply_brand_defaults(proj: Dict[str, Any]) -> None:
    proj.pop("badge_enabled", None)
    proj.pop("badge", None)
    proj["arranger"] = sanitize_no_ai(proj.get("arranger", ""), "")
    proj["cover_singer"] = sanitize_no_ai(proj.get("cover_singer", BRAND["singer"]), BRAND["singer"])
    proj["studio"] = sanitize_no_ai(proj.get("studio", BRAND["studio"]), BRAND["studio"])
    proj["outro_desc"] = sanitize_no_ai(proj.get("outro_desc", default_outro(proj)), default_outro(proj))


def _project_lock(slug: str):
    return _PROJECT_LOCKS[hash(slug) % len(_PROJECT_LOCKS)]


def load_project_dict(slug: str) -> Dict[str, Any]:
    fp = Path(project_dir(slug)) / "project.json"
    with _project_lock(slug):
        if not fp.is_file():
            raise ProjectNotFound(f"Project '{slug}' not found")
        data = fp.read_text(encoding="utf-8")
    proj = json.loads(data)
    proj["slug"] = slug
    _apply_brand_defaults(proj)
    proj = _resolve(proj)
    set_aside_foreign_photos(proj["illust_dir"])      # photos come in through the page only (see "photos" below)
    return proj


def list_project_slugs() -> List[str]:
    out = []
    songs = LIBRARY_ROOT / "songs"
    if not songs.is_dir():
        return out
    for sd in songs.iterdir():
        mv = sd / "mv"
        if not re.fullmatch(SONG_ID, sd.name) or not mv.is_dir():
            continue
        for pd in mv.iterdir():
            if NAME_RE.match(pd.name) and (pd / "project.json").is_file():
                out.append(f"{sd.name}_{pd.name}")
    return sorted(out)


class StoryboardConflict(ValueError):
    """An edit was posted from a page showing a different storyboard."""


def save_project_dict(proj: Dict[str, Any], *, new_storyboard: bool = False) -> Dict[str, Any]:
    slug = str(proj.get("slug") or "")
    parse_slug(slug)
    proj["slug"] = slug
    _apply_brand_defaults(proj)
    proj["intro_desc"] = sanitize_no_ai(proj.get("intro_desc", ""), "")
    for seg in proj.get("timeline", []):
        seg["text"] = sanitize_no_ai(str(seg.get("text", "")), str(seg.get("text", "")))
    normalize_instrumental_fields(proj.get("timeline", []))
    # transitions: mode fixed / sequence / random; style one of TRANSITION_KEYS; seed for random
    if proj.get("transition_mode") not in (None, "fixed", "sequence", "random"):
        proj["transition_mode"] = "fixed"
    if proj.get("transition_style") is not None and proj.get("transition_style") not in TRANSITION_KEYS:
        proj["transition_style"] = "fade"
    if proj.get("trans_duration") is not None:
        try:
            td = float(proj["trans_duration"])
            if math.isfinite(td):
                proj["trans_duration"] = round(max(TRANSITION_DUR_MIN, min(TRANSITION_DUR_MAX, td)), 3)
            else:
                proj["trans_duration"] = 0.40
        except (TypeError, ValueError):
            proj["trans_duration"] = 0.40
    for seg in proj.get("timeline", []):
        if "transition" in seg:
            clean_tr = normalize_transition_spec(seg.get("transition"), strict=False)
            if clean_tr is None:
                seg.pop("transition", None)
            else:
                seg["transition"] = clean_tr
    if "spectrum_enabled" in proj:
        proj["spectrum_enabled"] = bool(proj["spectrum_enabled"])
    if "karaoke_enabled" in proj:
        proj["karaoke_enabled"] = bool(proj["karaoke_enabled"])
    if "whisper_lead_only" in proj:
        proj["whisper_lead_only"] = bool(proj["whisper_lead_only"])
    if proj.get("karaoke_timing") is not None and proj.get("karaoke_timing") not in KARAOKE_TIMING_MODES:
        proj["karaoke_timing"] = "voice"
    if "karaoke_advance" in proj:
        proj["karaoke_advance"] = karaoke_advance(proj)
    if "spectrum_color" in proj:
        proj["spectrum_color"] = spectrum_color_hex(proj)
    lyric_style.normalize(proj)
    if proj.get("transition_pool") is not None:
        proj["transition_pool"] = transition_pool(proj)
    if proj.get("transition_seed") is not None:
        try:
            proj["transition_seed"] = int(proj["transition_seed"]) & 0x7FFFFFFF
        except (TypeError, ValueError):
            proj["transition_seed"] = 1
    if proj.get("credit_lang") not in (None, "zh", "en"):
        proj["credit_lang"] = "zh"
    motion.normalize(proj)
    cinema.normalize(proj)
    if "render_height" in proj or "render_fps" in proj:
        proj["render_height"], proj["render_fps"] = render_spec(proj)
    sid, _ = parse_slug(slug)
    stored = {k: v for k, v in proj.items() if k not in ("illust_dir", "whisper_json", "song_id", "name", "slug")}
    stored["audio_file"] = _rel_audio(sid, str(proj.get("audio_file") or ""))
    stored["output_mv"] = os.path.basename(str(proj.get("output_mv") or "")) or os.path.basename(default_output_mv(proj))
    stored["schema_version"] = 1
    if new_storyboard:
        stored["storyboard_rev"] = secrets.token_hex(10)
    pdir = Path(project_dir(slug))
    pdir.mkdir(parents=True, exist_ok=True)
    tmp = pdir / ("project.json." + secrets.token_hex(4) + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(stored, f, ensure_ascii=False, indent=2)
        with _project_lock(slug):
            current = pdir / "project.json"
            if current.is_file():
                latest = json.loads(current.read_text(encoding="utf-8"))
                if latest.get("storyboard_rev") != proj.get("storyboard_rev"):
                    raise StoryboardConflict("分鏡已切換，請重新載入專案再編輯。")
            # Other readers (e.g. OneDrive sync or the finished-folder indexer) can briefly hold the file.
            # Never overwrite it in place: a copy cut short would leave a broken project. Still locked: raise.
            atomic_replace(tmp, pdir / "project.json", allow_copy_fallback=False)
    except BaseException:
        with suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise
    return _resolve(dict(stored, slug=slug))


# ==== probe ====
_PROBE_LOCK = threading.Lock()
_PROBE_CACHE: "OrderedDict[Tuple[str, int, int], Dict[str, Any]]" = OrderedDict()
_PROBE_CACHE_MAX = 512


def probe_media_file(filepath: str) -> Dict[str, Any]:
    if not filepath:
        return {"exists": False}
    try:
        st = os.stat(filepath)
    except OSError:
        return {"exists": False}
    cache_key = (os.path.normcase(os.path.abspath(filepath)), st.st_mtime_ns, st.st_size)
    with _PROBE_LOCK:
        hit = _PROBE_CACHE.get(cache_key)
        if hit is not None:
            _PROBE_CACHE.move_to_end(cache_key)
            return dict(hit)
    cmd = [
        FFPROBE, "-v", "quiet", "-print_format", "json",
        "-show_format", "-show_streams", filepath
    ]
    try:
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", errors="replace", timeout=10, creationflags=NO_WINDOW)
        data = json.loads(res.stdout or "{}")
        fmt = data.get("format", {})
        streams = data.get("streams", [])
        v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
        a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
        info = {
            "exists": True,
            "path": filepath,
            "size_bytes": os.path.getsize(filepath),
            "size_mb": round(os.path.getsize(filepath) / (1024 * 1024), 2),
            "duration": round(float(fmt.get("duration", 0.0)), 3),
        }
        if v_stream:
            info["video_codec"] = v_stream.get("codec_name", "")
            info["width"] = int(v_stream.get("width", 0))
            info["height"] = int(v_stream.get("height", 0))
            info["r_frame_rate"] = v_stream.get("r_frame_rate", "")
        if a_stream:
            info["audio_codec"] = a_stream.get("codec_name", "")
            info["sample_rate"] = int(a_stream.get("sample_rate", 0))
            info["channels"] = int(a_stream.get("channels", 0))
        if filepath.lower().endswith(".wav") and info.get("duration", 0) > 20:
            try:
                import wave
                import numpy as np
                with wave.open(filepath, "rb") as wf:
                    sr = wf.getframerate()
                    ch = wf.getnchannels()
                    raw15 = np.frombuffer(wf.readframes(int(15 * sr)), dtype=np.int16).reshape(-1, ch)
                    intro_rms = round(float(np.sqrt(np.mean(raw15.astype(float) ** 2))), 1)
                    info["intro_rms"] = intro_rms
                    info["has_bgm"] = bool(intro_rms >= 120.0)
            except Exception:
                pass
        with _PROBE_LOCK:
            _PROBE_CACHE[cache_key] = dict(info)
            _PROBE_CACHE.move_to_end(cache_key)
            while len(_PROBE_CACHE) > _PROBE_CACHE_MAX:
                _PROBE_CACHE.popitem(last=False)
        return info
    except Exception as e:
        return {"exists": True, "path": filepath, "error": str(e)}


# ==== photos: only what the user put in through the page ====
# [SIGN2MV 2026-11-14] A photo used to be "whatever file is called scene_NN.png in the project's scenes folder".
# A program that wrote files there (another AI agent preparing pictures) made them appear on the MV page and in
# the render without the user having placed anything. Which photos an MV shows, and in which order, is the
# user's decision alone, so the project now keeps a list of the photos that came in through the page
# (<project>/photos.json: a fingerprint of each file's content, so moving and swapping slots needs no update),
# and every lookup ignores a file that is not on it. Such files are moved, never deleted, to
# <project>/not_imported/ so that they cannot be mistaken or overwritten; the page says how many are there.
PHOTO_EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")
NOT_IMPORTED_DIR = "not_imported"
_photo_prints: Dict[Tuple[str, int, int], str] = {}
_photo_lists: Dict[str, Tuple[int, set]] = {}


def _photo_list_path(illust_dir: str) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(illust_dir)), "photos.json")


def _photo_print(path: str) -> Optional[str]:
    """Content fingerprint: size + SHA-1 of the first and last 256 KB (photos are 1920x1080 PNGs of several MB)."""
    try:
        st = os.stat(path)
        key = (os.path.abspath(path), st.st_size, st.st_mtime_ns)
        hit = _photo_prints.get(key)
        if hit:
            return hit
        h = hashlib.sha1()
        with open(path, "rb") as f:
            h.update(f.read(262144))
            if st.st_size > 524288:
                f.seek(-262144, os.SEEK_END)
                h.update(f.read(262144))
        if len(_photo_prints) > 4000:
            _photo_prints.clear()
        _photo_prints[key] = out = f"{st.st_size}:{h.hexdigest()}"
        return out
    except OSError:
        return None


def _photo_files(illust_dir: str) -> List[str]:
    try:
        return sorted(fn for fn in os.listdir(illust_dir)
                      if fn.lower().endswith(PHOTO_EXT) and os.path.isfile(os.path.join(illust_dir, fn)))
    except OSError:
        return []


class _EveryPhoto(set):
    """Stands in for the list while it cannot be read: every photo counts as the user's, none is moved away."""

    def __contains__(self, item: object) -> bool:
        return True


class PhotoListUnreadable(OSError):
    """photos.json is there but stays locked (OneDrive, antivirus). Nothing may be decided from it now."""


def _read_photo_list(fp: str) -> Tuple[int, set]:
    """(mtime, fingerprints). A file that is locked or half written is tried again for about a second: one failed
    read must never look like an empty list, that would move every photo of the project out of the way.
    Raises FileNotFoundError (no list), PhotoListUnreadable (stays locked) or ValueError (damaged)."""
    last: Exception = PhotoListUnreadable(fp)
    for attempt in range(8):
        if attempt:
            time.sleep(min(0.3, 0.03 * (2 ** attempt)))
        try:
            mt = os.stat(fp).st_mtime_ns
            with open(fp, "r", encoding="utf-8") as f:
                data = json.load(f)
            photos = data.get("photos") if isinstance(data, dict) else None
            if not isinstance(photos, list):
                raise ValueError("photos.json has no list")
            return mt, {str(x) for x in photos}
        except FileNotFoundError:
            raise
        except (OSError, ValueError) as exc:
            last = exc
    if isinstance(last, ValueError):
        raise last
    raise PhotoListUnreadable(f"photos.json 暫時讀不到（可能正被 OneDrive 或防毒軟體使用），請稍後再試：{last}") from last


def _write_photo_list(illust_dir: str, prints: set) -> None:
    fp = _photo_list_path(illust_dir)
    tmp = fp + "." + secrets.token_hex(4) + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "photos": sorted(prints)}, f, indent=1)
        replace_json(tmp, fp)
    except BaseException:
        with suppress(OSError):
            os.unlink(tmp)
        raise
    _photo_lists.pop(fp, None)


def _load_accepted_photos(illust_dir: str) -> set:
    """Call with the list's lock held. Raises PhotoListUnreadable when the list exists but cannot be read now."""
    fp = _photo_list_path(illust_dir)
    try:
        mt = os.stat(fp).st_mtime_ns
        hit = _photo_lists.get(fp)
        if hit and hit[0] == mt:
            return hit[1]
    except OSError:
        pass          # missing or locked: _read_photo_list tells which
    try:
        mt, prints = _read_photo_list(fp)
        _photo_lists[fp] = (mt, prints)
        return prints
    except FileNotFoundError:
        if not os.path.isdir(illust_dir):
            return set()
    except ValueError:
        # damaged for good: keep it for a look and start again from the photos that are in place
        with suppress(OSError):
            shutil.copyfile(fp, fp + ".damaged")
    prints = {p for p in (_photo_print(os.path.join(illust_dir, fn)) for fn in _photo_files(illust_dir)) if p}
    with suppress(OSError):
        _write_photo_list(illust_dir, prints)
    return prints


def accepted_photos(illust_dir: str) -> set:
    """Fingerprints of the photos the user put in. A project from before this list existed starts with the
    photos it has at that moment (they were all placed by the user then). While the list cannot be read,
    every photo counts as accepted."""
    with _photo_lock(_photo_list_path(illust_dir)):
        try:
            return _load_accepted_photos(illust_dir)
        except PhotoListUnreadable:
            return _EveryPhoto()


def accept_photos(illust_dir: str, paths: Iterable[Union[str, os.PathLike]]) -> int:
    """Register one or more photos written through the page with at most one atomic photos.json update."""
    new_prints = [pr for p in paths if (pr := _photo_print(str(p)))]
    if not new_prints:
        return 0
    fp = _photo_list_path(illust_dir)
    with _photo_lock(fp):
        prints = set(_load_accepted_photos(illust_dir))
        before = len(prints)
        prints.update(new_prints)
        if len(prints) != before:
            _write_photo_list(illust_dir, prints)
    return len(new_prints)


def accept_photo(illust_dir: str, path: str) -> None:
    """Call after the page's upload / insert / project import wrote a photo."""
    accept_photos(illust_dir, (path,))


def photo_ok(illust_dir: str, path: str) -> bool:
    return bool(illust_dir) and _photo_print(path) in accepted_photos(illust_dir)


def set_aside_foreign_photos(illust_dir: str) -> Dict[str, Any]:
    """Move image files that did not come in through the page out of scenes/ into <project>/not_imported/
    (kept, never overwritten). Returns {"moved": now, "waiting": files in that folder, "folder": path}.
    A file that cannot be moved right now (still being written) stays and is ignored by every lookup."""
    out = {"moved": 0, "waiting": 0, "folder": ""}
    if not illust_dir or not os.path.isdir(illust_dir):
        return out
    hold = os.path.join(os.path.dirname(os.path.abspath(illust_dir)), NOT_IMPORTED_DIR)
    out["folder"] = hold
    ok = accepted_photos(illust_dir)
    for fn in _photo_files(illust_dir):
        src = os.path.join(illust_dir, fn)
        fingerprint = _photo_print(src)
        if fingerprint is None or fingerprint in ok:      # None: locked or just gone, not a stranger
            continue
        try:
            os.makedirs(hold, exist_ok=True)
            stem, ext = os.path.splitext(fn)
            dst, n = os.path.join(hold, fn), 2
            while os.path.exists(dst):
                dst, n = os.path.join(hold, f"{stem} ({n}){ext}"), n + 1
            os.replace(src, dst)
            out["moved"] += 1
        except OSError:
            continue
    try:
        out["waiting"] = sum(1 for fn in os.listdir(hold) if fn.lower().endswith(PHOTO_EXT))
    except OSError:
        pass
    return out


# ==== scenes_render ====
def resolve_scene_image_path(illust_dir: str, scene_id: int) -> Optional[str]:
    if not illust_dir or not os.path.exists(illust_dir):
        return None
    direct = os.path.join(illust_dir, f"scene_{scene_id:02d}.png")
    if os.path.exists(direct) and photo_ok(illust_dir, direct):
        return direct
    prefix = f"scene_{scene_id:02d}_"
    for fn in sorted(os.listdir(illust_dir)):
        if fn.startswith(prefix) and fn.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            fp = os.path.join(illust_dir, fn)
            if photo_ok(illust_dir, fp):
                return fp
    return None


def count_existing_scene_images(illust_dir: str) -> int:
    if not illust_dir or not os.path.exists(illust_dir):
        return 0
    max_sid = 0
    # [SIGN2MV] every slot up to MAX_SCENES (99, defined further down); this was still the old 36, so
    # photos 37-99 were not counted when lyrics were pasted or a render built its own timeline
    for sid in range(1, MAX_SCENES + 1):
        if resolve_scene_image_path(illust_dir, sid):
            max_sid = sid
    return max_sid


def list_scene_images(illust_dir: str, max_scene: int = 24) -> List[Dict[str, Any]]:
    scenes = []
    for sid in range(1, max_scene + 1):
        p = resolve_scene_image_path(illust_dir, sid)
        if p and os.path.exists(p):
            scenes.append({
                "scene_id": sid,
                "exists": True,
                "path": p,
                "filename": os.path.basename(p),
                "size_kb": round(os.path.getsize(p) / 1024, 1),
                "mtime": int(os.path.getmtime(p)),
                "print": _photo_print(p) or "",     # [SIGN2MV 2026-11-27] the key of the photo's own camera motion
            })
        else:
            scenes.append({
                "scene_id": sid,
                "exists": False,
                "path": "",
                "filename": f"scene_{sid:02d}.png",
                "size_kb": 0,
                "mtime": 0
            })
    return scenes


def create_fallback_scene_image(w: int, h: int, scene_id: int, title: str, text: str) -> Image.Image:
    img = Image.new("RGB", (w, h), (14, 20, 34))
    draw = ImageDraw.Draw(img)
    for y in range(h):
        r = int(14 + 24 * (y / h))
        g = int(20 + 28 * (y / h))
        b = int(34 + 45 * (y / h))
        draw.line([(0, y), (w, y)], fill=(r, g, b))
    try:
        f_lg = _font(True, 46)
        f_sm = _font(False, 28)
        draw.text((w // 2 - 180, h // 2 - 60), f"Scene {scene_id:02d} · {title}", font=f_lg, fill=(235, 205, 135))
        draw.text((w // 2 - 220, h // 2 + 10), text[:32], font=f_sm, fill=(180, 195, 215))
    except Exception:
        pass
    return img


# ---------------------------------------------------------------------------
# [Claude 2026-10-26] 畫面拆成「照片層」與「文字層」：轉場只作用在照片，標題／字幕用淡入淡出（使用者決定）
# ---------------------------------------------------------------------------
FRAME_W, FRAME_H = 1920, 1080


# [Claude 2026-10-26] 前奏／間奏／尾奏的專屬照片：<illust_dir>/inst_<key>.png
# key：intro、outro、interlude_<6碼id>。還沒上傳專屬照片時沿用該段 Scene 的照片。
INST_KEY_RE = re.compile(r"^(intro|outro|interlude_[0-9a-f]{6})$")
INTERLUDE_TYPES = ("interlude", "solo")


def instrumental_key(seg: Dict[str, Any]) -> Optional[str]:
    tp = str(seg.get("type", "lyric"))
    if tp in ("intro", "outro"):
        return tp
    if tp in INTERLUDE_TYPES and re.fullmatch(r"[0-9a-f]{6}", str(seg.get("id", ""))):
        return f"interlude_{seg['id']}"
    return None


def instrumental_photo_path(illust_dir: str, key: str) -> str:
    return os.path.join(illust_dir or "", f"inst_{key}.png")


def seg_photo_path(proj: Dict[str, Any], seg: Dict[str, Any]) -> str:
    """這一段實際用的照片檔（專屬照片優先，否則 Scene 照片；都沒有回傳空字串）"""
    illust_dir = proj.get("illust_dir", "")
    key = instrumental_key(seg)
    if key:
        ip = instrumental_photo_path(illust_dir, key)
        if illust_dir and os.path.exists(ip) and photo_ok(illust_dir, ip):
            return ip
    return resolve_scene_image_path(illust_dir, int(seg.get("scene", 1))) or ""


def list_instrumental_photos(illust_dir: str, timeline: List[Dict[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for seg in timeline or []:
        key = instrumental_key(seg)
        if key and key not in out:
            ip = instrumental_photo_path(illust_dir, key)
            if illust_dir and os.path.exists(ip) and photo_ok(illust_dir, ip):
                out[key] = {"path": ip, "mtime": int(os.path.getmtime(ip)), "print": _photo_print(ip) or ""}
    return out


def project_has_photos(proj: Dict[str, Any]) -> bool:
    """Does any part of the timeline have a photo (its scene's or its own)?"""
    return any(seg_photo_path(proj, seg) for seg in (proj.get("timeline") or []))


def create_plain_background(w: int, h: int) -> Image.Image:
    """The dark gradient of the no-photo placeholder, without its "Scene 05 · title" label."""
    img = Image.new("RGB", (w, h), (14, 20, 34))
    draw = ImageDraw.Draw(img)
    for y in range(h):
        draw.line([(0, y), (w, y)], fill=(int(14 + 24 * (y / h)), int(20 + 28 * (y / h)), int(34 + 45 * (y / h))))
    return img


def render_background(proj: Dict[str, Any], seg: Dict[str, Any], bg_cache: Optional[Dict[Any, Image.Image]] = None) -> Image.Image:
    """這一段的照片（1920x1080 RGB）；沒有照片時用深色底＋場景名。
    [SIGN2MV] A project without any photo is a lyric video: every part gets the same plain background (the
    "Scene 05" label is a hint that one card lacks its photo, not something to show on every card)."""
    sc_id = int(seg.get("scene", 1))
    img_path = seg_photo_path(proj, seg)
    if not img_path:
        if bg_cache is None:
            lyric_video = not project_has_photos(proj)
        else:
            if "__has_photos" not in bg_cache:
                bg_cache["__has_photos"] = project_has_photos(proj)
            lyric_video = not bg_cache["__has_photos"]
        if lyric_video:
            if bg_cache is None:
                return create_plain_background(FRAME_W, FRAME_H)
            if "__plain" not in bg_cache:
                bg_cache["__plain"] = create_plain_background(FRAME_W, FRAME_H)
            return bg_cache["__plain"]
    ck = img_path or sc_id
    if bg_cache is not None and ck in bg_cache:
        return bg_cache[ck]
    if img_path and os.path.exists(img_path):
        with Image.open(img_path) as raw_im:
            if raw_im.mode == "RGB" and raw_im.size == (FRAME_W, FRAME_H):
                bg = raw_im.copy()
            elif raw_im.size == (FRAME_W, FRAME_H):
                bg = raw_im.convert("RGB")
            else:
                bg = raw_im.convert("RGB").resize((FRAME_W, FRAME_H), Image.Resampling.LANCZOS)
    else:
        bg = create_fallback_scene_image(FRAME_W, FRAME_H, sc_id, proj.get("title", ""), str(seg.get("text", "")))
    if bg_cache is not None:
        bg_cache[ck] = bg
    return bg


def _layer() -> Image.Image:
    return Image.new("RGBA", (FRAME_W, FRAME_H), (0, 0, 0, 0))


def _vignette_layer() -> Image.Image:
    """Static top & bottom dark gradient overlay (cached once; bit-identical to redrawing per frame)."""
    global _VIGNETTE_LAYER
    with _CACHE_LOCK:
        if _VIGNETTE_LAYER is None:
            grad = _layer()
            d_ol = ImageDraw.Draw(grad)
            for y in range(220):
                a = int(140 * (1.0 - y / 220.0))
                d_ol.line([(0, y), (FRAME_W, y)], fill=(8, 12, 22, a))
            for y in range(FRAME_H - 260, FRAME_H):
                ratio = (y - (FRAME_H - 260)) / 260.0
                a = int(170 * ratio)
                d_ol.line([(0, y), (FRAME_W, y)], fill=(6, 10, 20, a))
            _VIGNETTE_LAYER = grad
        return _VIGNETTE_LAYER


def render_overlay_rgba(proj: Dict[str, Any], seg: Dict[str, Any]) -> Image.Image:
    """這一段的文字層（透明底 RGBA）：上下漸層暗角、歌名、作詞作曲、前奏／片尾卡、底部金框字幕。
    樣式與原本 render_single_styled_frame 相同，只是畫在透明層上。"""
    w, h = FRAME_W, FRAME_H
    text = str(seg.get("text", ""))
    seg_type = str(seg.get("type", "lyric"))
    ov = _vignette_layer().copy()

    font_title_hero = _font(True, 84)
    font_title = _font(True, 60)
    font_sub = _font(False, 24)
    font_credits = _font(False, 20)
    font_card_sub = _font(True, 38)
    font_card_desc = _font(False, 26)

    en = credit_lang(proj) == "en"
    unknown, untitled, orig_default = ("Unknown", "Untitled", "Unknown") if en else ("未知", "未命名歌曲", "原唱")
    title_str = sanitize_no_ai(proj.get("title", untitled), untitled)
    lyricist = sanitize_no_ai(proj.get("lyricist", unknown), unknown)
    composer = sanitize_no_ai(proj.get("composer", unknown), unknown)
    arranger = sanitize_no_ai(proj.get("arranger", ""), "")
    orig_singer = sanitize_no_ai(proj.get("original_singer", orig_default), orig_default)
    cover_singer = sanitize_no_ai(proj.get("cover_singer", BRAND["singer"]), BRAND["singer"])
    studio_name = sanitize_no_ai(proj.get("studio", BRAND["studio"]), BRAND["studio"])

    head = _layer()
    draw = ImageDraw.Draw(head)
    draw.text((90, 50), title_str, font=font_title, fill=(255, 255, 255, 255))
    draw.text((92, 128), writers_line(proj, lyricist, composer, arranger, "    "), font=font_sub, fill=(255, 220, 150, 255))
    draw.text((92, 164), credits_line(proj, orig_singer, cover_singer, studio_name), font=font_credits, fill=(225, 235, 248, 255))
    ov = Image.alpha_composite(ov, head)

    t_hero = sanitize_no_ai(proj.get("title_spaced") or default_title_spaced(title_str), title_str)
    if seg_type in ("intro", "outro") and seg.get("display", "card") != "photo_text":
        c_text1 = writers_line(proj, lyricist, composer, arranger, "        ")
        c_text2 = card_singers_line(proj, orig_singer, cover_singer)
        if seg_type == "intro":
            c_text3 = sanitize_no_ai(proj.get("intro_desc", default_intro(credit_lang(proj))), default_intro(credit_lang(proj)))
        else:
            c_text3 = sanitize_no_ai(proj.get("outro_desc", default_outro(proj)), default_outro(proj))

        ctext = _layer()
        draw = ImageDraw.Draw(ctext)
        nat_specs = (
            (t_hero, font_title_hero),
            (c_text1, font_card_desc),
            (c_text2, font_card_sub),
            (c_text3, font_card_desc),
        )
        nat_w = max(((bb[2] - bb[0]) for txt, fnt in nat_specs for bb in (draw.textbbox((0, 0), txt, font=fnt),)), default=0)
        pad_x = 64
        card_w = max(980, min(1520, int(nat_w) + pad_x * 2))
        card_h = 380
        inner_w = card_w - pad_x * 2
        cx = (w - card_w) // 2
        cy = (h - card_h) // 2 - 30
        card = _layer()
        d_card = ImageDraw.Draw(card)
        d_card.rounded_rectangle([cx, cy, cx + card_w, cy + card_h], radius=24, fill=(12, 16, 28, 220), outline=(245, 215, 135, 240), width=3)
        ov = Image.alpha_composite(ov, card)

        f_hero, bbox_h = _fit_font(draw, t_hero, True, 84, inner_w, min_size=34)
        f_c1, bbox_c1 = _fit_font(draw, c_text1, False, 26, inner_w, min_size=18)
        f_c2, bbox_c2 = _fit_font(draw, c_text2, True, 38, inner_w, min_size=22)
        f_c3, bbox_c3 = _fit_font(draw, c_text3, False, 26, inner_w, min_size=18)

        hero_y = cy + 30 + max(0, (86 - (bbox_h[3] - bbox_h[1])) // 2)
        draw.text(((w - (bbox_h[2] - bbox_h[0])) // 2 - bbox_h[0], hero_y), t_hero, font=f_hero, fill=(255, 248, 225, 255))
        draw.text(((w - (bbox_c1[2] - bbox_c1[0])) // 2 - bbox_c1[0], cy + 140), c_text1, font=f_c1, fill=(225, 220, 205, 255))
        draw.text(((w - (bbox_c2[2] - bbox_c2[0])) // 2 - bbox_c2[0], cy + 195), c_text2, font=f_c2, fill=(255, 215, 120, 255))
        draw.text(((w - (bbox_c3[2] - bbox_c3[0])) // 2 - bbox_c3[0], cy + 275), c_text3, font=f_c3, fill=(185, 215, 240, 255))
        ov = Image.alpha_composite(ov, ctext)

    if text.strip():
        _draw_subtitle(ov, proj, text, seg_type)
    return ov


def _draw_subtitle(ov, proj, text, seg_type, offset=0):
    """The same box and lettering fit both a complete frame and a timed strip."""
    if text.strip():
        # [Claude 2026-10-26] 位置計算抽成 subtitle_layout，逐字跳金的金字條用同一套，才會剛好蓋在白字上
        clean_lyric, curr_font, lx, ly = subtitle_layout(text, seg_type)
        ly -= offset
        bbox = ImageDraw.Draw(ov).textbbox((0, 0), clean_lyric, font=curr_font)
        lw = bbox[2] - bbox[0]
        # [Claude 2026-12-21] 框的上下以字的實際筆畫置中（原本 ly-16 到 ly+lh+20，中文字頂部本身有留白，字看起來偏下）。
        # 用「國」當基準，各句框高一致；有超出的字（英文下伸部、標點）再往外撐。
        ref = curr_font.getbbox("國")
        ink_top, ink_bot = ly + min(ref[1], bbox[1]), ly + max(ref[3], bbox[3])
        pad_x, pad_y = 52, 18
        sub_box = Image.new("RGBA", ov.size)
        ImageDraw.Draw(sub_box).rounded_rectangle([lx - pad_x, ink_top - pad_y, lx + lw + pad_x, ink_bot + pad_y], radius=16, fill=(10, 14, 24, 215), outline=(235, 195, 115, 240), width=2)
        ov.alpha_composite(sub_box)
        stext = Image.new("RGBA", ov.size)
        draw = ImageDraw.Draw(stext)
        draw.text((lx + 2, ly + 2), clean_lyric, font=curr_font, fill=(0, 0, 0, 255))
        # [Claude 2026-12-21] 前奏／間奏／尾奏的字跟歌詞字幕同一套字型、大小與顏色（原本細體 40 號淡金色）
        lyric_style.draw(stext, (lx, ly), clean_lyric, curr_font, proj, lyric_style.base_role(proj))
        ov.alpha_composite(stext)


def compose_frame(bg: Image.Image, ov: Image.Image) -> Image.Image:
    return Image.alpha_composite(bg.convert("RGBA"), ov).convert("RGB")


def render_single_styled_frame(proj: Dict[str, Any], seg: Dict[str, Any], bg_cache: Optional[Dict[int, Image.Image]] = None) -> Image.Image:
    """單張畫面（照片＋文字層）；給合成與卡片上的「👁️ 預覽」用"""
    return compose_frame(render_background(proj, seg, bg_cache), render_overlay_rgba(proj, seg))


# ---------------------------------------------------------------------------
# [Claude 2026-10-26] 20 種照片轉場（使用者要求：固定／依序／隨機；隨機用固定亂數＋「重新抽」）
# 網頁「即時對字幕」用同樣的定義在 canvas 上畫（mv_studio.html liveDrawTransition），改這裡要一起改。
# ---------------------------------------------------------------------------
TRANSITION_STYLES = [
    ("fade", "交叉淡化"), ("fadeblack", "黑場"), ("fadewhite", "白光閃"),
    ("slideleft", "向左推"), ("slideright", "向右推"), ("slideup", "向上推"), ("slidedown", "向下推"),
    ("wipe_lr", "由左往右擦除"), ("wipe_rl", "由右往左擦除"), ("wipe_tb", "由上往下擦除"),
    ("circleopen", "圓形展開"), ("circleclose", "圓形收合"), ("zoomin", "推近溶解"), ("zoomout", "拉遠溶解"),
    ("hblinds", "橫百葉窗"), ("vblinds", "直百葉窗"), ("diagonal", "斜角擦除"), ("radial", "時鐘掃描"),
    ("dooropen", "中間開門"), ("blur", "模糊溶解"),
]
OLD_TRANSITION_COUNT = len(TRANSITION_STYLES)     # what a project without transition_pool draws from
TRANSITION_STYLES += transitions_more.STYLES      # [2026-12-24] ten more; add new ones at the end only
TRANSITION_KEYS = [k for k, _ in TRANSITION_STYLES]
ALL_TRANSITION_KEYS = tuple(TRANSITION_KEYS) + ("warmfade", "softwipe")
TRANSITION_DUR_MIN, TRANSITION_DUR_MAX = 0.05, 3.0
TRANSITION_STRENGTH_MIN, TRANSITION_STRENGTH_MAX = 0.0, 2.0
TRANSITION_SOFTNESS_MIN, TRANSITION_SOFTNESS_MAX = 0.0, 1.0
_TRANSITION_SPEC_KEYS = frozenset({"style", "duration", "strength", "softness"})
BLINDS_N = 10
BLUR_MAX_PX = 20.0   # 1920 寬時的最大模糊半徑


def normalize_transition_spec(raw: Any, *, strict: bool = False) -> Optional[Dict[str, Any]]:
    """Normalize a per-shot transition override (string style or dict with style/duration/strength/softness)."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return None
        return {"style": s if s in ALL_TRANSITION_KEYS else "fade"}
    if not isinstance(raw, dict):
        if strict:
            raise ValueError("必須是轉場名稱字串或包含 style/duration/strength/softness 的物件")
        return None
    if not raw:
        return None
    if strict:
        unknown = sorted(set(raw.keys()) - _TRANSITION_SPEC_KEYS)
        if unknown:
            raise ValueError(f"不支援的欄位：{', '.join(unknown)}")
    out: Dict[str, Any] = {}
    if "style" in raw and raw["style"] is not None and raw["style"] != "":
        st = str(raw["style"]).strip()
        if st:
            if strict and not isinstance(raw["style"], str):
                raise ValueError("style 必須是字串")
            out["style"] = st if st in ALL_TRANSITION_KEYS else "fade"
    for key, lo, hi, label in (
        ("duration", TRANSITION_DUR_MIN, TRANSITION_DUR_MAX, "duration（秒數）"),
        ("strength", TRANSITION_STRENGTH_MIN, TRANSITION_STRENGTH_MAX, "strength（強度）"),
        ("softness", TRANSITION_SOFTNESS_MIN, TRANSITION_SOFTNESS_MAX, "softness（柔化程度）"),
    ):
        if key not in raw or raw[key] is None or raw[key] == "":
            continue
        val = raw[key]
        if isinstance(val, bool) or not isinstance(val, (int, float, str)):
            if strict:
                raise ValueError(f"{label} 必須是數字")
            continue
        try:
            fv = float(val)
        except (TypeError, ValueError):
            if strict:
                raise ValueError(f"{label} 必須是數字")
            continue
        if not math.isfinite(fv):
            if strict:
                raise ValueError(f"{label} 必須是有限數值")
            continue
        if strict and not (lo <= fv <= hi):
            raise ValueError(f"{label} 必須介於 {lo} 到 {hi} 之間（目前為 {fv}）")
        out[key] = round(max(lo, min(hi, fv)), 3)
    return out or None


def transition_specs(proj: Dict[str, Any], timeline: Optional[Sequence[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """Resolved per-boundary transition specs (len == max(0, len(tl) - 1)).

    Precedence (field-by-field): project defaults -> director shot override -> manual timeline[i]['transition'].
    """
    tl = list(proj.get("timeline") or []) if timeline is None else list(timeline)
    n = max(0, len(tl) - 1)
    if n == 0:
        return []
    from . import cinema
    base_plan = transition_plan(proj, n)
    try:
        base_dur = float(proj.get("trans_duration", 0.40) or 0.40)
        if not math.isfinite(base_dur):
            base_dur = 0.40
    except (TypeError, ValueError):
        base_dur = 0.40
    base_dur = round(max(0.10, min(TRANSITION_DUR_MAX, base_dur)), 3)
    out: List[Dict[str, Any]] = []
    for i in range(n):
        spec: Dict[str, Any] = {
            "style": base_plan[i],
            "duration": base_dur,
            "strength": 1.0,
            "softness": 0.0,
            "explicit_style": False,
        }
        d_ov = cinema.director_shot_override(proj, i, tl[i])
        d_spec = normalize_transition_spec(d_ov.get("transition"), strict=False) if isinstance(d_ov, dict) else None
        if d_spec:
            for k in ("style", "duration", "strength", "softness"):
                if k in d_spec:
                    spec[k] = d_spec[k]
            if "style" in d_spec:
                spec["explicit_style"] = True
        m_spec = normalize_transition_spec(tl[i].get("transition"), strict=False) if isinstance(tl[i], dict) else None
        if m_spec:
            for k in ("style", "duration", "strength", "softness"):
                if k in m_spec:
                    spec[k] = m_spec[k]
            if "style" in m_spec:
                spec["explicit_style"] = True
        out.append(spec)
    return out


def _mix32(x: int) -> int:
    x &= 0xFFFFFFFF
    x ^= x >> 16
    x = (x * 0x45D9F3B) & 0xFFFFFFFF
    x ^= x >> 16
    x = (x * 0x45D9F3B) & 0xFFFFFFFF
    x ^= x >> 16
    return x


def transition_pool(proj: Dict[str, Any]) -> int:
    """How many of TRANSITION_KEYS (from the first) "in order" and "random" use. A project made before the list
    grew has no transition_pool and keeps the first 20, so rendering it again gives the same transitions; the page
    sets the full count when the user picks the mode or draws again."""
    try:
        n = int(proj.get("transition_pool") or OLD_TRANSITION_COUNT)
    except (TypeError, ValueError):
        n = OLD_TRANSITION_COUNT
    return max(OLD_TRANSITION_COUNT, min(len(TRANSITION_KEYS), n))


def transition_plan(proj: Dict[str, Any], n_boundaries: int) -> List[str]:
    """每個交界用哪種轉場。固定：全片一種；依序：從第 1 種起循環；隨機：用專案的 transition_seed 算（同一個種子結果永遠一樣，
    連續兩個不重複）。舊專案沒有這些欄位 → 固定、交叉淡化（跟原本一樣）。"""
    mode = str(proj.get("transition_mode") or "fixed")
    style = str(proj.get("transition_style") or "fade")
    if style not in TRANSITION_KEYS:
        style = "fade"
    n = transition_pool(proj)
    out: List[str] = []
    if mode == "sequence":
        out = [TRANSITION_KEYS[k % n] for k in range(n_boundaries)]
    elif mode == "random":
        seed = int(proj.get("transition_seed") or 1) & 0xFFFFFFFF
        prev = -1
        for k in range(n_boundaries):
            idx = _mix32(seed * 0x9E3779B1 + k * 0x85EBCA77 + 1) % n
            if idx == prev:
                idx = (idx + 1) % n
            out.append(TRANSITION_KEYS[idx])
            prev = idx
    else:
        out = [style] * n_boundaries
    return out


def transition_steps(trans_duration: float, fps: int = 60) -> int:
    """How many pictures a transition of this length has: one per frame (0.4 s = 24 at 60 fps, 12 at 30).
    [SIGN2MV 2026-11-29] it was 40 a second (16 for 0.4 s): at 60 fps those 16 pictures covered 24 frames,
    every third frame repeated the one before and the transition moved in a stop-start rhythm. Each transition
    draws the frames it actually covers (frame_bounds); this is the usual count, for messages."""
    return max(1, int(round(float(trans_duration) * int(fps))))


def held_timeline(timeline: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The timeline as the MV shows it. A render lays the lines end to end, so a gap (a deleted line between two
    locked ones) or an overlap would move everything after it away from the music: over a gap the line before
    stays on screen until the next one starts, and an overlapped line ends early. The first line starts with the
    music. Steps of 0.02 s and less are rounding and stay; a timeline without gaps comes back unchanged."""
    out: List[Dict[str, Any]] = []
    for i, seg in enumerate(timeline):
        try:
            start, end = float(seg["start"]), float(seg["end"])
            nxt = float(timeline[i + 1]["start"]) if i + 1 < len(timeline) else None
        except (KeyError, TypeError, ValueError):
            out.append(seg)
            continue
        new_start = 0.0 if i == 0 else start
        new_end = nxt if nxt is not None and abs(nxt - end) > 0.02 and nxt - new_start >= 0.1 else end
        out.append(seg if (new_start, new_end) == (start, end) else dict(seg, start=new_start, end=new_end))
    return out


def frame_bounds(durations: Sequence[float], trans_duration: Union[float, Sequence[float]], fps: int,
                 transitions: bool = True) -> List[Tuple[int, int, int]]:
    """[SIGN2MV 2026-11-29] Per line of the MV: (first frame of its hold, first frame of the transition out of
    it, first frame of the next line). Found from the running time, so nothing drifts: every picture of every
    list starts on a whole frame and lasts whole frames. Before, the lists gave seconds (0.0333 for one frame
    at 30 fps, holds of any length): two transition pictures could land on one frame and one was lost (the
    picture jumped), and the gold text strip drifted from the pictures under it. The last line (and every line
    of a lyric video, which has no transitions) has no transition: its last two numbers are equal.
    Supports either a scalar global trans_duration or a per-boundary sequence of durations."""
    out: List[Tuple[int, int, int]] = []
    pos, last = 0.0, len(durations) - 1
    per_boundary = isinstance(trans_duration, (list, tuple))
    for i, d in enumerate(durations):
        if transitions and i != last:
            if per_boundary:
                raw_tr = float(trans_duration[i]) if i < len(trans_duration) else 0.40
                tr = min(max(0.0, raw_tr), max(0.0, float(d) - 0.05))
            else:
                tr = float(trans_duration)
        else:
            tr = 0.0
        hold = float(d) if tr == 0.0 else max(0.05, float(d) - tr)
        out.append((int(round(pos * fps)), int(round((pos + hold) * fps)), int(round((pos + hold + tr) * fps))))
        pos += hold + tr
    return out


def _scale_center(arr: np.ndarray, sc: float) -> np.ndarray:
    """以畫面中心放大 sc 倍（sc>=1），輸出同尺寸"""
    if sc <= 1.0001:
        return arr
    h, w = arr.shape[:2]
    cw, ch = w / sc, h / sc
    x0, y0 = (w - cw) / 2, (h - ch) / 2
    im = Image.fromarray(arr.astype(np.uint8))
    im = im.resize((w, h), Image.Resampling.BILINEAR, box=(x0, y0, x0 + cw, y0 + ch))
    return np.asarray(im, dtype=np.float32)


def _blur(arr: np.ndarray, px: float) -> np.ndarray:
    if px < 0.3:
        return arr
    from PIL import ImageFilter
    im = Image.fromarray(arr.astype(np.uint8)).filter(ImageFilter.GaussianBlur(radius=px))
    return np.asarray(im, dtype=np.float32)


_GRID_CACHE: Dict[Any, Any] = {}


def _grids(h: int, w: int):
    key = (h, w)
    with _CACHE_LOCK:
        if key not in _GRID_CACHE:
            yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
            cx, cy = w / 2.0, h / 2.0
            dist = np.hypot(xx + 0.5 - cx, yy + 0.5 - cy)
            theta = (np.arctan2(xx + 0.5 - cx, -(yy + 0.5 - cy)) % (2 * np.pi)) / (2 * np.pi)
            _GRID_CACHE[key] = (xx, yy, dist, theta)
        return _GRID_CACHE[key]


def _soft_ease(s: float, softness: float) -> float:
    if softness <= 1e-6:
        return s
    sm = s * s * s * (s * (s * 6.0 - 15.0) + 10.0)
    return s + (sm - s) * softness


def _smoothstep_arr(a, b, x):
    span = max(1e-6, b - a) if np.isscalar(a) and np.isscalar(b) else np.maximum(1e-6, b - a)
    t = np.clip((x - a) / span, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _sample_shift_x(arr: np.ndarray, dx: np.ndarray) -> np.ndarray:
    h, w = arr.shape[:2]
    xx = (np.arange(w, dtype=np.float32)[None, :] + 0.5) / w
    u = np.clip(xx + dx, 0.0, 1.0) * w - 0.5
    u = np.clip(u, 0.0, w - 1.0)
    x0 = u.astype(np.int32)
    x1 = np.minimum(x0 + 1, w - 1)
    fx = (u - x0)[..., None]
    return arr[:, x0[0]] * (1.0 - fx) + arr[:, x1[0]] * fx if dx.ndim == 0 else (
        np.take_along_axis(arr, x0[..., None], axis=1) * (1.0 - fx)
        + np.take_along_axis(arr, x1[..., None], axis=1) * fx
    )


def _sample_shift_y(arr: np.ndarray, dy: float) -> np.ndarray:
    h, w = arr.shape[:2]
    yy = (np.arange(h, dtype=np.float32)[:, None] + 0.5) / h
    v = np.clip(yy + dy, 0.0, 1.0) * h - 0.5
    v = np.clip(v, 0.0, h - 1.0)
    y0 = v.astype(np.int32)
    y1 = np.minimum(y0 + 1, h - 1)
    fy = (v - y0)[..., None]
    return arr[y0[:, 0]] * (1.0 - fy) + arr[y1[:, 0]] * fy


def apply_bg_transition(style: str, A: np.ndarray, B: np.ndarray, s: float,
                        strength: float = 1.0, softness: float = 0.0, sign_x: float = 1.0) -> np.ndarray:
    """照片轉場：A＝前一張、B＝下一張（float32 HxWx3），s＝0..1（已平滑）。支援 strength (0..2) 與 softness (0..1)。"""
    if s <= 0.00001:
        return A
    if s >= 0.99999:
        return B
    st = max(TRANSITION_STRENGTH_MIN, min(TRANSITION_STRENGTH_MAX, float(strength)))
    sf = max(TRANSITION_SOFTNESS_MIN, min(TRANSITION_SOFTNESS_MAX, float(softness)))
    if style in transitions_more.KEYS:
        return transitions_more.apply(style, A, B, s, strength=st, softness=sf)
    h, w = A.shape[:2]
    q = _soft_ease(float(s), sf)
    q_s = q + (q * q * (3.0 - 2.0 * q) - q) * (st - 1.0) if st > 1.0 else q
    if style == "fade":
        return A * (1.0 - q_s) + B * q_s
    if style in ("fadeblack", "fadewhite"):
        target = 0.0 if style == "fadeblack" else 255.0
        if abs(st - 1.0) < 1e-4 and sf < 1e-4:
            if style == "fadeblack":
                return A * (1.0 - 2.0 * q) if q < 0.5 else B * (2.0 * q - 1.0)
            return A + (255.0 - A) * (2.0 * q) if q < 0.5 else 255.0 + (B - 255.0) * (2.0 * q - 1.0)
        hold = max(0.0, st - 1.0) * 0.25
        edge = max(0.05, 0.5 - hold)
        w_lin = max(0.0, min(1.0, (0.5 - abs(q - 0.5)) / edge))
        w_sm = w_lin * w_lin * (3.0 - 2.0 * w_lin)
        wf = w_lin * (1.0 - sf) + w_sm * sf
        src = A if q < 0.5 else B
        through = src * (1.0 - wf) + target * wf
        if st < 1.0:
            base = A * (1.0 - q) + B * q
            return base * (1.0 - st) + through * st
        return through
    if style in ("slideleft", "slideright"):
        if sf < 1e-4 and abs(st - 1.0) < 1e-4:
            off = int(round(q * w))
            out = np.empty_like(A)
            if style == "slideleft":
                out[:, :w - off] = A[:, off:]
                out[:, w - off:] = B[:, :off]
            else:
                out[:, off:] = A[:, :w - off]
                out[:, :off] = B[:, w - off:]
            return out
        off = round(q_s * w) / float(w)
        xx = (np.arange(w, dtype=np.float32)[None, :] + 0.5) / w
        if style == "slideleft":
            cut = 1.0 - off
            sA = _sample_shift_x(A, np.float32(off))
            sB = _sample_shift_x(B, np.float32(-(1.0 - off)))
            d = xx - cut
        else:
            cut = off
            sA = _sample_shift_x(A, np.float32(-off))
            sB = _sample_shift_x(B, np.float32(1.0 - off))
            d = cut - xx
        if sf >= 1e-4:
            fw = 0.14 * sf * math.sin(math.pi * q_s)
            m = _smoothstep_arr(-fw, fw, d)[..., None] if fw > 1e-5 else (d >= 0.0).astype(np.float32)[..., None]
        else:
            m = (d >= 0.0).astype(np.float32)[..., None]
        out = sA * (1.0 - m) + sB * m
        if st < 1.0:
            base = A * (1.0 - q) + B * q
            return base * (1.0 - st) + out * st
        return out
    if style in ("slideup", "slidedown"):
        if sf < 1e-4 and abs(st - 1.0) < 1e-4:
            off = int(round(q * h))
            out = np.empty_like(A)
            if style == "slideup":
                out[:h - off] = A[off:]
                out[h - off:] = B[:off]
            else:
                out[off:] = A[:h - off]
                out[:off] = B[h - off:]
            return out
        off = round(q_s * h) / float(h)
        yy = (np.arange(h, dtype=np.float32)[:, None] + 0.5) / h
        if style == "slideup":
            cut = 1.0 - off
            sA = _sample_shift_y(A, off)
            sB = _sample_shift_y(B, -(1.0 - off))
            d = yy - cut
        else:
            cut = off
            sA = _sample_shift_y(A, -off)
            sB = _sample_shift_y(B, 1.0 - off)
            d = cut - yy
        if sf >= 1e-4:
            fw = 0.14 * sf * math.sin(math.pi * q_s)
            m = _smoothstep_arr(-fw, fw, d)[..., None] if fw > 1e-5 else (d >= 0.0).astype(np.float32)[..., None]
        else:
            m = (d >= 0.0).astype(np.float32)[..., None]
        out = sA * (1.0 - m) + sB * m
        if st < 1.0:
            base = A * (1.0 - q) + B * q
            return base * (1.0 - st) + out * st
        return out
    if style == "dooropen":
        if sf < 1e-4 and abs(st - 1.0) < 1e-4:
            out = B.copy()
            half = w // 2
            off = int(round(q * half))
            if off < half:
                out[:, 0:half - off] = A[:, off:half]
                out[:, half + off:] = A[:, half:w - off]
            return out
        half = float(w // 2)
        off = round(q_s * half) / float(w)
        xx = (np.arange(w, dtype=np.float32)[None, :] + 0.5) / w
        dx = np.abs(xx - 0.5)
        left_mask = (xx < 0.5)[..., None]
        sA_l = _sample_shift_x(A, np.float32(off))
        sA_r = _sample_shift_x(A, np.float32(-off))
        sA = np.where(left_mask, sA_l, sA_r)
        if sf >= 1e-4:
            fw = 0.14 * sf * math.sin(math.pi * q_s)
            mA = _smoothstep_arr(-fw, fw, dx - off)[..., None] if fw > 1e-5 else (dx >= off).astype(np.float32)[..., None]
        else:
            mA = (dx >= off).astype(np.float32)[..., None]
        out = B * (1.0 - mA) + sA * mA
        if st < 1.0:
            base = A * (1.0 - q) + B * q
            return base * (1.0 - st) + out * st
        return out
    if style == "zoomin":
        return _scale_center(A, 1.0 + 0.3 * st * q) * (1.0 - q) + B * q
    if style == "zoomout":
        return A * (1.0 - q) + _scale_center(B, 1.0 + 0.3 * st * (1.0 - q)) * q
    if style == "blur":
        rad = BLUR_MAX_PX * st * w / 1920.0
        extra = 0.25 * sf * math.sin(math.pi * q)
        return _blur(A, (q + extra) * rad) * (1.0 - q) + _blur(B, ((1.0 - q) + extra) * rad) * q
    xx, yy, dist, theta = _grids(h, w)
    R = float(np.hypot(w / 2.0, h / 2.0))
    if style == "warmfade":
        xn = (xx + 0.5) / w
        yn = (yy + 0.5) / h
        x = xn if sign_x > 0.0 else (1.0 - xn)
        c = A * (1.0 - q) + B * q
        spread = 0.398 * (1.0 + 1.2 * sf)
        f = math.sin(math.pi * q) * np.exp(-((x - 0.29 * yn - 1.25 * q + 0.32) / spread) ** 2)
        tint = np.float32([0.146, 0.101, 0.072])
        return np.clip(c + tint * (st * f)[..., None] * (255.0 - np.clip(c, 0.0, 255.0)), 0.0, 255.0)
    if style == "softwipe":
        xn = (xx + 0.5) / w
        yn = (yy + 0.5) / h
        x = xn if sign_x > 0.0 else (1.0 - xn)
        grain = 0.012 * np.cos(xn * 9.0 + yn * 6.0) * math.sin(math.pi * q) * min(st, 1.5)
        span = 0.82 / (1.0 + 1.4 * sf)
        lo = 0.04 + 0.25 * max(0.0, st - 1.0)
        hi = 0.96 - 0.25 * max(0.0, st - 1.0)
        k = _smoothstep_arr(lo, hi, q * (1.0 + span) - span * x + grain)
        if st < 1.0:
            k = q + (k - q) * st
        k = k[..., None]
        return A * (1.0 - k) + B * k
    if style == "wipe_lr":
        f = (xx + 0.5) / w
    elif style == "wipe_rl":
        f = 1.0 - (xx + 0.5) / w
    elif style == "wipe_tb":
        f = (yy + 0.5) / h
    elif style == "circleopen":
        f = dist / R
    elif style == "circleclose":
        f = 1.0 - dist / R
    elif style == "hblinds":
        band = h / BLINDS_N
        f = np.mod(yy + 0.5, band) / band
    elif style == "vblinds":
        band = w / BLINDS_N
        f = np.mod(xx + 0.5, band) / band
    elif style == "diagonal":
        f = ((xx + 0.5) / w + (yy + 0.5) / h) * 0.5
    elif style == "radial":
        f = theta
    else:
        return A * (1.0 - q_s) + B * q_s
    if sf < 1e-4:
        m = ((f <= q_s) if style == "circleclose" else (f < q_s)).astype(np.float32)
    else:
        fw = (0.35 if style in ("hblinds", "vblinds") else 0.22) * sf
        edge = q_s * (1.0 + 2.0 * fw) - fw
        m = 1.0 - _smoothstep_arr(edge - fw, edge + fw, f)
    if st < 1.0:
        m = q + (m - q) * st
    m = m[..., None]
    return A * (1.0 - m) + B * m


def _premul_overlay(ov: Image.Image) -> Tuple[np.ndarray, np.ndarray]:
    """Precompute float32 premultiplied RGB and alpha arrays once per overlay across a transition."""
    arr = np.asarray(ov, dtype=np.float32)
    alpha = arr[..., 3:4] / 255.0
    return arr[..., :3] * alpha, alpha


def _compose_transition_fast(style: str, bgA_arr: np.ndarray, bgB_arr: Optional[np.ndarray],
                             premA: np.ndarray, aA: np.ndarray, premB: np.ndarray, aB: np.ndarray,
                             s: float, same_photo: bool, strength: float = 1.0,
                             softness: float = 0.0, sign_x: float = 1.0) -> Image.Image:
    """Bit-identical accelerated version of compose_transition_frame using precomputed arrays."""
    bg = bgA_arr if (same_photo or bgB_arr is None) else apply_bg_transition(
        style, bgA_arr, bgB_arr, s, strength=strength, softness=softness, sign_x=sign_x)
    prem = premA * (1.0 - s) + premB * s
    alpha = aA * (1.0 - s) + aB * s
    out = bg * (1.0 - alpha) + prem
    return Image.fromarray(np.clip(out + 0.5, 0, 255).astype(np.uint8))


def compose_transition_frame(style: str, bgA: Image.Image, bgB: Image.Image, ovA: Image.Image, ovB: Image.Image,
                             s: float, same_photo: bool, strength: float = 1.0,
                             softness: float = 0.0, sign_x: float = 1.0) -> Image.Image:
    """轉場中的一格：照片依樣式轉場（同一張照片就不轉），文字層用淡入淡出（premultiplied 混合，標題不會閃）"""
    A = np.asarray(bgA, dtype=np.float32)
    B = None if same_photo else np.asarray(bgB, dtype=np.float32)
    premA, aA = _premul_overlay(ovA)
    premB, aB = _premul_overlay(ovB)
    return _compose_transition_fast(style, A, B, premA, aA, premB, aB, s, same_photo,
                                    strength=strength, softness=softness, sign_x=sign_x)




# ---------------------------------------------------------------------------
# [SIGN2MV 2026-11-27] camera motion (運鏡): see motion.py
# ---------------------------------------------------------------------------
_FFMPEG_MAJOR: Dict[str, int] = {}
M_RATE = "option framerate 60\n"      # a concat list's line: read this picture at 60 fps (every list of the render)

# [SIGN2MV 2026-11-28] the finished MV's size and frame rate, picked on the MV page by the render button. The
# pictures are always made at 1920x1080 (the photos, cards and text are drawn for it); 720p is scaled down
# just before encoding. 30 fps runs the whole render at 30: transition frames, camera motion, every list.
RENDER_HEIGHTS = (1080, 720)
RENDER_RATES = (60, 30)
RENDER_MBPS = {(1080, 60): 8, (1080, 30): 6, (720, 60): 5, (720, 30): 4}   # video bit rate, Mbit/s


def render_spec(proj: Dict[str, Any]) -> Tuple[int, int]:
    """(height, frames per second) of the project's MV: 1080 and 60 unless it says 720 or 30."""
    def _pick(key: str, allowed: Tuple[int, ...]) -> int:
        try:
            v = int(proj.get(key) or allowed[0])
        except (TypeError, ValueError):
            return allowed[0]
        return v if v in allowed else allowed[0]
    return _pick("render_height", RENDER_HEIGHTS), _pick("render_fps", RENDER_RATES)


def render_label(proj: Dict[str, Any]) -> str:
    h, fps = render_spec(proj)
    return f"{h}p {fps}fps"


def rate_line(fps: int) -> str:
    """A concat list's line: read this picture at the render's frame rate (see M_RATE)."""
    return f"option framerate {int(fps)}\n"


def encoder_args(args: List[str], height: int, fps: int) -> List[str]:
    """An encoder's arguments (RENDER_ENCODERS, written for 1080p 60) with the bit rate of this size and rate."""
    mbps = RENDER_MBPS.get((height, fps), 8)
    return [f"{mbps}M" if a == "8M" else (f"{mbps * 3 // 2}M" if a == "12M" else a) for a in args]


def ffmpeg_major() -> int:
    """Major version of the ffmpeg in use (handles release numbers and YYYY-MM-DD git builds cleanly)."""
    if FFMPEG not in _FFMPEG_MAJOR:
        major = 99
        try:
            out = subprocess.run([FFMPEG, "-hide_banner", "-version"], capture_output=True, text=True, timeout=30,
                                 creationflags=NO_WINDOW).stdout
            m = re.search(r"version\s+n?(\d+)\.", out or "")
            if m:
                major = int(m.group(1))
            else:
                ym = re.search(r"version\s+(20\d\d)-", out or "")
                if ym:
                    major = 6 if int(ym.group(1)) <= 2023 else 7
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
        _FFMPEG_MAJOR[FFMPEG] = major
    return _FFMPEG_MAJOR[FFMPEG]


def filter_script_args(path: str) -> List[str]:
    """Read -filter_complex from a file: "-/filter_complex" since ffmpeg 7 (SIGN2MV installs 8.1), the
    older -filter_complex_script before."""
    return ["-/filter_complex", path] if ffmpeg_major() >= 7 else ["-filter_complex_script", path]



def _mmss(sec: float) -> str:
    sec = max(0, int(round(sec)))
    return f"{sec // 60}:{sec % 60:02d}"


def _follow_encoder(proc: subprocess.Popen, total: float, stage: str) -> bytes:
    """[SIGN2MV 2026-11-28] Wait for the encoder and show how far it is (asked for by the user: the bar stood
    still at 70 % for minutes). ffmpeg writes "-progress pipe:1" blocks (out_time_us=…, speed=…x) on stdout;
    about once a second the bar moves from 70 to 91 % and the detail line says
    「已編碼 1:23／3:49（36%）· 速度 1.8 倍 · 約再 1 分 10 秒」. The stage line stays the same, so the job log
    (one line per stage) is not filled with it. stderr is read on its own thread (a full pipe would stall
    ffmpeg) and returned for the error message, as communicate() did."""
    err: List[bytes] = []
    reader = threading.Thread(target=lambda: err.append(proc.stderr.read() if proc.stderr else b""), daemon=True)
    reader.start()
    block: Dict[str, str] = {}
    last = 0.0
    for raw in iter(proc.stdout.readline, b"") if proc.stdout else ():
        line = raw.decode("utf-8", errors="replace").strip()
        if "=" not in line:
            continue
        key, _, val = line.partition("=")
        block[key] = val
        if key != "progress":
            continue
        now = time.time()
        if total > 0 and (now - last >= 1.0 or val == "end"):
            last = now
            us = block.get("out_time_us") or block.get("out_time_ms") or ""
            try:
                done = max(0.0, min(total, int(us) / 1e6))
            except ValueError:
                done = 0.0
            if val == "end":       # (the last block stops a few frames short of the length, e.g. at the audio's end)
                done = total
            frac = done / total
            detail = f"已編碼 {_mmss(done)}／{_mmss(total)}（{int(frac * 100)}%）"
            try:
                speed = float(block.get("speed", "").rstrip("x"))
            except ValueError:
                speed = 0.0
            if speed > 0 and val != "end":
                left = (total - done) / speed
                eta = f"{int(left // 60)} 分 {int(left % 60)} 秒" if left >= 60 else f"{int(left)} 秒"
                detail += f" · 速度 {speed:.1f} 倍 · 約再 {eta}"
            update_progress(True, "render", 70 + int(frac * 21), stage, detail)
        block = {}
    proc.wait()
    reader.join(timeout=10)
    return err[0] if err else b""

def _motion_streams(proj: Dict[str, Any], timeline: List[Dict[str, Any]], base_frames: List[Tuple[Any, ...]],
                    text_paths: List[str], run_of: List[int], run_first: List[int], mplan: List[Tuple[str, int]],
                    amt: float, eased: bool, plan: List[str], trans_duration: float, trans_steps: int, frames_dir: str,
                    old_sigs: Dict[str, Any], new_sigs: Dict[str, Any], concat_lines: List[str],
                    bg_cache: Dict[Any, Image.Image], overlay: Callable[[int], Image.Image],
                    gold_at: Optional[Callable[[int], int]], fps: int = 60,
                    line_slices: Optional[Dict[str, Any]] = None,
                    tspecs: Optional[Sequence[Dict[str, Any]]] = None) -> Tuple[str, List[Tuple[int, int, Any]]]:
    """The two streams of an MV whose photos move.
    concat_lines gets the photo stream: each line's photo alone for its hold (ffmpeg moves it), then the
    transition frames drawn here (photos at their pose, text fading as always). The text stream (a concat
    file, returned) has each line's text layer for its hold and nothing during the transitions. Every piece
    starts on a whole frame (found from the times, so nothing drifts), and the pieces (first
    frame, end frame, window line or None) are returned for motion.photo_chain.
    [SIGN2MV 2026-12-03] Transition frames inside each pair are rendered in parallel across worker threads
    with precomputed premultiplied overlays, and per-line slices are recorded into `line_slices` for chunked
    encoding."""
    FPS = int(fps)
    RATE = rate_line(FPS)
    last = len(base_frames) - 1
    tr_durs = [float(sp["duration"]) for sp in tspecs] if tspecs is not None else trans_duration
    bounds = frame_bounds([bf[5] for bf in base_frames], tr_durs, FPS)
    spans: List[Tuple[int, int]] = []                # per run: first and end frame the photo is seen
    for r, i0 in enumerate(run_first):
        i1 = run_first[r + 1] - 1 if r + 1 < len(run_first) else last
        spans.append((bounds[i0 - 1][1] if i0 > 0 else 0, bounds[i1][2]))

    def at(r: int, frame: float) -> Tuple[float, ...]:
        kind, var = mplan[r]
        if kind == "none":
            return motion.full(FRAME_W, FRAME_H)
        r0, r1 = spans[r]
        return motion.corners(kind, var, amt, (frame - r0) / max(1, r1 - r0 - 1), eased, FRAME_W, FRAME_H)

    empty = os.path.join(frames_dir, "m_empty.png")
    if not os.path.exists(empty):
        _layer().save(empty)
    _grids(FRAME_H, FRAME_W)
    pieces: List[Tuple[int, int, Any]] = []
    text_lines: List[str] = []
    line_photo: List[List[Tuple[str, int]]] = [[] for _ in base_frames]
    line_text: List[List[Tuple[str, int]]] = [[] for _ in base_frames]
    line_pieces: List[List[Tuple[int, int, Any]]] = [[] for _ in base_frames]
    n_pairs = max(1, last)
    workers = _render_workers()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for idx in range(len(base_frames)):
            _check_cancel()
            fhs, fhe, fte = bounds[idx]
            r = run_of[idx]
            if fhe > fhs:
                spec = None
                if mplan[r][0] != "none":
                    spec = (mplan[r][0], mplan[r][1], spans[r][0], max(1, spans[r][1] - spans[r][0] - 1))
                pieces.append((fhs, fhe, spec))
                line_pieces[idx].append((fhs, fhe, spec))
                concat_lines.append(f"file '{concat_path(base_frames[idx][0])}'\n{RATE}duration {(fhe - fhs) / FPS:.6f}\n")
                text_lines.append(f"file '{concat_path(text_paths[idx])}'\n{RATE}duration {(fhe - fhs) / FPS:.6f}\n")
                line_photo[idx].append((base_frames[idx][0], fhe - fhs))
                line_text[idx].append((text_paths[idx], fhe - fhs))
            if idx == last or fte <= fhe:
                continue
            sp = tspecs[idx] if (tspecs is not None and idx < len(tspecs)) else None
            style = sp["style"] if sp else plan[idx]
            pair_dur = float(sp["duration"]) if sp else trans_duration
            pair_str = float(sp["strength"]) if sp else 1.0
            pair_soft = float(sp["softness"]) if sp else 0.0
            pair_sign_x = -1.0 if idx % 2 == 1 else 1.0
            rb = run_of[idx + 1]
            same = rb == r
            update_progress(True, "render", 30 + int((idx + 1) / n_pairs * 35),
                            f"✨ [階段 2/4] 正在生成 {pair_dur:.2f}s 轉場（{dict(TRANSITION_STYLES).get(style, style)}），照片跟著運鏡 ({idx + 1}/{n_pairs} 組)", "")
            n_tr = fte - fhe
            pieces.append((fhe, fte, None))
            line_pieces[idx].append((fhe, fte, None))
            text_lines.append(f"file '{concat_path(empty)}'\n{RATE}duration {n_tr / FPS:.6f}\n")
            line_text[idx].append((empty, n_tr))
            steps = [(k, fhe + k - 1, fhe + k) for k in range(1, n_tr + 1)]       # one picture per frame
            gold_end = gold_at(idx) if gold_at else 0
            sig_parts = [str(base_frames[idx][6]), str(base_frames[idx + 1][6]), style, f"{pair_dur:.3f}", str(n_tr),
                         str(int(same)), f"{amt}", f"e{int(eased)}", repr(mplan[r]), repr(mplan[rb]), f"{n_tr}", f"k{gold_end}",
                         f"{fhe - spans[r][0]},{spans[r][1] - spans[r][0]},{fhe - spans[rb][0]},{spans[rb][1] - spans[rb][0]}"]
            if abs(pair_str - 1.0) >= 1e-4 or pair_soft >= 1e-4:
                sig_parts.append(f"p{pair_str:.3f},{pair_soft:.3f}")
            sig = "|".join(sig_parts)
            key = f"mtrans_{idx:03d}"
            new_sigs[key] = sig
            paths = [os.path.join(frames_dir, f"mtrans_{idx:03d}_{k:02d}.png") for k, _, _ in steps]
            if not (old_sigs.get(key) == sig and all(os.path.exists(p) for p in paths)):
                bgA = render_background(proj, timeline[idx], bg_cache)
                bgB = render_background(proj, timeline[idx + 1], bg_cache)
                ovA, ovB = overlay(idx), overlay(idx + 1)
                if gold_end:
                    ovA = ovA.copy()
                    ovA.alpha_composite(render_karaoke_strip(str(timeline[idx].get("text", "")), str(timeline[idx].get("type", "lyric")), gold_end, proj), (0, KARAOKE_STRIP_Y))
                premA, aA = _premul_overlay(ovA)
                premB, aB = _premul_overlay(ovB)

                def _draw_step(item):
                    (k, fa, fb), out_p = item
                    mid = (fa + fb - 1) / 2.0
                    sm = 0.5 - 0.5 * math.cos((k / float(n_tr)) * math.pi)
                    wa = motion.warp(bgA, at(r, mid))
                    A_arr = np.asarray(wa, dtype=np.float32)
                    B_arr = None if same else np.asarray(motion.warp(bgB, at(rb, mid)), dtype=np.float32)
                    _compose_transition_fast(style, A_arr, B_arr, premA, aA, premB, aB, sm, same,
                                             strength=pair_str, softness=pair_soft, sign_x=pair_sign_x).save(out_p, compress_level=1)

                if workers == 1 or len(steps) <= 2:
                    for item in zip(steps, paths):
                        _check_cancel()
                        _draw_step(item)
                else:
                    for fut in [pool.submit(_draw_step, item) for item in zip(steps, paths)]:
                        _check_cancel()
                        fut.result()
            for (k, fa, fb), p in zip(steps, paths):
                concat_lines.append(f"file '{concat_path(p)}'\n{RATE}duration {(fb - fa) / FPS:.6f}\n")
                line_photo[idx].append((p, fb - fa))

    text_lines.append(f"file '{concat_path(text_paths[-1])}'\n{RATE}")
    text_concat = os.path.join(frames_dir, "motion_text_concat.txt")
    with open(text_concat, "w", encoding="utf-8") as f:
        f.writelines(text_lines)
    if line_slices is not None:
        line_slices["photo"] = line_photo
        line_slices["text"] = line_text
        line_slices["pieces"] = line_pieces
        line_slices["empty_text"] = empty
    return text_concat, pieces

# ==== normalize ====
def normalize_instrumental_fields(timeline: List[Dict[str, Any]]) -> bool:
    """[Claude 2026-10-26] 間奏段補上不重複的 6 碼 id（專屬照片用）；前奏／尾奏的 display 只能是 card 或 photo_text。
    有改動回傳 True。"""
    changed = False
    all_ids = {str(x.get("id")) for x in timeline or [] if x.get("id")}
    seen = set()
    for seg in timeline or []:
        tp = seg.get("type")
        if tp in INTERLUDE_TYPES:
            sid = str(seg.get("id", ""))
            if not re.fullmatch(r"[0-9a-f]{6}", sid) or sid in seen:
                nid = secrets.token_hex(3)
                while nid in all_ids or nid in seen:
                    nid = secrets.token_hex(3)
                seg["id"] = sid = nid
                changed = True
            seen.add(sid)
        if tp in ("intro", "outro") and seg.get("display") not in (None, "card", "photo_text"):
            seg["display"] = "card"
            changed = True
        if "display_user" in seg:
            if tp in ("intro", "outro") and seg["display_user"]:
                if seg["display_user"] is not True:
                    seg["display_user"] = True
                    changed = True
            else:
                seg.pop("display_user", None)
                changed = True
    return changed


# ==== spectrum_to_verify ====
# [Claude 2026-10-26] 唱歌時字幕下方的頻譜跳動（跟 AI 翻唱 MV 一樣用 ffmpeg showfreqs，使用者可關）
# 位置：字幕金框下緣約在 y≈975，頻譜放 y=992 起、高 72、寬 720 置中，不會蓋到字幕
SPECTRUM_X, SPECTRUM_Y, SPECTRUM_W, SPECTRUM_H = 600, 992, 720, 72
SPECTRUM_COLOR = "0xf5d787"


def spectrum_ranges(timeline: List[Dict[str, Any]], positions: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    """歌詞段在成品影片裡的時間範圍（相鄰的併成一段）"""
    out: List[Tuple[float, float]] = []
    for seg, (a, b) in zip(timeline, positions):
        if seg.get("type", "lyric") != "lyric" or str(seg.get("text", "")).startswith("～") or not str(seg.get("text", "")).strip():
            continue
        if out and abs(out[-1][1] - a) < 1e-3:
            out[-1] = (out[-1][0], b)
        else:
            out.append((a, b))
    return out


SPECTRUM_PRESETS = {"gold": "#f5d787", "green": "#34d399", "blue": "#38bdf8", "pink": "#f472b6", "white": "#ffffff"}


def spectrum_color_hex(proj: Dict[str, Any]) -> str:
    """[Claude 2026-10-26] 頻譜顏色（使用者：預設色＋自訂色盤）。太暗會被去背吃掉，最暗拉到 #303030"""
    c = str(proj.get("spectrum_color") or SPECTRUM_PRESETS["gold"]).strip()
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", c):
        c = SPECTRUM_PRESETS["gold"]
    r, g, b = (int(c[i:i + 2], 16) for i in (1, 3, 5))
    if max(r, g, b) < 0x30:
        r, g, b = max(r, 0x30), max(g, 0x30), max(b, 0x30)
    return f"#{r:02x}{g:02x}{b:02x}"


def motion_head(pieces: Sequence[Tuple[int, int, Any]], amt: float, eased: bool, fps: int, text_input: int,
                w: int = FRAME_W, h: int = FRAME_H) -> str:
    """[SIGN2MV 2026-11-27] The chains that make [v0] when the photos move: the photo stream [0:v] moved by
    motion.photo_chain, with the still text layer (input text_input) on top.
    [SIGN2MV 2026-11-29] The moving photos are put back on exact frame times before the text goes on. Out of
    photo_chain's concat the time is in microseconds and 1/30 s does not divide: every frame came out a
    fraction of a microsecond early, so overlay took the text layer's frame before. At 30 fps the first
    frame of every transition had the hold's text layer (vignette) twice, darker, and the first frame after
    it had none, a white flash. (At 60 fps the times came out a little late, which overlay takes.)"""
    return (motion.photo_chain(f"[0:v]format=yuv420p,fps={int(fps)}", pieces, amt, eased, w, h, "[mpr]") + ";"
            f"[mpr]settb=1/{int(fps)},setpts=N[mph];"
            f"[{int(text_input)}:v]format=yuva420p,fps={int(fps)}[mtx];[mph][mtx]overlay=format=yuv420:eof_action=pass[v0]")


def build_video_filter(spec_ranges: Optional[List[Tuple[float, float]]], color_hex: str = "#f5d787",
                       karaoke: bool = False, head: Optional[str] = None, fps: int = 60,
                       out_h: int = 1080) -> Optional[str]:
    """合成最後一步的影片濾鏡：[0:v] 照片串 →（逐字金色字條 [2:v]）→（頻譜 [1:a]）→ [vout]。都沒有就回傳 None
    [SIGN2MV 2026-11-27] head: the chains that make [v0] instead of the plain photo stream (camera motion:
    the moving photos with the still text layer on them); with it there is always a filter.
    [SIGN2MV 2026-11-28] fps: the render's frame rate; out_h: the MV's height (720: everything is put together
    at 1920x1080 as always, then scaled down)."""
    if not spec_ranges and not karaoke and head is None and out_h == FRAME_H:
        return None
    out = "[vout]" if out_h == FRAME_H else "[vbig]"
    # 照片段是「一張圖停幾秒」：先轉 yuv420p 再補成每秒 60 格（顏色轉換每張圖只做一次），頻譜才會一直跳
    parts = [head or f"[0:v]format=yuv420p,fps={int(fps)}[v0]"]
    cur = "[v0]"
    if karaoke:
        parts.append("[2:v]format=rgba[kara]")
        parts.append(f"{cur}[kara]overlay=x=0:y={KARAOKE_STRIP_Y}:eof_action=pass:format=yuv420[v1]")
        cur = "[v1]"
    if spec_ranges:
        enable = "+".join(f"gte(t,{a:.3f})*lt(t,{b:.3f})" for a, b in spec_ranges)
        col = "0x" + color_hex.lstrip("#")
        parts.append("[1:a]aformat=channel_layouts=mono,"
                     f"showfreqs=s=60x36:rate={int(fps)}:mode=bar:ascale=cbrt:fscale=log:win_size=2048:colors={col},"
                     # 放大後每 12px 畫一條 3px 黑線當柱子間隔，再把黑色去背
                     f"scale={SPECTRUM_W}:{SPECTRUM_H}:flags=neighbor,drawgrid=w=12:h={SPECTRUM_H * 4}:t=3:c=black,"
                     "format=rgba,colorkey=black:0.05:0.0[spec]")
        parts.append(f"{cur}[spec]overlay=x={SPECTRUM_X}:y={SPECTRUM_Y}:eof_action=pass:format=yuv420:enable='{enable}'{out}")
    else:
        parts[-1] = parts[-1][:-len("[v1]")] + out
    if out_h != FRAME_H:
        parts.append(f"[vbig]scale={FRAME_W * out_h // FRAME_H}:{out_h}:flags=lanczos[vout]")
    return ";".join(parts)


def spectrum_filter(ranges: List[Tuple[float, float]], color_hex: str = "#f5d787") -> Optional[str]:
    return build_video_filter(ranges, color_hex) if ranges else None


# ---------------------------------------------------------------------------
# [Claude 2026-10-26] Whisper 逐字時間：自動找間奏、字幕逐字跳金
# ---------------------------------------------------------------------------
_WHISPER_CACHE: Dict[tuple, Any] = {}


def load_whisper_words(proj: Dict[str, Any], min_prob: float = 0.1) -> List[Dict[str, Any]]:
    """Whisper 結果攤平成一個個字（只留有長度的字；機率低於 min_prob 的略過）。
    [Claude 2026-10-27] 找間奏用 0.1（略過器樂段幻聽）；逐字變金用 0——台語被聽成國語時句首常是低把握的字，
    但那是真的有唱的音（《南都夜曲》：人、電、天…），丟掉會讓整句金色從錯的位置開始。"""
    w_path = str(proj.get("whisper_json") or "")
    if not w_path or not os.path.exists(w_path):
        return []
    from app import relisten
    # The live preview and render use the same gap fills as anchored lyrics.
    anchored = not proj.get("director_plan") and any(
        s.get("locked") and s.get("type", "lyric") == "lyric" for s in proj.get("timeline") or [])
    extra = relisten.store_file(w_path)
    audio = str(proj.get("audio_file") or "")
    try:
        stamp = extra.stat().st_mtime_ns if anchored and extra.is_file() else 0
        audio_time = int(os.path.getmtime(audio)) if audio and os.path.isfile(audio) else 0
        key = (w_path, os.stat(w_path).st_mtime_ns, min_prob, stamp, audio, audio_time, bool(proj.get("whisper_lead_only")))
    except OSError:
        return []
    if key in _WHISPER_CACHE:
        return _WHISPER_CACHE[key]
    try:
        with open(w_path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return []
    segs = raw.get("segments", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    if isinstance(raw, dict):
        source = raw.get("audio_file")
        if source and audio and os.path.normcase(os.path.abspath(source)) != os.path.normcase(os.path.abspath(audio)):
            return []
        if raw.get("audio_mtime") and audio_time and int(raw["audio_mtime"]) != audio_time:
            return []
        if "lead_requested" in raw and bool(raw["lead_requested"]) != bool(proj.get("whisper_lead_only")):
            return []
    if stamp:
        segs = relisten.merged({"segments": segs}, w_path)
    words = []
    for sg in segs:
        for w in (sg.get("words") or []):
            try:
                st, et = float(w.get("start", 0)), float(w.get("end", 0))
            except (TypeError, ValueError):
                continue
            txt = str(w.get("word", "")).strip()
            if et - st < 0.02 or not txt or float(w.get("probability", 1.0) or 0) < min_prob:
                continue
            words.append({"word": txt, "start": st, "end": et})
    words.sort(key=lambda x: x["start"])
    if len(_WHISPER_CACHE) > 8:
        _WHISPER_CACHE.clear()
    _WHISPER_CACHE[key] = words
    return words


def detect_interlude_candidates(words: List[Dict[str, Any]], timeline: List[Dict[str, Any]], min_gap: float = 8.0,
                                tail_ext: float = 2.5, early_lead: float = -0.7) -> List[Dict[str, Any]]:
    """人聲停 min_gap 秒以上（第一個字之前＝前奏、最後一個字之後＝尾奏，不算）＝間奏候選。
    間奏從「前一個字結束＋尾韻延展」開始，到「下一個字開始＋提前量」結束（跟歌詞對齊規則一樣）。"""
    out = []
    for a, b in zip(words, words[1:]):
        gap = b["start"] - a["end"]
        if gap < min_gap:
            continue
        st = round(a["end"] + min(max(0.0, tail_ext), gap * 0.3), 2)
        et = round(b["start"] + min(0.0, early_lead), 2)
        if et - st < 1.0:
            continue
        cand = {"start": st, "end": et, "gap": round(gap, 1), "voice_end": round(a["end"], 2), "voice_start": round(b["start"], 2),
                "locked_overlap": [], "lyric_overlap": [], "existing": False}
        for i, s in enumerate(timeline or []):
            ov = min(et, float(s["end"])) - max(st, float(s["start"]))
            if ov <= 0.01:
                continue
            if s.get("type") in INTERLUDE_TYPES and ov >= 0.5 * min(et - st, float(s["end"]) - float(s["start"])):
                cand["existing"] = True
            if s.get("locked"):
                cand["locked_overlap"].append(i)
            elif _is_plain_lyric(s) and ov >= 0.5 * (float(s["end"]) - float(s["start"])):
                cand["lyric_overlap"].append(i)
        out.append(cand)
    return out


def _sig_char(ch: str) -> bool:
    return bool(re.match(r"[\u3400-\u9fff\uf900-\ufaffA-Za-z0-9\u3040-\u30ff\uac00-\ud7af]", ch))


KARAOKE_TIMING_MODES = ("voice", "even")


def _align_positions(a: List[str], b: List[str]) -> List[Optional[int]]:
    """歌詞字 a 對唱出來的音 b：編輯距離對齊，同字 0 分、不同字也照位置配對（0.6 分）、多唱或少唱一個 1 分。
    回傳 a 每個字配到 b 的哪一個（沒配到是 None）。台語被聽成國語同音字時，字不同但位置對得上。"""
    n, m = len(a), len(b)
    INF = float("inf")
    D = [[INF] * (m + 1) for _ in range(n + 1)]
    B: List[List[Any]] = [[None] * (m + 1) for _ in range(n + 1)]
    D[0][0] = 0.0
    for i in range(n + 1):
        for j in range(m + 1):
            d = D[i][j]
            if d == INF:
                continue
            if i < n and j < m:
                c = d + (0.0 if a[i] == b[j] else 0.6)
                if c < D[i + 1][j + 1]:
                    D[i + 1][j + 1], B[i + 1][j + 1] = c, (i, j, True)
            # [Claude 2026-10-27] Whisper 漏聽一個音（例：「啊～啊～」只聽到一個啊）時，同分的情況下寧可讓「後面的字」沒配到：
            # 沒配到的字會在前後兩個音中間平均亮起；原本會讓第一個字沒配到，結果兩個「啊」同時亮
            # 跟前一個字一樣的字（「啊～啊～」「亂亂」）最可能是 Whisper 併成一個音：讓它沒配到的代價低一點
            dc = ((0.9 if i > 0 and a[i] == a[i - 1] else 1.0) + 0.01 * (n - i) / max(1, n)) if i < n else 0.0
            if i < n and d + dc < D[i + 1][j]:
                D[i + 1][j], B[i + 1][j] = d + dc, (i, j, False)
            if j < m and d + 1.0 < D[i][j + 1]:
                D[i][j + 1], B[i][j + 1] = d + 1.0, (i, j, False)
    out: List[Optional[int]] = [None] * n
    i, j = n, m
    while (i, j) != (0, 0):
        pi, pj, paired = B[i][j]
        if paired:
            out[pi] = pj
        i, j = pi, pj
    return out


KARAOKE_ADVANCE_DEFAULT = 0.30   # [Claude 2026-10-27] 使用者：金色比人聲提前 300ms，看的人有反應延遲


def karaoke_advance(proj: Dict[str, Any]) -> float:
    try:
        v = float(proj.get("karaoke_advance", KARAOKE_ADVANCE_DEFAULT))
    except (TypeError, ValueError):
        v = KARAOKE_ADVANCE_DEFAULT
    return round(min(1.0, max(0.0, v)), 2)


def karaoke_char_times(text: str, seg_start: float, seg_end: float, words: List[Dict[str, Any]],
                       lead_abs: float = 0.7, mode: str = "voice", advance: float = 0.0,
                       *, visible_from: Optional[float] = None) -> List[Optional[float]]:
    """字幕每個字什麼時候變金色（跟 text 一樣長；標點空白是 None，跟著前一個字）。
    mode="voice"（跟著人聲）：歌詞第幾個字對到這段時間內唱出來的第幾個音（_align_positions），沒對到的字前後內插。
    mode="even"（平均分散）：第一個字在人聲開始時亮、最後一個字在最後一個音時亮，中間平均分配（使用者提的選項）。
    這段時間 Whisper 沒有字 → 兩種都整句平均分配（從提前量之後開始）。"""
    idx = [i for i, ch in enumerate(text) if _sig_char(ch)]
    res: List[Optional[float]] = [None] * len(text)
    if not idx:
        return res
    wch = []
    last_end = None
    for w in words:
        if w["start"] < seg_start - 0.05 or w["start"] >= seg_end:
            continue
        chs = [c for c in w["word"] if _sig_char(c)]
        if not chs:
            continue
        last_end = w["end"] if last_end is None else max(last_end, w["end"])
        step = (w["end"] - w["start"]) / len(chs)
        for k, c in enumerate(chs):
            wch.append((TRAD_TO_SIMP.get(c, c).lower(), w["start"] + k * step))
    n = len(idx)
    t: List[Optional[float]] = [None] * n
    if wch and mode == "even":
        first, last = wch[0][1], wch[-1][1]
        for k in range(n):
            t[k] = first + (last - first) * (k / max(1, n - 1))
    elif wch:
        a = [TRAD_TO_SIMP.get(text[i], text[i]).lower() for i in idx]
        for k, j in enumerate(_align_positions(a, [c for c, _ in wch])):
            if j is not None:
                t[k] = wch[j][1]
        # 句尾沒配到的字：在最後一個音唱的期間平均亮完（原本全部擠在最後一個音開始的瞬間）
        first, last = wch[0][1], max(wch[-1][1], min(seg_end, float(last_end)) - 0.25)
    else:
        first = min(seg_end, seg_start + max(0.0, lead_abs))
        last = first + 0.85 * max(0.0, seg_end - first)
        for k in range(n):
            t[k] = first + (last - first) * (k / max(1, n - 1))
    known = [k for k in range(n) if t[k] is not None]
    for k in range(n):
        if t[k] is not None:
            continue
        lo = max((j for j in known if j < k), default=None)
        hi = min((j for j in known if j > k), default=None)
        if lo is not None and hi is not None:
            t[k] = t[lo] + (t[hi] - t[lo]) * (k - lo) / (hi - lo)
        elif hi is not None:      # 開頭沒比到：從 first 拉到第一個比到的字
            t[k] = first + (t[hi] - first) * (k / hi) if hi else t[hi]
        elif lo is not None:      # 結尾沒比到：從最後比到的字拉到 last
            span = max(1, n - 1 - lo)
            t[k] = t[lo] + (max(last, t[lo]) - t[lo]) * (k - lo) / span
    # The audio window stays on the original shot even when the text appears sooner.
    prev = seg_start if visible_from is None else visible_from
    for k in range(n):        # 提前 advance 秒；不倒退、在段落裡面
        v = min(max(float(t[k]) - max(0.0, advance), prev), seg_end)
        t[k] = prev = round(v, 3)
    for k, i in enumerate(idx):
        res[i] = t[k]
    return res


def karaoke_steps(text: str, times: List[Optional[float]]) -> List[Tuple[float, int]]:
    """[(時間, 變金的字數)]：標點空白跟著前一個字一起變"""
    steps: List[Tuple[float, int]] = []
    for i, tm in enumerate(times):
        if tm is None:
            continue
        j = i + 1
        while j < len(text) and times[j] is None:
            j += 1
        if steps and abs(steps[-1][0] - tm) < 1e-6:
            steps[-1] = (tm, j)
        else:
            steps.append((tm, j))
    return steps


def karaoke_enabled_for(seg: Dict[str, Any]) -> bool:
    # [Claude 2026-12-22] 前奏／間奏／尾奏的字也跟歌詞一樣漸變（逐字變色、動態漸層），使用者要求
    return bool(str(seg.get("text", "")).strip())


def karaoke_words_for(seg: Dict[str, Any], words: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """[Claude 2026-12-22] 前奏／間奏／尾奏不跟人聲（那段 Whisper 多半是幻聽）：整段平均漸變"""
    return words if _is_plain_lyric(seg) else []


KARAOKE_STRIP_Y, KARAOKE_STRIP_H = 840, 150


def subtitle_layout(text: str, seg_type: str):
    """字幕字型與位置（跟 render_overlay_rgba 完全一樣）"""
    clean = sanitize_no_ai(text, text)
    font = _font(True, 50)   # [Claude 2026-12-21] 前奏／間奏／尾奏也用歌詞字幕的字
    bbox = ImageDraw.Draw(Image.new("RGBA", (8, 8))).textbbox((0, 0), clean, font=font)
    return clean, font, (FRAME_W - (bbox[2] - bbox[0])) // 2, FRAME_H - 180


def render_karaoke_strip(text: str, seg_type: str, n_gold: int, proj: Optional[Dict[str, Any]] = None) -> Image.Image:
    """Render the sung prefix over the base lyrics using the project's highlight color."""
    clean, font, lx, ly = subtitle_layout(text, seg_type)
    im = Image.new("RGBA", (FRAME_W, KARAOKE_STRIP_H), (0, 0, 0, 0))
    if n_gold > 0:
        lyric_style.draw(im, (lx, ly - KARAOKE_STRIP_Y), clean, font, proj or {}, "karaoke", n_gold)
    return im


AUDIO_SWAP_WARN_SEC = 0.5


def audio_swap_check(output_mv: str, audio_file: str) -> Dict[str, Any]:
    """[2026-11-19] 「只換音軌」, before it runs: the MV's length, the new audio's, and how far apart they are.
    The subtitles were timed for the audio the MV was rendered with, so a length that differs by more than
    AUDIO_SWAP_WARN_SEC is said first (the MV keeps its own length: a longer audio is cut at its end)."""
    mv, au = probe_media_file(output_mv), probe_media_file(audio_file)
    if not mv.get("exists") or not mv.get("video_codec"):
        raise FileNotFoundError("還沒有成品 MV，請先渲染一次")
    if not au.get("exists") or not au.get("audio_codec"):
        raise FileNotFoundError(f"找不到這首歌目前選的音檔：{audio_file}")
    diff = round(float(au["duration"]) - float(mv["duration"]), 3)
    return {"mv_sec": mv["duration"], "audio_sec": au["duration"], "diff_sec": diff,
            "warn": abs(diff) > AUDIO_SWAP_WARN_SEC, "audio_name": os.path.basename(audio_file)}


def swap_mv_audio(output_mv: str, audio_file: str) -> Dict[str, Any]:
    """[2026-11-19] Put another audio under a rendered MV without rendering it again: the picture is copied
    as it is (not encoded again), the sound is encoded as a render does (AAC 320k), ending with the shorter
    of the two (as a render does). The spectrum bars stay those of the audio the MV was rendered with."""
    info = audio_swap_check(output_mv, audio_file)
    t0 = time.time()
    tmp_out = os.path.splitext(output_mv)[0] + f".{secrets.token_hex(4)}.swap.tmp.mp4"
    cmd = [FFMPEG, "-hide_banner", "-y", "-i", output_mv, "-i", audio_file, "-map", "0:v:0", "-map", "1:a:0",
           "-c:v", "copy", "-c:a", "aac", "-b:a", "320k", "-shortest", "-movflags", "+faststart", tmp_out]
    try:
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=1800, creationflags=NO_WINDOW)
        if res.returncode != 0 or not os.path.exists(tmp_out) or os.path.getsize(tmp_out) == 0:
            raise RuntimeError("換音軌失敗：" + (res.stderr or b"").decode("utf-8", errors="replace").strip()[-300:])
        _install_rendered_mv(tmp_out, output_mv)
    finally:
        if os.path.exists(tmp_out):
            try:
                os.remove(tmp_out)
            except OSError:
                pass
    after = probe_media_file(output_mv)
    return dict(info, elapsed_sec=round(time.time() - t0, 1), duration=after.get("duration"), output_mv=output_mv)


def _install_rendered_mv(tmp_out: str, output_mv: str) -> None:
    """[Claude 2026-10-26] 把編好的暫存檔換成正式成品。
    Windows 上舊 MV 若正被開著（網頁播放器透過 /media/file 讀取、外部播放器），改名會 WinError 5：
    先重試幾次；仍被占用就直接覆寫內容（別的程式以一般讀取方式開著時，Windows 允許覆寫但不允許改名）；
    真的寫不進去才報錯，並說明新檔在哪裡。"""
    last = None
    for _ in range(8):
        try:
            os.replace(tmp_out, output_mv)
            return
        except PermissionError as e:
            last = e
            time.sleep(0.5)
    try:
        with open(tmp_out, "rb") as src, open(output_mv, "wb") as dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)
    except OSError as e:
        raise RuntimeError(f"成品 MV 正被其他程式開著（例如影片播放器），無法覆寫：{output_mv}。"
                           f"新的 MV 已做好，在 {tmp_out}；關掉播放後再合成一次即可。（{e}）") from e
    try:
        os.remove(tmp_out)
    except OSError:
        pass
    print(f"[MV] 成品被占用無法改名（{last}），已改用覆寫內容：{output_mv}")


def execute_mv_render_pipeline(proj: Dict[str, Any]) -> Dict[str, Any]:
    """[Claude 2026-10-26] 包一層：取消或失敗時進度明確顯示「已取消／渲染失敗」，不會留在進行中或顯示完成"""
    global CANCEL_REQUESTED
    CANCEL_REQUESTED = False
    try:
        with tempfile.TemporaryDirectory(prefix="sign2mv-subtitles-") as scratch:
            return _execute_mv_render_pipeline(proj, scratch)
    except RenderCancelled:
        update_progress(False, "render", 0, "⏹️ 已取消 MV 合成", "")
        raise
    except Exception as e:
        update_progress(False, "render", 0, "❌ MV 合成失敗", str(e)[:300])
        raise
    finally:
        CANCEL_REQUESTED = False


def plan_cache_segments(bounds: Sequence[Tuple[int, int, int]], fps: int, target_sec: float = 10.0) -> List[Tuple[int, int]]:
    """Partition timeline lines `[0, len(bounds))` into ~`target_sec`-second contiguous slices aligned
    on exact line & integer-frame boundaries for segment-level incremental caching."""
    n = len(bounds)
    if n <= 1:
        return [(0, n)] if n > 0 else []
    target_frames = max(int(fps), int(round(target_sec * fps)))
    segs: List[Tuple[int, int]] = []
    start = 0
    for i in range(n):
        seg_frames = bounds[i][2] - bounds[start][0]
        if seg_frames >= target_frames and i + 1 < n:
            segs.append((start, i + 1))
            start = i + 1
    segs.append((start, n))
    # Merge a tiny trailing stub (< 35% of target) into the previous segment so we don't store slivers
    if len(segs) >= 2:
        last_s0, last_s1 = segs[-1]
        if (bounds[last_s1 - 1][2] - bounds[last_s0][0]) < target_frames * 0.35:
            prev_s0, _ = segs[-2]
            segs[-2] = (prev_s0, last_s1)
            segs.pop()
    return segs


def should_use_seg_cache(n_lines: int, total_frames: int, fps: int, lyric_video: bool) -> bool:
    """Whether to retain per-segment MP4 cache (`frames/seg_cache/`) for sub-10s partial re-renders."""
    if lyric_video or n_lines < 2:
        return False
    raw = os.environ.get("SIGN2MV_SEG_CACHE", "").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    if raw in ("1", "true", "yes", "on"):
        return True
    return n_lines >= 4 and total_frames >= int(fps) * 30


def choose_encode_chunks(n_lines: int, total_frames: int, fps: int, motion_on: bool, enc_name: str) -> int:
    """Choose how many parallel ffmpeg encoders to run for Stage 3 (1 = classic single-process path).
    Honours SIGN2MV_ENCODE_CHUNKS if set; otherwise adapts safely to CPU cores, GPU encoder, motion, and length."""
    if n_lines < 2:
        return 1
    raw = os.environ.get("SIGN2MV_ENCODE_CHUNKS", "").strip()
    if raw:
        try:
            return max(1, min(8, int(raw), max(1, n_lines // 2)))
        except ValueError:
            pass
    if n_lines < 6 or total_frames < int(fps) * 40:
        return 1
    if not motion_on and enc_name != "libx264":
        return 1
    cpus = os.cpu_count() or 2
    if cpus <= 4:
        return 1
    if enc_name == "h264_nvenc":
        return 4 if cpus >= 12 else (3 if cpus >= 8 else 2)
    if enc_name in ("h264_amf", "h264_qsv"):
        return 2
    if enc_name == "libx264":
        return 3 if cpus >= 12 else 2
    return 1


def plan_chunk_splits(bounds: Sequence[Tuple[int, int, int]], n_chunks: int) -> List[Tuple[int, int]]:
    """Partition timeline lines `[0, len(bounds))` into `<= n_chunks` contiguous non-empty slices
    balanced by total frame count so every split lands on an exact line & integer-frame boundary."""
    n = len(bounds)
    if n_chunks <= 1 or n < 2:
        return [(0, n)] if n > 0 else []
    k = min(n_chunks, max(1, n // 2))
    if k <= 1:
        return [(0, n)]
    total = bounds[-1][2]
    if total <= 0:
        return [(0, n)]
    splits: List[Tuple[int, int]] = []
    start = 0
    for c in range(1, k):
        target = (total * c) / k
        min_idx = start + 1
        max_idx = n - (k - c)
        best = min(range(min_idx, max_idx + 1), key=lambda i: abs(bounds[i - 1][2] - target))
        splits.append((start, best))
        start = best
    splits.append((start, n))
    return splits


class _MultiProcHandle:
    """Thread-safe handle wrapping parallel chunk ffmpeg subprocesses for instant cancellation."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._procs: List[subprocess.Popen] = []
        self.killed = False

    def add(self, proc: subprocess.Popen) -> None:
        kill_now = False
        with self._lock:
            self._procs.append(proc)
            kill_now = self.killed
        if kill_now:
            try:
                proc.kill()
            except OSError:
                pass

    def kill(self) -> None:
        with self._lock:
            self.killed = True
            procs = list(self._procs)
        for p in procs:
            try:
                p.kill()
            except OSError:
                pass

    def terminate(self) -> None:
        self.kill()


def _segment_cache_hash(
    s0: int,
    s1: int,
    bounds: Sequence[Tuple[int, int, int]],
    base_frames: Sequence[Tuple[Any, ...]],
    line_photo: Sequence[Sequence[Tuple[str, int]]],
    line_text: Optional[Sequence[Sequence[Tuple[str, int]]]],
    line_pieces: Optional[Sequence[Sequence[Tuple[int, int, Any]]]],
    line_kara: Optional[Sequence[Sequence[Tuple[str, int]]]],
    new_sigs: Dict[str, Any],
    spec_color: str,
    local_specs: Sequence[Tuple[float, float]],
    audio_file: str,
    t0: float,
    kara_on: bool,
    motion_on: bool,
    m_amt: float,
    eased: bool,
    enc_name: str,
    codec_args: Sequence[str],
    pix_fmt: str,
    out_h: int,
    FPS: int,
) -> str:
    """Content-addressed 20-char hash for one cached video segment (zero false hits on any edit)."""
    F0 = bounds[s0][0]
    F1 = bounds[s1 - 1][2]
    tr_prefix = "mtrans_" if motion_on else "trans_"
    parts: List[Any] = [
        "segcache_v1", enc_name, list(codec_args), pix_fmt, out_h, FPS, F1 - F0,
        bool(kara_on), bool(motion_on), round(float(m_amt), 6) if motion_on else 0, bool(eased) if motion_on else False,
    ]
    for li in range(s0, s1):
        parts.append((
            base_frames[li][6],
            new_sigs.get(f"{tr_prefix}{li:03d}", ""),
            [(os.path.basename(fp), nf) for fp, nf in line_photo[li]],
        ))
        if motion_on and line_text is not None and line_pieces is not None:
            parts.append([(os.path.basename(fp), nf) for fp, nf in line_text[li]])
            parts.append([
                (f0 - F0, f1 - F0, None if sp is None else (sp[0], sp[1], sp[2] - F0, sp[3]))
                for f0, f1, sp in line_pieces[li]
            ])
        if kara_on and line_kara is not None:
            parts.append([(os.path.basename(fp), nf) for fp, nf in line_kara[li]])
    if local_specs:
        try:
            ast = os.stat(audio_file)
            au_meta: Any = (os.path.basename(audio_file), ast.st_size, int(ast.st_mtime), round(t0, 6))
        except OSError:
            au_meta = os.path.basename(audio_file)
        parts.append((spec_color, [(round(a, 4), round(b, 4)) for a, b in local_specs], au_meta))
    payload = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:20]


def _encode_chunked(
    chunk_splits: List[Tuple[int, int]],
    bounds: Sequence[Tuple[int, int, int]],
    base_frames: Sequence[Tuple[Any, ...]],
    line_photo: Sequence[Sequence[Tuple[str, int]]],
    line_text: Optional[Sequence[Sequence[Tuple[str, int]]]],
    line_pieces: Optional[Sequence[Sequence[Tuple[int, int, Any]]]],
    line_kara: Optional[Sequence[Sequence[Tuple[str, int]]]],
    new_sigs: Dict[str, Any],
    kara_empty: str,
    spec_ranges: List[Tuple[float, float]],
    spec_color: str,
    kara_on: bool,
    motion_on: bool,
    m_amt: float,
    eased: bool,
    out_h: int,
    FPS: int,
    spec_label: str,
    audio_file: str,
    frames_dir: str,
    video_codec_args: List[str],
    enc_name: str,
    pix_fmt: str,
    tmp_out: str,
    enc_stage: str,
    max_workers: int,
    cache_dir: Optional[str] = None,
    subtitle_video: Optional[str] = None,
) -> Tuple[bool, str, int, int]:
    """Encode N independent line-aligned video segments concurrently (with optional persistent
    segment cache in `cache_dir`) and losslessly mux all segments + audio into `tmp_out`."""
    global ACTIVE_RENDER_PROC
    RATE = rate_line(FPS)
    n_segs = len(chunk_splits)
    total_frames = bounds[-1][2]
    total_sec = total_frames / float(FPS)
    cpus = os.cpu_count() or 2

    codec_args = list(encoder_args(video_codec_args, out_h, FPS))
    workers = max(1, min(max_workers, n_segs))
    if enc_name == "libx264" and "-threads" not in codec_args:
        codec_args += ["-threads", str(max(2, cpus // max(1, workers)))]

    chunk_dir = os.path.join(frames_dir, "_chunks")
    shutil.rmtree(chunk_dir, ignore_errors=True)
    os.makedirs(chunk_dir, exist_ok=True)
    if cache_dir:
        os.makedirs(cache_dir, exist_ok=True)

    # Plan all segments and partition into cache hits vs dirty segments needing encoding
    seg_plans: List[Tuple[int, int, int, int, float, float, List[Tuple[float, float]], Optional[str], str]] = []
    cached_paths: Dict[int, str] = {}
    dirty_indices: List[int] = []
    for ci, (s0, s1) in enumerate(chunk_splits):
        F0 = bounds[s0][0]
        F1 = bounds[s1 - 1][2]
        n_frames = F1 - F0
        t0 = F0 / float(FPS)
        dur_c = n_frames / float(FPS)
        local_specs: List[Tuple[float, float]] = []
        for a, b in spec_ranges:
            if b > t0 + 1e-4 and a < t0 + dur_c - 1e-4:
                la = max(0.0, a - t0)
                lb = min(dur_c, b - t0)
                if lb - la > 1e-3:
                    local_specs.append((la, lb))
        shash: Optional[str] = None
        target_mp4 = os.path.join(chunk_dir, f"chunk_{ci:02d}.mp4")
        if cache_dir:
            shash = _segment_cache_hash(
                s0, s1, bounds, base_frames, line_photo, line_text, line_pieces, line_kara,
                new_sigs, spec_color, local_specs, audio_file, t0, kara_on, motion_on,
                m_amt, eased, enc_name, codec_args, pix_fmt, out_h, FPS,
            )
            target_mp4 = os.path.join(cache_dir, f"seg_{shash}.mp4")
        seg_plans.append((ci, s0, s1, n_frames, t0, dur_c, local_specs, shash, target_mp4))
        if cache_dir and os.path.exists(target_mp4) and os.path.getsize(target_mp4) > 0:
            cached_paths[ci] = target_mp4
        else:
            dirty_indices.append(ci)

    reused = len(cached_paths)
    dirty_n = len(dirty_indices)
    stage_msg = enc_stage
    if reused == n_segs:
        stage_msg = f"⚡ [階段 3/4] 全部 {n_segs} 段視訊快取命中，直接無損封裝 {spec_label}..."
    elif reused > 0:
        stage_msg = f"⚡ [階段 3/4] 局部增量編碼 {spec_label}（沿用 {reused}/{n_segs} 段快取，僅重編 {dirty_n} 段）..."

    handle = _MultiProcHandle()
    ACTIVE_RENDER_PROC = handle
    done_us = [seg_plans[ci][5] * 1e6 if ci in cached_paths else 0.0 for ci in range(n_segs)]
    prog_lock = threading.Lock()
    emit_lock = threading.Lock()
    start_t = time.time()
    last_emit = [0.0]
    max_done = [sum(done_us) / 1e6]

    def _emit_prog(force: bool = False) -> None:
        now = time.time()
        with prog_lock:
            if not force and now - last_emit[0] < 1.0:
                return
            last_emit[0] = now
            tot_done = max(max_done[0], min(total_sec, sum(done_us) / 1e6))
            max_done[0] = tot_done
        frac = min(1.0, tot_done / max(0.01, total_sec))
        wall = max(0.1, now - start_t)
        dirty_done = max(0.0, tot_done - sum(seg_plans[i][5] for i in cached_paths))
        speed = (dirty_done if reused > 0 else tot_done) / wall
        detail = f"已編碼 {_mmss(tot_done)}／{_mmss(total_sec)}（{int(frac * 100)}%）"
        if speed > 0.01 and not force:
            left_sec = max(0.0, (total_sec - tot_done) / speed)
            eta = f"{int(left_sec // 60)} 分 {int(left_sec % 60)} 秒" if left_sec >= 60 else f"{int(left_sec)} 秒"
            detail += f" · 速度 {speed:.1f} 倍 · 約再 {eta}"
        with emit_lock:
            update_progress(True, "render", 70 + int(frac * 20), stage_msg, detail)

    if reused > 0:
        _emit_prog(force=(dirty_n == 0))

    def _run_chunk(ci: int) -> Tuple[int, str, str]:
        _, s0, s1, n_frames, t0, dur_c, local_specs, shash, target_mp4 = seg_plans[ci]
        F0 = bounds[s0][0]

        c_photo = os.path.join(chunk_dir, f"c{ci:02d}_photo.txt")
        p_lines: List[str] = []
        last_p = ""
        for li in range(s0, s1):
            for fp, nf in line_photo[li]:
                if nf > 0:
                    p_lines.append(f"file '{concat_path(fp)}'\n{RATE}duration {nf / FPS:.6f}\n")
                    last_p = fp
        p_lines.append(f"file '{concat_path(last_p)}'\n{RATE}")
        with open(c_photo, "w", encoding="utf-8") as fh:
            fh.writelines(p_lines)

        c_kara_args: List[str] = []
        if subtitle_video:
            c_kara_args = ["-ss", f"{F0/FPS:.9f}", "-i", subtitle_video]
        elif kara_on and line_kara is not None:
            c_kara = os.path.join(chunk_dir, f"c{ci:02d}_kara.txt")
            kl: List[str] = []
            for li in range(s0, s1):
                for fp, nf in line_kara[li]:
                    if nf > 0:
                        kl.append(f"file '{concat_path(fp)}'\n{RATE}duration {nf / FPS:.6f}\n")
            kl.append(f"file '{concat_path(kara_empty)}'\n{RATE}")
            with open(c_kara, "w", encoding="utf-8") as fh:
                fh.writelines(kl)
            c_kara_args = ["-f", "concat", "-safe", "0", "-i", c_kara]

        c_text_args: List[str] = []
        c_head: Optional[str] = None
        if motion_on and line_text is not None and line_pieces is not None:
            c_text = os.path.join(chunk_dir, f"c{ci:02d}_text.txt")
            tl: List[str] = []
            last_t = ""
            for li in range(s0, s1):
                for fp, nf in line_text[li]:
                    if nf > 0:
                        tl.append(f"file '{concat_path(fp)}'\n{RATE}duration {nf / FPS:.6f}\n")
                        last_t = fp
            tl.append(f"file '{concat_path(last_t)}'\n{RATE}")
            with open(c_text, "w", encoding="utf-8") as fh:
                fh.writelines(tl)
            c_text_args = ["-f", "concat", "-safe", "0", "-i", c_text]
            shifted: List[Tuple[int, int, Any]] = []
            for li in range(s0, s1):
                for f0, f1, sp in line_pieces[li]:
                    if sp is None:
                        shifted.append((f0 - F0, f1 - F0, None))
                    else:
                        kind, var, r0, den = sp
                        shifted.append((f0 - F0, f1 - F0, (kind, var, r0 - F0, den)))
            c_head = motion_head(shifted, m_amt, eased, FPS, 3 if kara_on else 2)

        c_vfc = build_video_filter(local_specs, spec_color, karaoke=kara_on, head=c_head, fps=FPS, out_h=out_h)
        if motion_on and c_vfc:
            c_flt = os.path.join(chunk_dir, f"c{ci:02d}_filter.txt")
            with open(c_flt, "w", encoding="utf-8") as fh:
                fh.write(c_vfc)
            vf_args = [*filter_script_args(c_flt), "-map", "[vout]"]
        elif c_vfc:
            vf_args = ["-filter_complex", c_vfc, "-map", "[vout]"]
        else:
            vf_args = ["-map", "0:v:0"]

        part_mp4 = os.path.join(chunk_dir, f"part_{ci:02d}.mp4") if cache_dir else target_mp4
        cmd = [
            FFMPEG, "-hide_banner", "-y", "-nostats", "-progress", "pipe:1",
            "-f", "concat", "-safe", "0", "-i", c_photo,
            "-ss", f"{t0:.6f}", "-t", f"{dur_c + 0.5:.6f}", "-i", audio_file,
            *c_kara_args, *c_text_args, *vf_args, "-an",
            *codec_args, "-frames:v", str(n_frames), "-r", str(FPS),
            "-video_track_timescale", str(FPS * 1000),
            "-pix_fmt", pix_fmt, part_mp4,
        ]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
        handle.add(proc)
        err_holder: List[bytes] = []
        er_th = threading.Thread(target=lambda: err_holder.append(proc.stderr.read() if proc.stderr else b""), daemon=True)
        er_th.start()
        blk: Dict[str, str] = {}
        for raw in iter(proc.stdout.readline, b"") if proc.stdout else ():
            line = raw.decode("utf-8", errors="replace").strip()
            if "=" not in line:
                continue
            k, _, v = line.partition("=")
            blk[k] = v
            if k != "progress":
                continue
            if CANCEL_REQUESTED:
                handle.kill()
                break
            us_s = blk.get("out_time_us") or blk.get("out_time_ms") or ""
            try:
                us = max(0.0, min(dur_c * 1e6, float(us_s)))
            except ValueError:
                us = 0.0
            if v == "end":
                us = dur_c * 1e6
            with prog_lock:
                if us > done_us[ci]:
                    done_us[ci] = us
            _emit_prog(False)
            blk = {}
        proc.wait()
        er_th.join(timeout=10)
        err_s = (err_holder[0] if err_holder else b"").decode("utf-8", errors="replace").strip()
        if proc.returncode == 0 and os.path.exists(part_mp4) and os.path.getsize(part_mp4) > 0:
            if cache_dir and part_mp4 != target_mp4:
                atomic_replace(part_mp4, target_mp4, allow_copy_fallback=False)
        return proc.returncode, target_mp4, err_s

    try:
        chunk_mp4s: List[Tuple[int, str]] = [(ci, p) for ci, p in cached_paths.items()]
        if dirty_indices:
            use_workers = max(1, min(workers, len(dirty_indices)))
            if use_workers == 1:
                for ci in dirty_indices:
                    rc, mp4_p, err_s = _run_chunk(ci)
                    if CANCEL_REQUESTED:
                        handle.kill()
                        return False, "cancelled", reused, n_segs
                    if rc != 0 or not os.path.exists(mp4_p) or os.path.getsize(mp4_p) == 0:
                        handle.kill()
                        return False, err_s, reused, n_segs
                    chunk_mp4s.append((ci, mp4_p))
            else:
                with ThreadPoolExecutor(max_workers=use_workers) as pool:
                    futs = [(ci, pool.submit(_run_chunk, ci)) for ci in dirty_indices]
                    for ci, fut in futs:
                        rc, mp4_p, err_s = fut.result()
                        if CANCEL_REQUESTED:
                            handle.kill()
                            return False, "cancelled", reused, n_segs
                        if rc != 0 or not os.path.exists(mp4_p) or os.path.getsize(mp4_p) == 0:
                            handle.kill()
                            return False, err_s, reused, n_segs
                        chunk_mp4s.append((ci, mp4_p))

        chunks_list = os.path.join(chunk_dir, "chunks_list.txt")
        with open(chunks_list, "w", encoding="utf-8") as fh:
            for _, mp4_p in sorted(chunk_mp4s):
                fh.write(f"file '{concat_path(mp4_p)}'\n")

        mux_cmd = [
            FFMPEG, "-hide_banner", "-y", "-f", "concat", "-safe", "0", "-i", chunks_list,
            "-i", audio_file, "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "320k",
            "-movflags", "+faststart", "-shortest", tmp_out,
        ]
        mux_proc = subprocess.Popen(mux_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
        handle.add(mux_proc)
        _, mux_err_b = mux_proc.communicate()
        if CANCEL_REQUESTED:
            return False, "cancelled", reused, n_segs
        if mux_proc.returncode != 0 or not os.path.exists(tmp_out) or os.path.getsize(tmp_out) == 0:
            return False, (mux_err_b or b"").decode("utf-8", errors="replace").strip(), reused, n_segs

        # Prune stale unused segments from seg_cache/ so disk usage stays bounded to ~1x output size
        if cache_dir:
            keep = {os.path.basename(p) for _, p in chunk_mp4s}
            for fn in os.listdir(cache_dir):
                if fn.startswith("seg_") and fn.endswith(".mp4") and fn not in keep:
                    try:
                        os.remove(os.path.join(cache_dir, fn))
                    except OSError:
                        pass
        _emit_prog(True)
        return True, "", reused, n_segs
    finally:
        handle.kill()
        ACTIVE_RENDER_PROC = None
        shutil.rmtree(chunk_dir, ignore_errors=True)


def _execute_mv_render_pipeline(proj: Dict[str, Any], scratch: str) -> Dict[str, Any]:
    from . import director, subtitles
    director.reconcile_scenes(proj)
    t0 = time.time()
    slug = proj["slug"]
    title = proj.get("title", slug)
    out_h, FPS = render_spec(proj)
    spec = render_label(proj)
    RATE = rate_line(FPS)
    update_progress(True, "render", 2, f"🎬 準備合成《{title}》{spec} MV...", "正在檢查母帶音源與分鏡資產")

    frames_dir = os.path.join(project_dir(slug), "frames")
    os.makedirs(frames_dir, exist_ok=True)
    sig_file = os.path.join(frames_dir, "frame_signatures.json")
    old_sigs = {}
    if os.path.exists(sig_file):
        try:
            with open(sig_file, "r", encoding="utf-8") as f:
                old_sigs = json.load(f)
        except Exception:
            old_sigs = {}

    output_mv = proj.get("output_mv") or default_output_mv(proj)
    os.makedirs(os.path.dirname(output_mv), exist_ok=True)
    audio_file = proj.get("audio_file", "")
    if not os.path.exists(audio_file):
        update_progress(False, "render", 0, "渲染失敗", f"找不到指定的音源檔案：{audio_file}")
        raise ValueError(f"找不到指定的音源檔案：{audio_file}")

    bg_cache: Dict[Any, Image.Image] = {}
    base_frames = []
    timeline = proj.get("timeline", [])
    if not timeline:
        au_probe = probe_media_file(audio_file)
        tot_d = float(au_probe.get("duration", 240.0) or 240.0)
        sc_cnt = count_existing_scene_images(proj.get("illust_dir", "")) or scene_count_of(proj) or 12
        timeline = build_guaranteed_fallback_timeline([], tot_d, -0.70, title, sc_cnt)
        proj["timeline"] = timeline
        save_project_dict(proj)
    timeline = held_timeline(timeline)
    proj = dict(proj, timeline=timeline)      # what is drawn; the saved project keeps the user's own times

    # [Claude 2026-10-26] 簽名多含 title_spaced／studio／前奏片尾說明：改這些也會重畫（原本不會）
    header_sig = "|".join(str(proj.get(k)) for k in ("title", "lyricist", "composer", "arranger", "original_singer", "cover_singer",
                                                      "studio", "title_spaced", "intro_desc", "outro_desc"))
    header_sig += "|" + repr(lyric_style.cache_key(proj))
    captions = subtitles.Track(proj) if subtitles.enabled(proj) else None
    if captions:
        # Lead can cross encoder chunk boundaries. Include the shared schedule and word timings.
        header_sig += "|subtitle_v1|" + hashlib.sha256(repr(captions.rows).encode()).hexdigest()
    new_sigs = {}
    total_segs = len(timeline)
    ov_cache: Dict[int, Image.Image] = {}
    # [SIGN2MV 2026-11-14] A project without any photo is a lyric video on one plain background. Transitions
    # between identical backgrounds only cost time (77 % of a 4 min 46 s render on the RTX 4060 machine: 43
    # pairs x 18 frames drawn and saved one by one), so they are left out: each line simply follows the last.
    lyric_video = not project_has_photos(proj)
    if lyric_video:
        header_sig += "|lyric_video"

    def _overlay(i: int) -> Image.Image:
        if i not in ov_cache:
            seg = timeline[i]
            ov_cache[i] = render_overlay_rgba(proj, dict(seg, text="") if captions else seg)
        return ov_cache[i]

    # [SIGN2MV 2026-11-27] camera motion (motion.py). A run is one photo on screen: consecutive lines with the
    # same photo (the same test as the transitions below). The motion path is taken only when the option is on,
    # the project has photos and at least one photo moves; otherwise everything below is as before.
    seg_paths = [seg_photo_path(proj, s) for s in timeline]

    def _same_photo(i: int, j: int) -> bool:
        a, b = seg_paths[i], seg_paths[j]
        return (a == b) if (a or b) else (int(timeline[i].get("scene", 1)) == int(timeline[j].get("scene", 1)))

    run_of: List[int] = []
    run_first: List[int] = []
    for i in range(len(timeline)):
        if i == 0 or not _same_photo(i - 1, i):
            run_first.append(i)
        run_of.append(len(run_first) - 1)
    run_prints = [] if lyric_video else [_photo_print(seg_paths[i]) if seg_paths[i] else None for i in run_first]
    mplan = motion.plan(proj, run_prints)
    motion_on = any(kind != "none" for kind, _ in mplan)
    m_amt = motion.amount(proj)
    m_text: List[str] = []

    # [SIGN2MV GPU] Fast 16-bit OpenGL 3.3 (ModernGL) render path (Stage 1 + Stage 2 Cinema + Combo B Micro-Expr).
    # Bypasses Stage 1/2 intermediate PNG disk writes and CPU ffmpeg perspective filters.
    # Transparently falls back to the original CPU/FFmpeg pipeline if disabled, unavailable, or on any GPU error.
    gpu_failed = ""   # why the GPU render gave up; shown with the result, since the CPU picture can differ
    gpu_wanted = (not lyric_video) and bool(proj.get("gpu_render", True))
    if gpu_wanted:
        try:
            from . import gpu_render as _gpu_mod
            _gpu_ok, _gpu_info = _gpu_mod.gpu_available()
        except Exception as _g_exc:  # noqa: BLE001
            _gpu_ok, _gpu_info = False, str(_g_exc)
        if _gpu_ok:
            try:
                _tspecs = transition_specs(proj, timeline)
                _tr_durs = [sp["duration"] for sp in _tspecs]
                _durs = [max(0.1, float(s["end"]) - float(s["start"])) for s in timeline]
                _bounds = frame_bounds(_durs, _tr_durs, FPS, transitions=True)
                _tplan = [sp["style"] for sp in _tspecs]

                _kara_on = not captions and bool(proj.get("karaoke_enabled", True))
                _kara_steps: Dict[int, List[Tuple[float, int]]] = {}
                if _kara_on:
                    _words = load_whisper_words(proj, 0.0)
                    _lead = abs(float(proj.get("early_lead_applied", -0.70) or 0.0))
                    _kmode = proj.get("karaoke_timing") if proj.get("karaoke_timing") in KARAOKE_TIMING_MODES else "voice"
                    for _i, _sg in enumerate(timeline):
                        if karaoke_enabled_for(_sg):
                            _clean = subtitle_layout(str(_sg.get("text", "")), str(_sg.get("type", "lyric")))[0]
                            _tm = karaoke_char_times(_clean, float(_sg["start"]), float(_sg["end"]), karaoke_words_for(_sg, _words), _lead, _kmode, karaoke_advance(proj))
                            _st = karaoke_steps(_clean, _tm)
                            if _st:
                                _kara_steps[_i] = _st
                    _kara_on = bool(_kara_steps)

                def _g_kara_frames(i: int) -> List[Tuple[int, int]]:
                    fhs, fhe, _ = _bounds[i]
                    return [(min(max(fhs, fhs + int(round((tm - float(timeline[i]["start"])) * FPS))), fhe), k)
                            for tm, k in _kara_steps.get(i, [])]

                def _g_gold_end(i: int) -> int:
                    n = 0
                    for f, k in _g_kara_frames(i):
                        if f < _bounds[i][1]:
                            n = k
                    return n

                _positions: List[Tuple[float, float]] = []
                for _i, (_fhs, _fhe, _fte) in enumerate(_bounds):
                    _positions.append((_fhs / float(FPS), _fte / float(FPS)))
                _spec_ranges = spectrum_ranges(timeline, _positions) if proj.get("spectrum_enabled", True) else []
                _spec_color = spectrum_color_hex(proj)
                _attempts = [a for a in RENDER_ENCODERS if a[0] == "libx264" or not os.environ.get("SIGN2MV_FORCE_CPU")]
                _total_frames = _bounds[-1][2] if _bounds else 0
                _use_seg_cache = should_use_seg_cache(len(timeline), _total_frames, FPS, False)
                _chunk_splits = plan_cache_segments(_bounds, FPS) if _use_seg_cache else []
                _tmp_out = os.path.splitext(output_mv)[0] + ".rendering.mp4"

                def _set_proc(p: Any) -> None:
                    global ACTIVE_RENDER_PROC
                    ACTIVE_RENDER_PROC = p

                _enc_used, _creused, _ctotal, _gstats = _gpu_mod.render_mv_gpu(
                    proj,
                    timeline=timeline,
                    seg_paths=seg_paths,
                    bounds=_bounds,
                    run_of=run_of,
                    run_first=run_first,
                    mplan=mplan,
                    run_prints=run_prints,
                    header_sig=header_sig,
                    captions=captions,
                    m_amt=m_amt,
                    eased=motion.ease(proj),
                    trans_plan=_tplan,
                    trans_specs=_tspecs,
                    kara_on=_kara_on,
                    kara_frames_fn=_g_kara_frames,
                    gold_end_fn=_g_gold_end,
                    render_bg_fn=lambda i: render_background(proj, timeline[i], bg_cache),
                    render_ov_fn=_overlay,
                    render_kara_fn=lambda i, ng: render_karaoke_strip(str(timeline[i].get("text", "")), str(timeline[i].get("type", "lyric")), ng, proj),
                    spec_ranges=_spec_ranges,
                    spec_color_hex=_spec_color,
                    audio_file=audio_file,
                    frames_dir=frames_dir,
                    tmp_out=_tmp_out,
                    out_h=out_h,
                    fps=FPS,
                    spec_label=spec,
                    attempts=_attempts,
                    encoder_args_fn=encoder_args,
                    encoder_labels=ENCODER_LABELS,
                    ffmpeg_bin=FFMPEG,
                    use_seg_cache=_use_seg_cache,
                    chunk_splits=_chunk_splits,
                    update_progress=update_progress,
                    check_cancel=_check_cancel,
                    set_active_proc=_set_proc,
                    lyric_video=False,
                )
                _install_rendered_mv(_tmp_out, output_mv)
                update_progress(
                    True, "render", 92,
                    "🔍 [階段 4/4] 正在執行 ffprobe 物理規格檢驗與關鍵秒數抽幀驗收...",
                    f"輸出檔案：{os.path.basename(output_mv)}"
                )
                elapsed = round(time.time() - t0, 2)
                verify_res = execute_mv_verification(proj, custom_timestamps=None,
                                                     focus_checks=_gstats.get("focus_checks"),
                                                     effect_checks=_gstats.get("effect_checks"))
                cache_note = f" | ⚡ 沿用 {_creused}/{_ctotal} 段 GPU 快取" if _creused > 0 else ""
                update_progress(
                    False, "render", 100,
                    f"🎉《{title}》{spec} MV GPU 合成渲染與驗收完成！(耗時 {elapsed}s)",
                    f"GPU + 編碼器：{_enc_used}{cache_note} | 輸出：{output_mv}"
                )
                return {
                    "status": "ok",
                    "elapsed_sec": elapsed,
                    "encoder": _enc_used,
                    "gpu_render": True,
                    "gpu_stats": _gstats,
                    "spec": spec,
                    "output_mv": output_mv,
                    "cache_reused": _creused,
                    "cache_total": _ctotal,
                    "verification": verify_res,
                }
            except RenderCancelled:
                raise
            except Exception as _gpu_err:  # noqa: BLE001
                gpu_failed = f"{type(_gpu_err).__name__}: {_gpu_err}"[:300]
                print(f"[MV] GPU 渲染失敗，改用 CPU：{gpu_failed}")
                _tmp_out_fail = os.path.splitext(output_mv)[0] + ".rendering.mp4"
                if os.path.exists(_tmp_out_fail):
                    try:
                        os.remove(_tmp_out_fail)
                    except OSError:
                        pass
                update_progress(
                    True, "render", 4,
                    "↩️ GPU 渲染失敗，改用 CPU 合成（電影光影與鏡頭特效不會出現）...",
                    str(_gpu_err)[:220],
                )

    workers = _render_workers()
    _grids(FRAME_H, FRAME_W)
    stage1_tasks: List[Tuple[int, str, str, Image.Image]] = []
    for idx, seg in enumerate(timeline):
        _check_cancel()
        pct = 4 + int((idx + 1) / max(1, total_segs) * 26)
        short_lyric = str(seg.get("text", ""))[:20]
        update_progress(
            True, "render", pct,
            f"🖼️ [階段 1/4] 正在合成 1080p 漸層暗角與金框字幕底圖 ({idx + 1}/{total_segs})",
            f"Scene {seg.get('scene', 1):02d} | 「{short_lyric}」"
        )
        st = float(seg["start"])
        et = float(seg["end"])
        dur = max(0.1, et - st)
        sc_id = int(seg.get("scene", 1))
        sc_path = seg_photo_path(proj, seg)
        sc_mtime = int(os.path.getmtime(sc_path)) if sc_path and os.path.exists(sc_path) else 0
        # [Claude 2026-10-26] 用專屬照片或「照片＋字」時簽名多帶這些（沒用到時簽名跟以前一樣，舊專案不用重畫）
        extra_sig = ""
        if os.path.basename(sc_path).startswith("inst_") or seg.get("display", "card") != "card":
            extra_sig = f"|{os.path.basename(sc_path)}|{seg.get('display', 'card')}"
        seg_sig = hashlib.md5(f"{header_sig}|{sc_id}|{sc_mtime}|{seg.get('type')}|{seg.get('text')}{extra_sig}".encode("utf-8")).hexdigest()

        if motion_on:
            # the photo alone (it moves under the text in the encoder) and the text layer alone
            frame_path = os.path.join(frames_dir, f"mbg_{idx:03d}.png")
            text_path = os.path.join(frames_dir, f"mov_{idx:03d}.png")
            new_sigs[f"mbg_{idx:03d}"] = seg_sig
            if not (old_sigs.get(f"mbg_{idx:03d}") == seg_sig and os.path.exists(frame_path) and os.path.exists(text_path)):
                stage1_tasks.append((idx, frame_path, text_path, render_background(proj, seg, bg_cache)))
            m_text.append(text_path)
        else:
            new_sigs[f"base_{idx:03d}"] = seg_sig
            frame_path = os.path.join(frames_dir, f"base_{idx:03d}.png")
            if not (old_sigs.get(f"base_{idx:03d}") == seg_sig and os.path.exists(frame_path)):
                stage1_tasks.append((idx, frame_path, "", render_background(proj, seg, bg_cache)))
        base_frames.append((frame_path, sc_id, sc_path, st, et, dur, seg_sig))

    if stage1_tasks:
        # Render overlays cleanly on caller thread (Fast FreeType + cached vignette) then compose/save in parallel
        s1_work = [(fp, tp, bg, _overlay(i)) for i, fp, tp, bg in stage1_tasks]

        def _save_stage1(item):
            fp, tp, bg, ov = item
            if motion_on:
                bg.save(fp, compress_level=1)
                ov.save(tp, compress_level=1)
            else:
                compose_frame(bg, ov).save(fp, compress_level=1)

        if workers == 1 or len(s1_work) <= 2:
            for item in s1_work:
                _check_cancel()
                _save_stage1(item)
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for fut in [pool.submit(_save_stage1, item) for item in s1_work]:
                    _check_cancel()
                    fut.result()

    # [Claude 2026-10-26] 轉場：照片層用 20 種樣式之一（固定／依序／隨機），文字層淡入淡出；
    # 格數跟秒數走（每秒 40 格）；前後同一張照片時照片不轉場。簽名含樣式、秒數、格數，換樣式才重畫。
    # [SIGN2MV 2026-11-29] 一格一張（frame_bounds）：每句停留、每張轉場圖都落在整格上
    concat_lines = []
    TRANS_DURATION = max(0.1, float(proj.get("trans_duration", 0.40) or 0.40))
    TRANS_STEPS = transition_steps(TRANS_DURATION, FPS)
    tspecs = transition_specs(proj, timeline)
    tr_durs = [sp["duration"] for sp in tspecs]
    bounds = frame_bounds([bf[5] for bf in base_frames], tr_durs, FPS, transitions=not lyric_video)
    total_trans_pairs = max(1, len(base_frames) - 1)
    plan = [sp["style"] for sp in tspecs]

    # [Claude 2026-10-26] 逐字跳金（使用者：一個字一個字跳金）：每句算出每個字變金的時間；
    # 停留畫面用另一條透明「金字條」影片疊上去（不用每個字重畫整張圖）；轉場畫面則把當下已變金的字畫進去
    kara_on = not captions and bool(proj.get("karaoke_enabled", True))
    kara_steps: Dict[int, List[Tuple[float, int]]] = {}
    kara_text: Dict[int, str] = {}
    if kara_on:
        _words = load_whisper_words(proj, 0.0)
        _lead = abs(float(proj.get("early_lead_applied", -0.70) or 0.0))
        _mode = proj.get("karaoke_timing") if proj.get("karaoke_timing") in KARAOKE_TIMING_MODES else "voice"
        for _i, _sg in enumerate(timeline):
            if karaoke_enabled_for(_sg):
                _clean = subtitle_layout(str(_sg.get("text", "")), str(_sg.get("type", "lyric")))[0]
                _tm = karaoke_char_times(_clean, float(_sg["start"]), float(_sg["end"]), karaoke_words_for(_sg, _words), _lead, _mode, karaoke_advance(proj))
                _st = karaoke_steps(_clean, _tm)
                if _st:
                    kara_steps[_i], kara_text[_i] = _st, _clean
        kara_on = bool(kara_steps)

    def _kara_frames(i: int) -> List[Tuple[int, int]]:
        """(frame, n): from that frame on, n characters of line i are gold (inside the line's hold)."""
        fhs, fhe, _ = bounds[i]
        return [(min(max(fhs, fhs + int(round((tm - float(timeline[i]["start"])) * FPS))), fhe), k)
                for tm, k in kara_steps.get(i, [])]

    def _gold_end(i: int) -> int:
        """How many characters of line i are gold on the last frame of its hold (drawn into its transition)."""
        n = 0
        for f, k in _kara_frames(i):
            if f < bounds[i][1]:
                n = k
        return n

    if captions:
        kara_on = True
    m_text_concat = ""
    m_head: Optional[str] = None
    line_slices: Dict[str, Any] = {}
    if motion_on:
        m_text_concat, m_pieces = _motion_streams(proj, timeline, base_frames, m_text, run_of, run_first, mplan, m_amt,
                                                  motion.ease(proj), plan,
                                                  TRANS_DURATION, TRANS_STEPS, frames_dir, old_sigs, new_sigs, concat_lines,
                                                  bg_cache, _overlay, _gold_end if kara_on else None, FPS,
                                                  line_slices=line_slices, tspecs=tspecs)
        m_head = motion_head(m_pieces, m_amt, motion.ease(proj), FPS, 3 if kara_on else 2)
    else:
        line_photo_nm: List[List[Tuple[str, int]]] = [[] for _ in base_frames]

        def _hold_line(path: str, n: int, li: int):
            if n > 0:
                concat_lines.append(f"file '{concat_path(path)}'\n{RATE}duration {n / FPS:.6f}\n")
                line_photo_nm[li].append((path, n))

        with ThreadPoolExecutor(max_workers=workers) as pool:
            for idx in range(len(base_frames)):
                _check_cancel()
                curr_path, curr_sc, curr_scp, st, et, dur, curr_sig = base_frames[idx]
                fhs, fhe, fte = bounds[idx]
                if idx < len(base_frames) - 1:
                    if lyric_video:
                        if idx == 0:
                            update_progress(True, "render", 65, "✨ [階段 2/4] 沒有照片：不做轉場，歌詞直接換句", "")
                        _hold_line(curr_path, fhe - fhs, idx)
                        continue
                    sp = tspecs[idx] if idx < len(tspecs) else {"style": "fade", "duration": TRANS_DURATION, "strength": 1.0, "softness": 0.0}
                    style = sp["style"]
                    pair_dur = float(sp["duration"])
                    pair_str = float(sp["strength"])
                    pair_soft = float(sp["softness"])
                    pair_sign_x = -1.0 if idx % 2 == 1 else 1.0
                    style_label = dict(TRANSITION_STYLES).get(style, style)
                    pct = 30 + int((idx + 1) / total_trans_pairs * 35)
                    n_tr = fte - fhe                                   # one picture per frame of the transition
                    update_progress(
                        True, "render", pct,
                        f"✨ [階段 2/4] 正在生成 {pair_dur:.2f}s 轉場（{style_label}）({idx + 1}/{total_trans_pairs} 組)",
                        f"正在合成 {n_tr} 張過渡幀"
                    )
                    next_path, next_sc, next_scp, _, _, _, next_sig = base_frames[idx + 1]
                    # [Claude 2026-10-26] 以實際照片檔判斷（間奏用專屬照片時，跟同 Scene 的歌詞段要照常轉場）
                    same_photo = (curr_scp == next_scp) if (curr_scp or next_scp) else (curr_sc == next_sc)
                    _hold_line(curr_path, fhe - fhs, idx)

                    pair_sig = f"{curr_sig}_{next_sig}_{style}_{pair_dur:.3f}_{n_tr}_{int(same_photo)}"
                    if abs(pair_str - 1.0) >= 1e-4 or pair_soft >= 1e-4:
                        pair_sig += f"_p{pair_str:.3f}_{pair_soft:.3f}"
                    gold_end = _gold_end(idx) if kara_on else 0
                    if gold_end:
                        pair_sig += f"_k{gold_end}"
                    pair_key = f"trans_{idx:03d}"
                    new_sigs[pair_key] = pair_sig
                    trans_paths = [os.path.join(frames_dir, f"trans_{idx:03d}_{step:02d}.png") for step in range(1, n_tr + 1)]
                    if trans_paths and not (old_sigs.get(pair_key) == pair_sig and all(os.path.exists(tp) for tp in (trans_paths[0], trans_paths[-1]))):
                        bgA = render_background(proj, timeline[idx], bg_cache)
                        bgB = render_background(proj, timeline[idx + 1], bg_cache)
                        ovA, ovB = _overlay(idx), _overlay(idx + 1)
                        if gold_end:
                            ovA = ovA.copy()
                            ovA.alpha_composite(render_karaoke_strip(str(timeline[idx].get("text", "")), str(timeline[idx].get("type", "lyric")), gold_end, proj), (0, KARAOKE_STRIP_Y))
                        A_arr = np.asarray(bgA, dtype=np.float32)
                        B_arr = None if same_photo else np.asarray(bgB, dtype=np.float32)
                        premA, aA = _premul_overlay(ovA)
                        premB, aB = _premul_overlay(ovB)

                        def _draw_nm(item):
                            step, tp = item
                            sm = 0.5 - 0.5 * math.cos((step / float(n_tr)) * math.pi)
                            _compose_transition_fast(style, A_arr, B_arr, premA, aA, premB, aB, sm, same_photo,
                                                     strength=pair_str, softness=pair_soft, sign_x=pair_sign_x).save(tp, compress_level=1)

                        items = list(enumerate(trans_paths, start=1))
                        if workers == 1 or len(items) <= 2:
                            for it in items:
                                _check_cancel()
                                _draw_nm(it)
                        else:
                            for fut in [pool.submit(_draw_nm, it) for it in items]:
                                _check_cancel()
                                fut.result()
                    for tp in trans_paths:
                        _hold_line(tp, 1, idx)
                else:
                    _hold_line(curr_path, fhe - fhs, idx)
        line_slices["photo"] = line_photo_nm

    with open(sig_file, "w", encoding="utf-8") as f:
        # [SIGN2MV 2026-11-27] old entries of the other path stay (a signature is only ever written together
        # with its frames), so switching motion off and on does not draw everything again
        json.dump({**old_sigs, **new_sigs}, f, indent=2)

    # [SIGN2MV 2026-11-28] every picture of every list is read at the render's rate ("option framerate 60", see M_RATE): the
    # concat input otherwise keeps the 1/25 s time base of the picture reader, rounds each start to 40 ms and
    # drops pictures that fall on the same tick (a 0.4 s transition showed 10 of its 16 frames)
    concat_lines.append(f"file '{concat_path(base_frames[-1][0])}'\n{RATE}")
    concat_file = os.path.join(frames_dir, "concat.txt")
    with open(concat_file, "w", encoding="utf-8") as f:
        f.writelines(concat_lines)

    enc_stage = f"🎬 [階段 3/4] 正在執行 NVENC {spec} 硬體加速編碼封裝..."
    update_progress(
        True, "render", 70, enc_stage,
        "🎥 運鏡：照片的每一格在這一步算出來，會比沒有運鏡久一些" if motion_on
        else f"h264_nvenc (-preset p5 -b:v {RENDER_MBPS[(out_h, FPS)]}M -r {FPS}) + AAC 320k 高音質母帶"
    )
    # [Claude 2026-10-26] 先編到暫存檔，成功才取代正式成品：失敗時舊 MV 不會被當成新成品驗收。
    # 原本的備援把 cmd[9]（音檔路徑）換成 libx264、cmd[11] 換成 veryfast，必失敗；而且兩次都不檢查結果。
    tmp_out = os.path.splitext(output_mv)[0] + ".rendering.mp4"

    # 成品裡每段的位置（跟 frame_bounds 一致）
    positions: List[Tuple[float, float]] = [(_fhs / float(FPS), _fte / float(FPS)) for _fhs, _fhe, _fte in bounds]
    spec_ranges = spectrum_ranges(timeline, positions) if proj.get("spectrum_enabled", True) else []

    # 金字條影片：跟照片串同樣的時間切法；停留時照每個字的時間換圖，轉場期間是空的（轉場畫面自己帶金字）
    kara_args: List[str] = []
    empty_p = ""
    line_kara: Optional[List[List[Tuple[str, int]]]] = None
    subtitle_video = None
    if captions:
        subtitle_video = os.path.join(scratch, "captions.mov")
        captions.write_video(subtitle_video, bounds, FPS)
        kara_args = ["-i", subtitle_video]
    elif kara_on:
        kdir = os.path.join(frames_dir, "karaoke")
        os.makedirs(kdir, exist_ok=True)
        empty_p = os.path.join(kdir, "k_empty.png")
        if not os.path.exists(empty_p):
            Image.new("RGBA", (FRAME_W, KARAOKE_STRIP_H), (0, 0, 0, 0)).save(empty_p)

        def _strip(i: int, n: int) -> str:
            if n <= 0:
                return empty_p
            sg = timeline[i]
            color = lyric_style.paint_key(proj, "karaoke")
            hsh = hashlib.md5(f"{kara_text[i]}|{sg.get('type')}|{n}|{color}".encode("utf-8")).hexdigest()[:16]
            kp = os.path.join(kdir, f"k_{hsh}.png")
            if not os.path.exists(kp):
                render_karaoke_strip(str(sg.get("text", "")), str(sg.get("type", "lyric")), n, proj).save(kp)
            return kp

        k_lines: List[str] = []
        line_kara = [[] for _ in base_frames]

        k_rate = RATE                            # the strip on the same frame grid as the text under it

        def _kadd(path: str, n: int, li: int):
            if n > 0:
                k_lines.append(f"file '{concat_path(path)}'\n{k_rate}duration {n / FPS:.6f}\n")
                line_kara[li].append((path, n))

        # [SIGN2MV 2026-11-29] on the pictures' own frames (frame_bounds): it changes with them, never a frame apart
        for i in range(len(base_frames)):
            if i % 8 == 0:
                _check_cancel()
            fhs, fhe, fte = bounds[i]
            cur_f, cur_n = fhs, 0
            for f, n in _kara_frames(i):
                if f > cur_f:
                    _kadd(_strip(i, cur_n), f - cur_f, i)
                    cur_f = f
                cur_n = n
            _kadd(_strip(i, cur_n), fhe - cur_f, i)
            _kadd(empty_p, fte - fhe, i)
        k_lines.append(f"file '{concat_path(empty_p)}'\n{k_rate}")
        kara_concat = os.path.join(frames_dir, "karaoke_concat.txt")
        with open(kara_concat, "w", encoding="utf-8") as f:
            f.writelines(k_lines)
        kara_args = ["-f", "concat", "-safe", "0", "-i", kara_concat]
    spec_color = spectrum_color_hex(proj)
    vfc = build_video_filter(spec_ranges, spec_color, karaoke=kara_on, head=m_head, fps=FPS, out_h=out_h)
    text_args: List[str] = []
    if motion_on:
        # the photo stream is followed by the still text layer; the filter is long (the window of every line),
        # so it goes in a file: Windows does not take command lines past 32 767 characters
        text_args = ["-f", "concat", "-safe", "0", "-i", m_text_concat]
        script = os.path.join(frames_dir, "motion_filter.txt")
        with open(script, "w", encoding="utf-8") as f:
            f.write(vfc or "")

    def _encode_cmd(video_codec_args: List[str], pix_fmt: str) -> List[str]:
        vf_args = ["-filter_complex", vfc, "-map", "[vout]", "-map", "1:a"] if vfc else []
        if motion_on:
            vf_args = [*filter_script_args(script), "-map", "[vout]", "-map", "1:a"]
        # -progress: ffmpeg says how far it is (read by _run_encoder, shown at 70 to 91 %)
        return [FFMPEG, "-hide_banner", "-y", "-nostats", "-progress", "pipe:1",
                "-f", "concat", "-safe", "0", "-i", concat_file, "-i", audio_file, *kara_args, *text_args, *vf_args,
                *encoder_args(video_codec_args, out_h, FPS), "-r", str(FPS), "-pix_fmt", pix_fmt,
                "-c:a", "aac", "-b:a", "320k", "-shortest", tmp_out]

    # [SIGN2MV] graphics card encoders in turn (NVIDIA, AMD, Intel), then the CPU; each one that cannot
    # start fails within a second. SIGN2MV_FORCE_CPU skips the cards.
    attempts = [a for a in RENDER_ENCODERS if a[0] == "libx264" or not os.environ.get("SIGN2MV_FORCE_CPU")]
    encoder_used = ""
    last_err = ""
    failures: List[str] = []
    global ACTIVE_RENDER_PROC
    total_frames = bounds[-1][2] if bounds else 0
    use_seg_cache = should_use_seg_cache(len(base_frames), total_frames, FPS, lyric_video)
    cache_reused = 0
    cache_total = 0
    for n_try, (enc_name, enc_args, pix_fmt) in enumerate(attempts):
        _check_cancel()
        if n_try:
            # show ffmpeg's reason (e.g. "minimum required Nvidia driver for nvenc is 610.00"), not the last
            # line ("Conversion failed!"), and keep every message next to the MV
            prev = attempts[n_try - 1][0]
            failures.append(f"===== {prev} =====\n{last_err}\n")
            try:
                with open(os.path.join(os.path.dirname(output_mv), "encoder_errors.log"), "w", encoding="utf-8") as fh:
                    fh.write("\n".join(failures))
            except OSError:
                pass
            enc_stage = (f"🎬 [階段 3/4] {ENCODER_LABELS[prev]} 編碼失敗，改用 {ENCODER_LABELS[enc_name]} 編碼"
                         + ("，會比較慢..." if enc_name == "libx264" else "..."))
            update_progress(True, "render", 70, enc_stage, encoder_reason(last_err))

        n_chunks = choose_encode_chunks(len(base_frames), total_frames, FPS, motion_on, enc_name)
        chunk_splits = (
            plan_cache_segments(bounds, FPS) if use_seg_cache
            else (plan_chunk_splits(bounds, n_chunks) if n_chunks > 1 else [])
        )
        seg_cache_dir = os.path.join(frames_dir, "seg_cache") if use_seg_cache else None
        seg_workers = max(n_chunks, 2 if (use_seg_cache and (os.cpu_count() or 2) >= 8) else 1)
        if len(chunk_splits) > 1 and line_slices.get("photo"):
            ok, c_err, c_reused, c_total = _encode_chunked(
                chunk_splits, bounds, base_frames, line_slices["photo"],
                line_slices.get("text"), line_slices.get("pieces"), line_kara, new_sigs, empty_p,
                spec_ranges, spec_color, kara_on, motion_on, m_amt, motion.ease(proj),
                out_h, FPS, spec, audio_file, frames_dir, enc_args, enc_name, pix_fmt, tmp_out,
                enc_stage, seg_workers, cache_dir=seg_cache_dir, subtitle_video=subtitle_video,
            )
            _check_cancel()
            if ok:
                encoder_used = enc_name
                cache_reused, cache_total = (c_reused, c_total) if use_seg_cache else (0, 0)
                break
            # Clean partial chunk output and retry the same encoder in single-process mode (e.g. GPU session cap)
            if os.path.exists(tmp_out):
                try:
                    os.remove(tmp_out)
                except OSError:
                    pass
            last_err = c_err

        try:
            proc = subprocess.Popen(_encode_cmd(enc_args, pix_fmt), stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
            ACTIVE_RENDER_PROC = proc
            err_b = _follow_encoder(proc, positions[-1][1] if positions else 0.0, enc_stage)
        finally:
            ACTIVE_RENDER_PROC = None
        _check_cancel()
        if proc.returncode == 0 and os.path.exists(tmp_out) and os.path.getsize(tmp_out) > 0:
            encoder_used = enc_name
            break
        last_err = (err_b or b"").decode("utf-8", errors="replace").strip()
    if not encoder_used:
        raise RuntimeError(f"ffmpeg 編碼失敗（顯示卡與 CPU 編碼都失敗）：{last_err[-300:]}")
    _install_rendered_mv(tmp_out, output_mv)

    update_progress(
        True, "render", 92,
        "🔍 [階段 4/4] 正在執行 ffprobe 物理規格檢驗與關鍵秒數抽幀驗收...",
        f"輸出檔案：{os.path.basename(output_mv)}"
    )
    elapsed = round(time.time() - t0, 2)
    verify_res = execute_mv_verification(proj, custom_timestamps=None)
    cache_note = f" | ⚡ 沿用 {cache_reused}/{cache_total} 段視訊快取" if cache_reused > 0 else ""
    update_progress(
        False, "render", 100,
        f"🎉《{title}》{spec} MV 合成渲染與驗收完成！(耗時 {elapsed}s)",
        (f"⚠️ GPU 渲染失敗，這支是 CPU 版（沒有電影光影與鏡頭特效）：{gpu_failed} | " if gpu_failed else "")
        + f"編碼器：{encoder_used}{cache_note} | 輸出：{output_mv}"
    )
    return {
        "status": "ok",
        "elapsed_sec": elapsed,
        "encoder": encoder_used,
        "gpu_failed": gpu_failed,
        "spec": spec,
        "output_mv": output_mv,
        "cache_reused": cache_reused,
        "cache_total": cache_total,
        "verification": verify_res,
    }


def execute_mv_verification(proj: Dict[str, Any], custom_timestamps: Optional[List[float]] = None,
                            focus_checks: Optional[List[dict]] = None,
                            effect_checks: Optional[List[dict]] = None) -> Dict[str, Any]:
    slug = proj["slug"]
    output_mv = proj.get("output_mv", "")
    probe = probe_media_file(output_mv)
    if not probe.get("exists"):
        return {"exists": False, "output_mv": output_mv}

    verify_dir = os.path.join(project_dir(slug), "verify")
    os.makedirs(verify_dir, exist_ok=True)
    report_json = os.path.join(verify_dir, "verify_report.json")

    timeline = proj.get("timeline", [])
    extract_targets = []
    if custom_timestamps:
        for i, ts in enumerate(custom_timestamps):
            extract_targets.append((float(ts), f"custom_{i+1}_{int(ts)}s.png", f"自訂檢驗點 {ts:.2f}s"))
    else:
        picks = []
        if len(timeline) > 0:
            first = timeline[0]
            show_card = first.get("type") == "intro" and first.get("display") != "photo_text"
            picks.append((first, "開場名牌卡 (Intro)" if show_card else "前奏"))
        if len(timeline) > 1:
            picks.append((timeline[1], "第一句主歌進字"))
        for idx, seg in enumerate(timeline):
            if seg.get("type") in ("interlude", "solo"):
                if idx > 0:
                    prev_s = timeline[idx - 1]
                    tail_ts = max(float(prev_s["start"]) + 1.0, float(prev_s["end"]) - 1.5)
                    extract_targets.append((round(tail_ts, 2), f"{slug}_pre_interlude_{int(tail_ts)}s.png", f"間奏前延展包覆 ({tail_ts:.1f}s)"))
                mid_inter = (float(seg["start"]) + float(seg["end"])) / 2.0
                extract_targets.append((round(mid_inter, 2), f"{slug}_interlude_{int(mid_inter)}s.png", f"間奏空鏡 ({mid_inter:.1f}s)"))
                if idx + 1 < len(timeline):
                    nxt_s = timeline[idx + 1]
                    nxt_ts = float(nxt_s["start"]) + 1.0
                    extract_targets.append((round(nxt_ts, 2), f"{slug}_post_interlude_{int(nxt_ts)}s.png", f"間奏後副歌切換 ({nxt_ts:.1f}s)"))
                break
        if len(timeline) >= 2:
            last_lyric = timeline[-2]
            last_ts = max(float(last_lyric["start"]) + 1.0, float(last_lyric["end"]) - 1.5)
            extract_targets.append((round(last_ts, 2), f"{slug}_last_lyric_tail_{int(last_ts)}s.png", f"片尾前字幕延展 ({last_ts:.1f}s)"))
            outro_seg = timeline[-1]
            outro_ts = min(probe.get("duration", float(outro_seg["end"])) - 1.5, float(outro_seg["start"]) + 3.0)
            extract_targets.append((round(max(0.5, outro_ts), 2), f"{slug}_outro_card_{int(outro_ts)}s.png", f"片尾榮譽名牌卡 ({outro_ts:.1f}s)"))

        for seg, label in picks:
            ts = round(float(seg["start"]) + min(2.5, (float(seg["end"]) - float(seg["start"])) * 0.4), 2)
            extract_targets.insert(0, (ts, f"{slug}_pick_{int(ts)}s.png", f"{label} ({ts:.1f}s)"))

    frames_out = []
    seen_ts = set()
    for ts, fname, desc in extract_targets:
        if ts in seen_ts:
            continue
        seen_ts.add(ts)
        out_fp = os.path.join(verify_dir, fname)
        cmd_ext = [
            FFMPEG, "-y", "-ss", str(ts),
            "-i", output_mv,
            "-vframes", "1", "-q:v", "2",
            out_fp
        ]
        subprocess.run(cmd_ext, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
        if os.path.exists(out_fp):
            frames_out.append({
                "timestamp": ts,
                "mmss": f"{int(ts // 60):02d}:{ts % 60:05.2f}",
                "description": desc,
                "path": out_fp,
                "size_kb": round(os.path.getsize(out_fp) / 1024, 1)
            })

    frames_out.sort(key=lambda x: x["timestamp"])
    result = {
        "storyboard": "director" if proj.get("director_plan") else "simple",
        "exists": True,
        "probe": probe,
        "frames": frames_out
    }
    if focus_checks:
        result["focus_checks"] = focus_checks
    if effect_checks:
        result["effect_checks"] = effect_checks
    with open(report_json, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    return result


# ==== tilde ====
# ---------------------------------------------------------------------------
# [Claude 2026-10-26] 使用者自己加的間奏（user=True）在重新對齊／重貼歌詞時要保留：
# 時間照使用者設的，前後歌詞讓開（有 Whisper 時把間奏當固定區段重跑一次對齊；其他情況把相鄰段落裁短或等比例壓縮）
# ---------------------------------------------------------------------------
def normalize_tilde(txt: str) -> str:
    """[Claude 2026-10-27] 使用者打的半形 ~ 或 〜 當成全形 ～（前奏／間奏／尾奏行靠開頭的 ～ 辨認）"""
    t = re.sub(r"^[~〜]", "～", str(txt or "").strip())
    return re.sub(r"[~〜]$", "～", t)


def is_kept_instrumental_line(seg: Dict[str, Any]) -> bool:
    """[Claude 2026-10-27] 歌詞裡寫的「～ 間奏 ～」行（當一般場景用）：重新對齊沿用舊歌詞時要保留，不能當成前奏尾奏丟掉"""
    txt = str(seg.get("text", ""))
    return (seg.get("type", "lyric") in ("lyric",) + INTERLUDE_TYPES and not seg.get("user")
            and txt.startswith("～") and ("間奏" in txt or "间奏" in txt))


def is_user_interlude(seg: Dict[str, Any]) -> bool:
    return seg.get("type") in INTERLUDE_TYPES and bool(seg.get("user"))


def _is_plain_lyric(seg: Dict[str, Any]) -> bool:
    return seg.get("type", "lyric") == "lyric" and not str(seg.get("text", "")).startswith("～")


def _fit_run(run: List[Dict[str, Any]], w0: float, w1: float, min_dur: float = 0.40) -> None:
    """把一串（未鎖定）段落塞進 [w0, w1]：先只動兩端（裁短），塞不下再依原本比例壓縮"""
    if not run:
        return
    w0, w1 = round(w0, 2), round(w1, 2)
    old = [(float(x["start"]), float(x["end"])) for x in run]
    run[0]["start"] = w0
    run[-1]["end"] = w1
    for k in range(len(run) - 1):
        b = min(max(float(run[k]["end"]), w0), w1)
        run[k]["end"] = run[k + 1]["start"] = round(b, 2)
    if all(float(x["end"]) - float(x["start"]) >= min_dur - 1e-6 for x in run):
        return
    n = len(run)
    if w1 - w0 < n * min_dur:
        step = (w1 - w0) / n
        b = [w0 + step * k for k in range(n + 1)]
    else:
        durs = [max(0.0, e - s0) for s0, e in old]
        tot = sum(durs) or 1.0
        spare = (w1 - w0) - n * min_dur
        b = [w0]
        for d in durs:
            b.append(b[-1] + min_dur + spare * d / tot)
    b[-1] = w1
    for k in range(n):
        run[k]["start"] = round(b[k], 2)
        run[k]["end"] = round(b[k + 1], 2)


def splice_interlude(tl: List[Dict[str, Any]], iv: Dict[str, Any], total_dur: float, min_dur: float = 0.40) -> bool:
    """把一段間奏（固定時間）插回時間軸，前後未鎖定段落讓開；成功回傳 True"""
    s0 = max(0.0, float(iv["start"]))
    e0 = min(float(total_dur), float(iv["end"]))
    mid = (s0 + e0) / 2.0
    k = 0
    while k < len(tl) and (float(tl[k]["start"]) + float(tl[k]["end"])) / 2.0 < mid:
        k += 1
    j = k - 1
    while j >= 0 and not tl[j].get("locked"):
        j -= 1
    m = k
    while m < len(tl) and not tl[m].get("locked"):
        m += 1
    left_bound = float(tl[j]["end"]) if j >= 0 else 0.0
    right_bound = float(tl[m]["start"]) if m < len(tl) else float(total_dur)
    left_run, right_run = tl[j + 1:k], tl[k:m]
    s1 = max(s0, left_bound + len(left_run) * min_dur)
    e1 = min(e0, right_bound - len(right_run) * min_dur)
    if not left_run:
        s1 = left_bound
    if not right_run:
        e1 = right_bound
    if e1 - s1 < min_dur:
        return False
    _fit_run(left_run, left_bound, s1, min_dur)
    _fit_run(right_run, e1, right_bound, min_dur)
    d = dict(iv)
    d["start"], d["end"] = round(s1, 2), round(e1, 2)
    tl.insert(k, d)
    return True


def interlude_after_line(tl: List[Dict[str, Any]], iv: Dict[str, Any]) -> int:
    mid = (float(iv["start"]) + float(iv["end"])) / 2.0
    return sum(1 for x in tl if _is_plain_lyric(x) and (float(x["start"]) + float(x["end"])) / 2.0 < mid)


def restore_instrumentals(new_tl: List[Dict[str, Any]], old_tl: List[Dict[str, Any]], user_ivs: List[Dict[str, Any]],
                          total_dur: float, realign=None) -> (List[Dict[str, Any]], List[str]):
    """重新產生的時間軸：放回使用者的間奏、帶回前奏／尾奏的顯示方式與文字、舊間奏的 id（專屬照片對得上）"""
    notes: List[str] = []
    old_tl = old_tl or []
    ivs = sorted((dict(x) for x in user_ivs), key=lambda x: float(x["start"]))

    def _dup_of_user_iv(x):   # 例如貼回「含時間碼」歌詞時，間奏那行又被解析成一段間奏：跟使用者間奏重疊一半以上就視為同一段
        if x.get("type") not in INTERLUDE_TYPES or x.get("locked"):
            return False
        xs, xe = float(x["start"]), float(x["end"])
        for iv in ivs:
            ov = min(xe, float(iv["end"])) - max(xs, float(iv["start"]))
            if ov > 0 and ov >= 0.5 * min(xe - xs, float(iv["end"]) - float(iv["start"])):
                return True
        return False

    tl = [s for s in (new_tl or []) if not is_user_interlude(s) and not _dup_of_user_iv(s)]
    if ivs and realign is not None:
        try:
            anchors = []
            for iv in ivs:
                a = dict(iv)
                a["after_line"] = interlude_after_line(tl, iv)
                a["_orig_locked"] = bool(iv.get("locked"))
                anchors.append(a)
            tl2 = realign(anchors)
            got = [x for x in tl2 if x.get("_ianchor")]
            if len(got) == len(ivs):
                for x in tl2:
                    if x.pop("_ianchor", None):
                        x["locked"] = bool(x.pop("_orig_locked", False))
                        x["user"] = True
                tl = tl2
                ivs = []
        except Exception as e:
            notes.append(f"（間奏改用簡易方式放回：{e}）")
    for iv in ivs:
        if not splice_interlude(tl, iv, total_dur):
            notes.append(f"⚠️ 間奏「{iv.get('text', '')}」{iv.get('start')}~{iv.get('end')}s 跟鎖定段落重疊，沒有放回")
    for x in tl:
        x.pop("_ianchor", None)
        x.pop("_orig_locked", None)
    for tp in ("intro", "outro"):
        old = next((x for x in old_tl if x.get("type") == tp), None)
        if old:
            for x in tl:
                if x.get("type") == tp:
                    if old.get("display"):
                        x["display"] = old["display"]
                    if old.get("custom_text"):
                        x["text"] = old.get("text", x.get("text"))
                        x["custom_text"] = True
    old_auto = [x for x in old_tl if x.get("type") in INTERLUDE_TYPES and not x.get("user") and x.get("id")]
    new_auto = [x for x in tl if x.get("type") in INTERLUDE_TYPES and not x.get("user") and not x.get("id")]
    for o, n in zip(old_auto, new_auto):
        n["id"] = o["id"]
    for i in range(len(tl) - 1):
        if abs(float(tl[i]["end"]) - float(tl[i + 1]["start"])) > 1e-6:
            if not tl[i + 1].get("locked"):
                tl[i + 1]["start"] = tl[i]["end"]
            elif not tl[i].get("locked"):
                tl[i]["end"] = tl[i + 1]["start"]
    normalize_instrumental_fields(tl)
    return tl, notes


# ==== renumber ====
# ---------------------------------------------------------------------------
# [Claude 2026-10-27] 中途刪一張／插一張（使用者：照片照歌詞順序放，要能刪某張或插到某個位置）：
# 照片檔改號、時間軸的 scene 一起改號，時間軸不清空；刪掉那張原本用它的段落改用前一句的照片（使用者選）
# ---------------------------------------------------------------------------
# [SIGN2MV] was 36 (old MV studio). Photo files are named scene_NN with two digits, so 99 keeps
# every name the same length (and their order the same when sorted as text).
MAX_SCENES = 99


# [SIGN2MV] video encoders, tried in this order: (name, options, pixel format)
RENDER_ENCODERS = [
    ("h264_nvenc", ["-c:v", "h264_nvenc", "-preset", "p5", "-b:v", "8M"], "yuv420p"),
    ("h264_amf", ["-c:v", "h264_amf", "-quality", "quality", "-rc", "vbr_peak", "-b:v", "8M", "-maxrate", "12M"], "yuv420p"),
    ("h264_qsv", ["-c:v", "h264_qsv", "-preset", "medium", "-b:v", "8M"], "nv12"),
    ("libx264", ["-c:v", "libx264", "-preset", "veryfast", "-b:v", "8M"], "yuv420p"),
]
ENCODER_LABELS = {"h264_nvenc": "NVIDIA 顯示卡（NVENC）", "h264_amf": "AMD 顯示卡（AMF）",
                  "h264_qsv": "Intel 顯示卡（Quick Sync）", "libx264": "CPU（libx264）"}


def encoder_reason(stderr: str) -> str:
    """The lines of an ffmpeg error that say why a graphics card encoder failed (driver / API version, no device...)."""
    banner = ("configuration:", "built with", "ffmpeg version", "lib")   # version banner lists every library
    lines = [l.strip() for l in (stderr or "").splitlines() if l.strip() and not l.strip().startswith(banner)]
    keys = ("nvenc", "cuda", "amf", "qsv", "mfx", "vpl", "driver", "openencodesession", "no capable devices",
            "cannot load", "no device", "device creation", "not supported")
    hit = [l.split("] ", 1)[-1] for l in lines if any(k in l.lower() for k in keys)]
    return (" ".join(dict.fromkeys(hit)) or " ".join(lines[-3:]))[:300]


def _scene_files(illust_dir: str, sid: int) -> List[str]:
    if not illust_dir or not os.path.isdir(illust_dir):
        return []
    out = []
    for fn in os.listdir(illust_dir):
        if not fn.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            continue
        if fn.lower() == f"scene_{sid:02d}.png" or fn.startswith(f"scene_{sid:02d}_"):
            out.append(fn)
    return out


def renumber_scene_files(illust_dir: str, mapping: Dict[int, int]) -> int:
    """照片檔改號（先全部改成暫存名再改成新號，避免互相覆蓋）。回傳改了幾個檔。
    中途有檔案被占用時，已改的全部改回原名再報錯：照片不會停在暫存名上而從專案裡消失。"""
    def move(a: str, b: str) -> None:
        atomic_replace(os.path.join(illust_dir, a), os.path.join(illust_dir, b), allow_copy_fallback=False)

    moves = []          # [original name, temporary name, new name, where it is now]
    for old, new in mapping.items():
        if old == new:
            continue
        for fn in _scene_files(illust_dir, old):
            moves.append([fn, f"__renum_{old:02d}_{fn}", f"scene_{new:02d}" + fn[len(f"scene_{old:02d}"):], fn])
    try:
        for m in moves:
            move(m[3], m[1])
            m[3] = m[1]
        now = time.time()
        for m in moves:
            move(m[3], m[2])
            m[3] = m[2]
            os.utime(os.path.join(illust_dir, m[2]), (now, now))   # 改修改時間：合成快取與網頁縮圖才會更新
    except OSError:
        for step in (1, 0):   # back over the temporary names, for the same reason
            for m in moves:
                if m[3] not in (m[0], m[step]):
                    with suppress(OSError):
                        move(m[3], m[step])
                        m[3] = m[step]
        raise
    return len(moves)


def scene_count_of(proj: Dict[str, Any]) -> int:
    """[Claude 2026-11-15] 專案存的照片槽位數；0 是使用者要的「先不開槽位」（照片卡跟著歌詞句數出現），沒存或讀不懂才當 12"""
    try:
        return max(0, int(proj.get("scene_count", 12)))
    except (TypeError, ValueError):
        return 12


def slot_floor(proj: Dict[str, Any]) -> int:
    """畫廊至少顯示幾格：照舊至少 12 格；建立時槽位數設成 0 的專案（slots_follow_lines）不補，照片卡跟著句數"""
    return 0 if (proj.get("director_plan") or proj.get("slots_follow_lines") or not scene_count_of(proj)) else 12


def _scene_payload(proj: Dict[str, Any]) -> List[Dict[str, Any]]:
    illust_dir = proj.get("illust_dir", "")
    tl_max = max([int(s.get("scene", 1)) for s in proj.get("timeline", [])] + [0])
    max_sc = max(tl_max, count_existing_scene_images(illust_dir), scene_count_of(proj), slot_floor(proj))
    return list_scene_images(illust_dir, max_scene=max_sc)


