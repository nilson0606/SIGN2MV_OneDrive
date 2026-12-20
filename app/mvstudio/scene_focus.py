"""Scene/detail focus for a whole photo run. Coordinates are in the source plate."""

from __future__ import annotations

import math

import numpy as np
from PIL import Image

from . import focus


def rack_window(seconds, incoming, outgoing, intent):
    """Leave a readable hold on both sides, outside the two dissolves."""
    windows = {"reveal": (0.14, 0.51), "release": (0.32, 0.74), "tail": (0.52, 0.86)}
    if intent not in windows or not all(
        math.isfinite(t) and t >= 0 for t in (seconds, incoming, outgoing)
    ):
        return None
    visible = seconds - incoming - outgoing
    if visible < 3.0:
        return None
    start, stop = windows[intent]
    duration = min(3.1, max(1.1, (stop - start) * visible))
    latest = visible - 0.75 - duration
    if latest < 0.35:
        return None
    a = incoming + min(latest, max(0.35, start * visible))
    return (a / seconds, (a + duration) / seconds)


def candidates(image, depth):
    """Score coherent, textured patches once per plate, independent of the camera.

    Each cell covers 1/32 of the width. Require connected support from neighbouring
    cells at the same depth and contrast on two scales, not just one bright edge.
    """
    if depth is None:
        return []
    gray = np.asarray(
        image.convert("L").resize((640, 360), Image.Resampling.BILINEAR), np.float32
    )
    z = np.asarray(
        Image.fromarray(np.asarray(depth, np.float32)).resize(
            (640, 360), Image.Resampling.BILINEAR
        )
    )

    def cells(a):
        return a.reshape(18, 20, 32, 20).transpose(0, 2, 1, 3).reshape(18, 32, -1)

    lo, middle, hi = np.percentile(cells(z), [8, 50, 92], axis=-1)
    if not np.isfinite(middle).all() or np.ptp(middle) < 0.16:
        return []
    detail = []
    for step in (1, 3):
        dy, dx = np.gradient(gray[::step, ::step])
        grad = np.minimum(np.hypot(dx, dy), 40)
        if step != 1:
            grad = np.repeat(np.repeat(grad, step, axis=0), step, axis=1)[:, :640]
        detail.append(cells(grad).mean(axis=-1))
    contrast = np.minimum(detail[0], detail[1])
    usable = (hi - lo < 0.095) & (contrast > 1.6) & (cells(gray).mean(axis=-1) < 242)
    ranked = []
    for y, x in zip(*np.nonzero(usable)):
        if not (2 <= x <= 29 and 2 <= y <= 13):
            continue
        plane = middle[y, x]
        near = np.abs(middle[y - 2 : y + 3, x - 2 : x + 3] - plane) < 0.075
        # Grow a four-connected component from the centre, excluding distant islands.
        blob = np.zeros((5, 5), bool)
        blob[2, 2] = True
        for _ in range(4):
            spread = blob.copy()
            spread[1:] |= blob[:-1]
            spread[:-1] |= blob[1:]
            spread[:, 1:] |= blob[:, :-1]
            spread[:, :-1] |= blob[:, 1:]
            blob = spread & near
        supported = blob & usable[y - 2 : y + 3, x - 2 : x + 3]
        if blob.sum() < 8 or supported.sum() < 4 or blob[1:4, 1:4].sum() < 6:
            continue
        xy = (float((x + 0.5) / 32), float((y + 0.5) / 18))
        texture = min(1.0, float(contrast[y, x]) / 9.0)
        score = (
            0.6 * texture
            + 0.2 * min(1.0, float(supported.sum()) / 12)
            + 0.2 * (1 - abs(xy[0] - 0.5))
        )
        ranked.append((score, xy, float(plane)))
    # Keep representatives of different depth layers, even with a busy backdrop.
    keep = []
    for score, xy, plane in sorted(ranked, reverse=True):
        if not any(
            abs(plane - z0) < 0.09 and math.dist(xy, p) < 0.13 for _, p, z0 in keep
        ):
            keep.append((score, xy, plane))
    return keep


def visible(xy, views):
    for view in views:
        x, y = focus.screen_point(view, xy)
        if not (0.075 < x < 0.925 and 0.09 < y < 0.78) or (x < 0.42 and y < 0.20):
            return False
    return bool(views)


def _distance(a, b):
    return math.hypot(a[0] - b[0], 0.5625 * (a[1] - b[1]))


def separate_targets(depth, views, cfg, cue):
    """Two stable islands separated by a different depth, never a single flat wall."""
    if (
        not cue.get("rack")
        or not cue.get("focus_xy")
        or not cue.get("other_xy")
        or cfg.get("has_echo")
        or abs(cfg["other_z"] - cfg["focal_z"]) > 0.09
    ):
        return False
    a, b = cfg["focus_xy"], cfg["other_xy"]
    if _distance(a, b) < 0.24 or not all(visible(p, views) for p in (a, b)):
        return False
    h, w = depth.shape

    def patch(p):
        x, y = round(p[0] * (w - 1)), round(p[1] * (h - 1))
        return depth[max(0, y - 5) : y + 6, max(0, x - 5) : x + 6]

    for p, z in ((a, cfg["focal_z"]), (b, cfg["other_z"])):
        if np.percentile(np.abs(patch(p) - z), 90) > 0.065:
            return False
    plane = 0.5 * (cfg["focal_z"] + cfg["other_z"])
    gaps = [
        abs(float(np.median(patch(p))) - plane) > 0.14 for p in np.linspace(a, b, 17)
    ]
    return any(all(gaps[i : i + 3]) for i in range(3, 12))


def choose(points, views, cfg, section, kind, incoming, outgoing, foreground=None):
    """Suggest one near/far pull, or a detail-to-eye reveal. Never displace a pair."""
    plan = cfg["auto_focus"]
    actors = plan["subjects"]
    seconds = plan["seconds"]
    if len(actors) > 1 or cfg.get("has_echo") or cfg.get("rack") is not None:
        return None
    if actors:
        s = actors[0]
        if (
            seconds - incoming - outgoing < 5.3
            or not 0.065 <= s["size"] <= 0.29
            or s["votes"] < 2
            or s["detail"] < 0.08
            or not visible(s["eyes"], views)
            or section == "outro"
            or kind in ("zoomout", "zoomout_pan")
        ):
            return None
    intent = "reveal"
    if not actors:
        if section == "outro":
            intent = "tail"
        elif kind in ("zoomout", "zoomout_pan", "breathe") or section in (
            "solo",
            "interlude",
        ):
            intent = "release"
    window = rack_window(seconds, incoming, outgoing, intent)
    if window is None:
        return None
    eligible = [pt for pt in points if visible(pt[1], views)]
    best, pair = -1.0, None
    if actors:
        primary = [(1.0, tuple(actors[0]["eyes"]), cfg["focal_z"])]
    else:
        primary = eligible
    for weight, xy, z in primary:
        if foreground and (
            abs(z - foreground[2]) > 0.12 or _distance(xy, foreground) > 0.19
        ):
            continue
        for w, other, oz in eligible:
            gap = abs(z - oz)
            distance = _distance(xy, other)
            if actors:
                if gap < 0.16 or distance < max(0.15, 0.72 * actors[0]["size"]):
                    continue
                # Prefer a visible foreground prop. Allow scenery behind a face
                # only when the existing portrait plan already calls for a reveal.
                if oz < z and plan["mode"] not in ("intro", "arrive"):
                    continue
            elif z - oz < 0.20 or distance < 0.17:
                continue
            score = weight + w + 0.42 * min(0.60, gap) + 0.28 * min(0.50, distance)
            if actors and oz > z:
                score += 0.22
            if score > best:
                best, pair = score, (xy, z, other, oz)
    if pair is None:
        return None
    xy, z, other, oz = pair
    schedule = dict(
        plan,
        mode="prop" if actors else "scenery",
        window=window,
        intent=intent,
        reverse=intent != "reveal",
        margins=(incoming, outgoing),
    )
    return dict(
        cfg, auto_focus=schedule, focus_xy=xy, focal_z=z, other_xy=other, other_z=oz
    )


def _rect(affine, xy):
    x, y = focus.screen_point(affine, xy)
    if not (0.02 < x < 0.98 and 0.035 < y < 0.965):
        return None
    return round(x * 1920) - 24, round(y * 1080) - 24, 48, 48


def _regions(cfg, affine, moving):
    actors = cfg.get("auto_focus", {}).get("subjects")
    primary = (
        focus._eye_rect(affine, actors[0]) if actors else _rect(affine, cfg["focus_xy"])
    )
    return [primary, _rect(affine, cfg["other_xy"])] if moving else [primary]


def _sample_frame(span, u):
    return span[0] + round(u * max(0, span[1] - span[0] - 1))


def _abrupt(t, detail):
    loss = np.maximum.accumulate(detail[0] - detail)
    if loss[-1] < 0.1 * detail[0]:
        return False
    change = loss / loss[-1]
    lo, hi = np.interp([0.1, 0.9], change, t)
    return hi - lo < 0.78 or np.max(np.interp(t + 0.2, t, change) - change) > 0.36


def tune(cfg, span, camera, sample):
    """Measure both responses at a fixed view. Ease through changes in actual detail."""
    plan = cfg["auto_focus"]
    a, b = plan["window"]
    seconds = plan["seconds"]
    u = (a + b) / 2
    frame = _sample_frame(span, u)
    view = camera(frame)
    regions = _regions(cfg, view, True)
    if None in regions:
        return "offscreen"
    levels = np.linspace(0, 1, 17)
    values = np.asarray(
        [
            sample(
                frame,
                u,
                view,
                regions,
                dict(cfg, auto_focus=dict(plan, probe=float(q))),
            )
            for q in levels
        ]
    )
    if min(values[0, 0], values[-1, 1]) <= 1.2:
        return "low_detail"
    if max(values[-1, 0] / values[0, 0], values[0, 1] / values[-1, 1]) > 0.90:
        return "weak_separation"
    # Loss at one end and recovery at the other must share a single optical plane.
    curves = [values[:, 0], values[::-1, 1]]

    def abrupt(duration, response):
        t = np.linspace(0, duration, max(3, round(60 * duration)))
        x = t / duration
        q = np.interp(x * x * (3 - 2 * x), levels, response)
        return _abrupt(t, np.interp(q, levels, curves[0])) or _abrupt(
            t, np.interp(1 - q[::-1], levels, curves[1])
        )

    if not abrupt((b - a) * seconds, levels):
        return None
    loss = [
        np.maximum.accumulate(np.clip((v[0] - v) / (v[0] - v[-1]), 0.0, 1.0))
        for v in curves
    ]
    change = 0.42 * (loss[0] + 1 - loss[1][::-1]) + 0.16 * levels
    response = np.interp(levels, change, levels)
    incoming, outgoing = plan["margins"]
    duration = min(3.1, seconds - incoming - outgoing - 1.1)
    start = max(
        incoming + 0.35,
        min(seconds - outgoing - 0.75 - duration, u * seconds - duration / 2),
    )
    plan["window"] = (start / seconds, (start + duration) / seconds)
    plan["response"] = response.round(6).tolist()
    if abrupt(duration, response):
        return "abrupt"
    return None


def inspect(cfg, span, camera, sample, *, manual=False, subjects=()):
    """Same-view GPU comparisons. Director choices are read-only, including timing."""
    plan = cfg.get("auto_focus", {})
    move = cfg.get("rack") if manual else plan
    report = {
        "mode": "manual" if manual else plan["mode"],
        "faces": len(subjects) if manual else len(plan.get("subjects", [])),
        "checks": 0,
        "fallback": False,
        "retimed": "response" in plan,
    }
    points = [cfg["focus_xy"]]
    if move:
        points.append(cfg["other_xy"])
    report["points"] = points
    if not move:
        steps = [(0.0, 0), (0.5, 0), (1.0, 0)]
    else:
        if manual:
            a, b = move.get("on", 0.14), move.get("off", 0.55)
        else:
            a, b = move["window"]
            report["intent"] = move["intent"]
        if not 0 <= a < b <= 1:
            return dict(report, warning="bad_window")
        report["window"] = [round(a, 5), round(b, 5)]
        first = 0 if move.get("reverse") else 1
        steps = [
            (a, first),
            ((a + b) / 2, None),
            (b, 1 - first),
            ((1 + b) / 2, 1 - first),
        ]
    clear, separation, eyes = [], [], []
    low_detail = False
    for u, target in steps:
        frame = _sample_frame(span, u)
        actual_u = (frame - span[0]) / max(1, span[1] - span[0] - 1)
        view = camera(frame)
        regions = _regions(cfg, view, bool(move))
        if None in regions:
            return dict(report, warning="offscreen")
        # A director may deliberately rack away from an actor. Check eyes only
        # when the requested sharp point is on that person's face.
        eye = None
        if manual and target is not None and subjects:
            p = points[target]
            near = min(subjects, key=lambda s: _distance(s["eyes"], p))
            if _distance(near["eyes"], p) <= max(.024, .38 * near["size"]):
                eye = focus._eye_rect(view, near)
                if eye is not None:
                    regions.append(eye)
        baseline = sample(frame, actual_u, view, regions, dict(cfg, bokeh_on=False))
        actual = sample(frame, actual_u, view, regions, cfg)
        ratios = [a / r if r > 1.2 else None for a, r in zip(actual, baseline)]
        report["checks"] += sum(v is not None for v in ratios)
        if target is not None:
            if eye is not None and ratios[-1] is not None:
                eyes.append(ratios[-1])
                clear.append(ratios[-1])
            if ratios[target] is None:
                low_detail = True
                continue
            clear.append(ratios[target])
            if move and ratios[1 - target] is not None:
                separation.append(ratios[target] - ratios[1 - target])
    if eyes:
        report["eye_ratio"] = round(min(eyes), 3)
    if not clear:
        return dict(report, warning="low_detail")
    report["min_ratio"] = round(min(clear), 3)
    if min(clear) < 0.78:
        report["warning"] = "target_soft"
    elif low_detail:
        report["warning"] = "low_detail"
    elif separation and min(separation) < 0.08:
        report["warning"] = "weak_separation"
    return report


def verify_director(cfg, span, camera, sample, subjects=()):
    """Keep the authored rack, points and timing. Widen the optical depth of
    field only on failed shots and only after an independent GPU recheck."""
    initial = inspect(cfg, span, camera, sample, manual=True, subjects=subjects)
    if initial.get("warning") != "target_soft":
        return initial
    for factor in (1.18, 1.4, 1.75, 2.1):
        trial = dict(cfg, focus_range=cfg.get("focus_range", .48) * factor)
        result = inspect(trial, span, camera, sample, manual=True, subjects=subjects)
        if result.get("min_ratio", 0) >= .78 and result.get("checks", 0) >= initial["checks"]:
            cfg["focus_range"] = trial["focus_range"]
            return dict(result, protected=True, before_ratio=initial["min_ratio"], range_factor=factor)
    return initial
