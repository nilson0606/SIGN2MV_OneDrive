"""Regression checks for timeline drift, scene identity and GPU verification."""
import copy
import unittest

from app.mvstudio import cinema, director, scene_focus


def project():
    return {
        "director_plan": {"shots": [
            {"scene": 1, "section": "前奏", "lyric": "old"},
            {"scene": 2, "lyric": "Aa"},
            {"scene": 3, "section": "第二段間奏上半", "lyric": "Aa"},
            {"scene": 4, "lyric": "B"},
            {"scene": 5, "section": "尾奏", "lyric": "B"},
        ]},
        "timeline": [
            {"type": "intro", "scene": 1},
            {"type": "lyric", "scene": 1, "text": "A a！", "start": 3.14, "locked": True},
            {"type": "lyric", "scene": 2, "text": "B", "start": 9.87},
            {"type": "outro", "scene": 2},
        ],
    }


class DirectorTimeline(unittest.TestCase):
    def test_minimal_template_numbers_instrumentals_once(self):
        p = project()
        p.pop("director_plan")
        p["timeline"][1]["start"] = 3.145
        result = director.build_director_template(p)["shots"]
        self.assertEqual([s["scene"] for s in result], [1, 2, 3, 4])
        self.assertEqual(result[1]["start"], 3.145)
        self.assertEqual(p["timeline"][1]["scene"], 1)
        self.assertEqual(result[0]["text"], "")

    def test_auto_numbering_repairs_only_photos(self):
        p = project()
        orig = copy.deepcopy(p["timeline"])
        self.assertEqual(director.reconcile_scenes(p), 3)
        for seg, saved, scene in zip(p["timeline"], orig, (1, 2, 4, 5)):
            self.assertEqual(seg, dict(saved, scene=scene))
        self.assertEqual(director.reconcile_scenes(p), 0)

    def test_protect_edited_and_incomplete_matches(self):
        for change in (dict(manual_scene=True), dict(text="X"), dict(scene=None), dict(scene=3)):
            p = project()
            p["timeline"][1].update(change)
            self.assertFalse(director.reconcile_scenes(p))
        p = project()
        p["director_plan"]["sync_timeline"] = False
        self.assertFalse(director.reconcile_scenes(p))
        p = project()
        p["director_plan"]["shots"][1]["scene"] = 1
        self.assertFalse(director.reconcile_scenes(p))

    def test_script_timing_exact_on_each_import(self):
        p = project()
        for i, shot in enumerate(p["director_plan"]["shots"]):
            shot.update(start=i * 3.25, end=(i + 1) * 3.25)
        for _ in range(4):
            p["early_lead_applied"] = -.7
            self.assertEqual(director.sync_shot_timeline(p), 5)
            self.assertEqual(p["early_lead_applied"], 0)
            self.assertEqual([s["type"] for s in p["timeline"]],
                             ["intro", "lyric", "interlude", "lyric", "outro"])
            self.assertEqual(p["timeline"][3]["start"], 9.75)

    def test_reordered_and_replaced_photos(self):
        p = project()
        shots = p["director_plan"]["shots"]
        shots[3].update(echo={"donor_idx": 1}, photo_print="ok")
        tl = [{"scene": i} for i in (4, 1, 2, 5, 99)]
        track = cinema.director_track(p, tl, ["a", "inst_intro.png", "b", "c", "d"], ["ok"]*5)
        self.assertEqual(track[0]["echo"]["donor_idx"], 2)
        self.assertEqual(shots[3]["echo"]["donor_idx"], 1)
        self.assertEqual(track[1], {})
        self.assertEqual(track[4], {})
        self.assertEqual(cinema.director_track(p, tl[:1], ["a"], ["changed"]), [{}])
        self.assertIsNone(cinema.director_track(p, tl[:1], ["a"], ["ok"])[0]["echo"])

    def test_same_scene_reused(self):
        p = project()
        shots = p["director_plan"]["shots"]
        shots[0].update(scene=2, start=0)
        shots[1].update(start=3)
        self.assertIs(cinema.director_shot_override(p, 0, {"scene": 2, "start": 3}), shots[1])
        self.assertEqual(cinema.director_shot_override(p, 3, {"scene": 2, "start": 1}), {})

    def test_only_confirmed_optical_change_is_committed(self):
        camera = lambda f: ((0., 0.), (1., 0.), (0., 1.))
        cfg = dict(bokeh_on=True, focus_xy=[.45, .45], focus_range=.4, rack=None)
        original = copy.deepcopy(cfg)

        def sample(f, u, v, rects, settings):
            return [10. if not settings["bokeh_on"] or settings["focus_range"] >= .55 else 5.]
        result = scene_focus.verify_director(cfg, (0, 300), camera, sample)
        self.assertTrue(result["protected"])
        self.assertEqual(result["before_ratio"], .5)
        self.assertEqual(cfg, dict(original, focus_range=.4*1.4))
        self.assertNotIn("protected", scene_focus.verify_director(cfg, (0, 300), camera, sample))

        def never_clear(f, u, v, rects, settings):
            return [2. if settings["bokeh_on"] else 10.]
        fail = scene_focus.verify_director(original, (0, 300), camera, never_clear)
        self.assertEqual(fail["warning"], "target_soft")
        self.assertEqual(original["focus_range"], .4)
