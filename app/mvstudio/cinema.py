"""Cinema lighting, mood-driven cinematography, and micro-expression configuration for SIGN2MV.

All cinema & micro-expression options default to OFF so existing projects behave identically
while still benefiting from Stage 1 16-bit GPU rendering acceleration.
"""
from __future__ import annotations

import os
from typing import Any, Dict, Optional, Sequence, Tuple

from . import shot_effects

CINEMA_PRESETS = ("subtle", "cinematic", "dramatic")

# Mood-driven cinematography presets keyed by (section, mood, light)
_LIGHT_WARM = {
    "dawn": 0.68,
    "day": 0.72,
    "golden": 0.90,
    "sunset": 0.92,
    "dusk": 0.42,
    "night": 0.18,
}

_PRESET_SCALE = {
    "subtle":    {"aperture": 4.2, "boost": 6.2, "rays": 0.55, "parallax": 0.010, "vignette": 0.10},
    "cinematic": {"aperture": 5.8, "boost": 8.4, "rays": 0.85, "parallax": 0.016, "vignette": 0.14},
    "dramatic":  {"aperture": 7.2, "boost": 10.2, "rays": 1.12, "parallax": 0.022, "vignette": 0.18},
}


def defaults() -> Dict[str, Any]:
    return {
        "gpu_render": True,
        "cinema_mode": False,
        "cinema_preset": "cinematic",
        "cinema_rack_focus": True,
        "cinema_scene_focus": True,
        "cinema_light": True,
        "cinema_parallax": True,
        "cinema_dual_echo": True,
        "cinema_mood_auto": True,
        "cinema_micro_expr": False,
        "cinema_micro_strength": 0.85,
        "cinema_fx_mode": "director",
        "cinema_fx_manual": {},
    }


def normalize(proj: Dict[str, Any]) -> None:
    """Sanitize optional GPU / cinema / micro-expression fields in place (only when present)."""
    for key in (
        "gpu_render",
        "cinema_mode",
        "cinema_rack_focus",
        "cinema_scene_focus",
        "cinema_light",
        "cinema_parallax",
        "cinema_dual_echo",
        "cinema_mood_auto",
        "cinema_micro_expr",
    ):
        if key in proj:
            proj[key] = bool(proj[key])
    if proj.get("cinema_fx_mode", "director") not in shot_effects.MODES:
        proj["cinema_fx_mode"] = "director"
    if "cinema_fx_manual" in proj:
        proj["cinema_fx_manual"] = shot_effects.validate(proj["cinema_fx_manual"])
    for i, row in enumerate(proj.get("timeline") or []):
        if isinstance(row, dict) and "fx_manual" in row:
            row["fx_manual"] = shot_effects.validate(row["fx_manual"], f"第 {i+1} 段 effects")
    if proj.get("cinema_preset") is not None and proj["cinema_preset"] not in CINEMA_PRESETS:
        proj["cinema_preset"] = "cinematic"
    if proj.get("cinema_micro_strength") is not None:
        try:
            v = float(proj["cinema_micro_strength"])
            proj["cinema_micro_strength"] = round(max(0.25, min(1.25, v)), 2)
        except (TypeError, ValueError):
            proj["cinema_micro_strength"] = 0.85


def cinema_enabled(proj: Dict[str, Any]) -> bool:
    return bool(proj.get("cinema_mode"))


def micro_expr_enabled(proj: Dict[str, Any]) -> bool:
    return bool(proj.get("cinema_micro_expr"))


def preset_params(proj: Dict[str, Any]) -> Dict[str, float]:
    name = str(proj.get("cinema_preset") or "cinematic")
    return dict(_PRESET_SCALE.get(name, _PRESET_SCALE["cinematic"]))


def is_minimalist_card_slot(proj: Dict[str, Any], seg: Dict[str, Any]) -> bool:
    """Return True if this timeline segment uses one of SIGN2MV's programmatic Minimalist cards."""
    cards_meta = proj.get("cards")
    if not isinstance(cards_meta, dict):
        return False
    items = cards_meta.get("items") or cards_meta.get("cards") or []
    tp = str(seg.get("type") or "lyric")
    if tp in ("intro", "interlude", "solo", "outro") and seg.get("id"):
        slot_key = f"inst:{seg['id']}"
    else:
        slot_key = f"scene:{int(seg.get('scene', 1)):02d}"
    for it in items:
        if not isinstance(it, dict):
            continue
        if str(it.get("slot") or "") == slot_key:
            st = str(it.get("style") or "")
            # "ai" and "director" are realistic/painted; anything else ("simple", "gemini*", "*svg*") is minimalist
            return st not in ("", "ai", "director", "photo")
    return False


def _card_world_spec_for_seg(proj: Dict[str, Any], seg: Dict[str, Any]) -> Optional[str]:
    """Read the saved cardworld spec string ('w2|place|light|weather|subject|...') if present."""
    cards_meta = proj.get("cards")
    if not isinstance(cards_meta, dict):
        return None
    items = cards_meta.get("items") or cards_meta.get("cards") or []
    tp = str(seg.get("type") or "lyric")
    slot_key = f"inst:{seg['id']}" if (tp in ("intro", "interlude", "solo", "outro") and seg.get("id")) else f"scene:{int(seg.get('scene', 1)):02d}"
    for it in items:
        if isinstance(it, dict) and str(it.get("slot") or "") == slot_key:
            spec = str(it.get("card") or "")
            if spec.startswith("w2|"):
                return spec
    return None


def infer_segment_mood(proj: Dict[str, Any], seg: Dict[str, Any], idx: int, total: int) -> Dict[str, Any]:
    """Derive cohesive mood/light/section hints from cardstory metadata, timeline type, or lyric cues."""
    tp = str(seg.get("type") or "lyric")
    section = tp if tp in ("intro", "interlude", "solo", "outro") else "verse"
    light = None
    weather = "clear"
    mood = "neutral"

    spec = _card_world_spec_for_seg(proj, seg)
    if spec:
        parts = spec.split("|")
        if len(parts) >= 4:
            light = parts[2]
            weather = parts[3]
        if len(parts) >= 10:
            face_tok = parts[9].split(".")[0]
            if face_tok in ("sad", "cry", "tear", "lonely", "down"):
                mood = "sad"
            elif face_tok in ("smile", "happy", "warm", "laugh", "hope"):
                mood = "warm"
            elif face_tok in ("calm", "peace", "still"):
                mood = "calm"

    # Detect repeated lyrics across the timeline as choruses
    text = str(seg.get("text") or "").strip()
    if section == "verse" and text and not text.startswith("～"):
        tl = proj.get("timeline") or []
        repeats = [j for j, other in enumerate(tl) if str(other.get("text") or "").strip() == text]
        if len(repeats) >= 2:
            section = "chorus"
            if repeats.index(idx) >= 1 and mood == "neutral":
                mood = "hopeful"

    # Natural progression if no explicit light tag from cardstory
    if light not in _LIGHT_WARM:
        frac = idx / max(1, total - 1)
        if section == "intro":
            light = "dusk"
        elif section == "outro":
            light = "sunset"
        elif frac < 0.35:
            light = "night"
        elif frac < 0.65:
            light = "dawn"
        else:
            light = "golden"

    if weather in ("rain", "storm", "snow") and mood == "neutral":
        mood = "sad"

    return {
        "section": section,
        "light": light,
        "weather": weather,
        "mood": mood,
        "warm": _LIGHT_WARM.get(light, 0.62),
    }


def mood_camera_choice(mood_info: Dict[str, Any], run_idx: int) -> Tuple[str, int]:
    """Pick an emotionally motivated camera move (kind, variant) from mood/section metadata."""
    sec = mood_info["section"]
    mood = mood_info["mood"]
    if sec in ("interlude", "solo"):
        return ("pan_lr", run_idx % 2)
    if sec == "intro":
        return ("zoomout", 0)
    if sec == "outro":
        return ("zoomout_pan", run_idx % 4)
    if sec == "chorus":
        return ("zoomin" if run_idx % 2 == 0 else "zoompan", run_idx % 4)
    if mood == "sad":
        return ("zoomout" if run_idx % 2 == 0 else "pan_lr", run_idx % 2)
    return ("zoomin" if run_idx % 3 == 0 else "zoompan", run_idx % 4)


def phrase_camera(mood, run_idx, bounds, first, last, fps):
    """Shared by the preview and GPU. A lyric boundary may turn a long push around."""
    f0 = bounds[first-1][1] if first else 0
    length = max(1, bounds[last][2] - f0 - 1)
    if length + 1 >= 8 * fps and mood["section"] in ("verse", "chorus"):
        joints = [(bounds[i][0] - f0) / length for i in range(first+1, last+1)]
        pivot = min(joints, key=lambda u: abs(u-.5), default=0.)
        if .36 <= pivot <= .64:
            return ("breathe", 0), pivot
    return mood_camera_choice(mood, run_idx), None


def plan_auto_echoes(
    timeline: Sequence[Dict[str, Any]],
    seg_paths: Sequence[str],
    bounds: Sequence[Tuple[int, int, int]],
    fps: int,
    moods: Sequence[Dict[str, Any]],
    max_echoes: int = 4,
    face_centers_by_idx: Optional[Dict[int, Sequence[Sequence[float]]]] = None,
) -> Dict[int, Dict[str, Any]]:
    """Automatically schedule tasteful dual-screen memory echoes on repeated choruses / long emotional lines.

    Guarantees at least 3.0s of sustained dual-screen overlap excluding fade-in/out, always pairs
    with a distinct earlier photo moving in the opposite direction, and respects detected face
    positions so an automatic seam never slices across a centered portrait face.
    """
    echoes: Dict[int, Dict[str, Any]] = {}
    used_sources = set()
    last_echo_idx = -4

    for idx, seg in enumerate(timeline):
        if len(echoes) >= max_echoes:
            break
        if idx < 3 or idx - last_echo_idx < 3:
            continue
        fhs, fhe, _ = bounds[idx]
        dur = (fhe - fhs) / float(fps)
        # Need >= 5.2s hold so 0.7s delay + 0.7s fade_in + 3.0s sustain + 0.7s fade_out fits cleanly
        if dur < 5.2:
            continue
        m = moods[idx]
        if m["section"] not in ("chorus", "interlude") and m["mood"] != "sad":
            continue
        cur_p = seg_paths[idx]
        if not cur_p:
            continue
        # Face-aware seam placement: skip if a face sits in the center band [0.36, 0.64];
        # otherwise place the echo strictly on the empty opposite side of the face.
        faces = list((face_centers_by_idx or {}).get(idx) or [])
        preferred_side: Optional[float] = None
        if faces:
            xs = [float(fc[0]) for fc in faces]
            if any(0.36 <= x <= 0.64 for x in xs):
                continue
            if all(x > 0.64 for x in xs):
                preferred_side = -1.0  # subject on right -> echo on left
            elif all(x < 0.36 for x in xs):
                preferred_side = 1.0   # subject on left -> echo on right
            else:
                continue  # faces on both sides -> never overlay echo
        # Find an earlier distinct photo for memory recall
        donor = -1
        for prev in range(idx - 2, -1, -1):
            p_prev = seg_paths[prev]
            if p_prev and p_prev != cur_p and p_prev not in used_sources:
                donor = prev
                break
        if donor < 0:
            continue
        side = preferred_side if preferred_side is not None else (-1.0 if len(echoes) % 2 == 0 else 1.0)
        seam = 0.44 if side < 0 else 0.56
        fade = 0.72
        delay = 0.70
        end_pad = 0.55
        if dur - delay - end_pad < 2.0 * fade + 3.0:
            continue
        if side < 0:
            cam_path = [[0.27, 0.36, 1.08], [0.21, 0.40, 1.24]]
        else:
            cam_path = [[0.78, 0.36, 1.24], [0.70, 0.32, 1.08]]
        echoes[idx] = {
            "donor_idx": donor,
            "photo_path": seg_paths[donor],
            "start_rel": round(delay, 3),
            "end_rel": round(dur - end_pad, 3),
            "fade": fade,
            "side": side,
            "seam": seam,
            "feather": 0.14,
            "alpha": 0.96,
            "memory": 0.68,
            "camera": cam_path,
            "focus": [0.5, 0.36],
        }
        used_sources.add(seg_paths[donor])
        last_echo_idx = idx
    return echoes


def director_shot_override(proj: Dict[str, Any], idx: int, seg: Dict[str, Any]) -> Dict[str, Any]:
    """Return any per-shot override stored by an imported director.json."""
    d = proj.get("director_plan")
    if not isinstance(d, dict):
        return {}
    shots = d.get("shots")
    if not isinstance(shots, list):
        return {}
    # The lyric editor can add or drop instrumental rows. An index alone
    # never identifies a photo. For a reused photo, prefer an exact cue.
    sc = str(seg.get("scene", ""))
    if not sc.isdecimal() or int(sc) < 1:
        return {}
    matches = [sh for n, sh in enumerate(shots, 1) if isinstance(sh, dict)
               and str(sh.get("scene", n)).isdecimal() and int(sh.get("scene", n)) == int(sc)]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        return {}
    for field, key in (("start", "start"), ("lyric", "text")):
        exact = [s for s in matches if s.get(field) == seg.get(key) and seg.get(key) not in ("", None)]
        if len(exact) == 1:
            return exact[0]
    if 0 <= idx < len(shots) and shots[idx] in matches and seg.get("start") is None:
        return shots[idx]
    return {}


def director_track(proj, timeline, paths, prints):
    """Bind camera and lens to the actual photos, then translate echo donors."""
    track = []
    for i, seg in enumerate(timeline):
        shot = director_shot_override(proj, i, seg)
        if (os.path.basename(paths[i] or "").startswith("inst_")
                or ("photo_print" in shot and shot["photo_print"] != prints[i])):
            shot = {}
        track.append(shot)
    shots = (proj.get("director_plan") or {}).get("shots", []) if any(track) else []
    by_id = {id(sh): i for i, sh in enumerate(track) if sh}
    for i, sh in enumerate(track):
        echo = sh.get("echo")
        if not isinstance(echo, dict) or echo.get("donor_idx") is None:
            continue
        n = echo["donor_idx"]
        donor = by_id.get(id(shots[n])) if isinstance(n, int) and 0 <= n < len(shots) else None
        if donor is None:
            track[i] = dict(sh, echo=None)
        else:
            track[i] = dict(sh, echo=dict(echo, donor_idx=donor))
    return track
