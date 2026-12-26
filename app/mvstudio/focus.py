"""Static subject detection for depth of field. No animation or identity inference."""

from __future__ import annotations

import json
import math
import os
import tempfile
from contextlib import suppress
from pathlib import Path

import numpy as np

from ..settings import replace_json


def detect_subjects(image):
    """Pyramid search: even a profile or a small face can be a focus target."""
    import mediapipe as mp

    from .micro_expr import _get_detector

    detector = _get_detector()
    pixels = np.asarray(image.convert("RGB"))
    h, w = pixels.shape[:2]
    candidates = []
    # A full 16:9 frame often loses faces in wide shots. Overlap the crops so
    # subjects at a tile boundary still appear intact in a neighbouring crop.
    for size in (w, h, round(h * 0.56), round(h * 0.30), round(h * 0.19)):
        if size < h * 0.25 and (max((hit[2] for hit in candidates), default=0) > h * 0.16):
            continue
        if size < 8:
            continue
        cols = max(1, int(np.ceil((w - size) / (size * 0.68))) + 1)
        rows = max(1, int(np.ceil((h - size) / (size * 0.68))) + 1)
        for y in np.linspace(0, max(0, h - size), rows, dtype=int):
            for x in np.linspace(0, w - size, cols, dtype=int):
                tile = pixels[y : y + size, x : x + size]
                if size < h and y > h * 0.73:
                    continue
                img = mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(tile))
                for mesh in detector.detect(img).face_landmarks:
                    if len(mesh) < 468:
                        continue
                    pts = np.array([(x + p.x * tile.shape[1], y + p.y * tile.shape[0]) for p in mesh])
                    eyes = pts[[33, 133, 362, 263]].mean(axis=0)
                    center = (pts[10] + pts[152]) * 0.5
                    height = float(np.linalg.norm(pts[10] - pts[152]))
                    if height < h * 0.032 or height > h * 0.9 or height > size * 0.74:
                        continue
                    if not (0 < eyes[0] < w and 0 < eyes[1] < h * 0.9):
                        continue
                    candidates.append((eyes, center, height))
    clusters = []
    for eye, center, size in sorted(candidates, key=lambda item: -item[2]):
        for group in clusters:
            if np.linalg.norm(eye - group[0][0]) < 0.47 * group[0][2]:
                group.append((eye, center, size))
                break
        else:
            clusters.append([(eye, center, size)])
    result = []
    for group in clusters:
        eye, center, size = [np.median(v, axis=0) for v in zip(*group)]
        if len(group) < 2 and any(len(g) >= 3 for g in clusters):
            continue
        # Distinguish a defocused foreground passerby from a smaller, detailed
        # subject. Normalize local gradients for shadows and different exposures.
        x, y = np.rint(eye).astype(int)
        r = max(4, round(size * 0.33))
        patch = pixels[max(0, y - r // 2) : y + r // 2, max(0, x - r) : x + r].mean(axis=2)
        detail = float(np.hypot(*np.gradient(patch)).mean() / (1 + patch.std()))
        result.append(
            {
                "detail": round(detail, 4),
                "eyes": np.round(eye / [w, h], 5).tolist(),
                "center": np.round(center / [w, h], 5).tolist(),
                "size": round(float(size) / h, 5),
                "votes": len(group),
            }
        )
    return sorted(result, key=lambda s: s["size"] * min(1.25, 0.9 + 0.1 * s["votes"]), reverse=True)[:8]


def cached_subjects(image, folder, key):
    """Cache only geometry. Never use the blink filter's empty result as a negative."""
    path = Path(folder) / f"focus_v2_{key[:24]}.json"
    if path.is_file():
        try:
            subjects = json.loads(path.read_text(encoding="utf-8"))
            if (
                isinstance(subjects, list)
                and len(subjects) <= 8
                and all(
                    len(s["eyes"]) == len(s["center"]) == 2
                    and 0 < s["size"] <= 1
                    and 1 <= s["votes"]
                    and 0 <= s["detail"] < 1000
                    and all(0 <= x <= 1 for x in s["eyes"] + s["center"])
                    for s in subjects
                )
            ):
                return subjects
        except (OSError, ValueError, TypeError, KeyError):
            pass
    subjects = detect_subjects(image)
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as fp:
            tmp = Path(fp.name)
            json.dump(subjects, fp)
        replace_json(tmp, path)
    except OSError:
        # A read-only cache must not prevent focusing.
        if tmp is not None:
            with suppress(OSError):
                tmp.unlink(missing_ok=True)
    return subjects


def screen_point(affine, xy):
    """Invert the same UV mapping the motion shader uses, including camera roll."""
    (x, y), (a, b), (c, d) = affine
    det = a * d - b * c
    if abs(det) < 1e-8:
        return (-1.0, -1.0)
    u, v = xy[0] - x, xy[1] - y
    return ((d * u - c * v) / det, (a * v - b * u) / det)


def select_subjects(candidates, views):
    """Rank in the moving frame. Cache detections, never a camera-specific choice."""
    ranked = []
    for s in candidates:
        weights = []
        for view in views:
            x, y = screen_point(view, s["eyes"])
            if not (0.02 < x < 0.98 and 0.03 < y < 0.91):
                weights.append(0.0)
                continue
            weights.append(1.0 - 1.8 * (x - 0.5) ** 2 - (y - 0.38) ** 2)
        frame = sum(weights) / max(1, len(weights))
        if frame <= 0:
            continue
        detail = min(1.0, s["detail"] / 0.14)
        confidence = min(1.0, 0.4 + 0.2 * s["votes"])
        score = frame * min(s["size"], 0.3) ** 0.72 * confidence * (0.18 + 0.82 * detail)
        ranked.append((score, s))
    ranked.sort(key=lambda pair: -pair[0])
    if not ranked:
        return []
    best, primary = ranked[0]
    selected = [primary]
    if len(ranked) > 1:
        score, other = ranked[1]
        if (
            score >= 0.5 * best
            and other["size"] >= 0.45 * primary["size"]
            and other["detail"] >= min(0.08, primary["detail"] * 0.6)
        ):
            selected.append(other)
    return selected


def isolated_plane(z):
    """Look for a vertical foreground region bounded by more distant scenery on both sides."""
    h, w = z.shape
    ys = np.linspace(0.27, 0.61, 23)[:, None]
    xs = np.linspace(0.13, 0.87, 69)[None, :]

    def read(dx, dy):
        return z[np.rint((ys + dy) * (h - 1)).astype(int), np.rint((xs + dx) * (w - 1)).astype(int)]

    best = 0.0
    result = None
    for r in (0.036, 0.056, 0.085, 0.12):
        samples = []
        for dy in (-0.06, 0.0, 0.06):
            center = np.minimum(read(-r * 0.18, dy), read(r * 0.18, dy))
            sides = np.maximum(read(-r, dy), read(r, dy))
            samples.append(center - sides)
        score = np.minimum.reduce(samples)
        iy, ix = np.unravel_index(np.argmax(score), score.shape)
        if score[iy, ix] > max(0.30, best):
            best = float(score[iy, ix])
            result = (float(xs[0, ix]), float(ys[iy, 0]), float(read(0.0, 0.0)[iy, ix]))
    return result


def entry_plane(z, subject_z):
    """Only use a well represented plane as a starting point, never as the final subject."""
    field = z[::6, ::6]
    far, near = np.percentile(field, (12, 88))
    # Depth Anything's normalized disparity is smaller at the back of the scene.
    return float(far if subject_z - far >= 0.16 else near)


def eye_plane(z, s):
    """Use an eye-sized patch, not a fixed wide window that can include the background."""
    h, w = z.shape
    x, y = (round(p * n) for p, n in zip(s["eyes"], (w, h)))
    r = max(1, round(h * s["size"] * 0.10))
    return float(np.median(z[max(0, y - r) : y + r + 1, max(0, x - r) : x + r + 1]))


def portrait_limit(z, subject, plane):
    """Allow for sloping depth on a close portrait, without including a distant backdrop."""
    if subject["size"] < 0.22:
        return plane
    h, w = z.shape
    x, y = (round(p * n) for p, n in zip(subject["eyes"], (w, h)))
    r = max(2, round(h * subject["size"] * 0.31))
    patch = z[max(0, y - r // 2) : y + r // 2 + 1, max(0, x - r) : x + r + 1]
    # Expand the entire optical interval only for a continuous depth slope.
    edge = max(np.percentile(patch, (20, 80)), key=lambda value: abs(value - plane))
    delta = float(edge - plane)
    if not 0.10 < abs(delta) < 0.23:
        return plane
    return plane + max(-0.16, min(0.16, delta))


def plan(
    subjects,
    seconds,
    intro,
    views,
    allow_pull=True,
    *,
    separation=0.0,
    lead=0.0,
    push_in=False,
    boost=7.392,
    plane_gap=0.0,
):
    """Use one deliberate focus move per camera run, then let the target settle."""
    result = {"subjects": subjects, "mode": "hold", "seconds": seconds, "boost": boost}
    if not subjects:
        result["mode"] = "safe"
        return result
    positions = [[screen_point(view, s["eyes"]) for view in views] for s in subjects]
    if (
        not allow_pull
        or seconds < 3.0
        or any(s["votes"] < 2 or s.get("detail", 1.0) < 0.08 for s in subjects)
        or any(not (0.06 < x < 0.94 and 0.07 < y < 0.83) for row in positions for x, y in row)
    ):
        return result
    if intro:
        result["mode"] = "intro"
    elif (
        len(subjects) == 2
        and seconds >= 5
        and min(s["size"] for s in subjects) >= 0.065
        # In a wide two-shot a small disparity difference can be depth noise.
        # Pull to their shared plane, including the objects beside them.
        and (max(s["size"] for s in subjects) >= 0.105 or plane_gap >= 0.20)
        and min(s["size"] for s in subjects) >= 0.60 * max(s["size"] for s in subjects)
        and math.dist(subjects[0]["eyes"], subjects[1]["eyes"]) > 0.14
    ):
        # Let the framing lead the eye. Keep close/overlapping heads sharp together.
        def prominence(i, frame):
            x, y = positions[i][frame]
            return subjects[i]["size"] / (0.45 + math.hypot(x - 0.5, (y - 0.4) * 0.5625))

        # Finish on the subject the camera actually frames. If both people stay
        # equally prominent and the camera has no lateral cue, keep both sharp.
        start = prominence(0, 0) - prominence(1, 0)
        end = prominence(0, -1) - prominence(1, -1)
        if abs(end) > 0.012 or abs(start - end) > 0.015:
            result["mode"] = "handoff"
            result["first"] = int(end > 0) if abs(end) > 0.012 else int(start < 0)
    elif separation >= 0.16:
        smallest = min(s["size"] for s in subjects)
        largest = max(s["size"] for s in subjects)
        visible = seconds - lead
        # A long establishing shot can reveal a pair together. A shorter
        # push-in needs a distinctly separate foreground/background plane.
        if (
            (visible >= 6.0 and smallest >= 0.065 and largest < 0.27 and (push_in or seconds >= 7.0))
            or (visible >= 10.0 and separation >= 0.30 and 0.055 <= smallest and largest < 0.34)
            or (visible >= 5.3 and push_in and separation >= 0.46 and 0.08 <= smallest and largest < 0.20)
        ):
            result["mode"] = "arrive"
    if result["mode"] in ("intro", "arrive"):
        # Count the incoming transition separately so the focus pull
        # remains visible after the dissolve.
        result["lead"] = min(lead, seconds * 0.1)
    return result


def _smooth(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3.0 - 2.0 * x)


def entry_weight(schedule, u):
    """Remaining focus on the environment. Zero once the eyes have settled."""
    if schedule["mode"] not in ("intro", "arrive"):
        return 0.0
    seconds = schedule["seconds"]
    lead = schedule["lead"]
    if "response" in schedule:
        duration = min(3.1, (seconds - lead) * 0.37)
        return 1.0 - _smooth((u * seconds - lead - 0.14) / duration)
    duration = min(2.65 if schedule["mode"] == "intro" else 2.0, (seconds - lead) * 0.27)
    return 1.0 - _smooth(((u * seconds - lead) / duration - 0.12) / 0.88)


def _defocus(schedule, u):
    """Fraction of the focus change, independent of each eye's blur response."""
    duration = schedule["seconds"]
    if schedule["mode"] in ("intro", "arrive"):
        r = entry_weight(schedule, u)
        return r, r
    if schedule["mode"] == "handoff":
        t = (u - 0.46) * duration
        if "response" in schedule:
            # Overlap the two ramps, with <7% detail change at the crossing.
            # No dwell at zero velocity between two separate focus pulls.
            x = t / min(2.65, duration * 0.34)
            pair = (_smooth(0.16 + x), _smooth(0.16 - x))
        else:
            pull = min(1.5, duration * 0.20)
            pair = (_smooth((t - 0.16) / pull), 1.0 - _smooth((t + 0.16 + pull) / pull))
        return pair if schedule["first"] == 0 else pair[::-1]
    return 0.0, 0.0


def softness(schedule, u):
    """Convert the intended change in detail to a blur radius at 1080p."""
    if "probe_radius" in schedule:
        return (schedule["probe_radius"],) * 2
    a, b = _defocus(schedule, u)
    response = schedule.get("response")
    if response:

        def radius(index, level):
            curve = response[index]
            p = level * (len(curve) - 1)
            j = min(int(p), len(curve) - 2)
            return curve[j] + (curve[j + 1] - curve[j]) * (p - j)

        a, b = radius(0, a), radius(len(response) - 1, b)
    return a * schedule["boost"], b * schedule["boost"]


def lens_settings(schedule, u):
    """One focus plane for the full frame, or a broad two-subject sweep."""
    if schedule["mode"] in ("scenery", "prop"):
        a, b = schedule["window"]
        q = _smooth((u - a) / (b - a))
        if not schedule["reverse"]:
            q = 1. - q
        if "response" in schedule:
            curve = schedule["response"]
            q = float(np.interp(q, np.linspace(0., 1., len(curve)), curve))
        return 4, schedule.get("probe", q), (0., 0.)
    if not schedule["subjects"]:
        return 3, 0.0, (0.0, 0.0)
    peak = max(0.001, schedule["boost"])
    a, b = (radius / peak for radius in softness(schedule, u))
    if schedule["mode"] == "handoff":
        return 2, 0.0, (a, b)
    return 1, (a + b) * 0.5, (0.0, 0.0)


def _eye_rect(affine, subject):
    x, y = screen_point(affine, subject["eyes"])
    if not (0.01 < x < 0.99 and 0.01 < y < 0.99):
        return None
    cx, cy = round(x * 1920), round(y * 1080)
    radius = max(9, min(80, round(subject["size"] * 1080 * 0.31)))
    w = min(radius, cx, 1920 - cx)
    h = min(radius // 2, cy, 1080 - cy)
    return cx - w, cy - h, 2 * w, 2 * h


# Extra probes near zero: the largest change in edge contrast often happens
# within the first two pixels of defocus.
_PROBES = (0.0, 0.08, 0.12, 0.16, 0.22, 0.30, 0.42, 0.56, 0.70, 0.85, 1.0)


def tune_motion(config, span, camera, sample):
    """Measure each eye under identical light and framing. Preserve smooth pulls."""
    plan = config["auto_focus"]
    if plan["mode"] not in ("intro", "arrive", "handoff") or plan["boost"] <= 0 or "response" in plan:
        return
    seconds = plan["seconds"]
    u = 0.46 if plan["mode"] == "handoff" else min(0.36, (plan["lead"] + 1.35) / seconds)
    frame = span[0] + round((span[1] - span[0] - 1) * u)
    affine = camera(frame)
    regions = [_eye_rect(affine, s) for s in plan["subjects"]]
    if None in regions:
        return
    values = []
    for level in _PROBES:
        probe = dict(config, auto_focus=dict(plan, probe_radius=level * plan["boost"]))
        values.append(sample(frame, u, affine, regions, probe))

    # Predict the existing move's 10–90% interval and the largest change in
    # any 200 ms. Test both directions, including a long high-detail plateau.
    time = np.linspace(0.0, seconds, max(2, min(3000, round(seconds * 60) + 1)))
    levels = np.array([_defocus(plan, t / seconds) for t in time]).T
    curves = []
    abrupt = False
    grid = np.linspace(0.0, 1.0, 33)
    for detail, movement in zip(np.asarray(values).T, levels):
        span_detail = detail[0] - detail[-1]
        if detail[0] <= 1.2 or span_detail < 0.15 * detail[0]:
            curves.append(grid.tolist())
            continue
        loss = np.maximum.accumulate(np.clip((detail[0] - detail) / span_detail, 0.0, 1.0))
        if movement[0] > movement[-1]:
            movement = movement[::-1]
        change = np.interp(movement, _PROBES, loss)
        lo, hi = np.interp([0.1, 0.9], change, time)
        jump = np.max(np.interp(time + 0.20, time, change) - change)
        abrupt |= hi - lo < 0.78 or jump > 0.36
        # Blend in radius to avoid amplifying noise on a flat part of the
        # response. Smooth the monotone inverse while keeping both endpoints.
        inverse = np.interp(grid, 0.80 * loss + 0.20 * np.array(_PROBES), _PROBES)
        for _ in range(2):
            inverse[1:-1] = 0.25 * inverse[:-2] + 0.5 * inverse[1:-1] + 0.25 * inverse[2:]
        curves.append(inverse.round(5).tolist())
    if abrupt:
        plan["response"] = curves


def edge_energy(rgb):
    """Relative, same-shot detail only. Smooth flat regions contribute very little."""
    gray = np.asarray(rgb, dtype=np.float32).mean(axis=2)
    dx = np.diff(gray, axis=1)
    dy = np.diff(gray, axis=0)
    return float(np.sqrt(0.5 * (np.mean(dx * dx) + np.mean(dy * dy))))


def inspect_shot(config, start, end, span, camera, sample):
    """Compare eye detail with and without defocus, before captions or transitions.

    sample(frame, u, affine, regions, config) reads just the eye rectangles on
    the GPU. Identical camera/lighting makes this a relative test, not a global
    sharpness threshold that penalizes naturally soft, small or shaded faces.
    """
    schedule = config["auto_focus"]
    subjects = schedule["subjects"]
    report = {
        "mode": schedule["mode"],
        "faces": len(subjects),
        "checks": 0,
        "fallback": False,
        "retimed": "response" in schedule and schedule["mode"] != "hold",
    }
    if not subjects:
        report["plane"] = config.get("focus_xy")
        return report
    report["eyes"] = [s["eyes"] for s in subjects]
    if schedule["mode"] == "handoff":
        first = schedule["first"]
        report["direction"] = "lr" if subjects[first]["eyes"][0] < subjects[1 - first]["eyes"][0] else "rl"
    ratios = []
    soft_ratios = []
    reversed_target = False
    frames = {start + round(q * max(0, end - start - 1)) for q in (0.02, 0.13, 0.31, 0.54, 0.72, 0.95)}
    crossing = span[0] + round(0.46 * (span[1] - span[0] - 1))
    if start <= crossing < end:
        frames.add(crossing)
    for frame in sorted(frames):
        u = (frame - span[0]) / max(1, span[1] - span[0] - 1)
        affine = camera(frame)
        regions = []
        levels = []
        for s, level in zip(subjects, _defocus(schedule, u)):
            rect = _eye_rect(affine, s)
            if rect is None:
                continue
            levels.append(level)
            regions.append(rect)
        if not regions:
            continue
        if schedule["mode"] == "handoff" and min(levels) > 0.08:
            reversed_target = True
        sharp = sample(frame, u, affine, regions, dict(config, bokeh_on=False))
        actual = sample(frame, u, affine, regions, config)
        clear, soft = [], []
        for ref, observed, level in zip(sharp, actual, levels):
            if ref <= 1.2:
                continue
            if level <= 0.08:
                clear.append(observed / ref)
            elif level >= 0.45:
                soft.append(observed / ref)
        ratios.extend(clear)
        soft_ratios.extend(soft)
        if clear and soft and max(soft) > min(clear) + 0.05:
            reversed_target = True
    report["checks"] = len(ratios)
    report["soft_checks"] = len(soft_ratios)
    if soft_ratios:
        report["soft_ratio"] = round(float(np.median(soft_ratios)), 3)
    if ratios:
        report["min_ratio"] = round(min(ratios), 3)
    if reversed_target or not ratios or min(ratios) < 0.78:
        if schedule["mode"] in ("arrive", "intro", "handoff"):
            # A failed pull can still keep depth behind the subjects.
            config["auto_focus"] = dict(schedule, mode="hold")
            retry = inspect_shot(config, start, end, span, camera, sample)
            retry["retry_from"] = schedule["mode"]
            return retry
        # Keep the camera and light, but use the exact no-defocus reference.
        config["bokeh_on"] = False
        report["fallback"] = True
    return report
