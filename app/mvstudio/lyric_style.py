"""Shared lyric color settings for still frames, karaoke strips and video caches."""

import math
import re

import numpy as np
from PIL import Image, ImageDraw

# Preserve legacy white/gold rendering until a project selects its own colors.
DEFAULTS = {
    "lyric": ("#ffffff", "#ffcd50"),
    "unsung": ("#ffffff", "#69d9ff"),
    "karaoke": ("#ffcd50", "#ff748f"),
}
FIELDS = tuple(f"{role}_{key}" for role in DEFAULTS for key in ("color", "color_end", "gradient")) + (
    "lyric_animation", "lyric_animation_speed", "lyric_animation_depth",
)
DIRECTIONS = ("solid", "horizontal", "vertical", "diagonal")
ANIMATIONS = ("off", "pulse", "wave", "trail")
SUBTITLE_LEAD_DEFAULT = 0.5


def _number(project, key, default, low, high):
    try:
        value = float(project.get(key, default))
    except (ValueError, TypeError, OverflowError):
        return default
    return round(max(low, min(high, value)), 2) if math.isfinite(value) else default


def subtitle_lead(project):
    if not project.get("director_plan"):
        return 0.
    return _number(project, "director_subtitle_lead", SUBTITLE_LEAD_DEFAULT, 0., 2.)


def animation(project):
    mode = project.get("lyric_animation")
    return mode if mode in ANIMATIONS else "off"


def animation_params(project):
    role = "karaoke" if project.get("karaoke_enabled", True) else "lyric"
    return (animation(project),
            _number(project, "lyric_animation_speed", 1., .25, 2.),
            _number(project, "lyric_animation_depth", 1., 0., 1.),
            _color(project.get(role + "_color"), "#fff2aa"),
            _color(project.get(role + "_color_end"), "#e98c26"))


def _color(value, default):
    value = str(value or "").strip().lower()
    return value if re.fullmatch(r"#[0-9a-f]{6}", value) else default


def _settings(project, role):
    start, end = DEFAULTS[role]
    direction = project.get(f"{role}_gradient")
    return (
        _color(project.get(f"{role}_color"), start),
        _color(project.get(f"{role}_color_end"), end),
        direction if direction in DIRECTIONS else "solid",
    )


def normalize(project):
    for key, value in zip(("lyric_animation", "lyric_animation_speed", "lyric_animation_depth"),
                          animation_params(project)):
        if key in project:
            project[key] = value
    if "director_subtitle_lead" in project:
        if project.get("director_plan"):
            project["director_subtitle_lead"] = subtitle_lead(project)
        else:
            project.pop("director_subtitle_lead")
    for role in DEFAULTS:
        for suffix, value in zip(("color", "color_end", "gradient"), _settings(project, role)):
            key = f"{role}_{suffix}"
            if key in project:
                project[key] = value


def base_role(project):
    return "unsung" if project.get("karaoke_enabled", True) else "lyric"


def paint_key(project, role):
    start, end, direction = _settings(project, role)
    return (start, end, direction) if direction != "solid" else (start,)


def cache_key(project):
    roles = ("unsung", "karaoke") if project.get("karaoke_enabled", True) else ("lyric",)
    key = tuple(paint_key(project, role) for role in roles)
    if animation(project) != "off":
        key += (animation_params(project),)
    lead = subtitle_lead(project)
    return key + (("subtitle_lead", lead),) if lead else key


def draw(image, xy, text, font, project, role, count=None):
    """Anchor the gradient to the complete line even when only a prefix is sung."""
    visible = text if count is None else text[:count]
    if not visible:
        return
    start, end, direction = _settings(project, role)
    pen = ImageDraw.Draw(image)
    if direction == "solid" or start == end:
        pen.text(xy, visible, font=font, fill=start)
        return
    left, top, right, bottom = pen.textbbox(xy, text, font=font)
    w, h = right - left, bottom - top
    if w <= 0 or h <= 0:
        return
    mask = Image.new("L", (w, h))
    ImageDraw.Draw(mask).text((xy[0] - left, xy[1] - top), visible, font=font, fill=255)
    x = np.linspace(0, 1, w, dtype=np.float32)[None, :]
    y = np.linspace(0, 1, h, dtype=np.float32)[:, None]
    t = {"horizontal": x, "vertical": y, "diagonal": (x + y) * 0.5}[direction]
    a, b = (np.array(list(bytes.fromhex(c[1:])), dtype=np.float32) for c in (start, end))
    rgb = np.rint(a + (b - a) * t[..., None]).astype(np.uint8)
    tile = Image.fromarray(np.broadcast_to(rgb, (h, w, 3)).copy())
    tile.putalpha(mask)
    image.alpha_composite(tile, (left, top))
