"""Subtitle lead, lyric motion and the picture clock must stay independent."""
from copy import deepcopy

import numpy as np
import pytest

from app.mvstudio import core, director, lyric_style, subtitles


def sample():
    shots = [
        dict(type="intro", start=0., end=2., text="～ 前奏 ～", scene=1),
        dict(type="lyric", start=2., end=5., text="ABC", scene=2),
        dict(type="lyric", start=5., end=6., text="DE", scene=2),
        dict(type="interlude", start=6., end=7., text="～ 間奏 ～", scene=3),
        dict(type="lyric", start=7., end=9., text="FG", scene=4),
        dict(type="outro", start=9., end=10., text="～ 尾奏 ～", scene=5),
    ]
    return dict(director_plan={"shots": deepcopy(shots)}, timeline=shots, early_lead_applied=0.,
                director_subtitle_lead=.7, karaoke_advance=.3)


def test_display_is_not_an_audio_or_picture_shift():
    p = sample()
    original = deepcopy(p)
    a = subtitles.cues(p, [])
    # [Claude 2026-12-22] 前奏／間奏／尾奏也漸變：不提前、整段平均，也不擋下一句歌詞的提前量
    for k in (0, 3, 5):
        seg = p["timeline"][k]
        assert a[k]["show"] == seg["start"]
        ts = [t for t in a[k]["times"] if t is not None]
        assert ts == sorted(ts) and seg["start"] <= ts[0] < ts[-1] <= seg["end"]
    assert a[1]["show"] == 1.30 and a[1]["times"][0] == 1.70
    assert a[4]["show"] == 6.30
    assert a[2]["show"] >= a[1]["times"][-1]+.15
    assert subtitles.cues(dict(p, karaoke_advance=0), [])[1]["times"][0] == 2.
    assert subtitles.cues(dict(p, director_subtitle_lead=.1), [])[1]["times"][0] == 1.9
    assert subtitles.cues(p, []) == a and p == original
    b = subtitles.cues(p, [dict(word="Z", start=1.35, end=1.68),
                           dict(word="A", start=2.2, end=2.4), dict(word="BC", start=4.8, end=5.)])
    assert b[1]["times"][0] == 1.9
    assert b[2]["show"] >= b[1]["times"][-1]+.15


def test_no_pre_roll_on_first_line_or_simple_board():
    p = sample()
    p["timeline"] = [dict(start=0., end=.25, text="A"), dict(start=.25, end=.5, text="B")]
    assert [r["show"] for r in subtitles.cues(p, [])] == [0., .25]
    p = sample()
    p.pop("director_plan")
    p["early_lead_applied"] = -.7
    assert not subtitles.enabled(p)
    assert subtitles.cues(p, [])[1] == subtitles.cues(dict(p, lyric_animation="wave"), [])[1]
    assert subtitles.cues(p, [])[1]["show"] == 2.
    assert subtitles.cues(p, [])[1]["times"][0] == 2.4
    lyric_style.normalize(p)
    assert "director_subtitle_lead" not in p


def test_animation_is_shared_but_lead_is_not(client, root):
    from test_mv_photos import project
    _, slug, _ = project(client, root)
    p = core.load_project_dict(slug)
    p.update(sample(), lyric_animation="wave")
    for _ in range(2):
        assert director.switch_board(p, "simple")
        assert "director_subtitle_lead" not in p and p["lyric_animation"] == "wave"
        assert director.switch_board(p, "director")
        assert p["director_subtitle_lead"] == .7


def test_live_clock_and_still_use_the_render_track(client, root):
    from PIL import Image
    from test_mv_photos import project
    _, slug, _ = project(client, root, secs=10)
    p = core.load_project_dict(slug)
    p.update(sample(), lyric_animation="trail", lyric_animation_speed=1.25)
    saved = core.save_project_dict(p)
    body = dict(slug=slug, project=saved, seg_idx=1)
    preview = client.post("/api/mv/karaoke_times", json=body).json()
    track = subtitles.Track(core.load_project_dict(slug))
    assert preview["segments"] == track.rows
    assert preview["segments"][1]["show"] == 1.3
    still = client.post("/api/mv/preview_frame", json=body).json()
    with Image.open(still["preview_path"]) as image:
        assert np.array_equal(np.array(image), np.array(track.preview(1)))
    assert saved["timeline"] == core.load_project_dict(slug)["timeline"]


def test_fractional_lead_does_not_show_early_at_30fps():
    p = dict(sample(), director_subtitle_lead=.05)
    track = subtitles.Track(p)
    bounds = core.frame_bounds([s["end"]-s["start"] for s in p["timeline"]], .4, 30)
    track.image(0, 58, bounds, 30)
    assert track.index == 0
    track.image(0, 59, bounds, 30)
    assert track.index == 1


@pytest.mark.parametrize("fps", (30, 60))
@pytest.mark.parametrize("mode", ("off", "pulse", "wave", "trail"))
def test_frame_boundaries_and_seek(mode, fps):
    p = dict(sample(), lyric_animation=mode)
    track = subtitles.Track(p)
    bounds = core.frame_bounds([s["end"]-s["start"] for s in p["timeline"]], .4, fps)
    def frame(i, t):
        return np.array(track.image(i, round(t*fps), bounds, fps))
    before = frame(0, 1.2)
    base = frame(0, 1.3)
    assert not np.array_equal(before, base)
    assert np.array_equal(base, frame(0, 1.65))
    first = frame(0, 1.7)
    assert not np.array_equal(first, base)
    assert np.array_equal(first[:, 965:], base[:, 965:])
    assert np.array_equal(first, frame(1, 2.1)) == (mode == "off")
    frame(3, 6.5)
    assert np.array_equal(first, frame(0, 1.7))


def test_motion_cache_and_timing_limits():
    p = sample()
    key = lyric_style.cache_key
    assert key(p) != key(dict(p, director_subtitle_lead=.4))
    assert key(p) == key(dict(p, lyric_animation="off", lyric_animation_speed=1.25))
    p.update(lyric_animation="wave")
    for field, value in dict(lyric_animation="pulse", lyric_animation_speed=1.25,
                             lyric_animation_depth=.4, karaoke_color_end="#0011ff").items():
        assert key(p) != key(dict(p, **{field:value}))
    p.update(director_subtitle_lead=5, lyric_animation_speed=float("nan"),
             lyric_animation_depth=-1, lyric_animation="invalid")
    lyric_style.normalize(p)
    assert p["director_subtitle_lead"] == 2 and p["lyric_animation"] == "off"
    assert p["lyric_animation_speed"] == 1 and p["lyric_animation_depth"] == 0


def test_non_karaoke_shows_all_chars_and_respects_color_settings():
    p = dict(sample(), karaoke_enabled=False, lyric_animation="trail",
             lyric_color="#00ff00", lyric_color_end="#ff0000")
    line = subtitles._Line(p, p["timeline"][1], subtitles.cues(p, [])[1])
    before, sung = np.array(line.at(1.5)), np.array(line.at(1.75))
    assert (before[:,:,0] == 255).any()
    assert not (before[:,:,1] == 255).any()
    assert (sung[:,:,1] > 240).any()
    assert np.array_equal(before[:, 965:], sung[:, 965:])


def test_director_subtitle_lead_defaults_to_half_second():
    p = sample()
    p.pop("director_subtitle_lead")
    assert lyric_style.subtitle_lead(p) == 0.5
    assert subtitles.enabled(p)
    assert subtitles.cues(p, [])[1]["show"] == 1.5

    p_zero = dict(p, director_subtitle_lead=0)
    assert lyric_style.subtitle_lead(p_zero) == 0.0
    assert not subtitles.enabled(p_zero)
    assert subtitles.cues(p_zero, [])[1]["show"] == 2.0

    p_simple = dict(p)
    p_simple.pop("director_plan")
    assert lyric_style.subtitle_lead(p_simple) == 0.0
