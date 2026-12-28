"""Explicit director timings remain independent of lyric lead."""
import pytest
from app.mvstudio import director, subtitles


def sample(times):
    shot = dict(scene=1, type="lyric", start=0, end=3, text="甲 乙，丙", char_times=times)
    doc = dict(schema=director.DIRECTOR_SCHEMA, mode="prompt", title="Test", shots=[shot])
    p = dict(director_plan=director.normalize_director_payload(doc), karaoke_advance=.3,
             director_subtitle_lead=0., early_lead_applied=0.)
    director.sync_shot_timeline(p)
    return p


def test_director_exact_onsets(root):
    p = sample([.12, 1., 1.8])
    assert subtitles.enabled(p)
    assert subtitles.cues(p, [dict(word="甲", start=.6, end=.8)])[0]["times"] == [.12, None, 1., None, 1.8]
    assert director.build_director_template(p)["shots"][0]["char_times"] == [.12, 1., 1.8]
    p["timeline"][0]["text"] = "丙 乙，甲"
    assert "char_times" not in director.build_director_template(p)["shots"][0]
    assert subtitles.cues(p, [])[0]["times"][0] == 0.


@pytest.mark.parametrize("times", [None, [], [.1, 1., 1.], [True, 1., 2.], [.1, 1., 3.],
                                   [.3, .2, 2.], [-.1, .5, 1.], [.1, float("nan"), 2.]])
def test_reject_invalid_char_times(root, times):
    with pytest.raises(ValueError, match="char_times"):
        sample(times)


def test_fast_last_word_and_lead_are_independent(root):
    p = sample([.02, .85, 2.38])
    p["director_subtitle_lead"] = .5
    p["timeline"].append(dict(type="lyric", text="丁", scene=2, start=3., end=5.))
    c = subtitles.cues(p, [])
    assert c[0]["times"][-1] == 2.38 and c[1]["show"] == 2.5
    p["timeline"][0]["end"] = 2.9
    assert "char_times" not in director.build_director_template(p)["shots"][0]
    assert subtitles.cues(p, [])[0]["times"][0] == 0.


def test_explicit_disabled_and_duplicate_shot(root):
    from app.mvstudio import core
    from copy import deepcopy
    p = sample([.12, .7, 1.2])
    p["timeline"].append(dict(p["timeline"][0], start=3., end=6.))
    p["director_plan"]["shots"].append(dict(deepcopy(p["director_plan"]["shots"][0]),
                                             start=3., end=6., char_times=[3.02, 4.7, 5.2]))
    c = subtitles.cues(p, [])
    assert c[0]["times"][0] == .12 and c[1]["times"][0] == 3.02
    p["karaoke_enabled"] = False
    track = subtitles.Track(p)
    frame = track.image(0, 0, [(0, 180, 180), (180, 360, 360)], 60)
    assert frame.tobytes() == track.image(0, 175, [(0, 180, 180), (180, 360, 360)], 60).tobytes()


def test_authored_times_rejects_mismatched_saved_length(root):
    p = sample([.12, 1., 1.8])
    p["director_plan"]["shots"][0]["char_times"] = [.12, 1.]
    assert subtitles.authored_times(p["director_plan"]["shots"][0], "甲 乙，丙", 0., 3.) is None
    assert subtitles.cues(p, [])[0]["times"][0] == 0.
    p["director_plan"]["shots"][0]["char_times"] = "bad"
    assert subtitles.authored_times(p["director_plan"]["shots"][0], "甲 乙，丙", 0., 3.) is None
    assert subtitles.cues(p, [])[0]["times"][0] == 0.


def test_api_roundtrip_board_switch_export_and_project_import(client, root):
    from test_mv_photos import project

    _, slug, _ = project(client, root, secs=6)
    doc = {
        "schema": director.DIRECTOR_SCHEMA,
        "mode": "prompt",
        "title": "CharTimesAPI",
        "shots": [
            {"scene": 1, "start": 0.0, "end": 1.0, "type": "intro", "text": "", "prompt": "opening"},
            {"scene": 2, "start": 1.0, "end": 3.5, "type": "lyric", "text": "看 海！", "prompt": "sea", "char_times": [1.10, 2.40]},
            {"scene": 3, "start": 3.5, "end": 6.0, "type": "lyric", "text": "天 晴", "prompt": "sky", "char_times": [3.75, 4.90]},
        ],
    }
    res = client.post("/api/mv/director/import", json={"slug": slug, "plan": doc, "import_photos": False})
    assert res.status_code == 200, res.text
    proj = res.json()["project"]
    assert proj["director_subtitle_lead"] == 0.5

    kt = client.post("/api/mv/karaoke_times", json={"slug": slug, "project": proj})
    assert kt.status_code == 200, kt.text
    kdata = kt.json()
    assert kdata["has_whisper"] is False
    assert kdata["has_char_times"] is True
    assert kdata["char_times_lines"] == 2
    assert kdata["lyric_lines"] == 2
    assert kdata["segments"][1]["show"] == 0.5
    assert kdata["segments"][1]["times"] == [1.10, None, 2.40, None]
    assert kdata["segments"][2]["show"] == 3.0
    assert kdata["segments"][2]["times"] == [3.75, None, 4.90]

    # Save & reload
    proj["karaoke_advance"] = 0.3
    sr = client.post("/api/mv/project/save", json=proj)
    assert sr.status_code == 200, sr.text
    loaded = client.get(f"/api/mv/project/{slug}").json()["project"]
    assert loaded["director_plan"]["shots"][1]["char_times"] == [1.10, 2.40]
    assert loaded["director_plan"]["shots"][2]["char_times"] == [3.75, 4.90]

    # Switch board simple -> director
    sw1 = client.post("/api/mv/storyboard/switch", json={"slug": slug, "target": "simple", "project": loaded})
    assert sw1.status_code == 200, sw1.text
    simple_proj = sw1.json()["project"]
    assert "director_plan" not in simple_proj
    sw2 = client.post("/api/mv/storyboard/switch", json={"slug": slug, "target": "director", "project": simple_proj})
    assert sw2.status_code == 200, sw2.text
    back_proj = sw2.json()["project"]
    assert back_proj["director_plan"]["shots"][1]["char_times"] == [1.10, 2.40]
    assert back_proj["director_plan"]["shots"][2]["char_times"] == [3.75, 4.90]

    # Export director template and re-import
    tpl_res = client.get(f"/api/mv/director/template/{slug}")
    assert tpl_res.status_code == 200, tpl_res.text
    tpl = tpl_res.json()["template"]
    assert tpl["shots"][1]["char_times"] == [1.10, 2.40]
    assert tpl["shots"][2]["char_times"] == [3.75, 4.90]
    reimp = client.post("/api/mv/director/import", json={"slug": slug, "plan": tpl, "import_photos": False})
    assert reimp.status_code == 200, reimp.text
    assert reimp.json()["project"]["director_plan"]["shots"][1]["char_times"] == [1.10, 2.40]
    assert reimp.json()["project"]["director_plan"]["shots"][2]["char_times"] == [3.75, 4.90]

    # Full project export/import as a new copy
    pimp = client.post("/api/mv/project/import", json={
        "song_id": back_proj["song_id"],
        "project": back_proj,
        "replace": False,
    })
    assert pimp.status_code == 200, pimp.text
    copied = pimp.json()["project"]
    assert copied["slug"] != slug
    assert copied["director_plan"]["shots"][1]["char_times"] == [1.10, 2.40]
    assert copied["director_plan"]["shots"][2]["char_times"] == [3.75, 4.90]


def test_cpu_render_respects_exact_char_times(client, root, monkeypatch):
    import io
    import subprocess
    import numpy as np
    from PIL import Image
    from app.mvstudio import core
    from test_mv_photos import project

    monkeypatch.setenv("SIGN2MV_FORCE_CPU", "1")
    _, slug, _ = project(client, root, secs=5)
    doc = {
        "schema": director.DIRECTOR_SCHEMA,
        "mode": "prompt",
        "title": "CharTimesRender",
        "shots": [
            {"scene": 1, "start": 0.0, "end": 2.0, "type": "intro", "text": "", "prompt": "intro"},
            {"scene": 2, "start": 2.0, "end": 5.0, "type": "lyric", "text": "甲乙丙", "prompt": "line", "char_times": [2.50, 3.20, 4.10]},
        ],
    }
    res = client.post("/api/mv/director/import", json={"slug": slug, "plan": doc, "import_photos": False})
    assert res.status_code == 200, res.text
    proj = res.json()["project"]
    proj.update(
        gpu_render=False,
        render_fps=30,
        render_height=720,
        director_subtitle_lead=0.5,
        karaoke_advance=0.3,
        karaoke_enabled=True,
        spectrum_enabled=False,
        motion_enabled=False,
        lyric_animation="off",
    )
    saved = core.save_project_dict(proj)
    render_res = core.execute_mv_render_pipeline(core.load_project_dict(saved["slug"]))
    assert render_res.get("output_mv"), render_res
    out_mp4 = render_res["output_mv"]

    def frame_counts(t_sec):
        proc = subprocess.run(
            [core.FFMPEG, "-v", "error", "-ss", f"{t_sec:.2f}", "-i", out_mp4, "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "pipe:1"],
            capture_output=True,
            check=True,
        )
        arr = np.asarray(Image.open(io.BytesIO(proc.stdout)).convert("RGB"))
        h = arr.shape[0]
        band = arr[int(h * 0.78):int(h * 0.96), :, :]
        gold = int(((band[:, :, 0] > 210) & (band[:, :, 1] > 170) & (band[:, :, 2] < 120)).sum())
        white = int(((band[:, :, 0] > 200) & (band[:, :, 1] > 200) & (band[:, :, 2] > 200)).sum())
        return gold, white

    g160, w160 = frame_counts(1.60)
    g230, _ = frame_counts(2.30)
    g265, _ = frame_counts(2.65)
    g425, _ = frame_counts(4.25)
    assert g160 == 0 and w160 > 50, (g160, w160)
    assert g230 == 0, g230
    assert g265 > 50, g265
    assert g425 > g265 * 2, (g265, g425)


def test_real_acceptance_case_dang_ni_gu_dan(client, root):
    import json
    import wave
    from pathlib import Path
    from app.mvstudio import core
    from test_mv_photos import project

    spec_path = Path(r"D:\OneDrive\My_song\當你孤單你會想起誰\當你孤單你會想起誰_director.json")
    if not spec_path.is_file():
        pytest.skip("acceptance file not present")
    raw = json.loads(spec_path.read_text(encoding="utf-8"))
    norm = director.normalize_director_payload(raw)
    assert len(norm["shots"]) == 46
    lyric_shots = [s for s in norm["shots"] if "char_times" in s]
    assert len(lyric_shots) == 38
    assert sum(len(s["char_times"]) for s in lyric_shots) == 374

    total_dur = float(raw["shots"][-1]["end"])
    _, slug, _ = project(client, root, secs=1)
    p0 = core.load_project_dict(slug)
    with wave.open(str(p0["audio_file"]), "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", "NONE"))
        wav.writeframes(bytes(int(round(total_dur * 8000)) * 2))

    res = client.post("/api/mv/director/import", json={
        "slug": slug,
        "plan": raw,
        "import_photos": False,
        "import_audio": False,
        "sync_timeline": True,
    })
    assert res.status_code == 200, res.text
    proj = core.load_project_dict(slug)

    kt = client.post("/api/mv/karaoke_times", json={"slug": slug, "project": proj})
    assert kt.status_code == 200, kt.text
    kdata = kt.json()
    assert kdata["has_char_times"] is True
    assert kdata["char_times_lines"] == 38
    assert kdata["lyric_lines"] == 38
    for i, (src_sh, cue) in enumerate(zip(raw["shots"], kdata["segments"])):
        if src_sh["type"] == "lyric":
            got_times = [t for t in cue["times"] if t is not None]
            assert got_times == src_sh["char_times"], f"shot {i} mismatch"
            assert cue["show"] <= src_sh["start"]

    tpl_res = client.get(f"/api/mv/director/template/{slug}")
    assert tpl_res.status_code == 200, tpl_res.text
    tpl_shots = tpl_res.json()["template"]["shots"]
    assert sum(len(s.get("char_times", [])) for s in tpl_shots) == 374
    for src_sh, exp_sh in zip(raw["shots"], tpl_shots):
        if "char_times" in src_sh:
            assert exp_sh["char_times"] == src_sh["char_times"]


def test_ui_rule_and_lyric_motion_char_times_wiring(client, root):
    import json
    import shutil
    import subprocess
    from pathlib import Path

    repo = Path(__file__).resolve().parents[1]
    (root / "DIRECTOR_JSON_SPEC.md").write_text((repo / "DIRECTOR_JSON_SPEC.md").read_text(encoding="utf-8"), encoding="utf-8")
    rule_res = client.get("/api/mv/director/rule")
    assert rule_res.status_code == 200
    rule_txt = rule_res.json()["rule"]
    assert "char_times" in rule_txt
    assert rule_txt.count("導演可用、可不用") >= 2
    assert "If `char_times` is provided on any `lyric` shot" in rule_txt

    lm_path = repo / "web" / "mv" / "lyric-motion.js"
    lm_txt = lm_path.read_text(encoding="utf-8")
    assert "hasCharTimes" in lm_txt
    if shutil.which("node"):
        proc = subprocess.run(["node", "--check", str(lm_path)], capture_output=True, text=True, encoding="utf-8")
        assert proc.returncode == 0, proc.stderr

    html_txt = (repo / "web" / "mv" / "index.html").read_text(encoding="utf-8")
    assert 'id="directorCharTimesNotice"' in html_txt
    assert "allAuthored" in html_txt
    i18n = json.loads((repo / "web" / "mv" / "i18n.en.json").read_text(encoding="utf-8"))
    pattern_zh = {item["zh"] for item in i18n["patterns"]}
    assert "🎯 已套用導演劇本逐字時間（{0} 句），變色直接使用劇本唱點（不扣變色提前量）。" in pattern_zh
    assert "🎯 已套用導演劇本逐字時間（{0}/{1} 句），其餘段落沿用原本跟字方式。" in pattern_zh


def test_gpu_upload_karaoke_skips_unchanged_subtitle_image():
    from collections import OrderedDict
    from PIL import Image
    from app.mvstudio import gpu_render

    created = []

    class FakeTex:
        def __init__(self, data):
            self.writes = 0
            self.data = data

        def write(self, data):
            self.writes += 1
            self.data = data

        def release(self):
            pass

    sess = gpu_render.GpuFrameSession.__new__(gpu_render.GpuFrameSession)
    sess._kara = OrderedDict()
    sess._kara_src = {}
    sess.t_empty_rgba = object()

    def fake_tex(size, ch, data, dtype="f1", repeat=False):
        tex = FakeTex(data)
        created.append(tex)
        return tex

    sess._tex = fake_tex

    p = sample([0.5, 1.5, 2.5])
    track = subtitles.Track(p)
    bounds = [(0, 180, 180)]
    for frame in range(180):
        strip = track.image(0, frame, bounds, 60)
        sess.upload_karaoke("subtitle", strip, update=True)

    assert len(created) == 1
    assert created[0].writes == 3

    fresh = Image.new("RGBA", (10, 10), (1, 2, 3, 255))
    sess.upload_karaoke("subtitle", fresh, update=True)
    assert created[0].writes == 4
    assert created[0].data == fresh.tobytes()

    sess.upload_karaoke("subtitle", fresh, update=True)
    assert created[0].writes == 4
