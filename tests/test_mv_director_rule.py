"""Technical preflight must leave the director's creative decisions intact."""
import copy
import json
import re
from pathlib import Path

import pytest
from PIL import Image

from app.mvstudio import cardprompt, director
from test_mv_photos import project


def _example():
    doc = (Path(__file__).resolve().parents[1] / "DIRECTOR_JSON_SPEC.md").read_text(encoding="utf-8")
    return json.loads(re.findall(r"```json\s*(.*?)```", doc, re.S)[-1])


def _held_take():
    return dict(schema=director.DIRECTOR_SCHEMA, mode="external", title="Test", shots=[
        dict(scene=sc, start=i*2, end=i*2+2, type=tp, text=text,
             photo=f"{sc}.png", camera_intent="static", rack=False)
        for i, (sc, tp, text) in enumerate([
            (7, "intro", ""), (7, "lyric", "A"), (7, "lyric", "B"),
            (4, "interlude", ""), (7, "lyric", "A"), (4, "outro", "")])
    ])


def test_rule_example_one_second_gap_and_overlap(root):
    doc = _example()
    proj = {"director_plan": director.normalize_director_payload(doc)}
    assert director.sync_shot_timeline(proj) == 2
    for offset, word in [(1, "空隙"), (-1, "重疊")]:
        broken = copy.deepcopy(doc)
        broken["shots"][1]["start"] += offset
        proj["director_plan"] = director.normalize_director_payload(broken)
        before = copy.deepcopy(proj)
        with pytest.raises(ValueError, match=f"1.000 秒{word}"):
            director.sync_shot_timeline(proj)
        assert proj == before


@pytest.mark.parametrize("change", [
    {"end": None}, {"end": 2}, {"start": "unknown"}, {"scene": 100}, {"scene": 1.5},
    {"scene": 0}, {"photo": ""}, {"text": ""}, {"type": "interlude"},
])
def test_bad_v1_fields_do_not_fall_through_to_legacy_inference(root, change):
    doc = _held_take()
    doc["shots"][1].update(change)
    with pytest.raises(ValueError, match="第 2 段"):
        director.normalize_director_payload(doc)


def test_legacy_and_optional_prompt_framing(root):
    legacy = {"seconds": 6, "shots": [{"time": 0}, {"time": 2.5}]}
    proj = {"director_plan": director.normalize_director_payload(legacy)}
    assert director.sync_shot_timeline(proj) == 2
    tpl = director.build_director_template(proj)
    for row in tpl["shots"]:
        assert not {"people", "light_tone", "mood", "transition", "micro_expr"} & row.keys()
        row["prompt"] = "portrait"
    tpl["shots"][1]["people"] = "away"
    items = director.build_director_ai_items({"director_plan": director.normalize_director_payload(tpl)}, root)
    assert items[0]["negative"] == cardprompt.NEGATIVE
    assert items[1]["negative"] == cardprompt.NEGATIVE + cardprompt.NEGATIVE_AWAY


def test_import_preflight_before_any_photo_or_timeline_changes(client, root):
    _, slug, folder = project(client, root, secs=12)
    source = root / "art"
    source.mkdir()
    for n in (7, 4):
        Image.new("RGB", (128, 72), (n*20, 5, 5)).save(source / f"{n}.png")

    def submit(doc, **opts):
        return client.post("/api/mv/director/import", json=dict(
            slug=slug, plan=doc, source_dir=str(source), **opts))

    good = _held_take()
    response = submit(good)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["timeline_synced"] == 6
    assert result["expected_photo_count"] == result["imported_photos"] == 2
    proj = result["project"]
    assert [r["scene"] for r in proj["timeline"]] == [7, 7, 7, 4, 7, 4]
    assert [r["text"] for r in proj["timeline"] if r["type"] == "lyric"] == ["A", "B", "A"]
    assert all(r["rack"] is False and r["camera_intent"] == "static" for r in proj["director_plan"]["shots"])

    # An interrupted import must not copy even the first valid replacement.
    image_path = Path(proj["illust_dir"]) / "scene_07.png"
    original = (folder / "project.json").read_bytes(), image_path.read_bytes()
    Image.new("RGB", (128, 72), "green").save(source / "7.png")
    (source / "invalid.png").write_bytes(b"invalid picture")
    for i, change, expected in [
        (0, {"start": 0.25}, "從 0 秒"), (2, {"start": 5}, "空隙"), (2, {"start": 3}, "重疊"),
        (-1, {"end": 11}, "音軌長"), (-1, {"end": 13}, "音軌長"),
        (3, {"photo": "missing.png"}, "missing.png"), (3, {"photo": "invalid.png"}, "無法讀取"),
        (4, {"photo": "4.png"}, "不同圖片"),
    ]:
        bad = copy.deepcopy(good)
        bad["shots"][i].update(change)
        response = submit(bad)
        assert response.status_code == 400 and expected in response.json()["detail"], response.text[:320]
        assert original == ((folder / "project.json").read_bytes(), image_path.read_bytes())

    draft = copy.deepcopy(good)
    draft["shots"][2]["start"] = 5
    (source / "7.png").unlink()
    response = submit(draft, import_photos=False, sync_timeline=False)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["imported_photos"] == result["timeline_synced"] == 0
    assert result["project"]["timeline"] == proj["timeline"]
    assert image_path.read_bytes() == original[1]
    # The page can re-open the stored normalized script and bind files later.
    Image.new("RGB", (128, 72), "green").save(source / "7.png")
    response = submit(result["project"]["director_plan"], sync_timeline=False)
    assert response.status_code == 200 and response.json()["imported_photos"] == 2
    assert image_path.read_bytes() != original[1]


def test_legacy_end_uses_actual_master_but_never_overrides_authored_end(client, root):
    _, slug, _ = project(client, root, secs=12)
    doc = {"shots": [{"time": 0}, {"time": 3, "text": "A"}]}
    response = client.post("/api/mv/director/import", json={"slug": slug, "plan": doc})
    assert response.status_code == 200, response.text
    proj = response.json()["project"]
    assert proj["timeline"][-1]["end"] == proj["director_plan"]["shots"][-1]["end"] == 12
    doc["shots"][-1]["end"] = 8
    response = client.post("/api/mv/director/import", json={"slug": slug, "plan": doc})
    assert response.status_code == 400 and "音軌長" in response.text


def test_exact_delivery_folder_and_imported_master(client, root):
    import wave

    _, slug, _ = project(client, root, secs=20)
    package = root / "package"
    frames = package / "分鏡"
    frames.mkdir(parents=True)
    other = root.parent / "My_song" / "Test" / "分鏡"
    other.mkdir(parents=True)
    Image.new("RGB", (128, 72), "blue").save(frames / "7.png")
    Image.new("RGB", (128, 72), "red").save(other / "4.png")
    with wave.open(str(package / "master.wav"), "wb") as audio:
        audio.setparams((1, 2, 8000, 0, "NONE", "NONE"))
        audio.writeframes(bytes(12 * 8000 * 2))
    doc = dict(_held_take(), audio="master.wav")
    body = {"slug": slug, "plan": doc, "source_dir": str(package)}
    url = "/api/mv/director/import"
    response = client.post(url, json=body)
    assert response.status_code == 400 and "4.png" in response.text
    Image.new("RGB", (128, 72), "green").save(frames / "4.png")
    response = client.post(url, json=dict(body, import_audio=False))
    assert response.status_code == 400 and "20.000" in response.text
    response = client.post(url, json=body)
    assert response.status_code == 200, response.text
    assert response.json()["audio_imported"] == "master.wav"
    assert response.json()["project"]["audio_duration"] == 12
