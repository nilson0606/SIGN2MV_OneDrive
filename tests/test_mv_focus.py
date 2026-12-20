"""Automatic cinematic focus: camera transforms, hold times, and reference checks."""

import unittest

import numpy as np

from app.mvstudio import focus

FULL = ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0))


def subject(x, size=0.2):
    return {"eyes": [x, 0.34], "center": [x, 0.39], "size": size, "votes": 4}


class FocusTests(unittest.TestCase):
    def test_only_abrupt_pulls_are_retimed(self):
        for curve in ("linear", "steep", "flat"):
            plan = focus.plan([subject(0.52)], 8, False, [FULL], separation=0.4)

            def sample(frame, u, affine, regions, settings, curve=curve):
                schedule = settings["auto_focus"]
                r = focus.softness(schedule, u)[0] / schedule["boost"]
                if curve == "flat":
                    return [0.2]
                return [10.0 - 7.0 * (min(1.0, r * 4.0) if curve == "steep" else r)]

            focus.tune_motion({"auto_focus": plan}, (0, 480), lambda f: FULL, sample)
            self.assertEqual("response" in plan, curve == "steep")
            radii = [focus.softness(plan, u)[0] for u in np.linspace(0, 1, 481)]
            self.assertEqual(radii, sorted(radii, reverse=True))
            self.assertAlmostEqual(radii[0], plan["boost"])
            self.assertTrue(all(r == 0 for r in radii[200:]))

    def test_handoff_responses_overlap_and_keep_detail_at_crossing(self):
        actors = [subject(0.29), subject(0.61)]
        for pair in (actors, actors[::-1]):
            plan = focus.plan(pair, 7, False, [FULL])
            cfg = {"auto_focus": plan, "bokeh_on": True}

            def sample(frame, u, affine, regions, settings):
                if not settings["bokeh_on"]:
                    return [10.0, 10.0]
                schedule = settings["auto_focus"]
                a, b = focus.softness(schedule, u)
                return [
                    10.0 - 7.0 * min(1.0, 3.0 * a / schedule["boost"]),
                    10.0 - 7.0 * b / schedule["boost"],
                ]

            focus.tune_motion(cfg, (0, 420), lambda f: FULL, sample)
            self.assertNotEqual(*plan["response"])
            levels = np.array([focus.softness(plan, u) for u in np.linspace(0, 1, 421)])
            self.assertTrue(np.all(np.diff(levels[:, plan["first"]]) >= -1e-8))
            self.assertTrue(np.all(np.diff(levels[:, 1 - plan["first"]]) <= 1e-8))
            self.assertGreater(min(focus.softness(plan, 0.46)), 0.0)
            report = focus.inspect_shot(cfg, 0, 420, (0, 420), lambda f: FULL, sample)
            self.assertTrue(report["retimed"])
            self.assertEqual(report["mode"], "handoff")
            self.assertGreater(report["min_ratio"], 0.85)

    def test_focus_opportunities_require_depth_and_time(self):
        wide = [subject(0.4, 0.07), subject(0.79, 0.075)]
        group = focus.plan(wide, 8, False, [FULL], plane_gap=0.13, separation=0.45)
        self.assertEqual(group["mode"], "arrive")
        for u in np.linspace(0, 1, 101):
            _, travel, sweep = focus.lens_settings(group, u)
            self.assertEqual(sweep, (0.0, 0.0))
        self.assertEqual(travel, 0.0)
        self.assertEqual(focus.plan(wide, 8, False, [FULL], plane_gap=0.13)["mode"], "hold")
        self.assertEqual(focus.plan(wide, 8, False, [FULL], plane_gap=0.35)["mode"], "handoff")
        close = [subject(0.5, 0.31)]
        self.assertEqual(focus.plan(close, 12, False, [FULL], separation=0.45)["mode"], "arrive")
        self.assertEqual(focus.plan(close, 6, False, [FULL], separation=0.45)["mode"], "hold")
        for sep, mode in [(0.24, "hold"), (0.52, "arrive")]:
            self.assertEqual(
                focus.plan([subject(0.4, 0.14)], 5.8, False, [FULL], separation=sep, push_in=True)["mode"],
                mode,
            )
        hold = focus.plan(close, 7, False, [FULL])
        focus.tune_motion({"auto_focus": hold}, (0, 420), None, None)
        self.assertNotIn("response", hold)

    def test_subject_ranking_rejects_blurred_foreground_and_small_extra(self):
        lead = dict(subject(0.48, 0.15), detail=0.23)
        passerby = dict(subject(0.21, 0.31), detail=0.025)
        extra = dict(subject(0.56, 0.06), detail=0.25)
        self.assertEqual(focus.select_subjects([passerby, extra, lead], [FULL]), [lead])
        partner = dict(subject(0.74, 0.145), detail=0.19)
        self.assertEqual(focus.select_subjects([partner, extra, lead], [FULL]), [lead, partner])
        crop = ((0.6, 0.1), (0.4, 0.0), (0.0, 0.7))
        self.assertEqual(focus.select_subjects([lead, partner], [crop]), [partner])

    def test_backlit_subject_between_distant_regions(self):
        z = np.zeros((108, 192))
        z[:, 160:] = 0.92
        self.assertIsNone(focus.isolated_plane(z))
        z[30:80, 122:135] = 0.63
        x, y, depth = focus.isolated_plane(z)
        self.assertTrue(122 <= round(x * 191) < 135)
        self.assertEqual(depth, 0.63)
        self.assertEqual(focus.eye_plane(z, dict(subject(0.66, 0.10), eyes=[x, y])), 0.63)

    def test_portrait_depth_band_excludes_distant_plane(self):
        face = subject(0.5, 0.30)
        z = np.full((200, 360), 0.6)
        z[:, :174] = 0.1
        self.assertEqual(focus.portrait_limit(z, face, 0.6), 0.6)
        z[:, :174] = 0.42
        self.assertAlmostEqual(focus.portrait_limit(z, face, 0.6), 0.44)
        self.assertEqual(focus.portrait_limit(z, subject(0.5, 0.12), 0.6), 0.6)

    def test_incoming_transition_and_settle(self):
        actor = subject(0.52)
        plan = focus.plan([actor], 9, False, [FULL], lead=0.55, separation=0.43)
        self.assertEqual(plan["mode"], "arrive")
        weights = [focus.entry_weight(plan, u) for u in np.linspace(0, 1, 241)]
        self.assertEqual(weights, sorted(weights, reverse=True))
        self.assertEqual(weights[14], 1.0)
        self.assertTrue(all(v == 0.0 for v in weights[70:]))
        self.assertEqual(focus.plan([actor], 9, False, [FULL], separation=0.02)["mode"], "hold")
        self.assertEqual(
            focus.plan([dict(actor, detail=0.02)], 9, False, [FULL], separation=0.43)["mode"], "hold"
        )

    def test_wrong_handoff_retries_with_both_sharp(self):
        pair = [subject(0.29), subject(0.61)]
        plan = focus.plan(pair, 8, False, [FULL])
        self.assertEqual(plan["mode"], "handoff")
        for wrong in (False, True):
            cfg = {"auto_focus": plan, "bokeh_on": True}

            def sample(frame, u, affine, regions, settings, wrong=wrong):
                if not settings["bokeh_on"]:
                    return [10.0, 10.0]
                radii = focus.softness(settings["auto_focus"], u)
                return [4.0 if r >= 2 else 10.0 for r in (radii[::-1] if wrong else radii)]

            report = focus.inspect_shot(cfg, 0, 240, (0, 240), lambda f: FULL, sample)
            self.assertFalse(report["fallback"])
            self.assertTrue(cfg["bokeh_on"])
            if wrong:
                self.assertEqual(report["retry_from"], "handoff")
                self.assertEqual(report["mode"], "hold")
            else:
                self.assertGreater(report["soft_checks"], 0)
                self.assertEqual(report["soft_ratio"], 0.4)

    def test_solo_never_leaves_and_intro_settles(self):
        face = subject(0.45)
        steady = focus.plan([face], 8, False, [FULL])
        self.assertEqual(steady["mode"], "hold")
        intro = focus.plan([face], 8, True, [FULL])
        self.assertGreater(focus.softness(intro, 0)[0], 0)
        for u in np.linspace(0.27, 1.0, 51):
            self.assertEqual(focus.softness(intro, u)[0], 0.0)
            self.assertEqual(focus.softness(steady, u)[0], 0.0)

    def test_two_faces_cross_in_both_directions_without_losing_both(self):
        pair = [subject(0.32), subject(0.68)]
        left = ((0.0, 0.0), (0.80, 0.0), (0.0, 1.0))
        right = ((0.2, 0.0), (0.80, 0.0), (0.0, 1.0))
        for first, views in enumerate(([left, right], [right, left])):
            plan = focus.plan(pair, 7, False, views)
            self.assertEqual(plan["mode"], "handoff")
            self.assertEqual(plan["first"], first)
            self.assertEqual(focus.softness(plan, 0)[first], 0.0)
            self.assertEqual(focus.softness(plan, 1)[1 - first], 0.0)
            for u in np.linspace(0.0, 1.0, 151):
                self.assertEqual(min(focus.softness(plan, u)), 0.0)
            self.assertEqual(focus.softness(plan, 0.46), (0.0, 0.0))

    def test_crop_short_hold_and_uncertain_faces(self):
        pair = [subject(0.30), subject(0.7)]
        crop = ((0.35, 0.15), (0.6, 0.0), (0.0, 0.6))
        self.assertEqual(focus.plan([], 8, False, [FULL])["mode"], "safe")
        for seconds, views, allow in [(2, [FULL], True), (8, [FULL, crop], True), (8, [FULL], False)]:
            self.assertEqual(focus.plan(pair, seconds, False, views, allow)["mode"], "hold")
        pair[0]["votes"] = 1
        self.assertEqual(focus.plan(pair, 8, False, [FULL])["mode"], "hold")
        self.assertTrue(
            np.allclose(focus.screen_point(((1.0, 0.0), (0.0, 1.0), (-1.0, 0.0)), (0.4, 0.3)), (0.3, 0.6))
        )

    def test_local_check_disables_only_the_failing_shot(self):
        plan = focus.plan([subject(0.3), subject(0.7)], 8, False, [FULL])
        for score, fallback in [(9.0, False), (3.0, True)]:
            cfg = {"bokeh_on": True, "auto_focus": plan, "light_on": True}

            def sample(frame, u, affine, regions, settings, score=score):
                return [score if settings["bokeh_on"] else 10.0] * len(regions)

            report = focus.inspect_shot(cfg, 0, 240, (0, 240), lambda f: FULL, sample)
            self.assertGreaterEqual(report["checks"], 5)
            self.assertEqual(report["fallback"], fallback)
            self.assertEqual(cfg["bokeh_on"], not fallback)
            self.assertTrue(cfg["light_on"])

    def test_edge_detail(self):
        img = np.zeros((40, 60, 3), np.uint8)
        self.assertEqual(focus.edge_energy(img), 0.0)
        img[:, ::2] = 255
        self.assertGreater(focus.edge_energy(img), 10.0)
