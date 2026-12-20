"""MV lyric ink must stay fixed as the sung prefix grows."""

import unittest

import numpy as np

from app.mvstudio import core, lyric_style


class LyricStyleTests(unittest.TestCase):
    def test_legacy_defaults_and_invalid_fields(self):
        p = {"karaoke_color": "bad", "unsung_color": "#ABcDEF", "lyric_gradient": "invalid"}
        lyric_style.normalize(p)
        self.assertEqual(lyric_style.cache_key(p), (("#abcdef",), ("#ffcd50",)))
        self.assertEqual(p["lyric_gradient"], "solid")
        self.assertEqual(lyric_style.cache_key({}), (("#ffffff",), ("#ffcd50",)))

    def test_fixed_color_is_independent_of_spectrum_and_karaoke(self):
        p = {
            "lyric_color": "#ffcd50",
            "unsung_color": "#59eea9",
            "karaoke_enabled": False,
            "spectrum_color": "#ef43cf",
            "karaoke_color": "#ad53ee",
        }
        seg = {"text": "MMMM", "type": "lyric"}
        fixed = np.asarray(core.render_overlay_rgba(p, seg))[895:975, 860:1060, :3]
        self.assertTrue(np.any(np.all(fixed == [255, 205, 80], axis=-1)))
        p["karaoke_enabled"] = True
        un = np.asarray(core.render_overlay_rgba(p, seg))[895:975, 860:1060, :3]
        self.assertTrue(np.any(np.all(un == [89, 238, 169], axis=-1)))

    def test_prefix_uses_full_line_color_coordinates(self):
        for direction in ("vertical", "horizontal", "diagonal"):
            p = {"karaoke_color": "#ff0000", "karaoke_color_end": "#0000ff", "karaoke_gradient": direction}
            part = np.asarray(core.render_karaoke_strip("MMMMMMMM", "lyric", 3, p))
            whole = np.asarray(core.render_karaoke_strip("MMMMMMMM", "lyric", 8, p))
            inside = part[:, :, 3] == 255
            self.assertTrue(inside.any())
            self.assertTrue(np.array_equal(part[inside], whole[inside]))
            pixels = whole[whole[:, :, 3] == 255]
            self.assertGreater(np.ptp(pixels[:, 0]), 165)
            self.assertLess(inside.sum(), (whole[:, :, 3] == 255).sum())
            self.assertIsNone(core.render_karaoke_strip("MMMMMMMM", "lyric", 0, p).getbbox())

    def test_cache_changes_only_for_active_colors(self):
        p = {"karaoke_enabled": False, "lyric_color": "#fade20"}
        key = lyric_style.cache_key
        self.assertNotEqual(key(p), key(dict(p, lyric_color="#00bb55")))
        self.assertEqual(key(p), key(dict(p, karaoke_color="#eeaa33")))
        self.assertEqual(key(p), key(dict(p, lyric_color_end="#eeaa33")))
        p["lyric_gradient"] = "horizontal"
        self.assertNotEqual(key(p), key(dict(p, lyric_color_end="#eeaa33")))
        self.assertNotEqual(key(p), key(dict(p, lyric_gradient="vertical")))
        p["karaoke_enabled"] = True
        self.assertNotEqual(key(p), key(dict(p, karaoke_gradient="vertical")))
        self.assertNotEqual(key(p), key(dict(p, unsung_color="#101010")))
