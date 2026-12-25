"""[2026-12-21] A file put in with 「點擊置入音檔」 while the other storyboard is on is saved in alternate/audio (each
board keeps its own master). It must still be in the 「這首歌的音檔」 menu, or the menu shows nothing."""
import json
import subprocess

from test_mv_photos import project


def test_audio_put_in_on_the_other_board_is_in_the_menu(client, root, tmp_path):
    sid, slug, pdir = project(client, root, 12)
    pj = pdir / "project.json"   # the other board on (as after 「切換分鏡」)
    data = json.loads(pj.read_text(encoding="utf-8"))
    data["storyboard_alt"] = True
    pj.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    assert "alternate" in client.get(f"/api/mv/project/{slug}").json()["project"]["illust_dir"]
    wav = tmp_path / "new.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=2", str(wav)], check=True)
    with open(wav, "rb") as fh:
        up = client.post("/api/mv/upload_audio", data={"slug": slug}, files={"file": ("new.wav", fh)}).json()
    assert up["status"] == "ok" and "alternate" in up["audio_file"]
    menu = client.get("/api/mv/projects").json()["available_audios"]
    hit = [a for a in menu if a["path"] == up["audio_file"]]
    assert len(hit) == 1 and hit[0]["song_id"] == sid and hit[0]["name"].startswith("上傳（另一套分鏡）")
