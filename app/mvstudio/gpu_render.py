"""16-bit OpenGL 3.3 (ModernGL) GPU MV rendering engine for SIGN2MV.

Handles:
  - Stage 1: Pure GPU acceleration for all 9 camera motions (exact Mipmap affine match
    to motion.corners()), all 30 transitions, still overlay crossfade, karaoke gold strip,
    precomputed 60-bar log-frequency spectrum, and 16-bit RGBA16F + triangular dithering.
  - Stage 2: Optional Cinema Mode using Depth Anything V2 (depth-v2.onnx) for two-layer
    near/far spiral bokeh rack focus, 1/4-res 3D ray-marched volumetric haze & dynamic
    lighting, restrained edge-safe 2.5D depth parallax, and dual-screen independent-motion
    memory echo overlays.
  - Combo B: Optional Automatic Shader Micro-Expressions (402x227 portrait mesh +
    spherical eyeball gaze + Catmull-Rom 5-point eyelid blink) driven by MediaPipe
    FaceLandmarker with strict safety gates.

Always preserves automatic fallback to SIGN2MV's original CPU/FFmpeg pipeline when
OpenGL 3.3+ is unavailable, SIGN2MV_FORCE_CPU=1, or SIGN2MV_GPU_RENDER=0.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import subprocess
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image

from ..settings import atomic_replace
from .concat import concat_path
from . import cinema, depth as depth_mod, focus, lyric_style, micro_expr as micro_mod, motion, scene_focus, shot_effects, transitions_more

SHADERS_DIR = Path(__file__).resolve().parent / "shaders"
FRAME_W, FRAME_H = 1920, 1080
KARAOKE_STRIP_Y, KARAOKE_STRIP_H = 840, 150
SPECTRUM_X, SPECTRUM_Y, SPECTRUM_W, SPECTRUM_H = 600, 992, 720, 72
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Effects before "gaze" run in shot_effects.glsl; gaze drives the portrait mesh instead.
SHADER_FX = shot_effects.KEYS.index("gaze")
SHADER_FX_MASK = (1 << SHADER_FX) - 1

TRANSITION_KEYS = [
    "fade", "fadeblack", "fadewhite",
    "slideleft", "slideright", "slideup", "slidedown",
    "wipe_lr", "wipe_rl", "wipe_tb",
    "circleopen", "circleclose", "zoomin", "zoomout",
    "hblinds", "vblinds", "diagonal", "radial",
    "dooropen", "blur",
]
TRANSITION_INDEX: Dict[str, int] = {k: i for i, k in enumerate(TRANSITION_KEYS)}
TRANSITION_INDEX["warmfade"] = 20
TRANSITION_INDEX["softwipe"] = 21
TRANSITION_INDEX.update({k: transitions_more.FIRST_KIND + i for i, k in enumerate(transitions_more.KEYS)})

_PROBE_LOCK = threading.Lock()
_PROBE_CACHE: Optional[Tuple[bool, str]] = None


def _drain(proc: subprocess.Popen) -> Callable[[], bytes]:
    """Read the encoder's messages on their own thread while frames are written to it: a full pipe of
    warnings would stop ffmpeg, and with it the render, for good. Returns a function that gives them."""
    got: List[bytes] = []
    reader = threading.Thread(target=lambda: got.append(proc.stderr.read() if proc.stderr else b""), daemon=True)
    reader.start()

    def said() -> bytes:
        reader.join(timeout=10)
        return got[0] if got else b""
    return said


def _close(pipe: Any) -> None:
    """Close the encoder's input. If it ended early, closing fails too: its exit code tells, and the next
    encoder is tried (an error here used to give up the whole GPU render)."""
    try:
        pipe.close()
    except OSError:
        pass


def gpu_render_disabled_by_env() -> bool:
    if os.environ.get("SIGN2MV_FORCE_CPU", "").strip().lower() in ("1", "true", "yes", "on"):
        return True
    if os.environ.get("SIGN2MV_GPU_RENDER", "").strip().lower() in ("0", "false", "no", "off"):
        return True
    return False


def gpu_available(force_reprobe: bool = False) -> Tuple[bool, str]:
    """Return (available, renderer_or_reason). Cached across calls."""
    global _PROBE_CACHE
    if gpu_render_disabled_by_env():
        return False, "disabled_by_env"
    with _PROBE_LOCK:
        if _PROBE_CACHE is not None and not force_reprobe:
            return _PROBE_CACHE
        try:
            import moderngl
            ctx = moderngl.create_standalone_context(require=330)
            info = f"{ctx.info.get('GL_RENDERER', 'OpenGL')} ({ctx.info.get('GL_VERSION', '')})"
            ctx.release()
            _PROBE_CACHE = (True, info)
        except Exception as exc:  # noqa: BLE001
            _PROBE_CACHE = (False, f"{type(exc).__name__}: {str(exc)[:200]}")
        return _PROBE_CACHE


def _read_shader(name: str) -> str:
    return (SHADERS_DIR / name).read_text(encoding="utf-8")


def _ease(q: float) -> float:
    q = max(0.0, min(1.0, float(q)))
    return q * q * (3.0 - 2.0 * q)


def _blend_tuple(a: Sequence[float], b: Sequence[float], u: float) -> Tuple[float, ...]:
    return tuple(float(x) + (float(y) - float(x)) * u for x, y in zip(a, b))


def corners_to_affine(c: Sequence[float], w: float = FRAME_W, h: float = FRAME_H) -> Tuple[Tuple[float, float], Tuple[float, float], Tuple[float, float]]:
    """Convert motion.corners() 8-tuple to normalized (c0, du, dv) matching motion.warp() pixel-for-pixel."""
    x0, y0, x1, y1, x2, y2 = float(c[0]), float(c[1]), float(c[2]), float(c[3]), float(c[4]), float(c[5])
    c0 = (x0 / w, y0 / h)
    du = ((x1 - x0) / w, (y1 - y0) / h)
    dv = ((x2 - x0) / w, (y2 - y0) / h)
    return c0, du, dv


def director_camera_to_affine(
    movement: Sequence[Sequence[float]],
    u: float,
) -> Tuple[Tuple[float, float], Tuple[float, float], Tuple[float, float]]:
    """Convert My_song/director.json [zoom, x_margin, y_margin, degrees] x2 into normalized (c0, du, dv)."""
    m = 0.34 * u + 0.66 * _ease(u)
    z, ax, ay, deg = _blend_tuple(movement[0], movement[1], m)
    z = max(1.0, float(z))
    ar_y = FRAME_H / float(FRAME_W)  # 0.5625
    # Respect both image edges even when the requested zoom cannot cover a roll.
    max_roll = math.asin(min(1., (z - 1.) * ar_y))
    theta = max(-max_roll, min(max_roll, math.radians(float(deg))))
    padx = abs(math.sin(theta)) * ar_y * 0.5
    pady = abs(math.sin(theta)) / ar_y * 0.5
    x = min(max((z - 1.0) * ax, padx), max(padx, z - 1.0 - padx))
    y = min(max((z - 1.0) * ay, pady), max(pady, z - 1.0 - pady))
    cx = (0.5 + x) / z
    cy = (0.5 + y) / z
    co, si = math.cos(theta), math.sin(theta)
    # Match river.frag: p = cam.yz + mat2(cos, sin, -sin, cos) * ((uv - 0.5)*ar) / (ar * z)
    # In GLSL column-major mat2(co, si, -si, co):
    # dx' = co * dx - si * dy_ar ; dy_ar' = si * dx + co * dy_ar
    du = (co / z, (si / ar_y) / z)
    dv = ((-si * ar_y) / z, co / z)
    c0 = (cx - 0.5 * du[0] - 0.5 * dv[0], cy - 0.5 * du[1] - 0.5 * dv[1])
    return c0, du, dv


def echo_camera_to_affine(
    cam_path: Sequence[Sequence[float]],
    focus: Sequence[float],
    k: float,
) -> Tuple[Tuple[float, float], Tuple[float, float], Tuple[float, float], Tuple[float, float]]:
    """Return (c0, du, dv, anchor_xy) for dual-screen echo independent camera."""
    m = 0.42 * k + 0.58 * _ease(k)
    x, y, z = _blend_tuple(cam_path[0], cam_path[1], m)
    z = max(1.0, float(z))
    fx, fy = float(focus[0]), float(focus[1])
    cx = fx + (0.5 - x) / z
    cy = fy + (0.5 - y) / z
    du = (1.0 / z, 0.0)
    dv = (0.0, 1.0 / z)
    c0 = (cx - 0.5 / z, cy - 0.5 / z)
    return c0, du, dv, (float(x), float(y))


def _hex_to_rgb01(color_hex: str) -> Tuple[float, float, float]:
    h = str(color_hex or "#f5d787").lstrip("#")
    if len(h) != 6:
        h = "f5d787"
    return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0)


def precompute_spectrum(
    audio_file: str,
    total_frames: int,
    fps: int,
    ffmpeg_bin: str = "ffmpeg",
    n_bars: int = 60,
) -> np.ndarray:
    """Compute (total_frames, n_bars) float32 log-frequency spectrum in [0, 1] using rFFT.

    Matches FFmpeg showfreqs(mode=bar, ascale=cbrt, fscale=log, win_size=2048) appearance
    in <0.5s for a 4-minute song, eliminating CPU showfreqs + colorkey overhead.
    """
    if total_frames <= 0 or not audio_file or not os.path.exists(audio_file):
        return np.zeros((max(1, total_frames), n_bars), dtype=np.float32)

    sr = 48000
    mono: Optional[np.ndarray] = None
    try:
        import soundfile as sf
        data, file_sr = sf.read(audio_file, dtype="float32", always_2d=True)
        mono = data.mean(axis=1)
        sr = int(file_sr)
    except Exception:
        try:
            cmd = [
                ffmpeg_bin, "-v", "error", "-i", audio_file,
                "-ac", "1", "-ar", "48000", "-f", "f32le", "pipe:1",
            ]
            raw = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
            mono = np.frombuffer(raw, dtype=np.float32)
            sr = 48000
        except Exception:
            return np.zeros((total_frames, n_bars), dtype=np.float32)

    if mono is None or mono.size < 256:
        return np.zeros((total_frames, n_bars), dtype=np.float32)

    win_size = 2048
    window = np.hanning(win_size).astype(np.float32)
    freqs = np.fft.rfftfreq(win_size, d=1.0 / sr)
    # 60 logarithmically spaced frequency bins from 55 Hz to min(14000 Hz, Nyquist*0.92)
    f_lo = 55.0
    f_hi = min(14000.0, sr * 0.46)
    edges = np.geomspace(f_lo, f_hi, n_bars + 1)
    bin_ranges: List[Tuple[int, int]] = []
    for b in range(n_bars):
        i0 = int(np.searchsorted(freqs, edges[b], side="left"))
        i1 = int(np.searchsorted(freqs, edges[b + 1], side="right"))
        i0 = max(1, min(len(freqs) - 1, i0))
        i1 = max(i0 + 1, min(len(freqs), i1))
        bin_ranges.append((i0, i1))

    hop = sr / float(fps)
    out = np.zeros((total_frames, n_bars), dtype=np.float32)
    n_samples = mono.size
    for f in range(total_frames):
        center = int(round(f * hop))
        s0 = center - win_size // 2
        s1 = s0 + win_size
        if s0 >= 0 and s1 <= n_samples:
            seg = mono[s0:s1]
        else:
            seg = np.zeros(win_size, dtype=np.float32)
            src0 = max(0, s0)
            src1 = min(n_samples, s1)
            if src1 > src0:
                seg[src0 - s0:src1 - s0] = mono[src0:src1]
        mag = np.abs(np.fft.rfft(seg * window)) / (win_size * 0.25)
        for b, (i0, i1) in enumerate(bin_ranges):
            out[f, b] = float(np.max(mag[i0:i1]))

    # Cube-root perceptual scaling + adaptive peak normalization + smooth attack/release
    out = np.cbrt(np.maximum(out, 0.0))
    scale = float(np.percentile(out, 99.3)) if out.size else 1.0
    if scale > 1e-5:
        out = np.clip(out / scale, 0.0, 1.0)
    # Slight temporal smoothing so 60fps bars look silky rather than jittery
    attack = 0.72
    release = 0.28
    for f in range(1, total_frames):
        prev = out[f - 1]
        cur = out[f]
        alpha = np.where(cur >= prev, attack, release)
        out[f] = prev + alpha * (cur - prev)
    return out


class GpuFrameSession:
    """Reusable OpenGL 3.3 (ModernGL) 16-bit rendering context for MV synthesis and verification."""

    def __init__(self, out_w: int = FRAME_W, out_h: int = FRAME_H, max_cached_plates: int = 8):
        import moderngl

        self.out_w = int(out_w)
        self.out_h = int(out_h)
        self.max_cached_plates = int(max_cached_plates)
        self.ctx = moderngl.create_standalone_context(require=330)
        self.renderer_name = str(self.ctx.info.get("GL_RENDERER", "OpenGL"))

        quad_src = _read_shader("quad.vert")
        self.p_haze = self.ctx.program(vertex_shader=quad_src, fragment_shader=_read_shader("cinema_haze.frag"))
        self.v_haze = self.ctx.vertex_array(self.p_haze, [])

        effects = _read_shader("shot_effects.glsl").replace("// #include shot_effects_more.glsl", _read_shader("shot_effects_more.glsl"))
        look = _read_shader("motion_look.frag").replace("// #include shot_effects.glsl", effects)
        self.p_look = self.ctx.program(vertex_shader=quad_src, fragment_shader=look)
        self.v_look = self.ctx.vertex_array(self.p_look, [])

        trans = _read_shader("transitions.frag").replace("// #include transitions_more.glsl", _read_shader("transitions_more.glsl"))
        self.p_trans = self.ctx.program(vertex_shader=quad_src, fragment_shader=trans)
        self.v_trans = self.ctx.vertex_array(self.p_trans, [])

        self.p_comp = self.ctx.program(vertex_shader=quad_src, fragment_shader=_read_shader("composite.frag"))
        self.v_comp = self.ctx.vertex_array(self.p_comp, [])

        # Micro-expression 402x227 portrait mesh
        self.p_micro = self.ctx.program(
            vertex_shader=_read_shader("micro_expr.vert"),
            fragment_shader=_read_shader("micro_expr.frag"),
        )
        w0, h0 = 402, 227
        grid = np.indices((h0, w0))[::-1].transpose(1, 2, 0).astype("f4") / np.float32([w0 - 1, h0 - 1])
        ix = (
            np.arange(w0 * h0, dtype="i4").reshape(h0, w0)[:-1, :-1].ravel()[:, None]
            + np.int32([0, 1, w0, w0, w0 + 1, 1])
        ).astype("i4")
        self._micro_vbo = self.ctx.buffer(grid.tobytes())
        self._micro_ibo = self.ctx.buffer(ix.tobytes())
        self.v_micro = self.ctx.vertex_array(self.p_micro, [(self._micro_vbo, "2f", "st")], self._micro_ibo)

        # Bind fixed sampler slots
        self._setu(self.p_haze, weather=0)
        self._setu(self.p_look, plate=0, glow=1, field=2, depthMap=3, people=4)
        self._setu(self.p_trans, texA=0, texB=1, texEcho=2)
        self._setu(self.p_comp, bgTex=0, ovA=1, ovB=2, karaTex=3)
        self._setu(self.p_micro, pic=0)

        # Deterministic repeating 256x256 noise texture for volumetric haze / leaf dapple
        rng = np.random.default_rng(816)
        noise_bytes = rng.integers(0, 256, (256, 256), dtype="uint8").tobytes()
        self.t_weather = self._tex((256, 256), 1, noise_bytes, "f1", repeat=True)
        # Neutral fallback depth texture (flat 0.5) when depth map is not needed
        self.t_flat_depth = self._tex((16, 9), 1, np.full((9, 16), 0.5, dtype="<f4").tobytes(), "f4")
        self.t_flat_depth.build_mipmaps()
        # Empty transparent RGBA dummy texture
        self.t_empty_rgba = self._tex((4, 4), 4, bytes(4 * 4 * 4), "f1")

        # 16-bit RGBA16F internal render targets
        self.t_haze = self._tex((480, 270), 4, None, "f2")
        self.fb_haze = self.ctx.framebuffer([self.t_haze])

        self.t_views = [self._tex((FRAME_W, FRAME_H), 4, None, "f2") for _ in range(3)]
        self.fb_views = [self.ctx.framebuffer([t]) for t in self.t_views]

        self.t_micro = [self._tex((FRAME_W, FRAME_H), 4, None, "f2") for _ in range(2)]
        self.fb_micro = [self.ctx.framebuffer([t]) for t in self.t_micro]

        self.t_mix = self._tex((FRAME_W, FRAME_H), 4, None, "f2")
        self.fb_mix = self.ctx.framebuffer([self.t_mix])

        # Output FBO at target render resolution (1080p or 720p), 8-bit RGB (3 channels)
        self.t_out = self._tex((self.out_w, self.out_h), 3, None, "f1")
        self.fb_out = self.ctx.framebuffer([self.t_out])

        # LRU texture caches
        self._plates: "OrderedDict[str, Any]" = OrderedDict()
        self._depths: "OrderedDict[str, Any]" = OrderedDict()
        self._mattes: "OrderedDict[str, Any]" = OrderedDict()
        self.person_maps = {}
        self._overlays: "OrderedDict[str, Any]" = OrderedDict()
        self._kara: "OrderedDict[str, Any]" = OrderedDict()
        self._kara_src: Dict[str, Any] = {}

    def __enter__(self) -> "GpuFrameSession":
        return self

    def __exit__(self, *exc) -> None:
        self.release()

    def _tex(self, size: Tuple[int, int], ch: int, data: Optional[bytes], dtype: str = "f1", repeat: bool = False):
        t = self.ctx.texture(size, ch, data, dtype=dtype, alignment=1)
        t.repeat_x = repeat
        t.repeat_y = repeat
        return t

    @staticmethod
    def _setu(prog, **kv) -> None:
        for k, v in kv.items():
            if k in prog:
                prog[k].value = v

    def upload_plate(self, key: str, img: Image.Image):
        if key in self._plates:
            self._plates.move_to_end(key)
            return self._plates[key]
        while len(self._plates) >= self.max_cached_plates:
            _, old = self._plates.popitem(last=False)
            old.release()
        rgb = img.convert("RGB")
        if rgb.size != (FRAME_W, FRAME_H):
            rgb = rgb.resize((FRAME_W, FRAME_H), Image.Resampling.LANCZOS)
        t = self._tex(rgb.size, 3, rgb.tobytes(), "f1")
        t.build_mipmaps()
        self._plates[key] = t
        return t

    def person_texture(self, key):
        if key not in self.person_maps:
            return self.t_empty_rgba
        if key in self._mattes:
            self._mattes.move_to_end(key)
        else:
            if len(self._mattes) >= self.max_cached_plates:
                self._mattes.popitem(last=False)[1].release()
            mat = self.person_maps[key]
            self._mattes[key] = self._tex((mat.shape[1], mat.shape[0]), 3, mat.tobytes())
        return self._mattes[key]

    def upload_depth(self, key: str, z: Optional[np.ndarray]):
        if z is None:
            return self.t_flat_depth
        if key in self._depths:
            self._depths.move_to_end(key)
            return self._depths[key]
        while len(self._depths) >= self.max_cached_plates:
            _, old = self._depths.popitem(last=False)
            old.release()
        zf = np.ascontiguousarray(z, dtype="<f4")
        t = self._tex((zf.shape[1], zf.shape[0]), 1, zf.tobytes(), "f4")
        t.build_mipmaps()
        self._depths[key] = t
        return t

    def upload_overlay(self, key: str, img: Optional[Image.Image]):
        if img is None:
            return self.t_empty_rgba
        if key in self._overlays:
            self._overlays.move_to_end(key)
            return self._overlays[key]
        while len(self._overlays) >= 12:
            _, old = self._overlays.popitem(last=False)
            old.release()
        rgba = img.convert("RGBA")
        if rgba.size != (FRAME_W, FRAME_H):
            rgba = rgba.resize((FRAME_W, FRAME_H), Image.Resampling.LANCZOS)
        t = self._tex(rgba.size, 4, rgba.tobytes(), "f1")
        self._overlays[key] = t
        return t

    def upload_karaoke(self, key: str, img: Optional[Image.Image], *, update=False):
        if img is None:
            return self.t_empty_rgba
        if key in self._kara:
            self._kara.move_to_end(key)
            if update and self._kara_src.get(key) is not img:
                rgba = img if img.mode == "RGBA" else img.convert("RGBA")
                self._kara[key].write(rgba.tobytes())
                self._kara_src[key] = img
            return self._kara[key]
        while len(self._kara) >= 24:
            old_k, old = self._kara.popitem(last=False)
            self._kara_src.pop(old_k, None)
            old.release()
        rgba = img if img.mode == "RGBA" else img.convert("RGBA")
        t = self._tex(rgba.size, 4, rgba.tobytes(), "f1")
        self._kara[key] = t
        self._kara_src[key] = img
        return t

    def _run_micro_expr(
        self,
        plate_tex,
        faces: Sequence[Dict[str, Any]],
        sec: float,
        total: float,
        shot_id: int,
        mood: str,
        strength: float,
        gaze_override=None,
        body_override=False,
    ):
        """Apply safety-gated micro-expression shader for up to 2 faces; returns resulting texture."""
        if not faces or (strength <= 0.01 and not gaze_override):
            return plate_tex
        cur = plate_tex
        for fi, face in enumerate(faces[:2]):
            u = micro_mod.eval_face_uniforms(face, sec, total, shot_id, fi, mood=mood, strength=strength)
            if strength <= .01:
                # Gaze alone never introduces an unrequested blink or facial pose.
                u = {key: 0. for key in u}
            if gaze_override is not None:
                valid = all(face.get(k) for k in ("gaze_ok", "blink_l_ok", "blink_r_ok"))
                if valid and not face.get("glasses"):
                    # Rotate both eyes together, without borrowing the blink
                    # curve when the director requested only a glance.
                    glance = gaze_override * (1. - .82*u["blink"])
                    u["gaze"] = (.070*glance*face.get("yaw", 1.), .013*glance)
                else:
                    u["gaze"] = (0., 0.)
            if body_override:
                u["breath"] = 0.
            self.fb_micro[fi].use()
            self.ctx.viewport = (0, 0, FRAME_W, FRAME_H)
            cur.use(0)
            left = face.get("left") or [0.0] * 10
            right = face.get("right") or [0.0] * 10
            self._setu(
                self.p_micro,
                origin=tuple(face.get("origin", (0.0, 0.0))),
                sz=(float(FRAME_W), float(FRAME_H)),
                eyes=tuple(face["eyes"]),
                lips=tuple(face["lips"]),
                s=float(face["scale"]),
                yaw=float(face.get("yaw", 1.0)),
                blink=u["blink"],
                blinkL=u["blinkL"],
                blinkR=u["blinkR"],
                gaze=u["gaze"],
                brow=u["brow"],
                mouth=u["mouth"],
                pitch=u["pitch"],
                breath=u["breath"],
                tense=u["tense"],
                leftBound=(float(left[0]), float(left[1])),
                topL=(float(left[2]), float(left[3]), float(left[4]), float(left[5])),
                botL=(float(left[6]), float(left[7]), float(left[8]), float(left[9])),
                rightBound=(float(right[0]), float(right[1])),
                topR=(float(right[2]), float(right[3]), float(right[4]), float(right[5])),
                botR=(float(right[6]), float(right[7]), float(right[8]), float(right[9])),
                lidSkinL=tuple(float(v) for v in face.get("lid_skin_l", (0.72, 0.56, 0.48))),
                lidSkinR=tuple(float(v) for v in face.get("lid_skin_r", (0.72, 0.56, 0.48))),
                lidRoom=tuple(float(v) for v in face.get("lid_room", (18.0, 18.0))),
            )
            self.v_micro.render()
            cur = self.t_micro[fi]
        cur.build_mipmaps(max_level=5)
        return cur

    def render_scene_slot(
        self,
        slot: int,
        plate_tex,
        depth_tex,
        affine: Tuple[Tuple[float, float], Tuple[float, float], Tuple[float, float]],
        *,
        cinema_cfg: Optional[Dict[str, Any]] = None,
        u: float = 0.0,
        t: float = 0.0,
        shot_id: int = 1,
        duo_mode: bool = False,
        micro_faces: Optional[Sequence[Dict[str, Any]]] = None,
        micro_sec: float = 0.0,
        micro_total: float = 4.0,
        micro_mood: str = "neutral",
        micro_strength: float = 0.0,
    ) -> None:
        """Render one photo layer into self.fb_views[slot] (16-bit RGBA16F)."""
        c0, du, dv = affine
        src_tex = plate_tex
        cfg = cinema_cfg or {}
        cues = cfg.get("effects") if cfg.get("cinema_on") and not duo_mode else {}
        flags, params, boxes = shot_effects.frame(cues, u, t) if cues else (0, [], [])
        gaze = params[shot_effects.KEYS.index("gaze")][0] if cues and "gaze" in cues else None
        if gaze:
            spec = cues["gaze"] if isinstance(cues["gaze"], dict) else {}
            start = spec.get("on", 0.)
            span = spec.get("off", 1.) - start
            phase = (u-start)/span
            step = min(.16, .17/max(.1, span*micro_total))
            gaze *= _ease((phase-.22)/step) - .67*_ease((phase-.69)/step)
        if micro_faces and (micro_strength > 0.01 or gaze) and not duo_mode:
            src_tex = self._run_micro_expr(
                plate_tex, micro_faces, micro_sec, micro_total, shot_id, micro_mood, micro_strength,
                gaze, bool(cues and "breathing" in cues),
            )

        cinema_on = bool(cinema_cfg and cinema_cfg.get("cinema_on"))
        light_on = bool(cinema_on and cinema_cfg.get("light_on"))
        bokeh_on = bool(cinema_on and cinema_cfg.get("bokeh_on"))
        parallax_on = bool(cinema_on and cinema_cfg.get("parallax_on") and not duo_mode)

        if light_on:
            warm = float(cinema_cfg.get("warm", 0.65))
            light_pt = tuple(cinema_cfg.get("light_xy", (0.78, 0.24)))
            rays = float(cinema_cfg.get("rays", 0.85)) * (0.75 if duo_mode else 1.0)
            light_power = rays * (0.083 + 0.058 * math.sin(shot_id * 1.61 + 5.61 * u))
            axis = (0.37 if light_pt[0] < 0.5 else -0.37, 0.81 if light_pt[1] < 0.61 else -0.48)
            day_style = int(bool(cinema_cfg.get("day_style", False)))
            ctime = t + shot_id * 7.0
            self.fb_haze.use()
            self.ctx.viewport = (0, 0, 480, 270)
            self.t_weather.use(0)
            self._setu(
                self.p_haze,
                c0=c0, du=du, dv=dv,
                keyPos=light_pt, axis=axis,
                tint=(0.71 + 0.29 * warm, 0.81 - 0.113 * warm, 1.0 - 0.59 * warm),
                t=ctime, mag=light_power, style=day_style,
            )
            self.v_haze.render(vertices=3)
        else:
            warm = float(cfg.get("warm", .65))
            light_pt = tuple(cfg.get("light_xy", (.78, .24)))
            rays = 0.0
            day_style = 0
            ctime = t

        # Keep explicitly authored focus pulls. Automatic plans use source-image
        # coordinates, so the eyes follow the camera and the parallax warp.
        schedule = cinema_cfg.get("auto_focus") if cinema_cfg and bokeh_on else None
        # Retain the protective lighting mask in the reference and fallback.
        mask_plan = cinema_cfg.get("auto_focus") if cinema_cfg else None
        heads = mask_plan["subjects"] if mask_plan else []
        kind, travel, sweep = focus.lens_settings(schedule, u) if schedule and not duo_mode else (int(bool(mask_plan)), 0., (0., 0.))
        def head(i):
            if i >= len(heads):
                return (-2., -2., 0.)
            return (*heads[i]["center"], heads[i]["size"])

        rack_val = 0.0
        if bokeh_on and not duo_mode and cinema_cfg.get("rack"):
            r = cinema_cfg["rack"]
            on_u, off_u = float(r.get("on", 0.14)), float(r.get("off", 0.55))
            rack_val = _ease((u - on_u) / max(1e-4, off_u - on_u))
            if not r.get("reverse", False):
                rack_val = 1.0 - rack_val
            if cinema_cfg.get("has_echo"):
                rack_val *= 0.65

        # Parallax shift derived from camera travel progress (u - 0.5)
        p_shift = (0.0, 0.0)
        if parallax_on:
            p_amp = float(cinema_cfg.get("parallax_amp", 0.015))
            p_dir = cinema_cfg.get("parallax_dir", (1.0, 0.18))
            p_shift = (float(p_dir[0]) * p_amp * (u - 0.5), float(p_dir[1]) * p_amp * (u - 0.5))

        self.fb_views[slot].use()
        self.ctx.viewport = (0, 0, FRAME_W, FRAME_H)
        src_tex.use(0)
        self.t_haze.use(1)
        self.t_weather.use(2)
        depth_tex.use(3)
        # A GLSL int holds 31 usable bits; effects past that go in the second word.
        self._setu(self.p_look, fxFlags=flags & SHADER_FX_MASK & 0x7fffffff, fxFlags2=(flags & SHADER_FX_MASK) >> 31)
        if flags & SHADER_FX_MASK:
            anchors = list(cfg.get("fx_heads", [])) + [(-2., -2., 0.)]*2
            self.person_texture(cfg.get("fx_map")).use(4)
            shapes, tints = shot_effects.styles(cues)
            self._setu(self.p_look, fx=params[:SHADER_FX], fxBox=boxes, fxHead=anchors[:2], fxShape=shapes, fxTint=tints)
            path, timing, erase = shot_effects.meteor_uniforms(
                cues.get("meteor", 0), float(u) * float(cfg.get("fx_run_seconds", 0.)))
            self._setu(self.p_look, meteorPath=path, meteorTime=timing, meteorErase=erase)
        self._setu(
            self.p_look,
            c0=c0, du=du, dv=dv,
            canvasSize=(float(FRAME_W), float(FRAME_H)),
            cinemaOn=1 if cinema_on else 0,
            bokehOn=1 if bokeh_on else 0,
            autoFocus=kind, entryWeight=travel, sweep=sweep,
            authoredSweep=int(bool(cinema_cfg and cinema_cfg.get("authored_sweep") and not duo_mode)),
            headA=head(0), headB=head(1),
            secondZ=float(cinema_cfg.get("second_z", cinema_cfg.get("focal_z", 0.5))) if cinema_cfg else 0.5,
            lightOn=1 if light_on else 0,
            parallaxOn=1 if parallax_on else 0,
            dayStyle=day_style,
            shotId=int(shot_id),
            focusPt=tuple(cinema_cfg.get("focus_xy", (0.5, 0.42))) if cinema_cfg else (0.5, 0.42),
            secondPt=tuple(cinema_cfg.get("second_xy", (-2.0, -2.0))) if cinema_cfg else (-2.0, -2.0),
            lightPt=light_pt,
            otherPt=tuple(cinema_cfg.get("other_xy", (-2.0, -2.0))) if cinema_cfg else (-2.0, -2.0),
            parallaxShift=p_shift,
            u=float(u), t=float(ctime),
            actor=1.0 if (cinema_cfg and cinema_cfg.get("has_actor")) else 0.0,
            rack=float(rack_val),
            warm=float(warm),
            focalZ=float(cinema_cfg.get("focal_z", 0.5)) if cinema_cfg else 0.5,
            otherZ=float(cinema_cfg.get("other_z", 0.5)) if cinema_cfg else 0.5,
            rangeZ=float(cinema_cfg.get("focus_range", 0.48)) if cinema_cfg else 0.48,
            aperture=float(cinema_cfg.get("aperture", 5.5)) * (0.56 if duo_mode else 1.0) if cinema_cfg else 0.0,
            boost=float(cinema_cfg.get("boost", 8.2)) if cinema_cfg else 0.0,
            rays=float(rays),
            waterline=float(cinema_cfg.get("waterline", 0.0)) if cinema_cfg else 0.0,
            vignette=float(cinema_cfg.get("vignette", 0.0)) if cinema_cfg else 0.0,
        )
        self.v_look.render(vertices=3)

    def composite_frame(
        self,
        *,
        trans_kind: int = -1,
        trans_s: float = 0.0,
        sign_x: float = 1.0,
        trans_strength: float = 1.0,
        trans_softness: float = 0.0,
        echo_params: Optional[Dict[str, Any]] = None,
        ov_a_tex=None,
        ov_b_tex=None,
        ov_blend: float = 0.0,
        kara_tex=None,
        spec_bars: Optional[Sequence[float]] = None,
        spec_color_rgb: Tuple[float, float, float] = (0.96, 0.84, 0.53),
        dither_amp: float = 1.0 / 255.0,
        frame_seed: float = 0.0,
    ) -> bytes:
        """Run Pass 2 (transitions + dual-screen echo) and Pass 3 (overlays + spectrum + dithering).

        Returns raw RGB24 bytes of size (out_w * out_h * 3) in top-down row order.
        """
        # Pass 2: transitions & dual-screen echo -> fb_mix (16-bit)
        if trans_kind == 19:
            self.t_views[0].build_mipmaps(max_level=5)
            self.t_views[1].build_mipmaps(max_level=5)
        if echo_params and echo_params.get("mist", 0.0) > 0.01:
            self.t_views[0].build_mipmaps(max_level=5)

        self.fb_mix.use()
        self.ctx.viewport = (0, 0, FRAME_W, FRAME_H)
        self.t_views[0].use(0)
        self.t_views[1].use(1)
        self.t_views[2].use(2)

        ep = echo_params or {}
        self._setu(
            self.p_trans,
            canvasSize=(float(FRAME_W), float(FRAME_H)),
            transKind=int(trans_kind),
            s=float(trans_s),
            signX=float(sign_x),
            transStrength=float(trans_strength),
            transSoftness=float(trans_softness),
            echoStrength=float(ep.get("strength", 0.0)),
            echoPeak=float(ep.get("peak", 1.0)),
            echoSide=float(ep.get("side", 1.0)),
            echoSeam=float(ep.get("seam", 0.5)),
            echoFeather=float(ep.get("feather", 0.13)),
            echoProgress=float(ep.get("progress", 0.5)),
            echoVeil=float(ep.get("veil", 1.0)),
            echoMist=float(ep.get("mist", 0.0)),
            echoAnchor=tuple(ep.get("anchor", (0.5, 0.5))),
        )
        self.v_trans.render(vertices=3)

        # If downscaling (720p), mipmap t_mix for crisp anti-aliased downsample
        if self.out_w != FRAME_W or self.out_h != FRAME_H:
            self.t_mix.build_mipmaps(max_level=3)

        # Pass 3: overlays + karaoke + spectrum + triangular dithering -> fb_out (8-bit RGB)
        self.fb_out.use()
        self.ctx.viewport = (0, 0, self.out_w, self.out_h)
        self.t_mix.use(0)
        (ov_a_tex if ov_a_tex is not None else self.t_empty_rgba).use(1)
        (ov_b_tex if ov_b_tex is not None else self.t_empty_rgba).use(2)
        (kara_tex if kara_tex is not None else self.t_empty_rgba).use(3)

        has_spec = spec_bars is not None
        bars60 = list(spec_bars) if has_spec else [0.0] * 60
        if len(bars60) < 60:
            bars60.extend([0.0] * (60 - len(bars60)))

        self._setu(
            self.p_comp,
            ovBlend=float(ov_blend),
            hasOvA=1 if ov_a_tex is not None else 0,
            hasOvB=1 if ov_b_tex is not None else 0,
            hasKara=1 if kara_tex is not None else 0,
            karaRect=(0.0, KARAOKE_STRIP_Y / float(FRAME_H), 1.0, KARAOKE_STRIP_H / float(FRAME_H)),
            specOn=1 if has_spec else 0,
            specRect=(
                SPECTRUM_X / float(FRAME_W),
                SPECTRUM_Y / float(FRAME_H),
                SPECTRUM_W / float(FRAME_W),
                SPECTRUM_H / float(FRAME_H),
            ),
            specColor=spec_color_rgb,
            specBars=bars60[:60],
            ditherAmp=float(dither_amp),
            frameSeed=float(frame_seed),
        )
        self.v_comp.render(vertices=3)
        return self.fb_out.read(components=3, alignment=1)

    def release(self) -> None:
        for cache in (self._plates, self._depths, self._mattes, self._overlays, self._kara):
            for tex in cache.values():
                try:
                    tex.release()
                except Exception:
                    pass
            cache.clear()
        self._kara_src.clear()
        for obj in (
            self.v_haze, self.v_look, self.v_trans, self.v_comp, self.v_micro,
            self._micro_vbo, self._micro_ibo,
            self.p_haze, self.p_look, self.p_trans, self.p_comp, self.p_micro,
            self.fb_haze, *self.fb_views, *self.fb_micro, self.fb_mix, self.fb_out,
            self.t_weather, self.t_flat_depth, self.t_empty_rgba,
            self.t_haze, *self.t_views, *self.t_micro, self.t_mix, self.t_out,
            self.ctx,
        ):
            try:
                obj.release()
            except Exception:
                pass


def render_mv_gpu(
    proj: Dict[str, Any],
    *,
    timeline: Sequence[Dict[str, Any]],
    seg_paths: Sequence[str],
    bounds: Sequence[Tuple[int, int, int]],
    run_of: Sequence[int],
    run_first: Sequence[int],
    mplan: Sequence[Tuple[str, int]],
    m_amt: float,
    eased: bool,
    trans_plan: Sequence[str],
    kara_on: bool,
    kara_frames_fn: Callable[[int], List[Tuple[int, int]]],
    gold_end_fn: Callable[[int], int],
    render_bg_fn: Callable[[int], Image.Image],
    render_ov_fn: Callable[[int], Image.Image],
    render_kara_fn: Callable[[int, int], Image.Image],
    spec_ranges: Sequence[Tuple[float, float]],
    spec_color_hex: str,
    audio_file: str,
    frames_dir: str,
    tmp_out: str,
    out_h: int,
    fps: int,
    spec_label: str,
    attempts: Sequence[Tuple[str, List[str], str]],
    encoder_args_fn: Callable[[List[str], int, int], List[str]],
    encoder_labels: Dict[str, str],
    ffmpeg_bin: str,
    use_seg_cache: bool,
    chunk_splits: Sequence[Tuple[int, int]],
    update_progress: Callable[..., None],
    check_cancel: Callable[[], None],
    set_active_proc: Callable[[Any], None],
    lyric_video: bool = False,
    run_prints: Sequence[Optional[str]] = (),
    header_sig: str = "",
    captions=None,
    trans_specs: Optional[Sequence[Dict[str, Any]]] = None,
) -> Tuple[str, int, int, Dict[str, Any]]:
    """Render full MV on GPU (16-bit ModernGL -> hardware encoder), returning
    (encoder_used, cache_reused, cache_total, stats_dict).
    """
    ok_gl, gl_info = gpu_available()
    if not ok_gl:
        raise RuntimeError(f"GPU OpenGL unavailable: {gl_info}")

    out_w = FRAME_W * out_h // FRAME_H
    total_frames = bounds[-1][2] if bounds else 0
    if total_frames <= 0:
        raise RuntimeError("Empty MV timeline (0 frames)")

    # Build run spans matching core._motion_streams exactly
    n_lines = len(timeline)
    n_runs = len(run_first)
    spans: List[Tuple[int, int]] = []
    for r in range(n_runs):
        i0 = run_first[r]
        i1 = (run_first[r + 1] - 1) if r + 1 < n_runs else (n_lines - 1)
        f_start = bounds[i0 - 1][1] if i0 > 0 else 0
        f_end = bounds[i1][2]
        spans.append((f_start, f_end))

    cinema_on = cinema.cinema_enabled(proj) and not lyric_video
    micro_on = cinema.micro_expr_enabled(proj) and not lyric_video
    micro_strength = float(proj.get("cinema_micro_strength", 0.85) or 0.85)
    preset = cinema.preset_params(proj)
    mood_auto = bool(proj.get("cinema_mood_auto", True))

    # Infer mood per segment (for cinema lighting, mood-driven motion, micro-expressions)
    moods = [cinema.infer_segment_mood(proj, seg, i, n_lines) for i, seg in enumerate(timeline)]

    from . import cards, core
    line_prints = [run_prints[r] if run_prints else core._photo_print(path) if path else None
                   for r, path in zip(run_of, seg_paths)]
    line_director = cinema.director_track(proj, timeline, seg_paths, line_prints)
    run_fx = [shot_effects.settings(proj, timeline[i], line_director[i], line_prints[i])
              if cinema_on else {} for i in run_first]
    auto_fx = cinema_on and proj.get("cinema_fx_mode") == "auto"
    card_record = cards.read_record(proj["illust_dir"])["cards"] if proj.get("illust_dir") else {}
    last = [i - 1 for i in run_first[1:]] + [n_lines - 1]
    # Never replace director keyframes, a fixed choice, or a per-photo override.
    eff_mplan = list(mplan)
    amounts = [m_amt] * n_runs
    turns = {}
    adaptive = set()
    if cinema_on and mood_auto and motion.enabled(proj) and proj.get("motion_mode") != "fixed":
        own = proj.get("photo_motion") if isinstance(proj.get("photo_motion"), dict) else {}
        for r in range(n_runs):
            first_idx = run_first[r]
            if (eff_mplan[r][0] == "none" or (own and (not run_prints or run_prints[r] in own))
                    or any(line_director[i].get("movement") for i in range(first_idx, last[r]+1))):
                continue
            adaptive.add(r)
            eff_mplan[r], pivot = cinema.phrase_camera(moods[first_idx], r, bounds, first_idx, last[r], fps)
            if pivot is not None:
                turns[r] = pivot

    # Check depth / face model readiness cleanly (degrade gracefully if optional model missing)
    has_depth_model = depth_mod.depth_model_ready() if cinema_on else False
    has_face_model = (micro_mod.face_model_ready() and micro_mod.mediapipe_available()) if (cinema_on or micro_on) else False

    # Pre-analyze unique photos (depth + auto focus/light + optional face landmarks)
    depth_cache_dir = os.path.join(frames_dir, "depth_cache")
    face_cache_dir = os.path.join(frames_dir, "face_cache")
    photo_imgs: Dict[str, Image.Image] = {}
    photo_shas: Dict[str, str] = {}
    photo_depths: Dict[str, Optional[np.ndarray]] = {}
    photo_analysis: Dict[str, Dict[str, Any]] = {}
    photo_faces: Dict[str, List[Dict[str, Any]]] = {}
    subjects_by_photo = {}
    photo_is_min: Dict[str, bool] = {}

    def _photo_key(idx: int) -> str:
        p = seg_paths[idx]
        if p and os.path.exists(p):
            return p
        return f"__seg_{idx:03d}_{timeline[idx].get('scene', 1)}"

    unique_indices: List[Tuple[str, int]] = []
    seen_keys = set()
    for idx in range(n_lines):
        k = _photo_key(idx)
        if k not in seen_keys:
            seen_keys.add(k)
            unique_indices.append((k, idx))

    fx_portraits = {_photo_key(i) for r, i in enumerate(run_first)
                    if auto_fx or {"breathing", "gaze", "hair"}.intersection(run_fx[r])}
    if cinema_on or micro_on:
        for ui, (pk, idx) in enumerate(unique_indices):
            check_cancel()
            pct = 8 + int((ui + 1) / max(1, len(unique_indices)) * 22)
            update_progress(
                True, "render", pct,
                f"🎞️ [GPU 分析] 正在計算景深、光影與人臉安全微表情 ({ui + 1}/{len(unique_indices)})",
                os.path.basename(pk) if os.path.exists(pk) else f"Scene {timeline[idx].get('scene', 1):02d}",
            )
            img = render_bg_fn(idx)
            photo_imgs[pk] = img
            sha = depth_mod.image_sha256(pk if os.path.exists(pk) else img)
            photo_shas[pk] = sha
            card = card_record.get(line_prints[idx])
            is_min = ((bool(card) and card.get("style") != "ai")
                      or cinema.is_minimalist_card_slot(proj, timeline[idx]) or depth_mod.is_flat_illustration(img))
            photo_is_min[pk] = is_min

            faces_list: List[Dict[str, Any]] = []
            if has_face_model and not is_min and (micro_on or pk in fx_portraits or not proj.get("cinema_rack_focus", True)):
                finfo = micro_mod.get_cached_faces(img, cache_dir=face_cache_dir, cache_key=sha, is_minimalist=False)
                faces_list = finfo.get("faces") or []
            photo_faces[pk] = faces_list

            z_map: Optional[np.ndarray] = None
            if cinema_on and has_depth_model and not is_min:
                z_map = depth_mod.get_cached_depth(img, cache_dir=depth_cache_dir, cache_key=sha)
            photo_depths[pk] = z_map

            if cinema_on and not is_min:
                lk = depth_mod.auto_key_light(img)
                f_centers = [f["eyes_norm"] for f in faces_list if "eyes_norm" in f]
                if has_face_model and z_map is not None and proj.get("cinema_rack_focus", True):
                    try:
                        subjects = focus.cached_subjects(img, face_cache_dir, sha)
                        subjects_by_photo[pk] = subjects
                    except (RuntimeError, ValueError, OSError) as exc:
                        update_progress(True, "render", pct, "人臉定位暫時無法使用，改為保守景深", str(exc)[:120])
                        subjects = []
                    if subjects:
                        f_centers = [s["eyes"] for s in subjects]
                if z_map is not None:
                    fp = depth_mod.auto_focus_points(z_map, f_centers)
                else:
                    fp = {
                        "focus_xy": f_centers[0] if f_centers else [0.5, 0.42],
                        "second_xy": f_centers[1] if len(f_centers) > 1 else [-2.0, -2.0],
                        "focal_z": 0.5, "other_xy": [-2.0, -2.0], "other_z": 0.5,
                        "rack_ok": False, "has_actor": bool(f_centers),
                    }
                photo_analysis[pk] = {**lk, **fp}
            else:
                photo_analysis[pk] = {}

    def _affine_for_line(idx: int, frame_pos: float) -> Tuple[Tuple[float, float], Tuple[float, float], Tuple[float, float]]:
        d_ov = line_director[idx]
        r = run_of[idx]
        r0, r1 = spans[r]
        u = (frame_pos - r0) / float(max(1, r1 - r0 - 1))
        u = max(0.0, min(1.0, u))
        if d_ov.get("movement") and len(d_ov["movement"]) == 2:
            return director_camera_to_affine(d_ov["movement"], u)
        kind, var = eff_mplan[r]
        if kind == "none":
            return ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0))
        if r in turns:
            turn = turns[r]
            q = u / turn if u <= turn else (1. - u) / (1. - turn)
            c = motion.corners("zoomin", 0, amounts[r], _ease(q), False, FRAME_W, FRAME_H)
        else:
            c = motion.corners(kind, var, amounts[r], u, eased, FRAME_W, FRAME_H)
        return corners_to_affine(c, FRAME_W, FRAME_H)

    selected, foreground, camera_views = {}, {}, {}
    for r in adaptive:
        idx = run_first[r]
        faces = subjects_by_photo.get(_photo_key(idx), [])
        if spans[r][1] - spans[r][0] < 3 * fps:
            amounts[r] = min(amounts[r], .06)
        if faces:
            main = focus.select_subjects(faces, [((0., 0.), (1., 0.), (0., 1.))])
            if any(s["size"] > .23 for s in main):
                amounts[r] = min(amounts[r], .08)
            # Reduce only automatic camera travel if it would crop an eye.
            f0, f1 = spans[r]
            for _ in range(4):
                views = [_affine_for_line(idx, f0 + q * (f1-f0-1)) for q in (0., turns.get(r, .5), 1.)]
                if all(.06 < x < .94 and .07 < y < .83 for v in views for s in main
                       for x, y in [focus.screen_point(v, s["eyes"])]):
                    break
                amounts[r] *= .6
    for idx in range(n_lines):
        pk = _photo_key(idx)
        if photo_depths.get(pk) is None or not proj.get("cinema_rack_focus", True):
            continue
        r = run_of[idx]
        start, end = spans[r]
        probes = sorted({i / 8 for i in range(9)} | {turns.get(r, .5)})
        views = [_affine_for_line(idx, start + q * (end-start-1)) for q in probes]
        camera_views[idx] = views
        selected[idx] = focus.select_subjects(subjects_by_photo.get(pk, []), views)
        if not subjects_by_photo.get(pk):
            region = focus.isolated_plane(photo_depths[pk])
            if region:
                foreground[idx] = region

    # Build per-line cinema config (merging auto analysis + mood + director.json overrides)
    # If director.json explicitly defines echoes, respect the director's exact echo schedule instead of injecting extras.
    dir_plan = proj.get("director_plan")
    dir_has_explicit_echoes = bool(
        isinstance(dir_plan, dict)
        and isinstance(dir_plan.get("shots"), list)
        and any(isinstance(sh, dict) and sh.get("echo") for sh in dir_plan["shots"])
    )
    auto_echoes: Dict[int, Dict[str, Any]] = {}
    if cinema_on and proj.get("cinema_dual_echo", True) and not dir_has_explicit_echoes:
        fc_by_idx = {
            i: ([s["eyes"] for s in selected.get(i, [])]
                or ([foreground[i][:2]] if i in foreground else [])
                or [f["eyes_norm"] for f in (photo_faces.get(_photo_key(i)) or []) if "eyes_norm" in f])
            for i in range(n_lines)
        }
        auto_echoes = cinema.plan_auto_echoes(
            timeline, seg_paths, bounds, fps, moods, face_centers_by_idx=fc_by_idx
        )
        for idx, event in list(auto_echoes.items()):
            # A memory overlay must stay clear of the subject as the camera moves.
            # For still life shots use the foreground anchor to protect the prop.
            if idx in camera_views:
                points = fc_by_idx[idx] or [photo_analysis[_photo_key(idx)]["focus_xy"]]
                xs = [focus.screen_point(view, pt)[0] for view in camera_views[idx] for pt in points]
                if min(xs) > .55:
                    side = -1.
                elif max(xs) < .45:
                    side = 1.
                else:
                    del auto_echoes[idx]
                    continue
                if side != event["side"]:
                    event["side"] = side
                    event["seam"] = 1. - event["seam"]
                    event["camera"] = [[1.-x, y, z] for x,y,z in event["camera"]]
            points = fc_by_idx.get(event["donor_idx"])
            if points:
                event["focus"] = list(points[0])

    line_cinema: List[Dict[str, Any]] = []
    for idx in range(n_lines):
        pk = _photo_key(idx)
        d_ov = line_director[idx]
        if not cinema_on or photo_is_min.get(pk, False):
            line_cinema.append({"cinema_on": False})
            continue
        an = photo_analysis.get(pk, {})
        md = moods[idx]
        focus_xy = d_ov.get("focus_xy") or d_ov.get("subject") or an.get("focus_xy", [0.5, 0.42])
        second_xy = d_ov.get("second_xy") or d_ov.get("second") or an.get("second_xy", [-2.0, -2.0])
        other_xy = d_ov.get("other_xy") or d_ov.get("prop") or an.get("other_xy", [-2.0, -2.0])
        light_xy = d_ov.get("light_xy") or d_ov.get("keyLight") or an.get("light_xy", [0.78, 0.24])
        z_map = photo_depths.get(pk)
        focal_z = float(d_ov.get("focal_z", depth_mod.sample_depth_at(z_map, focus_xy) if z_map is not None else an.get("focal_z", 0.5)))
        other_z = float(d_ov.get("other_z", depth_mod.sample_depth_at(z_map, other_xy) if (z_map is not None and other_xy[0] >= 0) else an.get("other_z", focal_z)))

        # Warmth combines scene analysis + mood progression (director override wins)
        if "warm" in d_ov and d_ov["warm"] is not None:
            warm = float(d_ov["warm"])
        elif d_ov.get("light_tone") == "cool":
            warm = 0.20
        elif d_ov.get("light_tone") == "warm":
            warm = 0.86
        else:
            warm = 0.55 * float(an.get("warm", 0.6)) + 0.45 * float(md["warm"])

        has_actor = bool(d_ov.get("face", an.get("has_actor", False)))
        rack_cfg = d_ov.get("rack")

        # Dual-screen echo: director override or automatic chorus echo
        echo_cfg = d_ov.get("echo") or auto_echoes.get(idx)

        # Parallax travel direction synced with camera move
        mk = eff_mplan[run_of[idx]][0] if run_of[idx] < len(eff_mplan) else "none"
        mv_var = eff_mplan[run_of[idx]][1] if run_of[idx] < len(eff_mplan) else 0
        if mk == "pan_lr":
            p_dir = (1.0 if mv_var % 2 == 0 else -1.0, 0.08)
        elif mk == "pan_ud":
            p_dir = (0.12, 1.0 if mv_var % 2 == 0 else -1.0)
        else:
            p_dir = (0.85 if run_of[idx] % 2 == 0 else -0.85, 0.22)

        line_cinema.append({
            "cinema_on": True,
            "bokeh_on": bool(proj.get("cinema_rack_focus", True) and z_map is not None),
            "light_on": bool(proj.get("cinema_light", True)),
            "parallax_on": bool(proj.get("cinema_parallax", True) and z_map is not None),
            "parallax_amp": float(d_ov.get("parallax_amp", preset["parallax"])),
            "parallax_dir": p_dir,
            "focus_xy": focus_xy,
            "second_xy": second_xy,
            "other_xy": other_xy,
            "light_xy": light_xy,
            "focal_z": focal_z,
            "other_z": other_z,
            "focus_range": float(d_ov.get("focus_range", 0.48)),
            "aperture": float(d_ov.get("aperture", preset["aperture"] * (0.86 if has_actor else 1.08))),
            "boost": float(d_ov.get("boost", preset["boost"] * (0.88 if has_actor else 1.05))),
            "rays": float(d_ov.get("light_level", preset["rays"])),
            "warm": warm,
            "day_style": bool(d_ov.get("day_style", an.get("day_style", False))),
            "waterline": float(d_ov.get("waterline", 0.0)),
            "vignette": float(d_ov.get("vignette", preset["vignette"])),
            "has_actor": has_actor,
            "rack": rack_cfg,
            "echo": echo_cfg,
            "has_echo": bool(echo_cfg),
        })

    # All cues for a held image use the first row, the same clock as the lens.
    person_maps = {}
    fx_checks = []
    model_path = micro_mod.face_model_path().parent.parent / shot_effects.MODEL
    for r, first in enumerate(run_first):
        if not auto_fx and not run_fx[r]:
            continue
        check_cancel()
        pk = _photo_key(first)
        cfg = line_cinema[first]
        faces = photo_faces.get(pk, [])
        depth = photo_depths.get(pk)
        duration = (spans[r][1] - spans[r][0]) / fps
        cues = run_fx[r]
        if auto_fx and not photo_is_min.get(pk):
            cues = {**shot_effects.suggest(photo_imgs[pk], line_director[first], moods[first]["weather"],
                     moods[first]["mood"], duration, depth is not None, faces), **cues}
        if not cues:
            continue
        sha = photo_shas[pk]
        if (sha not in person_maps and not photo_is_min.get(pk) and model_path.is_file()
                and any(shot_effects.strength(v) for v in cues.values())):
            try:
                person_maps[sha] = shot_effects.person_materials(photo_imgs[pk], model_path)
            except (ImportError, RuntimeError, ValueError, OSError, KeyError) as exc:
                update_progress(True, "render", 31, "無法取得人物遮罩，略過衣服與髮絲動態", str(exc)[:100])
        waterline = float(line_director[first].get("waterline", 0))
        settings, heads, skipped = shot_effects.plan_run(cues, duration, faces, person_maps.get(sha),
                                                          depth, cfg.get("bokeh_on"), waterline)
        fx_checks.append({"row": first + 1, "active": [k for k,v in settings.items() if shot_effects.strength(v)],
                          "skipped": skipped})
        for li in range(first, last[r]+1):
            # Hand-drawn cards can use the requested overlays without
            # enabling the depth, facial or lighting defaults on flat art.
            target = line_cinema[li]
            target.update(cinema_on=True, effects=settings, fx_heads=heads, fx_run_seconds=duration,
                          fx_map=sha if sha in person_maps else None)
            if photo_is_min.get(pk):
                target.update(waterline=waterline, rays=0., has_echo=False)

    # Precompute audio spectrum bars once (if enabled)
    spec_enabled = bool(spec_ranges)
    spec_rgb = _hex_to_rgb01(spec_color_hex)
    spec_table: Optional[np.ndarray] = None
    if spec_enabled:
        update_progress(True, "render", 32, "🎚️ [GPU 準備] 正在分析音訊頻譜能量...", "")
        spec_table = precompute_spectrum(audio_file, total_frames, fps, ffmpeg_bin=ffmpeg_bin)
        spec_active = np.zeros(total_frames, dtype=bool)
        for a, b in spec_ranges:
            fa = max(0, int(math.floor(a * fps)))
            fb = min(total_frames, int(math.ceil(b * fps)))
            spec_active[fa:fb] = True
    else:
        spec_active = np.zeros(total_frames, dtype=bool)

    # Precompute per-line karaoke step lookup
    kara_lookup: List[List[Tuple[int, int]]] = [kara_frames_fn(i) if kara_on else [] for i in range(n_lines)]
    gold_ends: List[int] = [gold_end_fn(i) if kara_on else 0 for i in range(n_lines)]

    # Overlay cache (PIL RGBA, built lazily per line)
    ov_imgs: Dict[int, Image.Image] = {}
    ov_end_imgs: Dict[int, Image.Image] = {}
    kara_imgs: Dict[Tuple[int, int], Image.Image] = {}

    def _get_ov(idx: int, with_gold_end: bool = False) -> Tuple[str, Image.Image]:
        if with_gold_end and gold_ends[idx] > 0:
            if idx not in ov_end_imgs:
                base = _get_ov(idx, False)[1].copy()
                base.alpha_composite(render_kara_fn(idx, gold_ends[idx]), (0, KARAOKE_STRIP_Y))
                ov_end_imgs[idx] = base
            return f"ov_end_{idx}", ov_end_imgs[idx]
        if idx not in ov_imgs:
            ov_imgs[idx] = render_ov_fn(idx)
        return f"ov_{idx}", ov_imgs[idx]

    def _get_bg(idx: int) -> Tuple[str, Image.Image]:
        pk = _photo_key(idx)
        if pk not in photo_imgs:
            photo_imgs[pk] = render_bg_fn(idx)
        return pk, photo_imgs[pk]

    def _get_kara(idx: int, n_gold: int) -> Optional[Tuple[str, Image.Image]]:
        if n_gold <= 0:
            return None
        k = (idx, n_gold)
        if k not in kara_imgs:
            kara_imgs[k] = render_kara_fn(idx, n_gold)
        return f"k_{idx}_{n_gold}", kara_imgs[k]

    def _kara_n_at(idx: int, frame_idx: int) -> int:
        n = 0
        for f, k in kara_lookup[idx]:
            if f <= frame_idx:
                n = k
            else:
                break
        return n

    # A line break never starts a new optical move. Keep each authored camera
    # or focal cue intact if the director varies them within a single run.
    shared = set()
    blocked = set()
    for r, first in enumerate(run_first):
        ids = range(first, last[r]+1)
        if any(line_cinema[i].get("has_echo") or line_cinema[i].get("rack") is not None for i in ids):
            blocked.add(r)
        if (all(line_cinema[i].get("bokeh_on") for i in ids)
                and all(line_director[i].get("movement") == line_director[first].get("movement") for i in ids)
                and all(not any(key in line_director[i] for key in
                            ("focus_xy", "subject", "focal_z", "other_z", "other_xy", "prop", "second_xy", "second",
                             "focus_range", "aperture", "boost")) and not line_cinema[i].get("rack") for i in ids)):
            shared.add(r)
        elif first != last[r]:
            blocked.add(r)

    for idx, cfg in enumerate(line_cinema):
        override = line_director[idx]
        if not cfg.get("bokeh_on") or cfg["rack"] or any(
            key in override for key in ("focus_xy", "subject", "focal_z", "other_z", "other_xy", "prop", "second_xy", "second")
        ):
            continue
        if run_of[idx] in shared and idx != run_first[run_of[idx]]:
            continue
        pk = _photo_key(idx)
        subjects = selected.get(idx, [])
        start, end = spans[run_of[idx]]
        views = camera_views.get(idx, [])
        if idx in foreground:
            x, y, cfg["focal_z"] = foreground[idx]
            cfg["focus_xy"] = [x, y]
        if subjects:
            cfg["focus_xy"] = subjects[0]["eyes"]
            cfg["second_xy"] = subjects[1]["eyes"] if len(subjects) == 2 else [-2., -2.]
            cfg["focal_z"] = focus.eye_plane(photo_depths[pk], subjects[0])
        if len(subjects) == 2:
            cfg["second_z"] = focus.eye_plane(photo_depths[pk], subjects[1])
        elif len(subjects) == 1:
            limit = focus.portrait_limit(photo_depths[pk], subjects[0], cfg["focal_z"])
            if limit != cfg["focal_z"]:
                cfg["second_z"] = limit
        middle = (cfg["focal_z"] + cfg.get("second_z", cfg["focal_z"])) * .5
        origin = focus.entry_plane(photo_depths[pk], middle)
        cfg["other_z"] = origin
        def area(view):
            _, (x, y), (a, b) = view
            return abs(x*b-y*a)
        first = run_first[run_of[idx]]
        cfg["auto_focus"] = focus.plan(
            subjects, (end-start)/fps, timeline[first].get("type") == "intro",
            views, allow_pull=run_of[idx] not in blocked and len(subjects_by_photo.get(pk, [])) <= 2,
            boost=cfg["boost"], separation=abs(origin-middle),
            plane_gap=abs(cfg.get("second_z", cfg["focal_z"])-cfg["focal_z"]),
            lead=(bounds[first][0]-start)/fps, push_in=bool(views) and area(views[-1]) < .96*area(views[0]),
        )

    def _effective_transition(idx: int) -> Tuple[int, float, float, float]:
        sp = trans_specs[idx] if (trans_specs is not None and idx < len(trans_specs)) else None
        if sp is not None:
            tr_name = str(sp.get("style") or "fade")
            explicit = bool(sp.get("explicit_style"))
            tr_str = float(sp.get("strength", 1.0))
            tr_soft = float(sp.get("softness", 0.0))
        else:
            d_ov = line_director[idx]
            raw_d = d_ov.get("transition")
            explicit = bool(raw_d)
            if isinstance(raw_d, dict):
                tr_name = str(raw_d.get("style") or (trans_plan[idx] if idx < len(trans_plan) else "fade"))
                tr_str = float(raw_d.get("strength", 1.0))
                tr_soft = float(raw_d.get("softness", 0.0))
            else:
                tr_name = str(raw_d or (trans_plan[idx] if idx < len(trans_plan) else "fade"))
                tr_str, tr_soft = 1.0, 0.0
        if cinema_on and not explicit and tr_name == "fade" and proj.get("transition_mode") in (None, "fixed"):
            # Upgrade plain fade softly in cinema mode when warm mood
            if moods[idx]["warm"] >= 0.65:
                tr_name = "warmfade"
        return TRANSITION_INDEX.get(tr_name, 0), (-1.0 if idx % 2 == 1 else 1.0), tr_str, tr_soft

    def _render_frame_bytes(sess: GpuFrameSession, frame_idx: int, line_idx: int) -> bytes:
        fhs, fhe, fte = bounds[line_idx]
        in_trans = (line_idx < n_lines - 1) and (fte > fhe) and (frame_idx >= fhe)
        r_a = run_of[line_idx]
        r0_a, r1_a = spans[r_a]
        u_a = max(0.0, min(1.0, (frame_idx - r0_a) / float(max(1, r1_a - r0_a - 1))))
        t_sec = frame_idx / float(fps)

        pk_a, img_a = _get_bg(line_idx)
        tex_a = sess.upload_plate(pk_a, img_a)
        dep_a = sess.upload_depth(pk_a, photo_depths.get(pk_a))
        aff_a = _affine_for_line(line_idx, float(frame_idx))

        d_a = line_director[line_idx]
        allow_micro_a = micro_on and (d_a.get("micro_expr") is not False) and not photo_is_min.get(pk_a, False)
        faces_a = photo_faces.get(pk_a) if allow_micro_a or "gaze" in line_cinema[line_idx].get("effects", {}) else None
        shot_dur_a = max(0.5, (r1_a - r0_a) / float(fps))
        shot_sec_a = max(0.0, (frame_idx - r0_a) / float(fps))

        sess.render_scene_slot(
            0, tex_a, dep_a, aff_a,
            cinema_cfg=line_cinema[line_idx],
            u=u_a, t=t_sec, shot_id=run_first[r_a] + 1,
            micro_faces=faces_a,
            micro_sec=shot_sec_a,
            micro_total=shot_dur_a,
            micro_mood=moods[line_idx]["mood"],
            micro_strength=micro_strength if allow_micro_a else 0.0,
        )

        echo_uniforms: Optional[Dict[str, Any]] = None
        if not in_trans and line_cinema[line_idx].get("echo"):
            ev = line_cinema[line_idx]["echo"]
            rel_t = (frame_idx - fhs) / float(fps)
            e_start = float(ev.get("start_rel", 0.7))
            e_end = float(ev.get("end_rel", max(e_start + 1.0, (fhe - fhs) / float(fps) - 0.5)))
            if e_start <= rel_t < e_end:
                fade_e = max(0.15, float(ev.get("fade", 0.72)))
                ek = (rel_t - e_start) / max(1e-4, e_end - e_start)
                estrength = float(ev.get("alpha", 0.96)) * min(
                    _ease((rel_t - e_start) / fade_e),
                    _ease((e_end - rel_t) / fade_e),
                )
                donor_idx = ev.get("donor_idx")
                donor_path = ev.get("photo_path")
                if donor_idx is not None and 0 <= int(donor_idx) < n_lines:
                    pk_e, img_e = _get_bg(int(donor_idx))
                    e_cin = line_cinema[int(donor_idx)]
                elif donor_path and os.path.exists(str(donor_path)):
                    pk_e = str(donor_path)
                    if pk_e not in photo_imgs:
                        photo_imgs[pk_e] = Image.open(pk_e).convert("RGB").resize((FRAME_W, FRAME_H), Image.Resampling.LANCZOS)
                    img_e = photo_imgs[pk_e]
                    e_cin = line_cinema[line_idx]
                else:
                    pk_e, img_e, e_cin = "", None, None
                if img_e is not None:
                    tex_e = sess.upload_plate(pk_e, img_e)
                    dep_e = sess.upload_depth(pk_e, photo_depths.get(pk_e))
                    c0_e, du_e, dv_e, anchor_e = echo_camera_to_affine(
                        ev.get("camera", [[0.27, 0.36, 1.08], [0.21, 0.40, 1.24]]),
                        ev.get("focus", [0.5, 0.36]),
                        ek,
                    )
                    sess.render_scene_slot(
                        2, tex_e, dep_e, (c0_e, du_e, dv_e),
                        cinema_cfg=e_cin, u=ek, t=t_sec + 35.0,
                        shot_id=(int(donor_idx) + 1) if donor_idx is not None else (line_idx + 101),
                        duo_mode=True,
                    )
                    echo_uniforms = {
                        "strength": estrength,
                        "peak": float(ev.get("alpha", 0.96)),
                        "side": float(ev.get("side", -1.0)),
                        "seam": float(ev.get("seam", 0.46)),
                        "feather": float(ev.get("feather", 0.14)),
                        "progress": ek,
                        "veil": 1.0 if float(ev.get("feather", 0.14)) > 0.06 else 0.18,
                        "mist": float(ev.get("memory", 0.68)),
                        "anchor": anchor_e,
                    }

        if in_trans:
            next_idx = line_idx + 1
            n_tr = max(1, fte - fhe)
            step = (frame_idx - fhe) + 1
            sm = 0.5 - 0.5 * math.cos((step / float(n_tr)) * math.pi)
            same_photo = (run_of[next_idx] == r_a)
            if not same_photo:
                r_b = run_of[next_idx]
                r0_b, r1_b = spans[r_b]
                u_b = max(0.0, min(1.0, (frame_idx - r0_b) / float(max(1, r1_b - r0_b - 1))))
                pk_b, img_b = _get_bg(next_idx)
                tex_b = sess.upload_plate(pk_b, img_b)
                dep_b = sess.upload_depth(pk_b, photo_depths.get(pk_b))
                aff_b = _affine_for_line(next_idx, float(frame_idx))
                animate_b = micro_on and line_director[next_idx].get("micro_expr") is not False
                sess.render_scene_slot(
                    1, tex_b, dep_b, aff_b,
                    cinema_cfg=line_cinema[next_idx], u=u_b, t=t_sec, shot_id=next_idx + 1,
                    micro_faces=photo_faces.get(pk_b), micro_sec=max(0., (frame_idx-r0_b)/fps),
                    micro_total=max(.5, (r1_b-r0_b)/fps), micro_mood=moods[next_idx]["mood"],
                    micro_strength=micro_strength if animate_b else 0.,
                )
                tr_kind, sign_x, tr_str, tr_soft = _effective_transition(line_idx)
            else:
                tr_kind, sign_x, tr_str, tr_soft = -1, 1.0, 1.0, 0.0

            oka, ova = _get_ov(line_idx, with_gold_end=True)
            okb, ovb = _get_ov(next_idx, with_gold_end=False)
            ov_a_tex = sess.upload_overlay(oka, ova)
            ov_b_tex = sess.upload_overlay(okb, ovb)
            kara_tex = None
            ov_blend = sm
        else:
            tr_kind, sign_x, sm, tr_str, tr_soft = -1, 1.0, 0.0, 1.0, 0.0
            oka, ova = _get_ov(line_idx, with_gold_end=False)
            ov_a_tex = sess.upload_overlay(oka, ova)
            ov_b_tex = None
            ov_blend = 0.0
            kara_tex = None
            if kara_on:
                ng = _kara_n_at(line_idx, frame_idx)
                ki = _get_kara(line_idx, ng)
                if ki is not None:
                    kara_tex = sess.upload_karaoke(ki[0], ki[1])

        if captions is not None:
            # The subtitle continues independently through photo transitions.
            # Reuse one texture instead of keeping a texture for every animation frame.
            strip = captions.image(line_idx, frame_idx, bounds, fps)
            kara_tex = sess.upload_karaoke("subtitle", strip, update=True)
        bars = spec_table[frame_idx] if (spec_table is not None and spec_active[frame_idx]) else None
        return sess.composite_frame(
            trans_kind=tr_kind,
            trans_s=sm,
            sign_x=sign_x,
            trans_strength=tr_str,
            trans_softness=tr_soft,
            echo_params=echo_uniforms,
            ov_a_tex=ov_a_tex,
            ov_b_tex=ov_b_tex,
            ov_blend=ov_blend,
            kara_tex=kara_tex,
            spec_bars=bars,
            spec_color_rgb=spec_rgb,
            dither_amp=1.0 / 255.0,
            frame_seed=float(frame_idx % 256),
        )

    def _segment_hash(s0: int, s1: int, enc_name: str, codec_args: List[str], pix_fmt: str) -> str:
        parts: List[Any] = [
            "gpu_v11_shot_fx" if cinema_on or micro_on else "gpu_v1", enc_name, codec_args, pix_fmt, out_w, out_h, fps,
            m_amt, int(eased), int(kara_on), int(cinema_on), int(micro_on),
            round(micro_strength, 2),
            spec_color_hex if spec_enabled else "",
            header_sig, lyric_style.cache_key(proj),
        ]
        # The last dissolve samples the next run even across an encoder chunk.
        for li in range(s0, min(n_lines, s1 + 1)):
            pk = _photo_key(li)
            mtime = int(os.path.getmtime(pk)) if os.path.exists(pk) else 0
            seg = timeline[li]
            parts.append((
                li, bounds[li], pk, mtime,
                seg.get("type"), seg.get("text"), seg.get("display"),
                eff_mplan[run_of[li]], spans[run_of[li]], amounts[run_of[li]], turns.get(run_of[li]),
                photo_shas.get(pk),
                trans_specs[li] if (trans_specs is not None and li < len(trans_specs)) else (trans_plan[li] if li < len(trans_plan) else ""),
                kara_lookup[li],
                line_cinema[li],
                line_director[li],
            ))
        if spec_enabled:
            f0, f1 = bounds[s0][0], bounds[s1 - 1][2]
            t0, t1 = f0 / float(fps), f1 / float(fps)
            loc = [(round(max(t0, a) - t0, 3), round(min(t1, b) - t0, 3)) for a, b in spec_ranges if b > t0 and a < t1]
            au_m = (os.path.basename(audio_file), int(os.path.getmtime(audio_file)), os.path.getsize(audio_file)) if os.path.exists(audio_file) else ""
            parts.append((loc, au_m))
        return hashlib.sha1(json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:20]

    # Build frame->line lookup array for O(1) rendering
    frame_to_line = np.zeros(total_frames, dtype=np.int32)
    for li, (fhs, _, fte) in enumerate(bounds):
        a = max(0, min(total_frames, fhs))
        b = max(0, min(total_frames, fte))
        frame_to_line[a:b] = li

    seg_cache_dir = os.path.join(frames_dir, "seg_cache_gpu") if use_seg_cache else None
    splits = list(chunk_splits) if (use_seg_cache and len(chunk_splits) > 1) else [(0, n_lines)]

    encoder_used = ""
    last_err = ""
    cache_reused = 0
    cache_total = len(splits) if use_seg_cache else 0

    focus_checks = []
    scene_points = {}
    with GpuFrameSession(out_w=out_w, out_h=out_h) as sess:
        sess.person_maps = person_maps
        for idx, cfg in enumerate(line_cinema):
            r = run_of[idx]
            if not cfg.get("bokeh_on") or (r in shared and idx != run_first[r]):
                continue
            check_cancel()
            update_progress(True, "render", 34, "檢查人物、景物及導演指定對焦", f"{idx+1}/{n_lines}")

            def sample(frame, u, affine, regions, settings, idx=idx):
                pk, image = _get_bg(idx)
                # Atmospheric contrast and individual particles must not
                # be counted as fine detail by the focus verifier.
                if settings.get("effects"):
                    settings = dict(settings, effects={k: v for k, v in settings["effects"].items()
                                                       if k in ("spatial", "lens_breath")})
                sess.render_scene_slot(0, sess.upload_plate(pk, image), sess.upload_depth(pk, photo_depths[pk]),
                                       affine, cinema_cfg=settings, u=u, t=frame/fps, shot_id=run_first[run_of[idx]]+1)
                values = []
                for rect in regions:
                    raw = sess.fb_views[0].read(viewport=rect, components=3, alignment=1)
                    values.append(focus.edge_energy(np.frombuffer(raw, np.uint8).reshape(rect[3], rect[2], 3)))
                return values

            def camera(frame, idx=idx):
                return _affine_for_line(idx, frame)

            span = spans[r]
            pk = _photo_key(idx)
            end_idx = last[r] if r in shared else idx
            start, end = bounds[idx][0], bounds[end_idx][1]
            result = None
            issue = None
            if "auto_focus" not in cfg:
                subjects = selected.get(idx, [])
                result = scene_focus.verify_director(cfg, span, camera, sample, subjects)
                if not result.get("warning") and not all(
                        scene_focus.visible(p, camera_views[idx]) for p in result["points"]):
                    result["warning"] = "edge_or_overlay"
                if result.get("warning") == "weak_separation" and scene_focus.separate_targets(
                        photo_depths[pk], camera_views[idx], cfg, line_director[idx]):
                    trial = dict(cfg, authored_sweep=True)
                    verified = scene_focus.inspect(trial, span, camera, sample, manual=True, subjects=subjects)
                    if "warning" not in verified:
                        cfg["authored_sweep"] = True
                        result = dict(verified, axis=True, **{k: result[k] for k in
                                      ("protected", "before_ratio", "range_factor") if k in result})
            elif (proj.get("cinema_scene_focus", True) and r not in blocked and pk in subjects_by_photo
                  and len(subjects_by_photo[pk]) == len(cfg["auto_focus"]["subjects"]) <= 1
                  and end - start >= 3 * fps):
                key = photo_shas[pk]
                if key not in scene_points:
                    scene_points[key] = scene_focus.candidates(photo_imgs[pk], photo_depths[pk])
                kind = eff_mplan[r][0]
                move = line_director[idx].get("movement")
                if move:
                    kind = "zoomout" if move[1][0] < move[0][0] else "zoomin"
                proposal = scene_focus.choose(
                    scene_points[key], camera_views[idx], cfg, moods[idx]["section"], kind,
                    (start-span[0])/fps, (span[1]-end)/fps, foreground.get(idx))
                if proposal:
                    issue = scene_focus.tune(proposal, span, camera, sample)
                    if not issue:
                        measured = scene_focus.inspect(proposal, span, camera, sample)
                        issue = measured.get("warning")
                        if not issue:
                            cfg.update(proposal)
                            result = measured
                    if issue and cfg["auto_focus"]["subjects"]:
                        cfg["auto_focus"]["mode"] = "hold"
            if result is None:
                focus.tune_motion(cfg, span, camera, sample)
                result = focus.inspect_shot(cfg, start, end, span, camera, sample)
                if issue:
                    result.update(retry_from="prop" if result["faces"] else "scenery", reason=issue)
                elif result["mode"] == "safe":
                    result["hold_reason"] = (
                        "director_or_echo" if r in blocked else
                        "scene_focus_off" if not proj.get("cinema_scene_focus", True) else
                        "short" if end-start < 3*fps else
                        "detector_unavailable" if pk not in subjects_by_photo else "no_reliable_pair"
                    )
            for li in range(idx+1, end_idx+1):
                for key in ("bokeh_on", "auto_focus", "focus_xy", "second_xy", "other_xy",
                            "focal_z", "other_z", "second_z", "aperture", "boost", "focus_range"):
                    if key in cfg:
                        line_cinema[li][key] = cfg[key]
            focus_checks.append(dict(result, shot=idx+1, through=end_idx+1, foreground=idx in foreground,
                                     scene=timeline[idx].get("scene"), director_scene=line_director[idx].get("scene"),
                                     echo=any(line_cinema[j]["has_echo"] for j in range(idx, end_idx+1)),
                                     camera=eff_mplan[r], amount=amounts[r], turn=turns.get(r),
                                     photo=run_prints[r] if run_prints else None, requested_amount=m_amt))

        # The verifier may have turned a proposed focus pull into a hold.
        # Only count a focus-linked framing effect if the lens actually travels.
        for item in fx_checks:
            if "lens_breath" not in item["active"]:
                continue
            idx = item["row"]-1
            run = line_cinema[idx:last[run_of[idx]]+1]
            if not any(c.get("bokeh_on") and (c.get("rack") or
                       (c.get("auto_focus") or {}).get("mode") not in (None, "hold", "safe")) for c in run):
                item["active"].remove("lens_breath")
                item["skipped"].append("lens_breath")
        for n_try, (enc_name, enc_args, pix_fmt) in enumerate(attempts):
            check_cancel()
            codec_args = list(encoder_args_fn(enc_args, out_h, fps))
            enc_label = encoder_labels.get(enc_name, enc_name)
            mode_tag = "電影光影＋微表情" if (cinema_on and micro_on) else ("電影光影" if cinema_on else ("微表情" if micro_on else "16-bit GPU"))
            enc_stage = f"⚡ [階段 3/4] 正在以 {mode_tag} ({enc_label}) 渲染 {spec_label}..."
            if n_try == 0:
                update_progress(True, "render", 35, enc_stage, f"GPU：{sess.renderer_name}")
            else:
                update_progress(True, "render", 35, f"⚡ [階段 3/4] 改用 {enc_label} 編碼 {spec_label}...", last_err[-200:])

            if seg_cache_dir and len(splits) > 1:
                os.makedirs(seg_cache_dir, exist_ok=True)
                chunk_dir = os.path.join(frames_dir, "_gpu_chunks")
                shutil.rmtree(chunk_dir, ignore_errors=True)
                os.makedirs(chunk_dir, exist_ok=True)
                seg_mp4s: List[str] = []
                reused_here = 0
                failed = False
                done_frames = 0
                wall_t0 = time.time()
                try:
                    for ci, (s0, s1) in enumerate(splits):
                        check_cancel()
                        f0, f1 = bounds[s0][0], bounds[s1 - 1][2]
                        sh = _segment_hash(s0, s1, enc_name, codec_args, pix_fmt)
                        target_mp4 = os.path.join(seg_cache_dir, f"gseg_{sh}.mp4")
                        if os.path.exists(target_mp4) and os.path.getsize(target_mp4) > 0:
                            seg_mp4s.append(target_mp4)
                            reused_here += 1
                            done_frames += (f1 - f0)
                            continue
                        part_mp4 = os.path.join(chunk_dir, f"part_{ci:02d}.mp4")
                        cmd = [
                            ffmpeg_bin, "-hide_banner", "-v", "error", "-y",
                            "-f", "rawvideo", "-pix_fmt", "rgb24",
                            "-s", f"{out_w}x{out_h}", "-r", str(fps), "-i", "pipe:0",
                            "-an",
                            "-vf", f"scale=out_color_matrix=bt709:out_range=tv,format={pix_fmt}",
                            *codec_args,
                            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                            "-video_track_timescale", str(fps * 1000),
                            part_mp4,
                        ]
                        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
                        set_active_proc(proc)
                        said = _drain(proc)
                        try:
                            assert proc.stdin is not None
                            for fn in range(f0, f1):
                                if fn % 15 == 0:
                                    check_cancel()
                                raw = _render_frame_bytes(sess, fn, int(frame_to_line[fn]))
                                try:
                                    proc.stdin.write(raw)
                                except OSError:   # the encoder ended (Windows says so with other errors than a broken pipe)
                                    break
                                done_frames += 1
                                if done_frames % max(15, fps) == 0:
                                    frac = done_frames / float(total_frames)
                                    wall = max(0.1, time.time() - wall_t0)
                                    rfps = done_frames / wall
                                    update_progress(
                                        True, "render", 35 + int(frac * 55), enc_stage,
                                        f"已算 {done_frames}/{total_frames} 格（{int(frac * 100)}%）· {rfps:.0f} fps",
                                    )
                            _close(proc.stdin)
                            proc.wait()
                            err_b = said()
                        finally:
                            set_active_proc(None)
                            if proc.poll() is None:   # a frame failed: do not leave the encoder waiting
                                proc.kill()
                        check_cancel()
                        if proc.returncode != 0 or not os.path.exists(part_mp4) or os.path.getsize(part_mp4) == 0:
                            last_err = err_b.decode("utf-8", errors="replace").strip()
                            failed = True
                            break
                        atomic_replace(part_mp4, target_mp4, allow_copy_fallback=False)
                        seg_mp4s.append(target_mp4)

                    if not failed and len(seg_mp4s) == len(splits):
                        clist = os.path.join(chunk_dir, "gpu_chunks.txt")
                        with open(clist, "w", encoding="utf-8") as fh:
                            for p in seg_mp4s:
                                fh.write(f"file '{concat_path(p)}'\n")
                        mux_cmd = [
                            ffmpeg_bin, "-hide_banner", "-v", "error", "-y",
                            "-f", "concat", "-safe", "0", "-i", clist,
                            "-i", audio_file, "-map", "0:v:0", "-map", "1:a:0",
                            "-c:v", "copy", "-c:a", "aac", "-b:a", "320k",
                            "-movflags", "+faststart", "-shortest", tmp_out,
                        ]
                        mproc = subprocess.Popen(mux_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
                        set_active_proc(mproc)
                        try:
                            _, merr = mproc.communicate()
                        finally:
                            set_active_proc(None)
                        if mproc.returncode == 0 and os.path.exists(tmp_out) and os.path.getsize(tmp_out) > 0:
                            # Prune stale unused GPU segment cache files
                            keep = {os.path.basename(p) for p in seg_mp4s}
                            for fn in os.listdir(seg_cache_dir):
                                if fn.startswith("gseg_") and fn.endswith(".mp4") and fn not in keep:
                                    try:
                                        os.remove(os.path.join(seg_cache_dir, fn))
                                    except OSError:
                                        pass
                            encoder_used = enc_name
                            cache_reused = reused_here
                            break
                        last_err = (merr or b"").decode("utf-8", errors="replace").strip()
                finally:
                    shutil.rmtree(chunk_dir, ignore_errors=True)
            else:
                # Single continuous GPU -> FFmpeg pass (zero intermediate files!)
                cmd = [
                    ffmpeg_bin, "-hide_banner", "-v", "error", "-y",
                    "-f", "rawvideo", "-pix_fmt", "rgb24",
                    "-s", f"{out_w}x{out_h}", "-r", str(fps), "-i", "pipe:0",
                    "-i", audio_file, "-map", "0:v:0", "-map", "1:a:0",
                    "-vf", f"scale=out_color_matrix=bt709:out_range=tv,format={pix_fmt}",
                    *codec_args,
                    "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                    "-c:a", "aac", "-b:a", "320k", "-movflags", "+faststart", "-shortest",
                    tmp_out,
                ]
                proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
                set_active_proc(proc)
                said = _drain(proc)
                wall_t0 = time.time()
                try:
                    assert proc.stdin is not None
                    for fn in range(total_frames):
                        if fn % 15 == 0:
                            check_cancel()
                        raw = _render_frame_bytes(sess, fn, int(frame_to_line[fn]))
                        try:
                            proc.stdin.write(raw)
                        except OSError:   # the encoder ended (Windows says so with other errors than a broken pipe)
                            break
                        if (fn + 1) % max(15, fps) == 0 or fn == total_frames - 1:
                            frac = (fn + 1) / float(total_frames)
                            wall = max(0.1, time.time() - wall_t0)
                            rfps = (fn + 1) / wall
                            update_progress(
                                True, "render", 35 + int(frac * 55), enc_stage,
                                f"已算 {fn + 1}/{total_frames} 格（{int(frac * 100)}%）· {rfps:.0f} fps",
                            )
                    _close(proc.stdin)
                    proc.wait()
                    err_b = said()
                finally:
                    set_active_proc(None)
                    if proc.poll() is None:   # a frame failed: do not leave the encoder waiting
                        proc.kill()
                check_cancel()
                if proc.returncode == 0 and os.path.exists(tmp_out) and os.path.getsize(tmp_out) > 0:
                    encoder_used = enc_name
                    break
                last_err = err_b.decode("utf-8", errors="replace").strip()

    if not encoder_used:
        raise RuntimeError(f"GPU encode failed on all encoders: {last_err[-300:]}")

    stats = {
        "gpu_renderer": gl_info,
        "cinema_mode": cinema_on,
        "micro_expr": micro_on,
        "depth_used": bool(cinema_on and has_depth_model),
        "faces_animated": sum(1 for pk, fl in photo_faces.items() if fl and not photo_is_min.get(pk, False)) if micro_on else 0,
        "focus_checks": focus_checks,
        "effect_checks": fx_checks,
        "minimalist_bypassed": sum(1 for v in photo_is_min.values() if v),
        "total_frames": total_frames,
    }
    return encoder_used, cache_reused, cache_total, stats
