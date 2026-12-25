"""Validated, per-image GPU cues. No project data or pixels leave the renderer."""
from __future__ import annotations

import math
import re

PARTICLES = ("rain", "snow", "petals", "leaves", "dust", "meteor")
ENVIRONMENT = ("water", "mist", "curtain", "foliage")
SKY = ("aurora", "lightning", "starlight", "fireworks", "rainbow", "sky_lanterns")
FLOATING = ("fireflies", "embers", "bubbles", "bokeh_lights", "smoke", "confetti", "hearts", "dandelion")
ATMOSPHERE = ("candlelight", "caustics", "heat_haze", "lens_flare", "passing_light", "neon_glow", "glass_rain", "old_film")
# Effects with a clock but no wind or travel side.
UNDIRECTED = {"breathing", "lightning", "starlight", "fireworks", "candlelight", "caustics", "heat_haze",
              "rainbow", "lens_flare", "neon_glow", "old_film"}
REGIONS = PARTICLES + ENVIRONMENT + SKY + FLOATING + ATMOSPHERE
# Order is shared with shot_effects.glsl. "gaze" stays last: the shader reads the keys before it.
KEYS = ("light_drift", "bloom", "lens_breath", *REGIONS, "foreground", "spatial", "breathing", "hair", "gaze")
SPEED = {"light_drift", *REGIONS, "foreground", "breathing", "hair"}
DIRECTION = (SPEED - UNDIRECTED) | {"spatial"}
# Optional looks. Size scales the pieces, density their number, colour replaces the built-in tints.
SIZE = {"rain", "snow", "petals", "leaves", "dust", "starlight", "fireworks", "sky_lanterns", "fireflies", "embers",
        "bubbles", "bokeh_lights", "smoke", "confetti", "hearts", "dandelion", "caustics", "glass_rain"}
DENSITY = SIZE - {"smoke", "caustics"}
COLOR = {"petals", "leaves", "aurora", "lightning", "starlight", "fireworks", "sky_lanterns", "fireflies", "embers",
         "bokeh_lights", "smoke", "confetti", "hearts", "candlelight", "caustics", "lens_flare", "passing_light", "neon_glow"}
MODES = ("director", "auto", "off")
# A single placed meteor: path, timing in seconds of the photo run, and an optional
# disc that removes a meteor already painted into the picture.
METEOR_PATH = ("from_xy", "to_xy")
METEOR_EXTRA = (*METEOR_PATH, "delay_s", "duration_s", "erase_head_xy", "erase_radius")
MODEL = "face/selfie_multiclass_256x256.tflite"


def _number(value, lo=0., hi=1.):
    if type(value) not in (int, float) or not lo <= value <= hi:
        raise ValueError(f"必須是 {lo:g} 到 {hi:g} 之間的數字")
    return value


def validate(raw, label="effects"):
    """Preserve compact numbers and explicit zeroes through save/import/export."""
    if not isinstance(raw, dict):
        raise ValueError(f"{label} 必須是物件")
    out = {}
    for name, item in raw.items():
        try:
            if name not in KEYS:
                raise ValueError("未知特效，請核對 AI Rule 第 2.3 節")
            if not isinstance(item, dict):
                out[name] = _number(item)
                if name == "curtain" and item:
                    raise ValueError("請指定窗簾 region")
                continue
            allowed = {"amount", "on", "off"}
            if name in REGIONS:
                allowed.add("region")
            if name in SPEED:
                allowed.add("speed")
            if name in DIRECTION:
                allowed.add("direction")
            allowed.update(k for k, names in (("size", SIZE), ("density", DENSITY), ("color", COLOR)) if name in names)
            if name == "meteor":
                allowed.update(METEOR_EXTRA)
            extra = item.keys() - allowed
            if extra:
                raise ValueError("不支援 " + ", ".join(sorted(extra)))
            _number(item.get("amount"))
            if _number(item.get("on", 0)) >= _number(item.get("off", 1)):
                raise ValueError("請設定 0 ≤ on < off ≤ 1")
            _number(item.get("speed", 1), .25, 2.)
            for key, lo in (("size", .5), ("density", .25)):
                try:
                    _number(item.get(key, 1), lo, 2.)
                except ValueError as exc:
                    raise ValueError(f"{key} {exc}") from None
            if "color" in item:
                colors(item["color"])
            if _number(item.get("direction", 1), -1., 1.) not in (-1, 1):
                raise ValueError("direction 必須是 -1 或 1")
            if "region" in item:
                rect = item["region"]
                if not isinstance(rect, list) or len(rect) != 4:
                    raise ValueError("region 需要 [左, 上, 右, 下]")
                lft, top, right, bottom = map(_number, rect)
                if lft >= right or top >= bottom:
                    raise ValueError("region 的右、下座標必須大於左、上座標")
            if name == "meteor":
                _meteor(item)
            out[name] = dict(item)
        except ValueError as exc:
            raise ValueError(f"{label}.{name} {exc}") from exc
        if name == "curtain" and strength(out[name]) and "region" not in item:
            raise ValueError(f"{label}.curtain 請指定窗簾 region")
    return out


def colors(value):
    """One "#RRGGBB" or a list of one to three, as packed 24-bit numbers."""
    rows = value if isinstance(value, list) else [value]
    if not 1 <= len(rows) <= 3 or not all(isinstance(c, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", c) for c in rows):
        raise ValueError('color 需要 "#RRGGBB" 或 1 到 3 個這種顏色的清單')
    return [int(c[1:], 16) for c in rows]


def styles(cues):
    """(size, density) and packed colours for each region effect. Defaults keep the built-in look."""
    shapes, tints = [], []
    for name in REGIONS:
        spec = cues.get(name)
        spec = spec if isinstance(spec, dict) else {}
        shapes.append((float(spec.get("size", 1)), float(spec.get("density", 1))))
        row = colors(spec["color"]) if "color" in spec else []
        tints.append((*map(float, row), *[0.] * (3 - len(row)), float(len(row))))
    return shapes, tints


def _point(value, key, lo=0., hi=1.):
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError(f"{key} 需要 [x, y]")
    try:
        return [_number(v, lo, hi) for v in value]
    except ValueError as exc:
        raise ValueError(f"{key} {exc}") from None


def _meteor(item):
    if ("from_xy" in item) != ("to_xy" in item):
        raise ValueError("from_xy 與 to_xy 必須一起指定")
    if "from_xy" in item:
        a, b = (_point(item[k], k, -.5, 1.5) for k in METEOR_PATH)
        if math.dist(a, b) < .02:
            raise ValueError("from_xy 與 to_xy 太接近")
    elif "delay_s" in item or "duration_s" in item:
        raise ValueError("delay_s／duration_s 需搭配 from_xy 與 to_xy")
    for key, lo, hi in (("delay_s", 0., 600.), ("duration_s", .1, 30.), ("erase_radius", .005, .2)):
        if key in item:
            try:
                _number(item[key], lo, hi)
            except ValueError as exc:
                raise ValueError(f"{key} {exc}") from None
    if "erase_head_xy" in item:
        _point(item["erase_head_xy"], "erase_head_xy")
    elif "erase_radius" in item:
        raise ValueError("erase_radius 需搭配 erase_head_xy")


def meteor_uniforms(value, run_seconds):
    """(path, timing, erase) vec4s for shot_effects.glsl. Zeros select the free-running shower."""
    spec = value if isinstance(value, dict) else {}
    path = timing = erase = (0., 0., 0., 0.)
    if "from_xy" in spec:
        path = (*map(float, spec["from_xy"]), *map(float, spec["to_xy"]))
        timing = (1., float(spec.get("delay_s", 0.)), float(spec.get("duration_s", 1.2)), float(run_seconds))
    if "erase_head_xy" in spec and strength(value) > 0:
        erase = (*map(float, spec["erase_head_xy"]), float(spec.get("erase_radius", .03)), 1.)
    return path, timing, erase


def strength(value):
    return value["amount"] if isinstance(value, dict) else value


def settings(proj, seg, shot, fingerprint):
    """Merge by key. A manual zero also vetoes auto selection."""
    mode = proj.get("cinema_fx_mode", "director")
    if mode == "off":
        return {}
    local = seg.get("fx_manual") if not seg.get("fx_print") or seg["fx_print"] == fingerprint else {}
    cues = dict(shot.get("effects") or {})
    cues.update(proj.get("cinema_fx_manual") or {})
    cues.update(local or {})
    return validate(cues) if cues else {}


def suggest(img, shot, weather, mood, duration, has_depth, portraits):
    """Local opt-in suggestions. Weather comes only from explicit image metadata."""
    import numpy as np
    rgb = np.asarray(img.convert("RGB").resize((128, 72)), dtype="f4") / 255.
    light = rgb @ np.array([.23, .68, .09], dtype="f4")
    highlights = float((light > .82).mean())
    suggestions = {}
    if .005 < highlights < .35 and float(light.std()) > .14:
        suggestions["bloom"] = .32
        if duration >= 4 and mood in ("warm", "hopeful", "calm"):
            suggestions["light_drift"] = .26
    if weather in ("rain", "snow"):
        suggestions[weather] = .37
    elif weather in ("mist", "fog"):
        suggestions["mist"] = .31
    if 0 < float(shot.get("waterline", 0)) < 1:
        suggestions["water"] = .44
    if has_depth and shot.get("rack") and shot.get("camera_intent") != "static":
        suggestions["lens_breath"] = .43
    if portraits and duration >= 3.5:
        suggestions["breathing"] = .36
    return suggestions


def active(cues, duration):
    """Cues eligible to render for a whole run, before material checks."""
    return {k: v for k, v in cues.items() if strength(v) > 0 and
            (k not in ("breathing", "gaze") or duration >= 1.5)}


def plan_run(cues, duration, faces, matte, depth, rack_enabled, waterline):
    """Apply safety gates once for the complete uninterrupted photo."""
    result = active(cues, duration)
    heads = face_shapes(faces)
    if depth is None or (hasattr(depth, "max") and float(depth.max()-depth.min()) < .03):
        result.pop("spatial", None)
    if depth is None or not rack_enabled:
        result.pop("lens_breath", None)
    if "water" in result and not 0 < waterline < 1:
        if not isinstance(result["water"], dict) or not result["water"].get("region"):
            result.pop("water")
    for key, channel in (("hair", 1), ("breathing", 2)):
        if key in result and (not heads or matte is None or matte[:, :, channel].max() < 140):
            result.pop(key)
    if not any(f.get("gaze_ok") and f.get("blink_l_ok") and f.get("blink_r_ok")
               and not f.get("glasses") for f in faces[:2]):
        result.pop("gaze", None)
    skipped = [name for name in cues if strength(cues[name]) and name not in result]
    # Explicitly suppressed or unsafe portrait cues must not be recreated
    # by the legacy expression pass.
    for name in ("gaze", "breathing"):
        if name in cues and name not in result:
            result[name] = 0
    return result, heads, skipped


def frame(cues, u, seconds):
    """Uniforms use the photo clock even during dissolves and chunk re-encodes."""
    params = []
    boxes = []
    flags = 0
    for i, name in enumerate(KEYS):
        value = cues.get(name, 0)
        spec = value if isinstance(value, dict) else {}
        start, end = spec.get("on", 0), spec.get("off", 1)
        amp = strength(value)
        fade = min(.10, (end - start) * .28)
        w = max(0., min(1., (u-start)/fade if start > 0 else 1., (end-u)/fade if end < 1 else 1.))
        amp *= w*w*(3.-2.*w)
        if amp > 0 or (name == "meteor" and "erase_head_xy" in spec and strength(value) > 0):
            flags |= 1 << i
        params.append((amp, seconds * spec.get("speed", 1), spec.get("direction", 1), float("region" in spec)))
        if name in REGIONS:
            boxes.append(tuple(spec.get("region", (0, 0, 1, 1))))
    return flags, params, boxes


def face_shapes(faces):
    # Height in picture units. Use the detected interocular distance, not
    # a screen-space mask, so anchors stay with their subject while moving.
    result = []
    for f in faces:
        x, y = f["eyes_norm"]
        h = 3.15 * f["eye_dist_1080"] / 1080.
        if h > .11 and 0 < x < 1 and 0 < y < 1 and math.isfinite(h):
            result.append((x, y, h))
    return result[:2]


def person_materials(image, model_path):
    """R = person, G = hair, B = clothing/body. One inference per source photo."""
    import numpy as np
    import mediapipe as mp
    from mediapipe.tasks import python as mp_py
    from mediapipe.tasks.python import vision
    from PIL import Image
    opts = vision.ImageSegmenterOptions(
        base_options=mp_py.BaseOptions(model_asset_path=str(model_path)),
        output_confidence_masks=True, output_category_mask=False)
    with vision.ImageSegmenter.create_from_options(opts) as model:
        frame = np.asarray(image.convert("RGB").resize((640, 360), Image.Resampling.LANCZOS))
        data = model.segment(mp.Image(image_format=mp.ImageFormat.SRGB, data=frame))
        masks = {k: v.numpy_view().reshape(frame.shape[:2]) for k, v in zip(model.labels, data.confidence_masks)}
        mat = np.stack((1 - masks["background"], masks["hair"],
                        masks["clothes"] + masks["body-skin"]), axis=-1)
        return np.clip(mat * 255., 0, 255).astype("uint8")
