"""Run-level focus planning and manual inspection with synthetic detail planes."""

import copy
import unittest

import numpy as np
from PIL import Image

from app.mvstudio import cinema, core, director, focus
from app.mvstudio import scene_focus as sf

FULL = ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0))
ACTOR = {
    "eyes": [0.72, 0.36],
    "center": [0.72, 0.41],
    "votes": 4,
    "size": 0.17,
    "detail": 0.25,
}


class SceneFocusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.z = np.full((360, 640), 0.18, np.float32)
        cls.z[:, :270] = 0.78
        cls.image = Image.fromarray(
            np.random.default_rng(37).integers(8, 226, cls.z.shape, np.uint8)
        )
        cls.points = sf.candidates(cls.image, cls.z)

    def proposal(self, subjects=(), kind="zoomin", section="verse", duration=7, **kw):
        cfg = {
            "focal_z": 0.18,
            "focus_xy": [0.72, 0.36],
            "bokeh_on": True,
            "auto_focus": focus.plan(
                list(subjects), duration, False, [FULL], separation=0.60
            ),
        }
        return sf.choose(self.points, [FULL], dict(cfg, **kw), section, kind, 0.4, 0.4)

    def test_clearance_around_dissolves(self):
        a, b = sf.rack_window(6, 0.5, 0.5, "reveal")
        self.assertAlmostEqual(a * 6, 1.2)
        self.assertAlmostEqual(b * 6, 3.05)
        self.assertIsNone(sf.rack_window(3.7, 0.4, 0.4, "tail"))
        self.assertIsNone(sf.rack_window(float("nan"), 0, 0, "reveal"))
        self.assertIsNone(self.proposal(duration=3.7))

    def test_keep_empty_and_unstable_areas_out(self):
        self.assertFalse(sf.candidates(self.image, None))
        self.assertFalse(sf.candidates(self.image, np.ones_like(self.z)))
        self.assertFalse(sf.candidates(Image.new("L", self.image.size, 130), self.z))
        self.assertFalse(
            sf.candidates(self.image, np.random.default_rng(5).random(self.z.shape))
        )
        self.assertTrue(self.points)
        self.assertFalse(sf.visible((0.21, 0.125), [FULL]))
        self.assertFalse(sf.visible((0.62, 0.84), [FULL]))
        crop = ((0.34, 0.10), (0.66, 0), (0.0, 0.66))
        self.assertFalse(sf.visible((0.24, 0.42), [FULL, crop, FULL]))

    def test_direction_and_subject_priority(self):
        for kind, section, reverse in [
            ("zoomin", "intro", False),
            ("zoomout", "verse", True),
            ("none", "outro", True),
            ("pan_lr", "interlude", True),
        ]:
            cfg = self.proposal(kind=kind, section=section)
            self.assertGreater(cfg["focal_z"], cfg["other_z"] + 0.2)
            plan = cfg["auto_focus"]
            self.assertEqual(plan["mode"], "scenery")
            self.assertEqual(focus.lens_settings(plan, 0)[1], int(not reverse))
            self.assertEqual(focus.lens_settings(plan, 1)[1], int(reverse))
        cfg = self.proposal([ACTOR])
        self.assertEqual(cfg["auto_focus"]["mode"], "prop")
        self.assertEqual(list(cfg["focus_xy"]), ACTOR["eyes"])
        self.assertEqual(focus.lens_settings(cfg["auto_focus"], 1)[1], 0)
        self.assertIsNone(self.proposal([ACTOR, ACTOR]))
        self.assertIsNone(self.proposal([dict(ACTOR, votes=1)]))
        self.assertIsNone(self.proposal(has_echo=True))
        self.assertIsNone(self.proposal(rack=False))
        self.assertIsNone(self.proposal(rack={"on": 0.2, "off": 0.6}))

    def test_manual_checks_never_rewrite_director(self):
        cfg = {
            "bokeh_on": True,
            "focus_xy": [0.27, 0.4],
            "other_xy": [0.74, 0.5],
            "rack": {"on": 0.15, "off": 0.65, "reverse": False},
        }
        original = copy.deepcopy(cfg)

        def sample(f, u, v, rects, settings):
            return [12.0] * len(rects)

        report = sf.inspect(cfg, (0, 240), lambda frame: FULL, sample, manual=True)
        self.assertEqual(report["warning"], "weak_separation")
        self.assertEqual(report["checks"], 8)
        self.assertEqual(cfg, original)
        cfg["rack"] = None
        report = sf.inspect(cfg, (0, 240), lambda frame: FULL, sample, manual=True)
        self.assertEqual(report["checks"], 3)
        self.assertNotIn("warning", report)
        cfg["focus_xy"] = [-2, -2]
        self.assertEqual(
            sf.inspect(cfg, (0, 240), lambda f: FULL, sample, manual=True)["warning"],
            "offscreen",
        )

    def test_axis_requires_confirmed_distinct_targets(self):
        cfg = {
            "focus_xy": [0.24, 0.38],
            "other_xy": [0.75, 0.41],
            "focal_z": 0.67,
            "other_z": 0.68,
            "rack": {"on": 0.2, "off": 0.7},
        }
        z = np.full_like(self.z, 0.68)
        self.assertFalse(sf.separate_targets(z, [FULL], cfg, cfg))
        z[:, 285:375] = 0.24
        self.assertTrue(sf.separate_targets(z, [FULL], cfg, cfg))
        self.assertFalse(sf.separate_targets(z, [FULL], cfg, {}))
        self.assertFalse(sf.separate_targets(z, [FULL], dict(cfg, has_echo=True), cfg))
        self.assertFalse(sf.separate_targets(z, [FULL], cfg, dict(cfg, rack=False)))

    def test_optical_response_and_failed_check(self):
        cfg = self.proposal()

        def sample(f, u, v, rects, settings):
            if not settings["bokeh_on"]:
                return [20.0, 20.0]
            _, q, _ = focus.lens_settings(settings["auto_focus"], u)
            return [20.0 - 16.0 * q, 4.0 + 16.0 * q]

        self.assertIsNone(sf.tune(cfg, (0, 210), lambda f: FULL, sample))
        report = sf.inspect(cfg, (0, 210), lambda f: FULL, sample)
        self.assertNotIn("warning", report)
        self.assertEqual(report["min_ratio"], 1.0)

        def flat(*args):
            return [0.0, 0.0]

        self.assertEqual(sf.tune(cfg, (0, 210), lambda f: FULL, flat), "low_detail")
        self.assertEqual(
            sf.inspect(cfg, (0, 210), lambda f: FULL, flat)["warning"], "low_detail"
        )

    def test_one_turn_on_the_phrase_at_both_frame_rates(self):
        for fps in (30, 60):
            bounds = core.frame_bounds([2.0, 4.0, 5.0, 2.0], 0.4, fps)
            move, pivot = cinema.phrase_camera(
                {"section": "chorus"}, 1, bounds, 1, 2, fps
            )
            self.assertEqual(move, ("breathe", 0))
            self.assertAlmostEqual(
                bounds[0][1] + pivot * (bounds[2][2] - bounds[0][1] - 1), bounds[2][0]
            )
            self.assertIsNone(
                cinema.phrase_camera(
                    {"section": "intro", "mood": "neutral"}, 1, bounds, 1, 2, fps
                )[1]
            )

    def test_template_round_trip_keeps_auto(self):
        project = {
            "title": "QA",
            "timeline": [{"start": 0.0, "end": 6.0, "type": "intro", "scene": 1}],
        }
        doc = director.build_director_template(project)
        shot = doc["shots"][0]
        shot["prompt"] = "A window and a distant garden"
        parsed = director.normalize_director_payload(doc)["shots"][0]
        self.assertNotIn("rack", parsed)
        self.assertNotIn("movement", parsed)
        self.assertNotIn("focus_xy", parsed)
        shot["rack"] = False
        self.assertIs(
            director.normalize_director_payload(doc)["shots"][0]["rack"], False
        )
        self.assertNotIn("cinema_scene_focus", doc["cinema"])
