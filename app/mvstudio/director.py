"""Unified director.json schema, import/export, and My_song edit JSON adapter for SIGN2MV.

Supports two complementary creative workflows:
  1. Prompt-only mode ("prompt"): an external AI writes a cohesive cinematic story with
     per-shot English prompts + mood/lighting/camera intent; SIGN2MV draws the cards locally
     using FLUX.2 klein 4B (card_sana.py) and renders them with automatic depth focus & lighting.
  2. External-photos + precise-coords mode ("external"): an external AI or editor supplies
     finished storyboard PNGs + exact focus/light/camera/rack/dual-screen coordinates (including
     direct compatibility with all generations of My_song edit*.json exports); SIGN2MV imports
     and registers the photos cleanly in photos.json and renders the final MV on GPU.
"""
from __future__ import annotations

import copy
import math
import os
import re
import secrets
import shutil
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image

from app.paths import get_paths
from . import cardprompt, cards, cinema, core, lyric_style, shot_effects

DIRECTOR_SCHEMA = "sign2mv.director.v1"

_CAMERA_INTENT_MAP = {
    "slow_push":  [[1.00, 0.50, 0.42, 0.0], [1.16, 0.50, 0.40, 0.0]],
    "slow_pull":  [[1.18, 0.50, 0.45, 0.0], [1.00, 0.50, 0.50, 0.0]],
    "pan_right":  [[1.14, 0.10, 0.50, 0.0], [1.14, 0.88, 0.50, 0.0]],
    "pan_left":   [[1.14, 0.88, 0.50, 0.0], [1.14, 0.10, 0.50, 0.0]],
    "tilt_push":  [[1.02, 0.42, 0.35, -0.2], [1.18, 0.56, 0.30, 0.2]],
    "static":     [[1.00, 0.50, 0.50, 0.0], [1.00, 0.50, 0.50, 0.0]],
}

_MY_SONG_TRANS = {
    0: "fade",
    1: "softwipe",
    2: "circleopen",
    3: "fade",
    4: "warmfade",
}

_IMG_EXTS = (".png", ".jpg", ".jpeg", ".webp")
_AUDIO_EXTS = (".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aac")

_CREDIT_KEY_MAP = {
    "lyricist": "lyricist",
    "作詞": "lyricist",
    "作词": "lyricist",
    "composer": "composer",
    "作曲": "composer",
    "arranger": "arranger",
    "編曲": "arranger",
    "编曲": "arranger",
    "original_singer": "original_singer",
    "原唱": "original_singer",
    "cover_singer": "cover_singer",
    "翻唱": "cover_singer",
    "翻唱者": "cover_singer",
    "studio": "studio",
    "錄音混音": "studio",
}


def _safe_xy(val: Any) -> Optional[List[float]]:
    if isinstance(val, (list, tuple)) and len(val) == 2:
        try:
            return [round(float(val[0]), 4), round(float(val[1]), 4)]
        except (TypeError, ValueError):
            return None
    return None


def _safe_pose4(val: Any) -> Optional[List[float]]:
    """Parse a 3- or 4-element camera pose [zoom, x, y(, tilt_deg)]."""
    if isinstance(val, (list, tuple)) and len(val) in (3, 4):
        try:
            arr = [round(float(x), 4) for x in val]
            if len(arr) == 3:
                arr.append(0.0)
            return arr
        except (TypeError, ValueError):
            return None
    return None


def _safe_movement(val: Any) -> Optional[List[List[float]]]:
    if isinstance(val, (list, tuple)) and len(val) == 2:
        a = _safe_pose4(val[0])
        b = _safe_pose4(val[1])
        if a is not None and b is not None:
            return [a, b]
    return None


def _parse_credits(payload: Dict[str, Any]) -> Dict[str, str]:
    """Extract normalized credits dict (supports canonical English and My_song zh-TW keys)."""
    out: Dict[str, str] = {}
    raw_c = payload.get("credits")
    if isinstance(raw_c, dict):
        for k, v in raw_c.items():
            dst = _CREDIT_KEY_MAP.get(str(k).strip())
            val = str(v or "").strip()
            if dst and val:
                out[dst] = val
    # Top-level fallbacks (e.g. My_song `artist` field)
    for tk, dst in (("lyricist", "lyricist"), ("composer", "composer"), ("arranger", "arranger"),
                    ("original_singer", "original_singer"), ("artist", "original_singer"),
                    ("cover_singer", "cover_singer"), ("studio", "studio")):
        if dst not in out and payload.get(tk):
            val = str(payload[tk]).strip()
            if val:
                out[dst] = val
    return out


def _resolve_audio_in_dirs(
    raw_audio: str,
    cand_dirs: List[Path],
) -> str:
    """Resolve an audio filename/path against song root dirs (including parents of `分鏡/`)."""
    ref = str(raw_audio or "").strip()
    if not ref:
        return ""
    if os.path.isfile(ref):
        return str(Path(ref))
    search_dirs: List[Path] = []
    seen = set()

    def _add(p: Path) -> None:
        try:
            k = os.path.normcase(os.path.abspath(str(p)))
        except OSError:
            return
        if k not in seen and p.is_dir():
            seen.add(k)
            search_dirs.append(p)

    for d in cand_dirs:
        _add(d.parent)
        _add(d)
        _add(d.parent / "素材")
    base_name = Path(ref).name
    for d in search_dirs:
        for rel in (ref, base_name):
            cand = d / rel
            if cand.is_file():
                return str(cand)
    return ""


def _build_candidate_dirs(
    payload: Dict[str, Any],
    source_dir: Optional[str] = None,
    fallback_title: str = "",
) -> List[Path]:
    """Collect candidate image directories in priority order.

    A selected v1 external folder is a complete delivery. Keep sibling
    auto-discovery for unbound scripts and legacy My_song exports.
    """
    dirs: List[Path] = []
    seen = set()

    def _add(p: Path) -> None:
        try:
            key = os.path.normcase(os.path.abspath(str(p)))
        except OSError:
            return
        if key not in seen and p.is_dir():
            seen.add(key)
            dirs.append(p)

    sf = str(payload.get("source_folder") or "").strip()
    ref_dir = ""
    ref_str = str(payload.get("reference") or "").strip()
    if ref_str and ("/" in ref_str or "\\" in ref_str):
        ref_dir = str(Path(ref_str).parent)

    sub_hints = [x for x in (sf, ref_dir, "分鏡") if x and x not in (".", "/")]

    if source_dir and os.path.isdir(source_dir):
        base = Path(source_dir)
        _add(base)
        for sub in sub_hints:
            _add(base / sub)
        if payload.get("schema") == DIRECTOR_SCHEMA and payload.get("mode") == "external":
            return dirs

    # Automatic sibling discovery under ../My_song/<song>
    titles = []
    for cand_t in (payload.get("song"), payload.get("title"), fallback_title):
        t = str(cand_t or "").strip()
        if t and t not in titles:
            titles.append(t)
    my_song_root = get_paths().root.parent / "My_song"
    for song_name in titles:
        cand = my_song_root / song_name
        if cand.is_dir():
            for sub in sub_hints:
                _add(cand / sub)
            _add(cand)

    return dirs


def _resolve_photo_in_dirs(
    raw_ref: str,
    cand_dirs: List[Path],
    scene_num: Optional[int] = None,
    *,
    prefer_dirs: bool = False,
) -> Tuple[str, Optional[Path]]:
    """Resolve an absolute/relative photo filename (or scene number prefix) across candidate dirs."""
    ref = str(raw_ref or "").strip()
    if ref and not prefer_dirs and os.path.isfile(ref):
        p = Path(ref)
        return str(p), p.parent

    if ref:
        base_name = Path(ref).name
        rel_cands = [base_name] if os.path.isabs(ref) else ([ref, base_name] if ref != base_name else [base_name])
        for d in cand_dirs:
            for rel in rel_cands:
                cand = d / rel
                if cand.is_file():
                    return str(cand), cand.parent

    # Fallback: match 2-digit prefix (e.g. 01_ / 01－) or scene_01* prefix
    if (not ref or prefer_dirs) and scene_num is not None and scene_num > 0:
        pat = re.compile(rf"^(?:scene[_\-\s]*)?0*{int(scene_num)}(?:[_\-－\s\.]|$)", re.IGNORECASE)
        for d in cand_dirs:
            try:
                entries = sorted(os.listdir(d))
            except OSError:
                continue
            for fn in entries:
                if not fn.lower().endswith(_IMG_EXTS):
                    continue
                if pat.match(fn):
                    cand = d / fn
                    if cand.is_file():
                        return str(cand), d
    return "", None


def _parse_top_lyrics(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Extract top-level lyrics/cues arrays used by My_song formats."""
    raw_list = payload.get("lyrics")
    if not isinstance(raw_list, list) or not raw_list:
        raw_list = payload.get("cues")
    if not isinstance(raw_list, list):
        return []
    out: List[Dict[str, Any]] = []
    for i, item in enumerate(raw_list):
        if isinstance(item, dict):
            txt = str(item.get("text") or item.get("lyric") or "").strip()
            if not txt:
                continue
            try:
                st = float(item.get("start")) if item.get("start") is not None else None
                en = float(item.get("end")) if item.get("end") is not None else None
                cut = float(item.get("cut")) if item.get("cut") is not None else (st + 0.7 if st is not None else None)
            except (TypeError, ValueError):
                st = en = cut = None
            out.append({
                "line": int(item.get("line", item.get("id", i + 1))),
                "text": txt,
                "start": st,
                "end": en,
                "cut": cut,
            })
        elif isinstance(item, (list, tuple)) and len(item) >= 3:
            try:
                st = float(item[0])
                en = float(item[1])
                txt = str(item[2] or "").strip()
            except (TypeError, ValueError):
                continue
            if txt:
                out.append({"line": i + 1, "text": txt, "start": st, "end": en, "cut": st + 0.7})
    return out


def _match_top_lyric(
    st: Optional[float],
    en: Optional[float],
    lyric_idx: Optional[int],
    top_lyrics: List[Dict[str, Any]],
) -> str:
    if not top_lyrics:
        return ""
    if lyric_idx is not None:
        for item in top_lyrics:
            if item["line"] == lyric_idx:
                return item["text"]
        if 1 <= lyric_idx <= len(top_lyrics):
            return top_lyrics[lyric_idx - 1]["text"]
    if st is None or en is None or en <= st:
        return ""
    # Prefer exact cut-time alignment (My_song cuts shots directly on lyric `cut`)
    best_txt = ""
    best_diff = 0.30
    for item in top_lyrics:
        cut = item.get("cut")
        if cut is not None:
            diff = abs(cut - st)
            if diff <= best_diff:
                best_diff = diff
                best_txt = item["text"]
    if best_txt:
        return best_txt
    # Fallback: largest temporal overlap between shot [st, en] and shifted lyric [cut, end+0.7]
    best_ov = 0.45
    for item in top_lyrics:
        cut = item.get("cut")
        en_l = item.get("end")
        if cut is None or en_l is None:
            continue
        ov = min(en, en_l + 0.7) - max(st, cut)
        if ov > best_ov:
            best_ov = ov
            best_txt = item["text"]
    return best_txt


def _normalize_legacy_list_shots(
    raw_shots: List[Any],
    payload: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Convert early My_song list-style shots `[start, scene_id, fx, fy, zoom]` into shot dicts."""
    images = payload.get("images") if isinstance(payload.get("images"), list) else []
    total_dur = None
    for dk in ("duration", "seconds", "duration_seconds"):
        if payload.get(dk) is not None:
            try:
                total_dur = float(payload[dk])
                break
            except (TypeError, ValueError):
                pass
    parsed: List[Dict[str, Any]] = []
    for i, item in enumerate(raw_shots):
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        try:
            st = float(item[0])
            sc = int(item[1])
        except (TypeError, ValueError):
            continue
        sh: Dict[str, Any] = {"index": i, "id": sc, "scene": sc, "start": st}
        if len(item) >= 4:
            try:
                sh["focus_xy"] = [float(item[2]), float(item[3])]
            except (TypeError, ValueError):
                pass
        if 1 <= sc <= len(images) and isinstance(images[sc - 1], str):
            sh["name"] = images[sc - 1]
        parsed.append(sh)
    for i, sh in enumerate(parsed):
        if i + 1 < len(parsed):
            sh["end"] = parsed[i + 1]["start"]
        elif total_dur is not None and total_dur > sh["start"]:
            sh["end"] = total_dur
        else:
            sh["end"] = round(sh["start"] + 6.0, 3)
    return parsed


def _normalize_shot(
    raw: Dict[str, Any],
    idx: int,
    cand_dirs: List[Path],
    *,
    next_start: Optional[float] = None,
    total_dur: Optional[float] = None,
    top_lyrics: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[Dict[str, Any], Optional[Path]]:
    out: Dict[str, Any] = {
        "index": int(raw.get("index", idx)),
        "scene": int(raw.get("scene", raw.get("id", idx + 1))),
    }
    if "effects" in raw:
        out["effects"] = shot_effects.validate(raw["effects"], f"第 {idx+1} 段 effects")
    if raw.get("prompt"):
        out["prompt"] = str(raw["prompt"]).strip()
    if raw.get("negative"):
        out["negative"] = str(raw["negative"]).strip()
    if raw.get("seed") is not None:
        try:
            out["seed"] = int(raw["seed"]) & 0x7FFFFFFF
        except (TypeError, ValueError):
            pass
    if raw.get("people") in ("", "away", "none", "small"):
        out["people"] = str(raw["people"])
    if raw.get("look_style") in ("", "cinema_real", "cinema_film", "cinema_ancient"):
        out["look_style"] = str(raw["look_style"])

    # Photo path: supports direct absolute path, relative filename, My_song `name`/`photo`/`file`, or legacy prefix
    raw_photo = str(raw.get("photo") or raw.get("photo_path") or "").strip()
    raw_name = str(raw.get("name") or raw.get("file") or raw.get("image") or raw.get("orig_name") or "").strip()
    orig_name = raw_name or (Path(raw_photo).name if raw_photo else "")
    if orig_name:
        out["orig_name"] = orig_name

    resolved_photo, resolved_dir = _resolve_photo_in_dirs(
        raw_photo or raw_name,
        cand_dirs,
        scene_num=out["scene"],
    )
    if resolved_photo:
        out["photo"] = resolved_photo

    # Timing: supports (`start`, `end`) as well as `time`-only (殘缺的溫柔)
    st_raw = raw.get("start") if raw.get("start") is not None else raw.get("time")
    en_raw = raw.get("end")
    st_v: Optional[float] = None
    en_v: Optional[float] = None
    if st_raw is not None:
        try:
            st_v = float(st_raw)
        except (TypeError, ValueError):
            st_v = None
    if en_raw is not None:
        try:
            en_v = float(en_raw)
        except (TypeError, ValueError):
            en_v = None
    elif st_v is not None:
        if next_start is not None and next_start > st_v:
            en_v = next_start
        elif total_dur is not None and total_dur > st_v:
            en_v = total_dur
        else:
            en_v = st_v + 5.0
    if st_v is not None and en_v is not None and math.isfinite(st_v) and math.isfinite(en_v) and en_v > st_v:
        out["start"] = round(st_v, 3)
        out["end"] = round(en_v, 3)

    # Lyrics & section metadata across all My_song generations
    board = raw.get("board") if isinstance(raw.get("board"), dict) else {}
    cue = raw.get("cue") if isinstance(raw.get("cue"), dict) else {}
    raw_lyric = raw.get("lyric")
    lyric_int = raw_lyric if isinstance(raw_lyric, int) and not isinstance(raw_lyric, bool) else None
    lyric_str = raw_lyric if isinstance(raw_lyric, str) else ""

    lyric_txt = str(
        raw.get("text")
        or lyric_str
        or cue.get("text")
        or board.get("歌詞")
        or ""
    ).strip()
    if not lyric_txt and top_lyrics:
        lyric_txt = _match_top_lyric(out.get("start"), out.get("end"), lyric_int, top_lyrics)
    if lyric_txt:
        out["lyric"] = lyric_txt

    if "char_times" in raw:
        times = raw["char_times"]
        count = sum(core._sig_char(c) for c in lyric_txt)
        if (raw.get("type") != "lyric" or not count or "start" not in out
                or not isinstance(times, list) or len(times) != count
                or any(type(t) not in (int, float) or not out["start"] <= t < out["end"] for t in times)
                or any(a >= b for a, b in zip(times, times[1:]))):
            raise ValueError(f"第 {idx+1} 段 char_times 僅適用歌詞，請依 {count} 個有效字提供句內嚴格遞增的絕對秒數。")
        out["char_times"] = list(times)

    sec_parts = [
        raw.get("type"),
        raw.get("section"),
        raw.get("segment"),
        board.get("段落"),
        board.get("name"),
        raw.get("purpose"),
        raw.get("title"),
        orig_name,
    ]
    sec_txt = " ".join(str(x).strip() for x in sec_parts if x and str(x).strip()).strip()
    if sec_txt:
        out["section"] = sec_txt

    # Movement: supports `movement`, `camera`, `move` (2x3 or 2x4), `A`+`B` (莫問歸期/惜別的海岸), or `camera_intent`
    mv = _safe_movement(raw.get("movement") or raw.get("camera") or raw.get("move"))
    if mv is None and raw.get("A") is not None and raw.get("B") is not None:
        mv = _safe_movement([raw.get("A"), raw.get("B")])
    if mv:
        out["movement"] = mv
    elif str(raw.get("camera_intent") or "") in _CAMERA_INTENT_MAP:
        out["movement"] = _CAMERA_INTENT_MAP[str(raw["camera_intent"])]
        out["camera_intent"] = str(raw["camera_intent"])

    # Focus / subject / secondary / light coordinates (supports sign2mv + all My_song keys)
    for dst_k, src_keys in (
        ("focus_xy", ("focus_xy", "subject", "focus")),
        ("second_xy", ("second_xy", "second")),
        ("other_xy", ("other_xy", "prop")),
        ("light_xy", ("light_xy", "keyLight", "lamp")),
    ):
        for sk in src_keys:
            xy = _safe_xy(raw.get(sk))
            if xy is not None:
                out[dst_k] = xy
                break

    if isinstance(raw.get("depth"), dict):
        if "subject" in raw["depth"]:
            out["focal_z"] = float(raw["depth"]["subject"])
        if "secondary" in raw["depth"]:
            out["other_z"] = float(raw["depth"]["secondary"])
    if raw.get("light_level") is None and raw.get("light") is not None:
        try:
            out["light_level"] = round(float(raw["light"]), 4)
        except (TypeError, ValueError):
            pass
    for fk in ("focal_z", "other_z", "warm", "light_level", "focus_range", "aperture", "boost", "waterline", "parallax_amp", "vignette"):
        if raw.get(fk) is not None:
            try:
                out[fk] = round(float(raw[fk]), 4)
            except (TypeError, ValueError):
                pass
    if raw.get("light_tone") in ("warm", "cool", "auto"):
        out["light_tone"] = str(raw["light_tone"])
    if raw.get("mood") in ("sad", "warm", "hopeful", "tense", "calm", "neutral"):
        out["mood"] = str(raw["mood"])
    if "face" in raw:
        out["face"] = bool(raw["face"])
    elif "actor" in raw:
        out["face"] = bool(raw["actor"])
    if "day_style" in raw:
        out["day_style"] = bool(raw["day_style"])
    if "micro_expr" in raw:
        out["micro_expr"] = bool(raw["micro_expr"])

    # Rack focus (dict, bool, string "hold"/"in"/"out" in 惜別的海岸, or 4-list [label, rev, on, off] in 情書)
    rack = raw.get("rack")
    if rack is None:
        fp = raw.get("focusPull")
        if isinstance(fp, dict):
            rack = fp
        elif isinstance(fp, (list, tuple)) and len(fp) >= 4:
            try:
                rack = {"reverse": bool(fp[1]), "on": float(fp[2]), "off": float(fp[3])}
            except (TypeError, ValueError):
                rack = None
    if rack is False or rack == "hold":
        out["rack"] = False
    elif isinstance(rack, str) and rack in ("in", "out"):
        out["rack"] = {"on": 0.20, "off": 0.70, "reverse": (rack == "out")}
    elif isinstance(rack, dict):
        out["rack"] = {
            "on": float(rack.get("on", 0.14)),
            "off": float(rack.get("off", 0.54)),
            "reverse": bool(rack.get("reverse", False)),
        }

    # Transition (string style, legacy int, or dict with style/duration/strength/softness)
    tr = raw.get("transition")
    if isinstance(tr, int) and not isinstance(tr, bool):
        out["transition"] = _MY_SONG_TRANS.get(tr, "fade")
    elif tr is not None and tr != "":
        try:
            tr_spec = core.normalize_transition_spec(tr, strict=True)
        except ValueError as exc:
            raise ValueError(f"第 {idx + 1} 段 transition 欄位無效：{exc}") from None
        if tr_spec:
            if set(tr_spec.keys()) == {"style"}:
                out["transition"] = tr_spec["style"]
            else:
                out["transition"] = tr_spec

    # Dual-screen independent-motion echo overlay
    ev = raw.get("echo")
    if isinstance(ev, dict):
        e_out: Dict[str, Any] = {}
        if ev.get("donor_idx") is not None:
            e_out["donor_idx"] = int(ev["donor_idx"])
        elif ev.get("photo") is not None and isinstance(ev["photo"], int):
            e_out["donor_idx"] = max(0, int(ev["photo"]) - 1)
        ep_ref = ""
        if ev.get("photo_path") or (isinstance(ev.get("photo"), str) and ev["photo"]):
            ep_ref = str(ev.get("photo_path") or ev["photo"])
        elif ev.get("name"):
            ep_ref = str(ev["name"])
        if ep_ref:
            ep_resolved, _ = _resolve_photo_in_dirs(ep_ref, cand_dirs)
            e_out["photo_path"] = ep_resolved or ep_ref
        # Relative or absolute echo timing
        if ev.get("start_rel") is not None:
            e_out["start_rel"] = float(ev["start_rel"])
        elif ev.get("start") is not None and out.get("start") is not None:
            e_out["start_rel"] = max(0.0, float(ev["start"]) - float(out["start"]))
        else:
            e_out["start_rel"] = 0.70
        if ev.get("end_rel") is not None:
            e_out["end_rel"] = float(ev["end_rel"])
        elif ev.get("end") is not None and out.get("start") is not None:
            e_out["end_rel"] = max(e_out["start_rel"] + 1.0, float(ev["end"]) - float(out["start"]))
        e_out["fade"] = float(ev.get("fade", 0.72))
        e_out["side"] = float(ev.get("side", -1.0))
        e_out["seam"] = float(ev.get("seam", 0.46 if e_out["side"] < 0 else 0.54))
        e_out["feather"] = float(ev.get("feather", 0.14))
        e_out["alpha"] = float(ev.get("alpha", 0.96))
        e_out["memory"] = float(ev.get("memory", 0.68))
        if isinstance(ev.get("camera"), list) and len(ev["camera"]) == 2:
            e_out["camera"] = [[float(x) for x in ev["camera"][0][:3]], [float(x) for x in ev["camera"][1][:3]]]
        if _safe_xy(ev.get("focus")):
            e_out["focus"] = _safe_xy(ev.get("focus"))
        out["echo"] = e_out

    return out, resolved_dir


def _attach_top_level_echoes(shots: List[Dict[str, Any]], payload: Dict[str, Any]) -> None:
    """Attach top-level `echoes` lists (莫問歸期 / 惜別的海岸 format) onto covering shots."""
    raw_echoes = payload.get("echoes")
    if not isinstance(raw_echoes, list) or not raw_echoes:
        return
    for item in raw_echoes:
        if not isinstance(item, (list, tuple)) or len(item) < 5:
            continue
        try:
            e_st = float(item[0])
            e_en = float(item[1])
            donor_1 = int(item[2])
            fa = _safe_xy(item[3]) or [0.5, 0.4]
            fb = _safe_xy(item[4]) or fa
        except (TypeError, ValueError):
            continue
        mid = 0.5 * (e_st + e_en)
        host = next(
            (s for s in shots if "start" in s and "end" in s and s["start"] <= mid <= s["end"]),
            None,
        )
        if host is None or "echo" in host:
            continue
        side = -1.0 if fa[0] < 0.5 else 1.0
        st_rel = max(0.0, e_st - float(host["start"]))
        en_rel = max(st_rel + 0.8, e_en - float(host["start"]))
        host["echo"] = {
            "donor_idx": max(0, donor_1 - 1),
            "start_rel": round(st_rel, 3),
            "end_rel": round(en_rel, 3),
            "fade": 0.65,
            "side": side,
            "seam": 0.46 if side < 0 else 0.54,
            "feather": 0.14,
            "alpha": 0.94,
            "memory": 0.65,
            "camera": [[fa[0], fa[1], 1.06], [fb[0], fb[1], 1.14]],
            "focus": fa,
        }


def normalize_director_payload(
    payload: Dict[str, Any],
    source_dir: Optional[str] = None,
    *,
    fallback_title: str = "",
    sync_timeline: bool = True,
) -> Dict[str, Any]:
    """Validate and normalize sign2mv.director.v1 or any generation of My_song edit*.json."""
    if not isinstance(payload, dict):
        raise ValueError("director.json 必須是 JSON 物件")
    raw_shots = payload.get("shots")
    if not isinstance(raw_shots, list) or not raw_shots:
        raise ValueError("director.json 缺少有效的 shots 陣列")

    if all(isinstance(x, (list, tuple)) for x in raw_shots):
        dict_shots = _normalize_legacy_list_shots(raw_shots, payload)
    else:
        dict_shots = [s for s in raw_shots if isinstance(s, dict)]
    if not dict_shots:
        raise ValueError("director.json 的 shots 內沒有有效鏡頭設定")
    if len(dict_shots) != len(raw_shots):
        raise ValueError("shots 中有無法辨識的鏡頭，請逐項核對。")

    # Check explicit v1 fields before the legacy adapter can infer a missing
    # end, assign a photo by number or silently drop a malformed interval.
    v1 = payload.get("schema") == DIRECTOR_SCHEMA
    external = payload.get("mode") == "external"
    has_clock = any(any(key in sh for key in ("start", "time", "end")) for sh in dict_shots)
    for n, sh in enumerate(dict_shots, 1):
        scene = sh.get("scene", sh.get("id", n))
        if (not str(scene).isdecimal() or not 1 <= int(scene) <= core.MAX_SCENES
                or (v1 and type(sh.get("scene")) is not int)):
            raise ValueError(f"第 {n} 段的 scene 必須是 1 到 {core.MAX_SCENES} 的整數。")
        if v1 and external and not str(sh.get("photo") or sh.get("orig_name") or "").strip():
            raise ValueError(f"第 {n} 段（scene {scene}）缺少 photo，請填寫實際圖檔名。")
        if sync_timeline and v1 and (has_clock or external):
            if any(type(sh.get(key)) not in (float, int) for key in ("start", "end")):
                raise ValueError(f"第 {n} 段需要以秒數填寫 start 和 end。")
            if sh.get("type") == "lyric" and not str(sh.get("text") or "").strip():
                raise ValueError(f"第 {n} 段標為 lyric，請填入歌詞 text，或改用器樂段落。")
            if sh.get("type") in ("intro", "interlude", "outro") and str(sh.get("text") or "").strip():
                raise ValueError(f"第 {n} 段標為器樂，請將 text 留空或改為 lyric。")

    cand_dirs = _build_candidate_dirs(payload, source_dir=source_dir, fallback_title=fallback_title)
    top_lyrics = _parse_top_lyrics(payload)
    total_dur: Optional[float] = None
    for dk in ("seconds", "duration", "duration_seconds"):
        if payload.get(dk) is not None:
            try:
                total_dur = float(payload[dk])
                break
            except (TypeError, ValueError):
                pass

    # Pre-extract start/time values so time-only formats can infer shot end times
    starts: List[Optional[float]] = []
    for s in dict_shots:
        sv = s.get("start") if s.get("start") is not None else s.get("time")
        try:
            starts.append(float(sv) if sv is not None else None)
        except (TypeError, ValueError):
            starts.append(None)

    shots: List[Dict[str, Any]] = []
    matched_dir: Optional[Path] = None
    for i, s in enumerate(dict_shots):
        nxt = starts[i + 1] if i + 1 < len(starts) else None
        norm_s, rdir = _normalize_shot(
            s, i, cand_dirs,
            next_start=nxt,
            total_dur=total_dur,
            top_lyrics=top_lyrics,
        )
        if sync_timeline and has_clock and "end" not in norm_s:
            raise ValueError(f"第 {i+1} 段時間無效，請確認 start 和 end，結束必須晚於開始。")
        if rdir is not None and matched_dir is None:
            matched_dir = rdir
        shots.append(norm_s)

    # Early My_song files only record the in-points. Their last 5/6 second
    # fallback is provisional until the actual master can be measured.
    if not v1 and has_clock and total_dur is None and (
            isinstance(raw_shots[-1], (list, tuple)) or raw_shots[-1].get("end") is None):
        shots[-1]["end_inferred"] = True

    _attach_top_level_echoes(shots, payload)

    has_prompts = any(s.get("prompt") for s in shots)
    has_photos = any(s.get("photo") for s in shots)
    mode = str(payload.get("mode") or ("hybrid" if (has_prompts and has_photos) else ("external" if has_photos else "prompt")))

    cin = payload.get("cinema") if isinstance(payload.get("cinema"), dict) else {}
    cin_clean: Dict[str, Any] = {}
    for k in (
        "cinema_mode", "cinema_preset", "cinema_rack_focus", "cinema_scene_focus", "cinema_light",
        "cinema_parallax", "cinema_dual_echo", "cinema_mood_auto",
        "cinema_micro_expr", "cinema_micro_strength",
    ):
        if k in cin:
            cin_clean[k] = cin[k]
    if "cinema_mode" not in cin_clean and ("renderer" in payload or "shots" in payload):
        cin_clean["cinema_mode"] = True
    if "face_animation" in payload and "cinema_micro_expr" not in cin_clean:
        cin_clean["cinema_micro_expr"] = bool(payload["face_animation"])

    resolved_dir_str = str(matched_dir or (cand_dirs[0] if cand_dirs else ""))
    expected_photos = len({s["scene"] for s in shots if s.get("photo") or s.get("orig_name")})
    # Legacy list-style My_song JSONs without `images` still expect one photo per scene.
    if expected_photos == 0 and not has_prompts and any(isinstance(x, (list, tuple)) for x in raw_shots):
        expected_photos = len({s["scene"] for s in shots})

    credits_clean = _parse_credits(payload)
    raw_audio_obj = payload.get("audio") or payload.get("master") or payload.get("source_audio") or ""
    if isinstance(raw_audio_obj, dict):
        raw_audio = str(raw_audio_obj.get("file") or raw_audio_obj.get("path") or raw_audio_obj.get("aac_path") or "").strip()
    else:
        raw_audio = str(raw_audio_obj or "").strip()
    resolved_audio = _resolve_audio_in_dirs(raw_audio, ([matched_dir] if matched_dir else []) + cand_dirs)

    return {
        "schema": DIRECTOR_SCHEMA,
        "mode": mode,
        "title": str(payload.get("title") or payload.get("song") or fallback_title or ""),
        "audio": resolved_audio,
        "audio_name": Path(raw_audio).name if raw_audio else "",
        "credits": credits_clean,
        "ai_style": str(payload.get("ai_style") or "cinema_real"),
        "tone": str(payload.get("tone") or "fresh"),
        "cinema": cin_clean,
        "shots": shots,
        "prompt_count": sum(1 for s in shots if s.get("prompt")),
        "photo_count": sum(1 for s in shots if s.get("photo")),
        "expected_photo_count": expected_photos,
        "resolved_source_dir": resolved_dir_str,
    }


_INST_LABELS = frozenset({
    "前奏", "間奏", "尾奏", "intro", "interlude", "outro", "solo",
    "（前奏）", "（間奏）", "（尾奏）", "(前奏)", "(間奏)", "(尾奏)",
    "[前奏]", "[間奏]", "[尾奏]", "【前奏】", "【間奏】", "【尾奏】",
})


def _shot_segment_type(sh: Dict[str, Any], idx: int, total: int) -> Tuple[str, str]:
    lyric = str(sh.get("lyric") or "").strip()
    # Some legacy scripts carry the last sung line through the instrumental.
    # The first section token is the declared role, later tokens include filenames.
    role = str(sh.get("type") or sh.get("section") or "").strip().lower().split()
    role = role[0] if role else ""
    if role in ("intro", "前奏"):
        return ("intro" if idx == 0 else "interlude"), "～ 前奏 ～"
    if role in ("outro", "尾奏", "片尾"):
        return ("outro" if idx == total-1 else "interlude"), "～ 尾奏 ～"
    if role in ("interlude", "solo") or re.fullmatch(r"(?:第[一二三四五六七八九十\d]+[段次遍]?)?間奏(?:[上下]半(?:段)?|[一二三四\d]+)?", role):
        return "interlude", "～ 間奏 ～"
    if lyric and not lyric.startswith(("～", "~")) and lyric.lower() not in _INST_LABELS:
        return "lyric", lyric
    sec = f"{lyric} {sh.get('section') or ''}".lower()
    if idx == 0:
        return "intro", "～ 前奏 ～"
    if idx == total - 1:
        return "outro", "～ 尾奏 ～"
    # Keep intermediate instrumental shots as "interlude" so each gets its own scene slot
    if "前奏" in sec or "intro" in sec:
        return "interlude", "～ 前奏 ～"
    if "尾奏" in sec or "outro" in sec:
        return "interlude", "～ 尾奏 ～"
    return "interlude", "～ 間奏 ～"


# Only storyboard-specific state travels with the photos. Song credits, audio,
# subtitle styling and output options are shared. Never nest previous snapshots.
_BOARD_FIELDS = (
    "timeline", "scene_count", "slots_follow_lines", "early_lead_sec",
    "early_lead_applied", "director_subtitle_lead", "tail_extend_sec", "style_theme", "intro_desc",
    "director_plan", "cards", "photo_motion", "storyboard_alt", "whisper_lead_only",
    *(key for key in cinema.defaults() if key.startswith("cinema_")),
)


def _copy_cuts(timeline):
    """Carry timing to another board without transferring the physical photo's effects."""
    rows = copy.deepcopy(timeline)
    for row in rows:
        row.pop("fx_manual", None)
        row.pop("fx_print", None)
        row.pop("transition", None)
    return rows


def switch_board(proj: Dict[str, Any], target: str) -> bool:
    """Swap the active and parked boards in memory. Persist once after import."""
    if target not in ("simple", "director"):
        raise ValueError("未知的分鏡模式")
    if bool(proj.get("director_plan")) == (target == "director"):
        return False
    current = {k: proj[k] for k in _BOARD_FIELDS if k in proj}
    if proj.get("audio_file"):
        current["audio_file"] = core._rel_audio(proj["song_id"], proj["audio_file"])
        current["audio_duration"] = proj.get("audio_duration", 0)
    other = proj.get("storyboard_other")
    if not isinstance(other, dict) or (target == "simple" and not other.get("timeline")):
        # First switch. Carry the song cues, never the other board's photo IDs,
        # focus plan, director locks or per-image options.
        other = {"timeline": _copy_cuts(current.get("timeline", [])),
                 "storyboard_alt": not current.get("storyboard_alt", False)}
        if target == "simple":
            n = 0
            for seg in other["timeline"]:
                if seg.get("type", "lyric") == "lyric":
                    n += 1
                seg["scene"] = max(1, min(n, core.MAX_SCENES))
                seg.pop("locked", None)
                seg.pop("manual_scene", None)
            other.update(scene_count=min(n, core.MAX_SCENES), slots_follow_lines=True,
                         cinema_mode=False, early_lead_sec=0., early_lead_applied=0.)
        else:
            other["scene_count"] = current.get("scene_count", 0)
    for key in _BOARD_FIELDS:
        proj.pop(key, None)
        if key in other:
            proj[key] = other[key]
    proj["storyboard_other"] = current
    core._resolve(proj)
    # First use inherits the selected audio. Restore a parked board's master
    # with its timing if the director imported a different recording.
    if other.get("audio_file"):
        restored = core._abs_audio(proj["song_id"], other["audio_file"])
        if os.path.isfile(restored):
            proj["audio_file"] = restored
            proj["audio_duration"] = other.get("audio_duration", 0)
    return True


def _shot_has_usable_photo(proj: Dict[str, Any], sh: Dict[str, Any], scene: int, import_external_photos: bool) -> bool:
    if import_external_photos:
        src = str(sh.get("photo") or "").strip()
        if src and os.path.isfile(src):
            return True
    illust_dir = str(proj.get("illust_dir") or "")
    return bool(illust_dir and core.resolve_scene_image_path(illust_dir, scene))


def sync_shot_timeline(proj: Dict[str, Any], *, master_duration: float = 0.0, import_external_photos: bool = True) -> int:
    """Use the script clock exactly once. Never renumber by lyric position."""
    shots = (proj.get("director_plan") or {}).get("shots") or []
    if not any("start" in sh or "end" in sh for sh in shots):
        return 0
    old = proj.get("timeline") or []
    timeline = []
    previous_end = 0.0
    for idx, sh in enumerate(shots):
        scene = int(sh.get("scene", idx+1))
        if not 1 <= scene <= core.MAX_SCENES:
            raise ValueError(f"第 {idx+1} 段的 scene 必須在 1 到 {core.MAX_SCENES} 之間。")
        try:
            start, end = float(sh["start"]), float(sh["end"])
        except (KeyError, ValueError, TypeError, OverflowError):
            raise ValueError(f"第 {idx+1} 段需要以秒數填寫 start 和 end。") from None
        if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end):
            raise ValueError(f"第 {idx+1} 段時間無效，需符合 0 ≤ start < end。")
        if idx == 0 and start != 0:
            raise ValueError(f"第 1 段從 {start:.3f} 秒開始，請從 0 秒起涵蓋完整音軌。")
        # Compare the millisecond clock used by the importer. Never stretch
        # a hold, shift a lyric or infer a new cut to hide a discontinuity.
        delta = round(start, 3) - round(previous_end, 3)
        if delta:
            issue = "空隙" if delta > 0 else "重疊"
            raise ValueError(f"第 {idx} 段結束於 {previous_end:.3f} 秒，第 {idx+1} 段從 {start:.3f} 秒開始，"
                             f"有 {abs(delta):.3f} 秒{issue}。請核對分段時間，連續畫面可以沿用同一張圖。")
        previous_end = end
        tp, text = _shot_segment_type(sh, idx, len(shots))
        seg = {"scene": scene, "start": start, "end": end,
               "type": tp, "text": text, "locked": True}
        if tp in ("intro", "outro"):
            previous = next((s for s in old if s.get("type") == tp), {})
            if tp == "intro":
                default_display = "photo_text"
            else:
                default_display = "photo_text" if _shot_has_usable_photo(proj, sh, scene, import_external_photos) else "card"
            same_seg = bool(previous) and (tp == "intro" or int(previous.get("scene", -1)) == scene)
            prev_disp = previous.get("display")
            if same_seg and previous.get("display_user") and prev_disp in ("card", "photo_text"):
                seg["display"] = prev_disp
                seg["display_user"] = True
            elif same_seg and tp == "intro" and prev_disp == "card":
                seg["display"] = "card"
            elif same_seg and tp == "outro" and prev_disp == "photo_text":
                seg["display"] = "photo_text"
            else:
                seg["display"] = default_display
            if previous.get("custom_text"):
                seg.update(custom_text=True, text=previous.get("text", text))
        timeline.append(seg)
    # Allow codec padding at the tail only. Internal cuts must still meet.
    if master_duration > 0 and round(abs(previous_end - master_duration), 3) > 0.100:
        raise ValueError(f"劇本結束於 {previous_end:.3f} 秒，音軌長 {master_duration:.3f} 秒。"
                         "請確認音軌版本與最後一段的 end。")
    core.normalize_instrumental_fields(timeline)
    proj.update(timeline=timeline, early_lead_applied=0., early_lead_sec=0.,
                scene_count=max(s["scene"] for s in timeline), slots_follow_lines=False)
    return len(timeline)


def reconcile_scenes(proj: Dict[str, Any]) -> int:
    """Undo a lyric-only counter replacing the director's scene IDs.

    Require a complete ordered lyric match and the signature of automatic
    numbering. Never change cuts, partial matches, or hand-selected photos.
    """
    plan = proj.get("director_plan")
    if not isinstance(plan, dict) or plan.get("sync_timeline") is False:
        return 0
    shots = plan.get("shots") or []
    tl = proj.get("timeline") or []
    if not shots or not tl or any(s.get("manual_scene") or s.get("user") for s in tl):
        return 0
    if any(not isinstance(s, dict) or not str(s.get("scene", "")).isdigit() for s in [*tl, *shots]):
        return 0
    roles = [_shot_segment_type(sh, i, len(shots)) for i, sh in enumerate(shots)]
    lines = [s for s in tl if s.get("type", "lyric") == "lyric"]
    cues = [(sh, text) for sh, (tp, text) in zip(shots, roles) if tp == "lyric"]
    if not lines or len(lines) != len(cues):
        return 0
    # Intro + first lyric using scene 1 is valid when the director wants it.
    if tl[0].get("type") != "intro" or roles[0][0] != "intro":
        return 0
    if int(tl[0].get("scene", 0)) != 1 or int(shots[0].get("scene", 0)) != 1:
        return 0
    if int(cues[0][0].get("scene", 0)) == 1:
        return 0
    if any(int(s.get("scene", 0)) != n for n, s in enumerate(lines, 1)):
        return 0
    def key(text):
        return re.sub(r"[^\w]", "", str(text)).casefold()

    changes = []
    for seg, (cue, text) in zip(lines, cues):
        if not key(text) or key(text) != key(seg.get("text", "")):
            return 0
        changes.append((seg, int(cue.get("scene", 0))))
    if tl[-1].get("type") == roles[-1][0] == "outro" and tl[-1].get("scene") == lines[-1].get("scene"):
        changes.append((tl[-1], int(shots[-1].get("scene", 0))))
    if any(not 1 <= sc <= core.MAX_SCENES for _, sc in changes):
        return 0
    changed = sum(s.get("scene") != sc for s, sc in changes)
    for s, sc in changes:
        s["scene"] = sc
    return changed


def _retry_win_io(fn, retries: int = 8):
    """Retry transient Windows/OneDrive file-lock errors (WinError 5/32/33)."""
    import time
    for attempt in range(retries):
        try:
            return fn()
        except OSError as exc:
            if getattr(exc, "winerror", None) not in (5, 32, 33) or attempt == retries - 1:
                raise
            time.sleep(min(0.3, 0.02 * (2 ** attempt)))


def _copy_photo_fast(src: str, dst: str) -> None:
    """Copy a 1920x1080 RGB PNG losslessly via shutil.copy2; convert/resize with fast PNG level=1 otherwise."""
    if os.path.abspath(src) == os.path.abspath(dst):
        return
    if src.lower().endswith(".png"):
        try:
            with Image.open(src) as im:
                if im.size == (core.FRAME_W, core.FRAME_H) and im.mode == "RGB":
                    pass
                else:
                    rgb = im.convert("RGB")
                    if rgb.size != (core.FRAME_W, core.FRAME_H):
                        rgb = rgb.resize((core.FRAME_W, core.FRAME_H), Image.Resampling.LANCZOS)
                    _retry_win_io(lambda: rgb.save(dst, format="PNG", compress_level=1))
                    return
            _retry_win_io(lambda: shutil.copy2(src, dst))
            return
        except OSError:
            pass
    with Image.open(src) as im:
        rgb = im.convert("RGB")
        if rgb.size != (core.FRAME_W, core.FRAME_H):
            rgb = rgb.resize((core.FRAME_W, core.FRAME_H), Image.Resampling.LANCZOS)
        _retry_win_io(lambda: rgb.save(dst, format="PNG", compress_level=1))


def _src_sig(src: str) -> List[int]:
    st = os.stat(src)
    return [st.st_size, st.st_mtime_ns]


def _put_photos(illust_dir: str, jobs: List[Tuple[str, str]]) -> None:
    """Copy pictures (source, scene file) into the project. Each is made beside its place under another name and
    put on the project's list of photos first: a page or a render that looks at the folder meanwhile never sees
    half a picture, and never takes one for a stranger's file and moves it out of the way."""
    made = [(src, dst, f"{dst}.{secrets.token_hex(3)}.part") for src, dst in jobs]
    try:
        if len(made) > 2:
            with ThreadPoolExecutor(max_workers=min(6, os.cpu_count() or 4)) as pool:
                list(pool.map(lambda j: _copy_photo_fast(j[0], j[2]), made))
        else:
            for src, _dst, part in made:
                _copy_photo_fast(src, part)
        if made:
            core.accept_photos(illust_dir, [part for _s, _d, part in made])
        for _src, dst, part in made:
            core.atomic_replace(part, dst)
    finally:
        for _src, _dst, part in made:
            with suppress(OSError):
                os.unlink(part)


def _clear_stale_minimalist_inst_cards(illust_dir: str) -> None:
    """Remove generated minimalist inst_*.png cards when external director photos replace the storyboard.

    Only removes files whose fingerprint is recorded in cards.json as a non-AI generated card,
    never touching user-uploaded custom instrumental photos.
    """
    if not illust_dir or not os.path.isdir(illust_dir):
        return
    rec = cards.read_record(illust_dir)
    known = rec.get("cards") if isinstance(rec, dict) else None
    if not isinstance(known, dict) or not known:
        return
    for fn in list(os.listdir(illust_dir)):
        if not re.fullmatch(r"inst_(?:intro|outro|interlude_[0-9a-f]{6})\.png", fn):
            continue
        fp = os.path.join(illust_dir, fn)
        pr = core._photo_print(fp) or ""
        info = known.get(pr)
        if isinstance(info, dict) and str(info.get("style") or "") != "ai":
            try:
                os.remove(fp)
            except OSError:
                pass


def _check_director_photos(plan: Dict[str, Any], import_photos: bool) -> None:
    """One image per scene slot, with arbitrary holds, returns and repeated files."""
    slots: Dict[int, Tuple[int, str]] = {}
    checked = set()
    missing = []
    for n, sh in enumerate(plan["shots"], 1):
        scene = int(sh.get("scene", n))
        src = sh.get("photo")
        name = sh.get("orig_name") or (os.path.basename(src) if src else "")
        if not name and plan.get("mode") != "external":
            continue
        key = os.path.normcase(os.path.abspath(src)) if src else os.path.normcase(name)
        if import_photos and (not src or not os.path.isfile(src)):
            missing.append(f"第 {n} 段（scene {scene}）{name or '缺少 photo'}")
            continue
        prev, original = slots.setdefault(scene, (n, key))
        if key != original:
            raise ValueError(f"第 {prev}、{n} 段的 scene {scene} 指向不同圖片，"
                             "請為不同圖片分配不同的 scene，或指定同一檔案。")
        if import_photos and key not in checked:
            try:
                with Image.open(src) as image:
                    image.load()
            except (OSError, ValueError, Image.DecompressionBombError) as exc:
                raise ValueError(f"第 {n} 段圖片無法讀取，請檢查 {name}。") from exc
            checked.add(key)
    if missing:
        examples = "、".join(missing[:3])
        raise ValueError(f"有 {len(missing)} 段找不到分鏡圖，請核對資料夾及檔名。{examples}")


def apply_director_plan(
    proj: Dict[str, Any],
    plan: Dict[str, Any],
    *,
    import_external_photos: bool = True,
    sync_timeline: bool = True,
    import_credits: bool = True,
    import_audio: bool = True,
) -> Dict[str, Any]:
    """Attach a normalized director plan onto `proj`, registering any referenced local photos safely,
    optionally syncing timed shots into `proj['timeline']`, and importing credits & master audio."""
    shots = plan["shots"]

    # Second-chance sibling folder resolution using project title (for legacy edit.json with no title)
    if (import_external_photos and not plan.get("resolved_source_dir")
            and plan.get("photo_count", 0) == 0 and plan.get("expected_photo_count", 0) > 0):
        proj_title = str(proj.get("title") or "").strip()
        if proj_title:
            fb_dirs = _build_candidate_dirs({"title": proj_title}, fallback_title=proj_title)
            matched_dir: Optional[Path] = None
            for sh in shots:
                if sh.get("photo"):
                    continue
                ref = str(sh.get("orig_name") or "")
                rp, rd = _resolve_photo_in_dirs(ref, fb_dirs, scene_num=sh.get("scene"))
                if rp:
                    sh["photo"] = rp
                    if rd is not None and matched_dir is None:
                        matched_dir = rd
            new_cnt = sum(1 for s in shots if s.get("photo"))
            if new_cnt > 0:
                plan["photo_count"] = new_cnt
                plan["mode"] = "hybrid" if plan.get("prompt_count", 0) > 0 else "external"
                if matched_dir is not None:
                    plan["resolved_source_dir"] = str(matched_dir)
            if not plan.get("audio") and plan.get("audio_name"):
                plan["audio"] = _resolve_audio_in_dirs(plan["audio_name"], fb_dirs)

    # When sync is off (or the script has no clock), keep the CURRENT cuts
    # even if the other board has its own previously saved timeline.
    # Stage the board swap in memory. Validate against the selected board's
    # actual master before replacing any timeline, audio or registered image.
    original_proj = proj
    proj = proj.copy()
    timed = sync_timeline and all("start" in sh and "end" in sh for sh in shots)
    keep = {k: copy.deepcopy(proj[k]) for k in ("timeline", "early_lead_sec", "early_lead_applied",
            "slots_follow_lines", "scene_count", "tail_extend_sec") if k in proj}
    if not proj.get("director_plan") and proj.get("slug") and (
            proj.get("storyboard_other") is not None or proj.get("timeline")
            or core.count_existing_scene_images(proj.get("illust_dir", ""))):
        switch_board(proj, "director")
        if not timed:
            if "timeline" in keep:
                keep["timeline"] = _copy_cuts(keep["timeline"])
            proj.update(keep)
    plan["sync_timeline"] = bool(timed)
    proj["director_plan"] = plan
    proj.setdefault("director_subtitle_lead", lyric_style.SUBTITLE_LEAD_DEFAULT)
    src_audio = str(plan.get("audio") or "").strip()
    ext = os.path.splitext(src_audio)[1].lower()
    use_master = bool(import_audio and src_audio and os.path.isfile(src_audio) and proj.get("slug")
                      and ext in _AUDIO_EXTS)
    master = src_audio if use_master else proj.get("audio_file")
    probe = core.probe_media_file(str(master)) if master and (timed or use_master) else {}
    duration = float(probe.get("duration") or 0)
    if use_master and not probe.get("audio_codec"):
        raise ValueError(f"無法讀取指定音軌，請確認 {os.path.basename(src_audio)}。")
    if timed and duration > 0 and shots[-1].pop("end_inferred", False):
        shots[-1]["end"] = duration
    timeline_synced = sync_shot_timeline(proj, master_duration=duration, import_external_photos=import_external_photos) if sync_timeline else 0
    _check_director_photos(plan, import_external_photos)
    cin = plan.get("cinema") or {}
    for k, v in cin.items():
        proj[k] = v
    cinema.normalize(proj)

    # Apply credits into SIGN2MV project metadata when present
    credits_applied = 0
    if import_credits and isinstance(plan.get("credits"), dict):
        for ck in ("lyricist", "composer", "arranger", "original_singer", "cover_singer", "studio"):
            val = str(plan["credits"].get(ck) or "").strip()
            if val:
                proj[ck] = val
                credits_applied += 1

    # Import master audio into <project>/audio/ when present and playable
    audio_imported = ""
    if use_master:
        try:
            out_dir = Path(proj["illust_dir"]).parent / "audio"
            out_dir.mkdir(parents=True, exist_ok=True)
            out_name = f"{core.safe_file_title(proj.get('title', ''), proj.get('name', 'song'))}_master{ext}"
            out_path = out_dir / out_name
            if os.path.abspath(src_audio) != os.path.abspath(str(out_path)):
                need_copy = True
                if out_path.is_file():
                    st_s, st_d = os.stat(src_audio), os.stat(out_path)
                    need_copy = (st_s.st_size, st_s.st_mtime_ns) != (st_d.st_size, st_d.st_mtime_ns)
                if need_copy:
                    shutil.copy2(src_audio, out_path)
            proj["audio_file"] = str(out_path)
            proj["audio_duration"] = duration
            audio_imported = os.path.basename(src_audio)
        except OSError as exc:
            raise ValueError(f"無法匯入音軌 {os.path.basename(src_audio)}，請確認檔案可讀寫。") from exc

    imported_photos = 0
    illust_dir = proj.get("illust_dir") or ""
    if import_external_photos and illust_dir:
        os.makedirs(illust_dir, exist_ok=True)
        copy_jobs: List[Tuple[str, str]] = []
        seen_dsts = set()
        for sh in shots:
            src = sh.get("photo")
            if not src or not os.path.isfile(src):
                continue
            sc = max(1, min(core.MAX_SCENES, int(sh.get("scene", sh.get("index", 0) + 1))))
            dst = os.path.join(illust_dir, f"scene_{sc:02d}.png")
            if dst in seen_dsts:
                continue
            seen_dsts.add(dst)
            copy_jobs.append((src, dst))
        _put_photos(illust_dir, [(s, d) for s, d in copy_jobs if os.path.abspath(s) != os.path.abspath(d)])
        if copy_jobs:
            imported_photos = len(copy_jobs)
        if imported_photos > 0:
            _clear_stale_minimalist_inst_cards(illust_dir)
            _bind_photos(proj)

    if not timeline_synced:
        proj["scene_count"] = min(core.MAX_SCENES, max(core.scene_count_of(proj),
                                  max(int(sh.get("scene", 1)) for sh in shots)))

    saved = core.save_project_dict(proj, new_storyboard=True)
    proj["storyboard_rev"] = saved["storyboard_rev"]
    original_proj.clear()
    original_proj.update(proj)
    return {
        "project": saved,
        "mode": plan["mode"],
        "shot_count": len(shots),
        "prompt_count": plan["prompt_count"],
        "imported_photos": imported_photos,
        "expected_photo_count": plan.get("expected_photo_count", 0),
        "resolved_source_dir": plan.get("resolved_source_dir", ""),
        "timeline_synced": timeline_synced,
        "credits_applied": credits_applied,
        "audio_imported": audio_imported,
    }


def build_director_template(proj: Dict[str, Any]) -> Dict[str, Any]:
    """Export a clean sign2mv.director.v1 JSON template matching the project's timeline."""
    tl = proj.get("timeline") or []
    # Minimal cards use scene slots for vocals and separate inst_* files for
    # instrumentals. A director script has only one scene namespace.
    ids = [int(s.get("scene", i+1)) for i, s in enumerate(tl)]
    if not proj.get("director_plan") and len(tl) <= core.MAX_SCENES:
        keys = [("inst", i) if s.get("type") in ("intro", "interlude", "solo", "outro")
                and not s.get("manual_scene") else ("scene", sc)
                for i, (s, sc) in enumerate(zip(tl, ids))]
        if len(set(keys)) > len(set(ids)):
            lookup = {key: i for i, key in enumerate(dict.fromkeys(keys), 1)}
            ids = [lookup[k] for k in keys]
    shots: List[Dict[str, Any]] = []
    for idx, seg in enumerate(tl):
        tp = str(seg.get("type") or "lyric")
        sc = ids[idx]
        txt = str(seg.get("text") or "").strip()
        if tp in ("intro", "interlude", "solo", "outro") or txt.startswith(("～", "~")):
            txt = ""
        shots.append({
            "scene": sc,
            "start": float(seg.get("start", 0.0)),
            "end": float(seg.get("end", 0.0)),
            "type": "interlude" if tp == "solo" else tp,
            "text": txt,
            "prompt": "",
        })
        artist = cinema.director_shot_override(proj, idx, seg)
        if artist.get("char_times") and tp == "lyric":
            from .subtitles import authored_times
            times = authored_times(artist, txt, shots[-1]["start"], shots[-1]["end"])
            if times:
                shots[-1]["char_times"] = list(times)
        if artist.get("effects"):
            shots[-1]["effects"] = copy.deepcopy(artist["effects"])
        merged_tr: Dict[str, Any] = {}
        d_tr = core.normalize_transition_spec(artist.get("transition"), strict=False) if artist.get("transition") is not None else None
        m_tr = core.normalize_transition_spec(seg.get("transition"), strict=False) if seg.get("transition") is not None else None
        if d_tr:
            merged_tr.update(d_tr)
        if m_tr:
            merged_tr.update(m_tr)
        if merged_tr:
            shots[-1]["transition"] = merged_tr["style"] if set(merged_tr.keys()) == {"style"} else merged_tr
    credits_out: Dict[str, str] = {}
    for ck in ("lyricist", "composer", "arranger", "original_singer", "cover_singer", "studio"):
        val = str(proj.get(ck) or "").strip()
        if val and val not in ("未知", "Unknown"):
            credits_out[ck] = val
    audio_name = os.path.basename(str(proj.get("audio_file") or "")) if proj.get("audio_file") else ""
    tpl: Dict[str, Any] = {
        "schema": DIRECTOR_SCHEMA,
        "title": str(proj.get("title") or ""),
        "mode": "prompt",
        "source_folder": "分鏡",
        "ai_style": "cinema_real",
        "tone": "fresh",
    }
    if audio_name:
        tpl["audio"] = audio_name
    if credits_out:
        tpl["credits"] = credits_out
    tpl["cinema"] = {
        "cinema_mode": True,
        "cinema_preset": str(proj.get("cinema_preset") or "cinematic"),
        "cinema_rack_focus": bool(proj.get("cinema_rack_focus", True)),
        "cinema_light": bool(proj.get("cinema_light", True)),
        "cinema_parallax": bool(proj.get("cinema_parallax", True)),
        "cinema_dual_echo": bool(proj.get("cinema_dual_echo", True)),
        "cinema_mood_auto": bool(proj.get("cinema_mood_auto", True)),
        "cinema_micro_expr": bool(proj.get("cinema_micro_expr", False)),
        "cinema_micro_strength": float(proj.get("cinema_micro_strength", 0.85)),
    }
    tpl["shots"] = shots
    return tpl


def build_director_ai_items(proj: Dict[str, Any], work_dir: Path) -> List[Dict[str, Any]]:
    """Build FLUX.2 klein 4B (card_sana.py) items directly from an imported director.json's shot prompts."""
    plan = proj.get("director_plan")
    if not isinstance(plan, dict) or not isinstance(plan.get("shots"), list):
        return []
    default_style = str(plan.get("ai_style") or "cinema_real")
    style_suffix = cardprompt.CINEMA_STYLES.get(default_style, cardprompt.STYLE)
    items: List[Dict[str, Any]] = []
    seen_scenes = set()
    for idx, sh in enumerate(plan["shots"]):
        prompt = str(sh.get("prompt") or "").strip()
        if not prompt:
            continue
        sc = max(1, min(core.MAX_SCENES, int(sh.get("scene", idx + 1))))
        if sc in seen_scenes:
            continue
        seen_scenes.add(sc)
        st_name = str(sh.get("look_style") or default_style)
        suffix = cardprompt.CINEMA_STYLES.get(st_name, style_suffix)
        full_prompt = prompt if ("35mm" in prompt.lower() or "film still" in prompt.lower() or "photograph" in prompt.lower()) else f"{prompt}, {suffix}"
        # Only suppress frontal faces when the director asks for it.
        people = str(sh.get("people") or "")
        neg = str(sh.get("negative") or "").strip()
        if not neg:
            neg = cardprompt.NEGATIVE + {
                "away": cardprompt.NEGATIVE_AWAY,
                "none": cardprompt.NEGATIVE_SCENERY,
                "small": cardprompt.NEGATIVE_SCENERY,
            }.get(people, "")
        # API slot IDs are unpadded. Only the corresponding PNG is zero-padded.
        slot = f"scene:{sc}"
        items.append({
            "slot": slot,
            "card": f"director:{idx}",
            "look": 0,
            "print": "",
            "redraw": True,
            "seed": int(sh.get("seed", 1000 + sc * 17)),
            "prompt": full_prompt,
            "negative": neg,
            "way": "klein",
            "people": people,
            "look_style": st_name,
            "follow": False,
            "out": str(work_dir / f"scene_{sc:02d}.png"),
        })
    return items


def _bind_photos(proj: Dict[str, Any]) -> None:
    """Record image identity so a later manual replacement cannot inherit its lens."""
    folder = proj["illust_dir"]
    for sh in proj["director_plan"]["shots"]:
        if sh.get("photo"):
            fp = os.path.join(folder, f"scene_{int(sh['scene']):02d}.png")
            sh["photo_print"] = core._photo_print(fp) or ""
            with suppress(OSError):
                sh["photo_sig"] = _src_sig(str(sh["photo"]))
    proj.pop("cards", None)


def resync_external_photos(
    proj: Dict[str, Any],
    source_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Incrementally re-copy modified or newly added external storyboard photos into <project>/scenes/
    without re-importing or overwriting the project's timeline or credits."""
    plan = proj.get("director_plan")
    if not isinstance(plan, dict) or not isinstance(plan.get("shots"), list) or not plan["shots"]:
        raise ValueError("目前尚未匯入任何導演劇本，無法熱同步外部照片")
    illust_dir = proj.get("illust_dir") or ""
    if not illust_dir:
        raise ValueError("專案尚未建立分鏡圖片目錄")
    os.makedirs(illust_dir, exist_ok=True)

    explicit_dir = (source_dir or "").strip()
    if explicit_dir and not os.path.isdir(explicit_dir):
        raise ValueError(f"找不到指定的圖庫資料夾：{explicit_dir}")

    if explicit_dir:
        base = Path(explicit_dir)
        cand_dirs: List[Path] = []
        seen_c: set[str] = set()
        for c in (base, base / "分鏡"):
            if c.is_dir():
                key = os.path.normcase(os.path.abspath(str(c)))
                if key not in seen_c:
                    seen_c.add(key)
                    cand_dirs.append(c)
        prefer_dirs = True
    else:
        hint_dir = str(plan.get("resolved_source_dir") or "").strip() or None
        cand_dirs = _build_candidate_dirs(
            {"title": plan.get("title") or proj.get("title") or "", "source_folder": "分鏡"},
            source_dir=hint_dir,
            fallback_title=str(proj.get("title") or ""),
        )
        prefer_dirs = False

    copy_jobs: List[Tuple[str, str]] = []
    unchanged = 0
    missing = 0
    seen_dsts = set()
    matched_dir: Optional[Path] = None

    for sh in plan["shots"]:
        if not isinstance(sh, dict):
            continue
        sc = max(1, min(core.MAX_SCENES, int(sh.get("scene", sh.get("index", 0) + 1))))
        dst = os.path.join(illust_dir, f"scene_{sc:02d}.png")
        if dst in seen_dsts:
            continue
        seen_dsts.add(dst)

        ref = str(sh.get("orig_name") or sh.get("photo") or "").strip()
        src, rdir = _resolve_photo_in_dirs(ref, cand_dirs, scene_num=sc, prefer_dirs=prefer_dirs)
        if not src or not os.path.isfile(src):
            missing += 1
            continue
        if rdir is not None and matched_dir is None:
            matched_dir = rdir
        prev_photo = str(sh.get("photo") or "")
        switched_src = bool(
            explicit_dir
            and (
                not prev_photo
                or os.path.normcase(os.path.abspath(prev_photo)) != os.path.normcase(os.path.abspath(src))
            )
        )
        sh["photo"] = src

        # Skip copy only when destination already exists with identical size & mtime (and source folder wasn't switched)
        if not switched_src and os.path.isfile(dst):
            try:
                st_s, st_d = os.stat(src), os.stat(dst)
                # a picture that had to be converted has another size than its source: its marks tell
                converted = (sh.get("photo_sig") == _src_sig(src) and sh.get("photo_print")
                             and core._photo_print(dst) == sh.get("photo_print"))
                if converted or (st_s.st_size == st_d.st_size and int(st_s.st_mtime) == int(st_d.st_mtime)):
                    unchanged += 1
                    continue
            except OSError:
                pass
        copy_jobs.append((src, dst))

    _put_photos(illust_dir, [(s, d) for s, d in copy_jobs if os.path.abspath(s) != os.path.abspath(d)])

    if copy_jobs:
        _clear_stale_minimalist_inst_cards(illust_dir)
        _bind_photos(proj)
        for seg in proj.get("timeline") or []:
            if seg.get("type") == "outro" and not seg.get("display_user") and seg.get("display") != "photo_text":
                if core.resolve_scene_image_path(illust_dir, int(seg.get("scene", 0))):
                    seg["display"] = "photo_text"

    if explicit_dir:
        used_dir: Optional[Path] = matched_dir or Path(explicit_dir)
    else:
        hint_prev = str(plan.get("resolved_source_dir") or "").strip()
        used_dir = matched_dir or (Path(hint_prev) if hint_prev and os.path.isdir(hint_prev) else None)

    if used_dir is not None:
        plan["resolved_source_dir"] = str(used_dir)
        core.save_project_dict(proj)

    return {
        "updated": len(copy_jobs),
        "unchanged": unchanged,
        "missing": missing,
        "total": len(seen_dsts),
        "source_dir": str(used_dir or ""),
    }
