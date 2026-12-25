"""Ten more photo transitions for the CPU render (2026-12-24).

The same pictures as shaders/transitions_more.glsl, which the GPU render and the MV page's live preview use.
Change both together: tests/test_mv_transitions_more.py compares them.
"""
from __future__ import annotations

import math
import threading
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
from PIL import Image

# key, label; the order is the shader's transKind, from FIRST_KIND (20 and 21 are warmfade and softwipe)
STYLES: List[Tuple[str, str]] = [
    ("whippan", "快速甩鏡"), ("crosszoom", "衝刺變焦"), ("glitch", "數位故障"), ("ripple", "水波漣漪"),
    ("swirl", "漩渦扭轉"), ("pixelate", "像素方塊"), ("ink", "水墨暈染"), ("filmburn", "底片漏光"),
    ("pageturn", "翻頁"), ("heart", "愛心展開"),
]
KEYS = [k for k, _ in STYLES]
FIRST_KIND = 22
GLSL_FILE = Path(__file__).resolve().parent / "shaders" / "transitions_more.glsl"
TAPS = 32

_LOCK = threading.RLock()     # a cached grid may be made from another one
_CACHE: Dict[Any, Any] = {}


def _cached(key: Any, make):
    with _LOCK:
        if key not in _CACHE:
            if len(_CACHE) > 8:
                _CACHE.clear()
            _CACHE[key] = make()
        return _CACHE[key]


def _grid(h: int, w: int) -> Tuple[np.ndarray, np.ndarray]:
    """Pixel centres, 0..1 (x as one row, y as one column)."""
    return _cached(("grid", h, w), lambda: ((np.arange(w, dtype=np.float32)[None, :] + 0.5) / w,
                                            (np.arange(h, dtype=np.float32)[:, None] + 0.5) / h))


def _smooth(a, b, x):
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _hash(x, y) -> np.ndarray:
    n = ((np.asarray(x, dtype=np.int64) + 1024) * 374761393 + (np.asarray(y, dtype=np.int64) + 1024) * 668265263) & 0xFFFFFFFF
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    n = n ^ (n >> 16)
    return (n & 65535).astype(np.float32) / 65535.0


def _noise(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """x: one row, y: one column. The cells are few, so their hashes are worked out once and looked up."""
    cx, cy = np.floor(x), np.floor(y)
    fx, fy = x - cx, y - cy
    fx, fy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
    ix, iy = cx.astype(np.int64).ravel(), cy.astype(np.int64).ravel()
    table = _hash(np.arange(ix.min(), ix.max() + 2)[None, :], np.arange(iy.min(), iy.max() + 2)[:, None])
    ix, iy = ix - ix.min(), iy - iy.min()
    top = table[iy][:, ix] * (1 - fx) + table[iy][:, ix + 1] * fx
    low = table[iy + 1][:, ix] * (1 - fx) + table[iy + 1][:, ix + 1] * fx
    return top * (1 - fy) + low * fy


def _noise2(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """The same noise at any points (slower: a hash per pixel corner)."""
    cx, cy = np.floor(x), np.floor(y)
    fx, fy = x - cx, y - cy
    fx, fy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
    ix, iy = cx.astype(np.int64), cy.astype(np.int64)
    return ((_hash(ix, iy) * (1 - fx) + _hash(ix + 1, iy) * fx) * (1 - fy)
            + (_hash(ix, iy + 1) * (1 - fx) + _hash(ix + 1, iy + 1) * fx) * fy)


def _sample(img: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Bilinear, edges held: what the GPU's texture lookup returns at (u, v)."""
    h, w = img.shape[:2]
    x = np.clip(np.clip(u, 0.0, 1.0) * w - 0.5, 0.0, w - 1.0)
    y = np.clip(np.clip(v, 0.0, 1.0) * h - 0.5, 0.0, h - 1.0)
    x0, y0 = x.astype(np.int32), y.astype(np.int32)
    x1, y1 = np.minimum(x0 + 1, w - 1), np.minimum(y0 + 1, h - 1)
    fx, fy = (x - x0)[..., None], (y - y0)[..., None]
    return (img[y0, x0] * (1 - fx) + img[y0, x1] * fx) * (1 - fy) + (img[y1, x0] * (1 - fx) + img[y1, x1] * fx) * fy


def _soft_ease(s: float, soft: float) -> float:
    if soft <= 1e-6:
        return s
    sm = s * s * s * (s * (s * 6.0 - 15.0) + 10.0)
    return s + (sm - s) * soft


def _whippan(A, B, s, st=1.0, sf=0.0):
    h, w = A.shape[:2]
    strip = np.concatenate([A, B], axis=1)
    reach = 0.16 * st * (1.0 + 0.6 * sf) * math.sin(math.pi * s)
    out = np.zeros_like(A)
    for i in range(TAPS):
        off = int(round((s + reach * ((i + 0.5) / TAPS - 0.5)) * w))
        if 0 <= off <= w:
            out += strip[:, off:off + w]
        else:
            out += strip[:, np.clip(np.arange(w) + off, 0, 2 * w - 1)]
    return out / TAPS


def _zoom(im: Image.Image, t: float) -> np.ndarray:
    w, h = im.size
    cw, ch = w * t, h * t
    x, y = (w - cw) / 2, (h - ch) / 2
    return np.asarray(im.transform((w, h), Image.Transform.AFFINE, (t, 0, x, 0, t, y), resample=Image.Resampling.BILINEAR),
                      dtype=np.float32)


def _crosszoom(A, B, s, st=1.0, sf=0.0):
    lo, hi = 0.3 - 0.18 * sf, 0.7 + 0.18 * sf
    k = float(_smooth(lo, hi, s))
    reach = 0.34 * st * math.sin(math.pi * s)
    zA, zB = 1.0 + 0.8 * st * s, 1.0 + 0.5 * st * (1.0 - s)
    out = np.zeros_like(A)
    for img, weight, zoom in ((A, 1 - k, zA), (B, k, zB)):
        if weight <= 0:
            continue
        im = Image.fromarray(np.clip(img + 0.5, 0, 255).astype(np.uint8))
        for i in range(TAPS):
            out += _zoom(im, (1 - reach * (i + 0.5) / TAPS) / zoom) * (weight / TAPS)
    return out


def _glitch(A, B, s, st=1.0, sf=0.0):
    h, w = A.shape[:2]
    x, y = _grid(h, w)
    y = y.ravel()
    amp = math.sin(math.pi * s) * st
    tick = int(math.floor(s * 12.0))
    band, wide = np.floor(y * 27.0).astype(np.int64), np.floor(y * 7.0).astype(np.int64)
    dx = np.where(_hash(band, tick) < 0.6 * min(amp, 1.6), (_hash(band + 57, tick) - 0.5) * 0.24 * amp, 0.0)
    dx = dx + np.where(_hash(wide + 211, tick) < 0.5 * min(amp, 1.6), (_hash(wide + 307, tick) - 0.5) * 0.16 * amp, 0.0)
    fade_mix = 0.0
    if sf > 1e-4:
        k = float(_smooth(0.0, 1.0, s))
        fade_mix = sf * 0.45
    img = np.where((_hash(band + 113, tick) < _smooth(0.12, 0.88, s))[:, None, None], B, A)
    out = np.empty_like(A)
    rows = np.arange(h)[:, None]
    for c, split in enumerate((0.014 * amp, 0.0, -0.014 * amp)):
        px = np.clip(np.clip(x + dx[:, None] + split, 0.0, 1.0) * w - 0.5, 0.0, w - 1.0)
        x0 = px.astype(np.int32)
        f = px - x0
        out[..., c] = img[rows, x0, c] * (1 - f) + img[rows, np.minimum(x0 + 1, w - 1), c] * f
    if fade_mix > 0.0:
        out = out * (1.0 - fade_mix) + (A * (1.0 - k) + B * k) * fade_mix
    return out


def _polar(h, w):
    def make():
        x, y = _grid(h, w)
        rx, ry = np.broadcast_arrays((x - 0.5) * (w / h), y - 0.5)
        return rx, ry, np.hypot(rx, ry)
    return _cached(("polar", h, w), make)


def _ripple(A, B, s, st=1.0, sf=0.0):
    h, w = A.shape[:2]
    x, y = _grid(h, w)
    rx, ry, d = _polar(h, w)
    amp = math.sin(math.pi * s) * st
    wave = d * 42.0 - s * 26.0
    push = np.sin(wave) * (0.026 * amp) * _smooth(0.0, 0.06, d) / np.maximum(d, 0.0001)
    u, v = x + rx * push / (w / h), y + ry * push
    band = 0.12 + 0.18 * sf
    k = _smooth(d - band, d + band, s * (1.3 + 0.2 * sf) - (0.14 + 0.1 * sf))[..., None]
    out = _sample(A, u, v) * (1 - k) + _sample(B, u, v) * k
    return np.clip(out + (np.cos(wave) * (0.07 * amp * (1.0 - 0.4 * sf) * 255.0))[..., None], 0, 255)


def _swirl(A, B, s, st=1.0, sf=0.0):
    h, w = A.shape[:2]
    rx, ry, d = _polar(h, w)
    turn = 6.0 * st * math.sin(math.pi * s) * np.maximum(0.0, 1.0 - d / 1.02) ** 2
    co, si = np.cos(turn), np.sin(turn)
    u, v = (co * rx - si * ry) / (w / h) + 0.5, si * rx + co * ry + 0.5
    k = float(_smooth(0.35 - 0.22 * sf, 0.65 + 0.22 * sf, s))
    if k <= 0:
        return _sample(A, u, v)
    if k >= 1:
        return _sample(B, u, v)
    return _sample(A * (1 - k) + B * k, u, v)


def _pixelate(A, B, s, st=1.0, sf=0.0):
    h, w = A.shape[:2]
    x, y = _grid(h, w)
    asp = w / h
    raw = 6.0 * math.sin(math.pi * s)
    steps = raw * sf + min(6.0, math.ceil(raw)) * (1.0 - sf)
    size = 0.012 * max(0.0, st) * steps
    if size <= 1e-5:
        return A if s < 0.5 else B
    k = float(_smooth(0.3 - 0.18 * sf, 0.7 + 0.18 * sf, s))
    mixed = A * (1 - k) + B * k
    cx, ix = np.unique(np.floor((x.ravel() - 0.5) * asp / size), return_inverse=True)
    cy, iy = np.unique(np.floor((y.ravel() - 0.5) / size), return_inverse=True)
    acc = 0.0
    for ox, oy in ((-0.25, -0.25), (0.25, -0.25), (-0.25, 0.25), (0.25, 0.25)):
        u, v = np.meshgrid((cx + 0.5 + ox) * size / asp + 0.5, (cy + 0.5 + oy) * size + 0.5)
        acc = acc + _sample(mixed, u, v)
    return (acc * 0.25)[iy][:, ix].astype(np.float32)


def _ink(A, B, s, st=1.0, sf=0.0):
    h, w = A.shape[:2]

    def dn():
        x, y = _grid(h, w)
        vx = x * (w / h)
        d = np.hypot(vx - 0.52, y - 0.62)
        for px, py, late in ((1.30, 0.34, 0.10), (0.95, 0.90, 0.22), (0.16, 0.12, 0.26)):
            d = np.minimum(d, np.hypot(vx - px, y - py) + late)
        ax, ay = 0.8 * vx - 0.6 * y, 0.6 * vx + 0.8 * y
        bx = ax + 0.16 * _noise2(ax * 6.0 + 7.0, ay * 6.0 + 7.0)
        by = ay + 0.16 * _noise2(ax * 6.0 + 71.0, ay * 6.0 + 71.0)
        cx, cy = 0.6 * bx - 0.8 * by, 0.8 * bx + 0.6 * by
        n = (0.55 * _noise2(bx * 5.0 + 3.0, by * 5.0 + 3.0) + 0.27 * _noise2(cx * 13.0 + 19.0, cy * 13.0 + 19.0)
             + 0.12 * _noise2(bx * 29.0 + 47.0, by * 29.0 + 47.0) + 0.06 * _noise2(cx * 67.0 + 5.0, cy * 67.0 + 5.0))
        return d.astype(np.float32), n.astype(np.float32)

    d, n = _cached(("ink_dn", h, w), dn)
    nscale = 0.55 * (0.5 + 0.5 * min(st, 2.0))
    field = np.clip(0.95 * d + nscale * (n - 0.3), 0.0, 1.0)
    f = s * (1.5 + 0.2 * sf) - field
    a = (0.92 * min(st, 1.0) * _smooth(0.0, 0.10 + 0.18 * sf, f))[..., None]
    k = _smooth(0.16, 0.42 + 0.24 * sf, f)[..., None]
    wet = A * (1 - a) + np.float32([0.055, 0.06, 0.085]) * 255.0 * a
    return wet * (1 - k) + B * k


def _filmburn(A, B, s, st=1.0, sf=0.0):
    h, w = A.shape[:2]
    x, y = _grid(h, w)
    vx = x * (w / h)
    amp = math.sin(math.pi * s) * st
    n = _noise(vx * 1.7 - s * 3.0, y * 1.3 + s) * 0.7 + _noise(vx * 3.6 + s * 4.0, y * 2.9 + 31.0) * 0.3
    side = np.exp(-((x - 1.25 + 1.5 * s) / (0.42 + 0.36 * sf)) ** 2)
    g = np.clip(amp * (0.30 + 1.0 * side) * (0.35 + 1.1 * n), 0.0, 1.4)[..., None]
    k = _smooth(0.35 - 0.20 * sf, 0.65 + 0.20 * sf, s + (n - 0.5) * 0.3)[..., None]
    c = A * (1 - k) + B * k
    light = np.clip(np.float32([1.0, 0.42, 0.10]) * g + np.float32([0.30, 0.38, 0.22]) * g * g, 0.0, 1.0)
    return 255.0 - (255.0 - c) * (1.0 - light)


def _pageturn(A, B, s, st=1.0, sf=0.0):
    h, w = A.shape[:2]
    x, y = _grid(h, w)
    asp, R, ux, uy = w / h, 0.10 + 0.08 * sf, 0.94, 0.34117444
    vx, vy = np.broadcast_arrays(x * asp, y)
    end = asp * ux + uy
    fold = end + (-R - 0.001 - end) * s
    t = vx * ux + vy * uy
    dx = t - fold
    dark = 0.5 * st * np.exp(-np.maximum(0.0, dx - R) / (0.09 + 0.06 * sf)) * min(1.0, min(s, 1 - s) * 10.0)
    out = B * np.clip(1.0 - dark, 0.0, 1.0)[..., None]
    flat = dx <= 0
    out[flat] = A[flat]

    def lay(rows, where, paint):
        """Put the page points at distance `where` along the turn on the pixels `rows`, if they are on the page."""
        gx, gy = vx[rows] + ux * (where - t[rows]), vy[rows] + uy * (where - t[rows])
        on = (gx >= 0) & (gy >= 0) & (gx <= asp) & (gy <= 1)
        r, c = np.nonzero(rows)
        out[r[on], c[on]] = paint(_sample(A, gx[on] / asp, gy[on]), dx[rows][on])

    curl = (dx > 0) & (dx <= R)
    arc = R * np.arcsin(np.minimum(1.0, dx[curl] / R))
    lay(curl, fold + arc, lambda c, d: c * (1 - 0.35 * d / R)[:, None])
    paper = np.float32([0.98, 0.96, 0.92]) * 255.0
    lay(curl, fold + math.pi * R - arc, lambda c, d: (c * 0.10 + paper * 0.90) * (1 - 0.45 * (d / R) ** 2)[:, None])
    over = flat & (dx > -end)
    lay(over, fold + math.pi * R - dx[over], lambda c, d: (c * 0.10 + paper * 0.90) * (1 - 0.10 * np.exp(d / 0.05))[:, None])
    if st < 1.0:
        return (A * (1.0 - s) + B * s) * (1.0 - st) + out * st
    return out


def _heart(A, B, s, st=1.0, sf=0.0):
    h, w = A.shape[:2]
    rx, ry, _ = _polar(h, w)
    size = max(0.001, 1.35 * s ** 1.3)
    vx, vy = rx / size, -ry / size
    edge = (vx * vx + vy * vy - 1.0 - vy * np.cbrt(np.maximum(vx * vx, 1e-7))) * size * 0.5
    ew = 0.003 + 0.06 * sf
    k = _smooth(-ew, ew, edge)[..., None]
    if st < 1.0:
        k = (1.0 - s) + (k - (1.0 - s)) * st
    c = B * (1 - k) + A * k
    glow_w = 0.022 + 0.045 * sf
    glow = np.clip(0.8 * st * np.exp(-(edge / glow_w) ** 2) * min(1.0, min(s, 1 - s) * 8.0), 0.0, 1.0)
    return 255.0 - (255.0 - c) * (1.0 - np.float32([1.0, 0.74, 0.80]) * glow[..., None])


_DRAW = {"whippan": _whippan, "crosszoom": _crosszoom, "glitch": _glitch, "ripple": _ripple, "swirl": _swirl,
         "pixelate": _pixelate, "ink": _ink, "filmburn": _filmburn, "pageturn": _pageturn, "heart": _heart}


def apply(style: str, A: np.ndarray, B: np.ndarray, s: float,
          strength: float = 1.0, softness: float = 0.0) -> np.ndarray:
    """A: photo before, B: photo after (float32 HxWx3, 0..255), s: eased progress 0..1."""
    if s <= 0.00001:
        return A
    if s >= 0.99999:
        return B
    st = max(0.0, min(2.0, float(strength)))
    sf = max(0.0, min(1.0, float(softness)))
    q = _soft_ease(float(s), sf)
    return _DRAW[style](A, B, q, st, sf).astype(np.float32)
