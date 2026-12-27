"""Automatic portrait landmark detection and safety-gated Shader micro-expression planning.

Uses MediaPipe FaceLandmarker (478 landmarks + 3D facial transformation matrix) locally to
extract pixel-accurate 5-point upper/lower eyelid splines, iris/eye midpoint, mouth center,
scale, and yaw for up to 2 faces per frame. Strict geometric and image-quality safety gates
automatically skip unsafe faces (tiny faces, extreme profiles, tilted heads, flat minimalist
cards, already-closed eyes, or strong eyeglasses rims on eyelids) so portraits never distort.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image

from app.paths import get_paths
from app.settings import replace_json
from . import depth as depth_mod

FACE_MODEL_REL = "face/face_landmarker.task"
FACE_MODEL_SIZE = 3758596
FACE_MODEL_SHA256 = "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff"
FACE_MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task"
)

# MediaPipe 478-point eye contour rings (ordered left-to-right in image X space for each eye)
# Image-left eye (subject's right eye): outer corner 33 -> inner corner 133
_LEFT_EYE_UPPER = (33, 246, 161, 160, 159, 158, 157, 173, 133)
_LEFT_EYE_LOWER = (33, 7, 163, 144, 145, 153, 154, 155, 133)
# Image-right eye (subject's left eye): inner corner 362 -> outer corner 263
_RIGHT_EYE_UPPER = (362, 398, 384, 385, 386, 387, 388, 466, 263)
_RIGHT_EYE_LOWER = (362, 382, 381, 380, 374, 373, 390, 249, 263)

# Safety gate thresholds (at 1920x1080 reference scale)
MIN_INTEROCULAR_PX = 46.0
MAX_YAW_BLINK_DEG = 28.0
MAX_YAW_FACE_DEG = 48.0
MAX_ROLL_DEG = 22.0
MIN_EYE_RATIO_SYMMETRY = 0.62
MIN_EYE_APERTURE_PX = 4.5
MIN_EYE_ASPECT = 0.14

_DET_LOCK = threading.Lock()
_DETECTOR: Any = None
_DET_PATH: Optional[str] = None


def face_model_path() -> Path:
    return get_paths().models / FACE_MODEL_REL


def face_model_ready() -> bool:
    p = face_model_path()
    return p.is_file() and p.stat().st_size > 500_000


def mediapipe_available() -> bool:
    try:
        import mediapipe  # noqa: F401
        return True
    except Exception:
        return False


def _get_detector():
    global _DETECTOR, _DET_PATH
    mp_path = str(face_model_path())
    with _DET_LOCK:
        if _DETECTOR is not None and _DET_PATH == mp_path:
            return _DETECTOR
        if not face_model_ready():
            raise FileNotFoundError(f"FaceLandmarker model not found: {mp_path}")
        from mediapipe.tasks import python as mp_py
        from mediapipe.tasks.python import vision as mp_vis

        opts = mp_vis.FaceLandmarkerOptions(
            base_options=mp_py.BaseOptions(model_asset_path=mp_path),
            running_mode=mp_vis.RunningMode.IMAGE,
            num_faces=3,
            min_face_detection_confidence=0.55,
            min_face_presence_confidence=0.55,
            output_face_blendshapes=False,
            output_facial_transformation_matrixes=True,
        )
        _DETECTOR = mp_vis.FaceLandmarker.create_from_options(opts)
        _DET_PATH = mp_path
        return _DETECTOR


def _resample_lid_5(pts: List[Tuple[float, float]]) -> Tuple[float, float, List[float]]:
    """Given ordered contour points (x, y) across an eye, return (x0, x1, [y0, y25, y50, y75, y100])."""
    pts_sorted = sorted(pts, key=lambda p: p[0])
    x0, x1 = pts_sorted[0][0], pts_sorted[-1][0]
    if x1 - x0 < 2.0:
        y_mid = pts_sorted[len(pts_sorted) // 2][1]
        return x0, x1, [y_mid] * 5
    xs = np.array([p[0] for p in pts_sorted], dtype=np.float64)
    ys = np.array([p[1] for p in pts_sorted], dtype=np.float64)
    # Deduplicate non-increasing x values slightly so np.interp is exact
    for i in range(1, len(xs)):
        if xs[i] <= xs[i - 1]:
            xs[i] = xs[i - 1] + 1e-4
    targets = np.linspace(xs[0], xs[-1], 5)
    vals = np.interp(targets, xs, ys)
    return float(x0), float(x1), [round(float(v), 2) for v in vals]


def _pack_eye_spline(
    lm_px: np.ndarray, upper_ids: Sequence[int], lower_ids: Sequence[int]
) -> Dict[str, Any]:
    """Build shader uniform payload [x0, x1, u0, u25, u50, u75, u100, l25, l50, l75] plus eye stats."""
    up_pts = [(float(lm_px[i, 0]), float(lm_px[i, 1])) for i in upper_ids]
    lo_pts = [(float(lm_px[i, 0]), float(lm_px[i, 1])) for i in lower_ids]
    x0, x1, u5 = _resample_lid_5(up_pts)
    _, _, l5 = _resample_lid_5(lo_pts)
    # Tie exact corner heights so upper & lower lid meet smoothly at inner/outer canthus
    y_left = round(0.5 * (u5[0] + l5[0]), 2)
    y_right = round(0.5 * (u5[4] + l5[4]), 2)
    width = max(0.0, x1 - x0)
    aperture = max(0.0, l5[2] - u5[2])
    aspect = aperture / max(width, 1.0)
    # Shader format matching micro_expr.frag:
    # bound = [x0, x1], top = [y_left, u25, u50, u75], bot = [y_right, l25, l50, l75]
    spline10 = [
        round(x0, 2), round(x1, 2),
        y_left, u5[1], u5[2], u5[3],
        y_right, l5[1], l5[2], l5[3],
    ]
    return {
        "spline": spline10,
        "width": round(width, 2),
        "aperture": round(aperture, 2),
        "aspect": round(aspect, 3),
        "center": [round(0.5 * (x0 + x1), 2), round(0.5 * (u5[2] + l5[2]), 2)],
        "open_ok": bool(width >= 10.0 and aperture >= MIN_EYE_APERTURE_PX and aspect >= MIN_EYE_ASPECT),
    }


def _lid_room_px(lm_px: np.ndarray, eye_top_idx: int, brow_ids: Sequence[int], scale: float) -> float:
    """Safe vertical skin strip height (px) strictly between upper lash line and eyebrow lower edge."""
    ey = float(lm_px[eye_top_idx, 1])
    # Lowest (largest Y) point of the eyebrow directly over the eye
    by = max(float(lm_px[i, 1]) for i in brow_ids)
    gap = ey - by
    # Leave a safe margin below eyebrow hairs and cap height to natural eyelid crease room
    return round(max(7.5 * scale, min(13.5 * scale, gap - 5.0 * scale)), 2)


def _sample_lid_skin_rgb01(
    rgb: np.ndarray, lm_px: np.ndarray, eye_top_idx: int, brow_idx: int, scale: float
) -> List[float]:
    """Sample clean upper-eyelid skin RGB (0..1) strictly between upper lid and eyebrow.

    Uses the 75th-percentile luminance pixels inside the inter-lid/brow patch so dark
    eyelashes and eyebrow hairs never contaminate the closed eyelid skin color.
    """
    h, w = rgb.shape[:2]
    p_eye = lm_px[eye_top_idx]
    p_brow = lm_px[brow_idx]
    # Center 48% of the way from upper lash line toward eyebrow
    cx = int(round(float(0.52 * p_eye[0] + 0.48 * p_brow[0])))
    cy = int(round(float(0.52 * p_eye[1] + 0.48 * p_brow[1])))
    rx = max(5, int(round(14.0 * scale)))
    ry = max(3, int(round(5.0 * scale)))
    x0, x1 = max(0, cx - rx), min(w, cx + rx + 1)
    y0, y1 = max(0, cy - ry), min(h, cy + ry + 1)
    if x1 <= x0 or y1 <= y0:
        return [0.72, 0.56, 0.48]
    patch = rgb[y0:y1, x0:x1].reshape(-1, 3).astype(np.float32) / 255.0
    luma = 0.299 * patch[:, 0] + 0.587 * patch[:, 1] + 0.114 * patch[:, 2]
    # Keep pixels between 55th and 90th percentile luma (clean mid-lit skin, ignoring dark hair & specular glare)
    lo_t, hi_t = np.percentile(luma, [55.0, 90.0])
    sel = patch[(luma >= lo_t) & (luma <= hi_t)]
    if sel.shape[0] < 3:
        sel = patch
    col = np.median(sel, axis=0)
    return [round(float(col[0]), 4), round(float(col[1]), 4), round(float(col[2]), 4)]


def _detect_glasses_rim(rgb: np.ndarray, lm_px: np.ndarray, scale: float) -> bool:
    """Conservative edge-density check across nose bridge & upper brow-eye gap to spot eyeglasses rims."""
    h, w = rgb.shape[:2]
    gray = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
    # Nose bridge box around landmark 168 (between eyes)
    bx, by = int(round(lm_px[168, 0])), int(round(lm_px[168, 1]))
    rad = max(6, int(round(12 * scale)))
    x0, x1 = max(2, bx - rad), min(w - 2, bx + rad)
    y0, y1 = max(2, by - rad), min(h - 2, by + rad)
    if x1 - x0 < 6 or y1 - y0 < 6:
        return False
    patch = gray[y0:y1, x0:x1]
    # Horizontal frame bar across nose bridge creates strong vertical gradient (gy) relative to skin
    gy = np.abs(np.diff(patch, axis=0))
    strong_bar = float(np.percentile(gy, 95.0))
    # Also check vertical dark/bright rim right beside outer eye temples (landmarks 33 & 263)
    temple_scores = []
    for idx, side in ((33, -1), (263, 1)):
        tx = int(round(lm_px[idx, 0] + side * 14 * scale))
        ty = int(round(lm_px[idx, 1]))
        rx0, rx1 = max(2, tx - rad), min(w - 2, tx + rad)
        ry0, ry1 = max(2, ty - rad), min(h - 2, ty + rad)
        if rx1 - rx0 >= 6 and ry1 - ry0 >= 6:
            gx = np.abs(np.diff(gray[ry0:ry1, rx0:rx1], axis=1))
            temple_scores.append(float(np.percentile(gx, 95.0)))
    temple_edge = min(temple_scores) if temple_scores else 0.0
    # Require both bridge bar and temple rims to avoid false positives on heavy eyebrows/hair
    return bool(strong_bar > 36.0 and temple_edge > 34.0)


def _pose_angles_deg(mat4: Optional[np.ndarray], lm_px: np.ndarray) -> Tuple[float, float, float]:
    """Return (yaw_deg, pitch_deg, roll_deg). Falls back to 2D landmark geometry if matrix absent."""
    # Roll from eye-line angle
    le = lm_px[33]
    re = lm_px[263]
    roll_deg = math.degrees(math.atan2(float(re[1] - le[1]), max(1.0, float(re[0] - le[0]))))
    if mat4 is not None and mat4.shape == (4, 4):
        R = mat4[:3, :3]
        sy = math.sqrt(float(R[0, 0] * R[0, 0] + R[1, 0] * R[1, 0]))
        if sy > 1e-5:
            pitch_deg = math.degrees(math.atan2(float(-R[2, 0]), sy))
            yaw_deg = math.degrees(math.atan2(float(R[2, 1]), float(R[2, 2])))
            # MediaPipe transformation matrix stores yaw around Y axis in R[0,2]/R[2,2]
            yaw_y = math.degrees(math.atan2(float(R[0, 2]), max(1e-5, float(R[2, 2]))))
            pitch_x = math.degrees(math.atan2(float(-R[1, 2]), max(1e-5, math.hypot(float(R[1, 1]), float(R[1, 0])))))
            return yaw_y, pitch_x, roll_deg
    # Fallback yaw from nose-to-cheek horizontal symmetry
    nose_x = float(lm_px[1, 0])
    left_x = float(lm_px[234, 0])
    right_x = float(lm_px[454, 0])
    half = max(1.0, 0.5 * (right_x - left_x))
    asym = (nose_x - 0.5 * (left_x + right_x)) / half
    yaw_est = max(-60.0, min(60.0, asym * 55.0))
    return yaw_est, 0.0, roll_deg


def analyze_portrait_faces(
    img: Image.Image,
    *,
    is_minimalist: bool = False,
) -> Dict[str, Any]:
    """Detect faces and build safety-checked shader rigs (up to 2 faces) for a 1920x1080 portrait."""
    if is_minimalist:
        return {"faces": [], "skipped_reason": "minimalist_style"}
    if not mediapipe_available() or not face_model_ready():
        return {"faces": [], "skipped_reason": "model_unavailable"}
    if depth_mod.is_flat_illustration(img):
        return {"faces": [], "skipped_reason": "flat_illustration"}

    rgb_img = img.convert("RGB")
    w, h = rgb_img.size
    rgb = np.asarray(rgb_img, dtype=np.uint8)
    scale_ref = w / 1920.0

    import mediapipe as mp

    det = _get_detector()
    mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb))
    res = det.detect(mp_img)
    if not res.face_landmarks:
        return {"faces": [], "skipped_reason": "no_face_detected"}

    candidates: List[Dict[str, Any]] = []
    mats = res.facial_transformation_matrixes or []
    for fi, lms in enumerate(res.face_landmarks):
        if len(lms) < 468:
            continue
        lm_px = np.array([[lm.x * w, lm.y * h] for lm in lms], dtype=np.float32)
        left_eye = _pack_eye_spline(lm_px, _LEFT_EYE_UPPER, _LEFT_EYE_LOWER)
        right_eye = _pack_eye_spline(lm_px, _RIGHT_EYE_UPPER, _RIGHT_EYE_LOWER)

        le_c = left_eye["center"]
        re_c = right_eye["center"]
        eye_dist = math.hypot(re_c[0] - le_c[0], re_c[1] - le_c[1])
        eye_dist_1080 = eye_dist / max(scale_ref, 0.1)
        if eye_dist_1080 < MIN_INTEROCULAR_PX:
            continue

        mat4 = np.asarray(mats[fi], dtype=np.float64) if fi < len(mats) else None
        yaw_deg, pitch_deg, roll_deg = _pose_angles_deg(mat4, lm_px)
        if abs(yaw_deg) > MAX_YAW_FACE_DEG:
            continue

        # Apparent scale calibrated to micro_expr.vert baseline (inter-ocular ~106 px => s = 1.0)
        s = eye_dist / 106.0
        eye_mid = [round(0.5 * (le_c[0] + re_c[0]), 2), round(0.5 * (le_c[1] + re_c[1]), 2)]
        lip_mid = [
            round(0.5 * float(lm_px[13, 0] + lm_px[14, 0]), 2),
            round(0.5 * float(lm_px[13, 1] + lm_px[14, 1]), 2),
        ]
        # Facing yaw sign (+1 looking right, -1 looking left)
        yaw_sign = 1.0 if yaw_deg >= 0.0 else -1.0

        # Symmetry & glasses & roll safety gates for blinking
        w_min = min(left_eye["width"], right_eye["width"])
        w_max = max(left_eye["width"], right_eye["width"], 1.0)
        sym = w_min / w_max
        glasses = _detect_glasses_rim(rgb, lm_px, s)

        blink_geom_ok = (
            abs(yaw_deg) <= MAX_YAW_BLINK_DEG
            and abs(roll_deg) <= MAX_ROLL_DEG
            and sym >= MIN_EYE_RATIO_SYMMETRY
            and not glasses
        )
        blink_l_ok = bool(blink_geom_ok and left_eye["open_ok"])
        blink_r_ok = bool(blink_geom_ok and right_eye["open_ok"])
        gaze_ok = bool(abs(yaw_deg) <= MAX_YAW_BLINK_DEG and abs(roll_deg) <= MAX_ROLL_DEG)

        left_skin = _sample_lid_skin_rgb01(rgb, lm_px, 159, 105, s)
        right_skin = _sample_lid_skin_rgb01(rgb, lm_px, 386, 334, s)
        lid_room_l = _lid_room_px(lm_px, 159, (52, 65, 105, 53), s)
        lid_room_r = _lid_room_px(lm_px, 386, (282, 295, 334, 283), s)

        # Store relative to origin=[0, 0] in native image pixel coordinates (sz = [w, h])
        candidates.append({
            "origin": [0.0, 0.0],
            "sz": [float(w), float(h)],
            "eyes": eye_mid,
            "lips": lip_mid,
            "eyes_norm": [round(eye_mid[0] / w, 4), round(eye_mid[1] / h, 4)],
            "scale": round(float(s), 4),
            "yaw": yaw_sign,
            "yaw_deg": round(float(yaw_deg), 1),
            "roll_deg": round(float(roll_deg), 1),
            "eye_dist_1080": round(float(eye_dist_1080), 1),
            "glasses": glasses,
            "left": left_eye["spline"] if (blink_l_ok or gaze_ok) else [0.0] * 10,
            "right": right_eye["spline"] if (blink_r_ok or gaze_ok) else [0.0] * 10,
            "lid_skin_l": left_skin,
            "lid_skin_r": right_skin,
            "lid_room": [lid_room_l, lid_room_r],
            "blink_l_ok": blink_l_ok,
            "blink_r_ok": blink_r_ok,
            "gaze_ok": gaze_ok,
            "mouth_ok": bool(abs(yaw_deg) <= 42.0),
        })

    # Keep up to 2 largest/most prominent faces
    candidates.sort(key=lambda f: f["eye_dist_1080"], reverse=True)
    kept = candidates[:2]
    return {
        "faces": kept,
        "skipped_reason": "" if kept else "safety_gate_filtered",
    }


def get_cached_faces(
    img: Image.Image,
    cache_dir: Optional[str] = None,
    cache_key: Optional[str] = None,
    *,
    is_minimalist: bool = False,
) -> Dict[str, Any]:
    """Load or compute safety-gated face micro-expression rigs, cached by image SHA-256."""
    if is_minimalist:
        return {"faces": [], "skipped_reason": "minimalist_style"}
    key = cache_key or depth_mod.image_sha256(img)
    if cache_dir:
        cdir = Path(cache_dir)
        cdir.mkdir(parents=True, exist_ok=True)
        fp = cdir / f"face_{key[:24]}.json"
        if fp.is_file():
            try:
                data = json.loads(fp.read_text(encoding="utf-8"))
                if isinstance(data, dict) and "faces" in data:
                    return data
            except Exception:
                pass
        data = analyze_portrait_faces(img, is_minimalist=False)
        tmp = fp.with_suffix(".tmp.json")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        replace_json(tmp, fp)
        return data
    return analyze_portrait_faces(img, is_minimalist=False)


def _ease(q: float) -> float:
    q = max(0.0, min(1.0, q))
    return q * q * (3.0 - 2.0 * q)


def eval_face_uniforms(
    face: Dict[str, Any],
    sec: float,
    total: float,
    shot_id: int,
    face_idx: int,
    mood: str = "neutral",
    strength: float = 0.85,
) -> Dict[str, Any]:
    """Compute restrained, natural per-frame shader uniforms for one face rig."""
    total = max(0.5, float(total))
    u = max(0.0, min(1.0, sec / total))
    st = max(0.0, min(1.3, float(strength)))

    def ramp(x: float, y: float) -> float:
        return _ease((u - x) / max(1e-4, y - x))

    # Mood-tuned emotional parameters (restrained so portraits always look natural)
    mood_map = {
        "sad":     (0.68, -0.45, 0.58, 1.08),
        "warm":    (0.18,  0.52, -0.35, 0.90),
        "hopeful": (0.20,  0.48, -0.42, 0.92),
        "tense":   (0.75, -0.50, 0.45, 0.96),
        "calm":    (0.24,  0.18, 0.25, 0.95),
        "neutral": (0.30,  0.10, 0.30, 0.95),
    }
    brow_amp, mouth_amp, pitch_amp, slow = mood_map.get(mood, mood_map["neutral"])
    brow_amp *= st
    mouth_amp *= st
    pitch_amp *= st

    # Natural blink placed around 38%..62% of shot (only if shot >= 2.2s)
    blink_t = 0.0
    if total >= 2.2:
        frac = 0.40 + 0.18 * (((shot_id * 7 + face_idx * 3) % 5) / 4.0)
        blink_t = total * frac
    if blink_t > 0.0:
        dt = (sec - blink_t) / slow
        closed = _ease((dt + 0.133) / 0.133) * (1.0 - _ease((dt - 0.065) / 0.223))
        lower = _ease((dt + 0.10) / 0.21) - 0.24 * _ease((dt - 0.74) / 0.57)
    else:
        closed, lower = 0.0, 0.0

    # Subtle gaze micro-saccade followed by steady rest
    if face.get("gaze_ok", False):
        gl = ramp(0.31, 0.31 + 0.135 / total) - 0.54 * ramp(0.72, 0.72 + 0.14 / total)
        if blink_t > 0.0 and blink_t / total < 0.43:
            gl = ramp(0.63, 0.63 + 0.13 / total)
        blink_down = lower * 0.078 * st
        yaw_dir = float(face.get("yaw", 1.0))
        gaze = (yaw_dir * 0.036 * gl * st, blink_down + 0.018 * gl * st)
    else:
        gaze = (0.0, 0.0)

    worry = brow_amp * (ramp(0.08, 0.52) - 0.65 * ramp(0.58, 0.99))
    feel = (mouth_amp * (ramp(0.16 + 0.09 * face_idx, 0.66 + 0.08 * face_idx) - 0.38 * ramp(0.73, 1.0))) if face.get("mouth_ok", True) else 0.0
    if blink_t > 0.0:
        dip = pitch_amp * (0.55 * ramp(blink_t / total - 0.07, blink_t / total + 0.23) + 0.45 * ramp(0.14, 0.80)) - 0.07 * ramp(0.84, 1.0)
    else:
        dip = pitch_amp * ramp(0.15, 0.84) - 0.07 * ramp(0.84, 1.0)
    breath = math.sin(2.0 * math.pi * sec / (4.77 + 0.31 * face_idx) + shot_id * 2.712 + face_idx) * min(1.0, st)

    blink_l = closed if face.get("blink_l_ok", False) else 0.0
    blink_r = closed if face.get("blink_r_ok", False) else 0.0

    return {
        "blinkL": float(blink_l),
        "blinkR": float(blink_r),
        "blink": float(max(blink_l, blink_r)),
        "gaze": gaze,
        "brow": float(worry),
        "mouth": float(feel),
        "pitch": float(dip),
        "breath": float(breath),
        "tense": float(abs(worry)),
    }
