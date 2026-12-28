"""Independent lyric clock shared by live preview, OpenGL and FFmpeg."""
import math
import subprocess

from PIL import Image, ImageDraw

from . import cinema, core, lyric_style


def enabled(project):
    plan = project.get("director_plan") or {}
    return (lyric_style.subtitle_lead(project) > 0 or lyric_style.animation(project) != "off"
            or any("char_times" in s for s in plan.get("shots", []) if isinstance(s, dict)))


def authored_times(shot, text, start, end):
    """Only use cues that still match the words and cut supplied by the director."""
    times = shot.get("char_times")
    if (not isinstance(times, list) or not times or shot.get("lyric") != text
            or shot.get("start") != round(start, 3) or shot.get("end") != round(end, 3)
            or len(times) != sum(core._sig_char(c) for c in text)):
        return None
    return times


def cues(project, words):
    """Keep voice alignment on the authored audio. Only the display boundary moves."""
    lead = lyric_style.subtitle_lead(project)
    mode = project.get("karaoke_timing", "voice")
    applied = abs(float(project.get("early_lead_applied", -.70) or 0.))
    advance = core.karaoke_advance(project)
    timeline = project.get("timeline") or []
    rows = []
    last_hold = .16
    for i, seg in enumerate(timeline):
        if not core.karaoke_enabled_for(seg):
            rows.append(None)
            continue
        raw = str(seg["text"])
        text = core.sanitize_no_ai(raw, raw)
        start, end = float(seg["start"]), float(seg["end"])
        show = start
        inst = not core._is_plain_lyric(seg)
        if lead and i and not inst:   # [Claude 2026-12-22] 前奏／間奏／尾奏不提前
            # Never skip a short shot or hide the last highlighted syllable.
            floor = float(timeline[i-1]["start"])
            if rows[-1] and core._is_plain_lyric(timeline[i-1]):
                last = max((t for t in rows[-1]["times"] if t is not None), default=floor)
                floor = max(floor + .40, last + last_hold)
            show = min(start, max(0., floor, start - lead))
        show = round(show, 3)
        manual = None if inst else authored_times(
            cinema.director_shot_override(project, i, seg), text, start, end)
        if manual is not None:
            # Absolute sung onsets. Lead and karaoke_advance must not shift these a second time.
            it = iter(manual)
            times = [next(it) if core._sig_char(ch) else None for ch in text]
        else:
            times = core.karaoke_char_times(text, start, end, core.karaoke_words_for(seg, words),
                                            applied, mode, advance, visible_from=show)
        last_hold = .10 if manual is not None else .16
        rows.append({"text": text, "times": times, "show": show})
    return rows


class _Line:
    """Rasterize the glyphs once. Repaint only their ink, never the photo or title."""
    def __init__(self, project, seg, cue):
        self.project = project
        self.base = Image.new("RGBA", (core.FRAME_W, core.KARAOKE_STRIP_H))
        self.text, self.kind = str(seg.get("text", "")), seg.get("type", "lyric")
        core._draw_subtitle(self.base, project, self.text, self.kind, core.KARAOKE_STRIP_Y)
        self.cue = cue
        if not cue:
            return
        self.follow = project.get("karaoke_enabled", True)
        self.mode, self.speed, self.depth, light, dark = lyric_style.animation_params(project)
        self.steps = core.karaoke_steps(cue["text"], cue["times"])
        self.held = (0, self.base)
        if self.mode == "off":
            return
        self.colors = [tuple(bytes.fromhex(c[1:])) for c in (light, dark)]
        text, font, x, y = core.subtitle_layout(self.text, self.kind)
        y -= core.KARAOKE_STRIP_Y
        box = font.getbbox(text)
        self.origin = (x + box[0], y + box[1])
        self.mask = Image.new("L", (max(1, box[2]-box[0]), max(1, box[3]-box[1])))
        ImageDraw.Draw(self.mask).text((-box[0], -box[1]), text, font=font, fill=255)
        # Prefix widths match the whole-line layout, including spaces and punctuation.
        self.edges = [0] + [round(font.getlength(text[:i]))-box[0] for i in range(1, len(text))] + [self.mask.width]
        self.onsets = []
        for when, n in self.steps:
            self.onsets.extend([when] * (n-len(self.onsets)))
        if not self.onsets:
            self.onsets = [cue["show"]] * len(text)

    def at(self, t):
        if not self.cue:
            return self.base
        if self.mode == "off":
            n = next((n for tm, n in reversed(self.steps) if tm <= t + 1e-6), 0)
            if self.follow and n != self.held[0]:
                image = self.base.copy()
                image.alpha_composite(core.render_karaoke_strip(self.text, self.kind, n, self.project))
                self.held = (n, image)
            return self.held[1]
        light, dark = self.colors
        phase = math.tau * (t - self.cue["show"]) * self.speed / 3.6
        stripe = Image.new("RGB", (self.mask.width, 1))
        pen = ImageDraw.Draw(stripe)
        width = 0
        for i, when in enumerate(self.onsets):
            age = t - when
            if self.follow and age < -1e-6:
                break
            if self.mode == "trail":
                weight = 0. if age < -1e-6 else .5 + .5*math.cos(math.pi*min(1., max(0., age)*self.speed/1.18))
            else:
                weight = .5 + .5*math.cos(phase - (.82*i if self.mode == "wave" else 0.))
            color = tuple(round(a + (b-a)*(1.-weight)*self.depth) for a, b in zip(light, dark))
            width = min(self.mask.width, self.edges[i+1])
            if width > self.edges[i]:
                pen.line((self.edges[i], 0, width-1, 0), fill=color)
        if width <= 0:
            return self.base
        box = (0, 0, width, self.mask.height)
        ink = stripe.crop((0, 0, width, 1)).resize((width, self.mask.height), Image.Resampling.NEAREST)
        ink.putalpha(self.mask.crop(box))
        image = self.base.copy()
        image.alpha_composite(ink, self.origin)
        return image


class Track:
    def __init__(self, project):
        self.project = project
        self.timeline = project["timeline"]
        self.rows = cues(project, core.load_whisper_words(project, 0.))
        self.index = None

    def image(self, i, frame, bounds, fps):
        # The camera chooses i. An early caption may already belong to i+1.
        if i+1 < len(self.rows) and self.rows[i+1]:
            delta = self.rows[i+1]["show"] - float(self.timeline[i+1]["start"])
            if frame >= bounds[i+1][0] + math.ceil(delta * fps - 1e-6):
                i += 1
        if self.index != i:
            self.line = _Line(self.project, self.timeline[i], self.rows[i])
            self.index = i
        return self.line.at(float(self.timeline[i]["start"]) + (frame-bounds[i][0])/fps)

    def preview(self, index):
        """Use the midpoint of the visible line for a representative still."""
        seg, cue = self.timeline[index], self.rows[index]
        stop = float(seg["end"])
        if index+1 < len(self.rows) and self.rows[index+1]:
            stop = min(stop, self.rows[index+1]["show"])
        overlay = core.render_overlay_rgba(self.project, dict(seg, text=""))
        line = _Line(self.project, seg, cue)
        t = (cue["show"] + stop)/2 if cue else float(seg["start"])
        overlay.alpha_composite(line.at(t), (0, core.KARAOKE_STRIP_Y))
        return core.compose_frame(core.render_background(self.project, seg), overlay)

    def write_video(self, path, bounds, fps):
        """One temporary lossless alpha stream for CPU fallback, including photo-free MVs."""
        cmd = [core.FFMPEG, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba",
               "-s", f"{core.FRAME_W}x{core.KARAOKE_STRIP_H}", "-r", str(fps), "-i", "pipe:0",
               "-an", "-c:v", "qtrle", "-pix_fmt", "argb", path]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, creationflags=core.NO_WINDOW) as proc:
            try:
                for i, (first, _, end) in enumerate(bounds):
                    for frame in range(first, end):
                        core._check_cancel()
                        if frame % fps == 0:
                            core.update_progress(True, "render", 65 + int(4*frame/bounds[-1][2]),
                                                 "正在合成字幕圖層", f"{frame} / {bounds[-1][2]}")
                        proc.stdin.write(self.image(i, frame, bounds, fps).tobytes())
                proc.stdin.close()
                if proc.wait():
                    raise RuntimeError("FFmpeg 字幕圖層合成失敗")
            except BaseException:
                proc.kill()
                raise
