"""Depth estimation (Depth Anything V2 Small ONNX) and automatic scene focus / light analysis.

All models live under <app>/models/depth/depth-v2.onnx. Every depth map is cached by
the source image's SHA-256 inside the project's frames/depth_cache/ directory so each
unique photo is inferred only once.
"""
from __future__ import annotations

import hashlib
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image

from app.paths import get_paths
from app.settings import atomic_replace

DEPTH_MODEL_REL = "depth/depth-v2.onnx"
DEPTH_MODEL_SIZE = 99060839
DEPTH_MODEL_SHA256 = "afb6a5c28f3b6bf1618c6e43f02073ef9dfdc70e937502d51603e57b0a1df10c"
DEPTH_MODEL_URL = (
    "https://huggingface.co/onnx-community/depth-anything-v2-small/resolve/main/onnx/model.onnx"
)
DEPTH_W, DEPTH_H = 784, 448

_NET_LOCK = threading.Lock()
_NET_SESSION: Any = None
_NET_PATH: Optional[str] = None


def depth_model_path() -> Path:
    return get_paths().models / DEPTH_MODEL_REL


def depth_model_ready() -> bool:
    p = depth_model_path()
    return p.is_file() and p.stat().st_size > 1_000_000


def _get_session():
    global _NET_SESSION, _NET_PATH
    mp = str(depth_model_path())
    with _NET_LOCK:
        if _NET_SESSION is not None and _NET_PATH == mp:
            return _NET_SESSION
        if not depth_model_ready():
            raise FileNotFoundError(f"Depth model not found: {mp}")
        import onnxruntime as ort

        opt = ort.SessionOptions()
        cpus = os.cpu_count() or 4
        opt.intra_op_num_threads = min(6, max(2, cpus // 2))
        opt.inter_op_num_threads = 1
        avail = set(ort.get_available_providers())
        providers = []
        if not os.environ.get("SIGN2MV_FORCE_CPU"):
            if "CUDAExecutionProvider" in avail:
                providers.append("CUDAExecutionProvider")
            elif "DmlExecutionProvider" in avail:
                providers.append("DmlExecutionProvider")
        providers.append("CPUExecutionProvider")
        try:
            sess = ort.InferenceSession(mp, sess_options=opt, providers=providers)
        except Exception:
            sess = ort.InferenceSession(mp, sess_options=opt, providers=["CPUExecutionProvider"])
        _NET_SESSION = sess
        _NET_PATH = mp
        return sess


def image_sha256(img_or_path: Any) -> str:
    if isinstance(img_or_path, (str, Path)):
        h = hashlib.sha256()
        with open(img_or_path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    # PIL Image fallback
    arr = np.asarray(img_or_path.convert("RGB").resize((128, 72), Image.Resampling.BILINEAR))
    return hashlib.sha256(arr.tobytes()).hexdigest()


def infer_depth_map(img: Image.Image) -> np.ndarray:
    """Return normalized float32 depth map (shape DEPTH_H x DEPTH_W, range 0..1, higher = closer)."""
    sess = _get_session()
    rgb = img.convert("RGB").resize((DEPTH_W, DEPTH_H), Image.Resampling.BICUBIC)
    x = np.asarray(rgb, dtype=np.float32) / 255.0
    mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
    std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
    x = (x - mean) / std
    inp_name = sess.get_inputs()[0].name
    z = sess.run(None, {inp_name: x.transpose(2, 0, 1)[None].copy()})[0].squeeze()
    z = np.asarray(z, dtype=np.float32)
    if z.shape != (DEPTH_H, DEPTH_W):
        z_img = Image.fromarray(z).resize((DEPTH_W, DEPTH_H), Image.Resampling.BILINEAR)
        z = np.asarray(z_img, dtype=np.float32)
    if not np.isfinite(z).all():
        z = np.nan_to_num(z, nan=0.5, posinf=1.0, neginf=0.0)
    lo, hi = np.percentile(z, [0.2, 99.8])
    if hi - lo < 1e-5:
        return np.full((DEPTH_H, DEPTH_W), 0.5, dtype=np.float32)
    return np.clip((z - lo) / (hi - lo), 0.0, 1.0).astype("<f4")


def get_cached_depth(
    img: Image.Image,
    cache_dir: Optional[str] = None,
    cache_key: Optional[str] = None,
) -> np.ndarray:
    """Load or compute a normalized float32 depth map (448 x 784), cached by SHA-256."""
    key = cache_key or image_sha256(img)
    if cache_dir:
        cdir = Path(cache_dir)
        cdir.mkdir(parents=True, exist_ok=True)
        fp = cdir / f"{key[:24]}.npy"
        if fp.is_file():
            try:
                z = np.load(fp)
                if z.shape == (DEPTH_H, DEPTH_W) and np.isfinite(z).all():
                    return z.astype("<f4", copy=False)
            except Exception:
                pass
        z = infer_depth_map(img)
        tmp = fp.with_suffix(".tmp.npy")
        np.save(tmp, z)
        atomic_replace(tmp, fp, allow_copy_fallback=False)
        return z
    return infer_depth_map(img)


def sample_depth_at(z: np.ndarray, pt: Sequence[float]) -> float:
    """Median depth around a normalized point (x, y) in [0, 1]."""
    if len(pt) < 2 or min(pt[0], pt[1]) < 0.0:
        return 0.5
    h, w = z.shape
    cx = max(0, min(w - 1, int(round(float(pt[0]) * w))))
    cy = max(0, min(h - 1, int(round(float(pt[1]) * h))))
    y0, y1 = max(0, cy - 8), min(h, cy + 9)
    x0, x1 = max(0, cx - 8), min(w, cx + 9)
    return round(float(np.median(z[y0:y1, x0:x1])), 4)


def auto_key_light(img: Image.Image) -> Dict[str, Any]:
    """Estimate natural key-light position (lx, ly) and warmness (0..1) from an RGB frame."""
    small = np.asarray(img.convert("RGB").resize((160, 90), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
    luma = 0.2126 * small[..., 0] + 0.7152 * small[..., 1] + 0.0722 * small[..., 2]
    # Favor upper 68% of frame where skies, windows, and lamps naturally sit
    upper = luma[:62, :]
    thresh = float(np.percentile(upper, 92.0))
    mask = upper >= max(thresh, 0.35)
    if np.any(mask):
        yy, xx = np.where(mask)
        w = np.maximum(upper[mask] - thresh + 0.05, 0.01)
        lx = float(np.sum(xx * w) / np.sum(w)) / 160.0
        ly = float(np.sum(yy * w) / np.sum(w)) / 90.0
        hi_rgb = small[:62, :][mask]
        warm_delta = float(np.mean(hi_rgb[:, 0] - hi_rgb[:, 2]))
    else:
        lx, ly = 0.78, 0.24
        warm_delta = float(np.mean(small[..., 0] - small[..., 2]))
    lx = max(0.08, min(0.92, lx))
    ly = max(0.08, min(0.58, ly))
    warm = max(0.12, min(0.92, 0.52 + warm_delta * 1.85))
    mean_luma = float(np.mean(luma))
    return {
        "light_xy": [round(lx, 3), round(ly, 3)],
        "warm": round(warm, 3),
        "day_style": bool(mean_luma > 0.44 and warm > 0.45),
        "mean_luma": round(mean_luma, 3),
    }


def auto_focus_points(
    z: np.ndarray,
    face_centers: Optional[Sequence[Sequence[float]]] = None,
) -> Dict[str, Any]:
    """Pick primary focus point (subject) and contrasting rack-focus secondary point."""
    h, w = z.shape
    faces = [list(fc) for fc in (face_centers or []) if len(fc) >= 2]
    if faces:
        focus_xy = [round(float(faces[0][0]), 3), round(float(faces[0][1]), 3)]
        second_xy = [round(float(faces[1][0]), 3), round(float(faces[1][1]), 3)] if len(faces) > 1 else [-2.0, -2.0]
        focal_z = sample_depth_at(z, focus_xy)
        has_actor = True
    else:
        # Find salient foreground/midground mass inside rule-of-thirds interior
        sub = z[int(h * 0.16):int(h * 0.80), int(w * 0.14):int(w * 0.86)]
        p75 = float(np.percentile(sub, 75.0))
        mask = sub >= p75
        if np.any(mask):
            yy, xx = np.where(mask)
            fx = (float(np.mean(xx)) + w * 0.14) / w
            fy = (float(np.mean(yy)) + h * 0.16) / h
        else:
            fx, fy = 0.50, 0.45
        focus_xy = [round(fx, 3), round(fy, 3)]
        second_xy = [-2.0, -2.0]
        focal_z = sample_depth_at(z, focus_xy)
        has_actor = False

    # Secondary rack-focus target: find contrasting depth region (foreground or background)
    # separated horizontally/vertically from primary focus so the focus pull is clearly visible
    yy_g, xx_g = np.mgrid[0:h:4, 0:w:4]
    zz_g = z[::4, ::4]
    nx = xx_g / float(w)
    ny = yy_g / float(h)
    # Keep inside comfortable visible frame (avoid bottom subtitle strip y > 0.82)
    inside = (nx >= 0.10) & (nx <= 0.90) & (ny >= 0.12) & (ny <= 0.78)
    sep = np.hypot(nx - focus_xy[0], (ny - focus_xy[1]) * 0.5625)
    dz = np.abs(zz_g - focal_z)
    score = dz * np.clip(sep / 0.25, 0.0, 1.2) * inside.astype(np.float32)
    best_idx = int(np.argmax(score))
    best_dz = float(dz.ravel()[best_idx])
    if best_dz >= 0.20:
        oy = float(ny.ravel()[best_idx])
        ox = float(nx.ravel()[best_idx])
        other_xy = [round(ox, 3), round(oy, 3)]
        other_z = sample_depth_at(z, other_xy)
        rack_ok = True
    else:
        other_xy = [-2.0, -2.0]
        other_z = focal_z
        rack_ok = False

    return {
        "focus_xy": focus_xy,
        "second_xy": second_xy,
        "focal_z": focal_z,
        "other_xy": other_xy,
        "other_z": other_z,
        "rack_ok": rack_ok,
        "has_actor": has_actor,
    }


def is_flat_illustration(img: Image.Image) -> bool:
    """Fast heuristic check to detect flat-color / minimalist vector illustrations
    where real-photo depth/micro-expression processing should be bypassed."""
    small = np.asarray(img.convert("RGB").resize((160, 90), Image.Resampling.BILINEAR), dtype=np.float32)
    gx = np.abs(np.diff(small, axis=1)).mean(axis=2)
    gy = np.abs(np.diff(small, axis=0)).mean(axis=2)
    # Flat vector cards have a huge fraction of nearly zero-gradient pixels
    flat_ratio = 0.5 * (float(np.mean(gx < 1.2)) + float(np.mean(gy < 1.2)))
    return flat_ratio > 0.76
