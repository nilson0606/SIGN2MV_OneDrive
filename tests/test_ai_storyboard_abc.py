"""End-to-end automated tests for SIGN2MV Storyboard Studio Routes A (Cloud BYOK),
B (Local Free + Reference Conditioning), and C (External AI Rule + Hot-Sync).

Runs standalone with SIGN2MV's `server` Python (no real API keys required; exercises real
FastAPI HTTP endpoints, real `card_cloud.py` / `card_sana.py` worker subprocesses, and
local mock Gemini & OpenAI REST servers).
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List

from PIL import Image

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from app.mvstudio import cloud_image, core  # noqa: E402
from app.paths import Paths  # noqa: E402
from app.server import create_app  # noqa: E402
import app.api_mv  # noqa: E402, F401
import app.api_songs  # noqa: E402, F401
import uvicorn  # noqa: E402


def _png_bytes(color: tuple[int, int, int], size: tuple[int, int] = (320, 180)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


class _MockCloudState:
    def __init__(self) -> None:
        self.requests: List[Dict[str, Any]] = []
        self.fail_next_429 = False
        self.refuse = ""        # a prompt with this in it is refused
        self.no_credit = False
        self.gemini_key = "AIzaTestSecretKey987654321"
        self.openai_key = "sk-test-secret-openai-999999"


def _start_mock_cloud_server(state: _MockCloudState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _send_json(self, status: int, obj: Dict[str, Any]):
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.path.startswith("/v1beta/models/"):
                key = self.headers.get("x-goog-api-key", "")
                if key != state.gemini_key:
                    self._send_json(401, {"error": {"message": "Invalid Gemini key"}})
                    return
                model = self.path.split("/v1beta/models/", 1)[1]
                self._send_json(200, {"name": f"models/{model}", "displayName": f"Mock {model}"})
                return
            if self.path == "/v1/models":
                auth = self.headers.get("Authorization", "")
                if auth != f"Bearer {state.openai_key}":
                    self._send_json(401, {"error": {"message": "Invalid OpenAI key"}})
                    return
                self._send_json(200, {"data": [{"id": "gpt-image-2.6-flare"}]})
                return
            self._send_json(404, {"error": {"message": "not found"}})

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            ctype = self.headers.get("Content-Type", "")

            if state.fail_next_429:
                state.fail_next_429 = False
                self._send_json(429, {"error": {"message": "Temporary rate limit"}})
                return

            if state.no_credit:
                self._send_json(429, {"error": {"message": "No prepaid credits", "code": "credit_balance_exhausted"}})
                return
            if state.refuse and state.refuse.encode("utf-8") in raw:
                self._send_json(400, {"error": {"message": "Your request was rejected by the safety system.",
                                                "code": "moderation_blocked"}})
                return

            # Gemini :generateContent
            if ":generateContent" in self.path:
                key = self.headers.get("x-goog-api-key", "")
                if key != state.gemini_key:
                    self._send_json(401, {"error": {"message": "Invalid Gemini key"}})
                    return
                body = json.loads(raw.decode("utf-8"))
                parts = body["contents"][0]["parts"]
                n_refs = sum(1 for p in parts if "inline_data" in p)
                txt = next((p["text"] for p in parts if "text" in p), "")
                state.requests.append({
                    "kind": "gemini",
                    "path": self.path,
                    "n_refs": n_refs,
                    "aspect": body.get("generationConfig", {}).get("imageConfig", {}).get("aspectRatio"),
                    "modalities": body.get("generationConfig", {}).get("responseModalities"),
                    "prompt": txt,
                })
                col = (30 + 40 * n_refs, 120, 210)
                b64 = base64.b64encode(_png_bytes(col, (640, 360))).decode("ascii")
                self._send_json(200, {
                    "candidates": [{"content": {"parts": [{"inlineData": {"mimeType": "image/png", "data": b64}}]}}]
                })
                return

            # OpenAI /v1/images/generations & /v1/images/edits
            if self.path in ("/v1/images/generations", "/v1/images/edits"):
                auth = self.headers.get("Authorization", "")
                if auth != f"Bearer {state.openai_key}":
                    self._send_json(401, {"error": {"message": "Invalid OpenAI key"}})
                    return
                if self.path.endswith("/edits"):
                    assert "multipart/form-data" in ctype
                    n_refs = raw.count(b'name="image[]"')
                    state.requests.append({"kind": "openai_edits", "n_refs": n_refs, "ctype": ctype})
                    col = (220, 90, 60)
                else:
                    body = json.loads(raw.decode("utf-8"))
                    state.requests.append({"kind": "openai_gen", "size": body.get("size"), "model": body.get("model")})
                    col = (60, 190, 110)
                # Return 3:2 image (like 1536x1024) to verify clean 16:9 ImageOps.fit conversion
                b64 = base64.b64encode(_png_bytes(col, (480, 320))).decode("ascii")
                self._send_json(200, {"data": [{"b64_json": b64}]})
                return

            self._send_json(404, {"error": {"message": f"unknown {self.path}"}})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, f"http://127.0.0.1:{port}"


class _LocalApiClient:
    def __init__(self, base_url: str):
        self.base = base_url

    def request(self, method: str, path: str, json_body: Any = None, data: bytes | None = None, headers: dict | None = None):
        hdrs = {"X-SIGN2MV": "1"}
        if headers:
            hdrs.update(headers)
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read()
                ct = resp.headers.get("Content-Type", "")
                return resp.status, (json.loads(raw.decode("utf-8")) if "json" in ct else raw), resp.headers
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                return exc.code, json.loads(raw.decode("utf-8")), exc.headers
            except ValueError:
                return exc.code, raw.decode("utf-8", "replace"), exc.headers

    def upload_file(self, path: str, fields: dict[str, str], file_field: str, filename: str, content: bytes, mime: str):
        body, ctype = cloud_image._build_multipart(list(fields.items()), [(file_field, filename, mime, content)])
        return self.request("POST", path, data=body, headers={"Content-Type": ctype})


def _wait_ai_idle(cli: _LocalApiClient, slug: str, timeout: float = 30.0) -> Dict[str, Any]:
    deadline = time.time() + timeout
    last: Dict[str, Any] = {}
    while time.time() < deadline:
        st, data, _ = cli.request("POST", "/api/mv/cards/ai_state", {"slug": slug})
        assert st == 200
        last = data["ai"]
        if not last.get("running"):
            return last
        time.sleep(0.2)
    raise AssertionError(f"AI job did not finish: {last}")


def test_storyboard_routes_abc_end_to_end():
    mock_state = _MockCloudState()
    mock_srv, mock_url = _start_mock_cloud_server(mock_state)

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        app_root = tmp / "app_root"
        app_root.mkdir()
        # Provide minimal spec file for Route C rule export
        (app_root / "DIRECTOR_JSON_SPEC.md").write_text(
            (REPO / "DIRECTOR_JSON_SPEC.md").read_text(encoding="utf-8"), encoding="utf-8"
        )
        # Point workers to real repo workers
        paths = Paths(app_root, local_root=app_root)
        # Patch paths.workers via a small subclass so create_app uses real workers + server python
        class _TestPaths(Paths):
            @property
            def workers(self) -> Path:
                return REPO / "workers"

            @property
            def web(self) -> Path:
                return REPO / "web"

            def env_python(self, name: str) -> Path:
                return Path(sys.executable)

        tpaths = _TestPaths(app_root, local_root=app_root)
        old_root = os.environ.get("SIGN2MV_ROOT")
        old_fake = os.environ.get("SIGN2MV_CARD_AI")
        os.environ["SIGN2MV_ROOT"] = str(app_root)
        os.environ["SIGN2MV_CARD_AI"] = "fake"

        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()

        fastapi_app = create_app(tpaths, port=port)
        uv_srv = uvicorn.Server(uvicorn.Config(fastapi_app, host="127.0.0.1", port=port, log_level="error"))
        th = threading.Thread(target=uv_srv.run, daemon=True)
        th.start()
        for _ in range(50):
            if uv_srv.started:
                break
            time.sleep(0.1)

        cli = _LocalApiClient(f"http://127.0.0.1:{port}")
        try:
            # Create song + MV project with a 3-segment timeline
            st, song, _ = cli.request("POST", "/api/songs", {"title": "TestSongABC"})
            assert st == 200, song
            st, proj_res, _ = cli.request("POST", "/api/mv/project/create", {
                "title": "TestSongABC", "song_id": song["song_id"], "scene_count": 3
            })
            assert st == 200, proj_res
            slug = proj_res["project"]["slug"]
            proj = core.load_project_dict(slug)
            assert "badge" not in proj_res["project"] and "badge_enabled" not in proj_res["project"]
            assert "badge" not in proj and "badge_enabled" not in proj
            st, saved, _ = cli.request("POST", "/api/mv/project/save", dict(proj, badge="Nilson 翻唱", badge_enabled=True))
            assert st == 200
            assert "badge" not in saved["project"] and "badge_enabled" not in saved["project"]
            reloaded = core.load_project_dict(slug)
            assert "badge" not in reloaded and "badge_enabled" not in reloaded
            proj["timeline"] = [
                {"scene": 1, "start": 0.0, "end": 4.0, "type": "intro", "text": "～ 前奏 ～"},
                {"scene": 2, "start": 4.0, "end": 8.0, "type": "lyric", "text": "雨落在窗外"},
                {"scene": 3, "start": 8.0, "end": 12.0, "type": "lyric", "text": "夜空有微光"},
            ]
            core.save_project_dict(proj)

            # ---- 1. API Key storage, masking, validation & zero-cost connection test ----
            st, k0, _ = cli.request("GET", "/api/mv/ai/keys")
            assert st == 200 and not k0["config"]["gemini"]["configured"]

            st, bad_url, _ = cli.request("POST", "/api/mv/ai/keys", {"gemini_base_url": "ftp://bad"})
            assert st == 400, bad_url

            st, saved_k, _ = cli.request("POST", "/api/mv/ai/keys", {
                "default_provider": "gemini",
                "gemini_api_key": mock_state.gemini_key,
                "gemini_model": "gemini-3.1-flash-image-preview",
                "gemini_base_url": mock_url,
                "openai_api_key": mock_state.openai_key,
                "openai_model": "gpt-image-2.6-flare",
                "openai_base_url": f"{mock_url}/v1",
            })
            assert st == 200
            assert saved_k["config"]["gemini"]["configured"] is True
            assert mock_state.gemini_key not in json.dumps(saved_k)  # NEVER leak plaintext!
            assert "••••" in saved_k["config"]["gemini"]["masked"]
            assert mock_state.openai_key not in json.dumps(saved_k)

            # Connection tests: valid + invalid key
            st, ok_g, _ = cli.request("POST", "/api/mv/ai/test", {"provider": "gemini"})
            assert st == 200 and ok_g["ok"] is True
            st, ok_o, _ = cli.request("POST", "/api/mv/ai/test", {"provider": "openai"})
            assert st == 200 and ok_o["ok"] is True
            st, bad_t, _ = cli.request("POST", "/api/mv/ai/test", {"provider": "gemini", "api_key": "wrong-key"})
            assert st == 401, bad_t

            # ---- 2. Character Reference Photos (max 3 + preview + path safety) ----
            for idx, col in enumerate(((200, 120, 100), (100, 140, 220), (80, 180, 120)), 1):
                st, up, _ = cli.upload_file("/api/mv/refs/upload", {"slug": slug, "label": f"hero{idx}"}, "file", f"h{idx}.png", _png_bytes(col), "image/png")
                assert st == 200 and len(up["refs"]) == idx, up
            # 4th upload rejected
            st, over, _ = cli.upload_file("/api/mv/refs/upload", {"slug": slug}, "file", "h4.png", _png_bytes((1, 2, 3)), "image/png")
            assert st == 400, over
            # Preview serves image/jpeg
            ref_url = up["refs"][0]["url"]
            st, img_raw, hdrs = cli.request("GET", ref_url)
            assert st == 200 and "image/jpeg" in hdrs.get("Content-Type", "")
            # Path traversal rejected, valid delete works
            st, _, _ = cli.request("DELETE", f"/api/mv/refs/{slug}/..evil.jpg")
            assert st == 400
            st, after_del, _ = cli.request("DELETE", f"/api/mv/refs/{slug}/{up['refs'][2]['name']}")
            assert st == 200 and len(after_del["refs"]) == 2
            print("  PASS Test 1 & 2: API key masking, connection tests, and 3-slot character refs")

            # ---- 3. Route A (Gemini Nano Banana): batch + retry on 429 + ref conditioning + single redraw ----
            mock_state.fail_next_429 = True  # verify automatic transient retry!
            st, cg, _ = cli.request("POST", "/api/mv/cards/cloud", {
                "slug": slug, "provider": "gemini", "source": "lyrics",
                "look_style": "cinema_real", "people": "", "tone": "fresh", "use_refs": True,
            })
            assert st == 200 and cg["total"] >= 2, cg
            end_ai = _wait_ai_idle(cli, slug)
            assert not end_ai.get("error"), end_ai
            assert end_ai["done"] == cg["total"]
            gemini_reqs = [r for r in mock_state.requests if r["kind"] == "gemini"]
            assert len(gemini_reqs) == cg["total"]
            assert all(r["aspect"] == "16:9" and r["n_refs"] == 2 and "IMAGE" in r["modalities"] for r in gemini_reqs)

            # Verify PNGs are 1920x1080 and whitelisted by accept_photo()
            proj_now = core.load_project_dict(slug)
            sc2 = Path(proj_now["illust_dir"]) / "scene_02.png"
            assert sc2.is_file()
            with Image.open(sc2) as im:
                assert im.size == (1920, 1080)
            # Single-card cloud redraw on scene:02 with people="none" -> 0 refs sent!
            st, rd, _ = cli.request("POST", "/api/mv/cards/cloud", {
                "slug": slug, "provider": "gemini", "slot": "scene:02", "people": "none", "use_refs": True,
            })
            assert st == 200 and rd["total"] == 1, rd
            end_rd = _wait_ai_idle(cli, slug)
            assert not end_rd.get("error"), end_rd
            assert mock_state.requests[-1]["n_refs"] == 0  # pure scenery skips refs!
            print("  PASS Test 3: Route A Gemini batch, 429 retry, multi-ref conditioning & single redraw")

            # ---- 4. Route A (OpenAI GPT-Image 2.6): both /images/edits (with refs) & /images/generations (no refs) ----
            # Import a 2-shot director script with prompts (shot 1 = scenery "none", shot 2 = portrait "")
            plan_prompts = {
                "schema": "sign2mv.director.v1",
                "title": "TestSongABC",
                "mode": "prompt",
                "shots": [
                    {"scene": 1, "start": 0.0, "end": 5.0, "type": "intro", "text": "", "prompt": "misty mountain dawn", "people": "none"},
                    {"scene": 2, "start": 5.0, "end": 10.0, "type": "lyric", "text": "測試一句", "prompt": "woman by rainy window", "people": ""},
                ],
            }
            st, imp_p, _ = cli.request("POST", "/api/mv/director/import", {"slug": slug, "plan": plan_prompts, "sync_timeline": True})
            assert st == 200 and imp_p["prompt_count"] == 2, imp_p
            # A director board has its own accepted photos and card record.
            simple_dir = Path(proj_now["illust_dir"])
            proj_now = core.load_project_dict(slug)
            assert Path(proj_now["illust_dir"]) != simple_dir

            mock_state.requests.clear()
            st, co, _ = cli.request("POST", "/api/mv/cards/cloud", {
                "slug": slug, "provider": "openai", "source": "director", "quality": "high", "use_refs": True,
            })
            assert st == 200 and co["total"] == 2, co
            end_o = _wait_ai_idle(cli, slug)
            assert not end_o.get("error"), end_o
            assert len(mock_state.requests) == 2
            assert mock_state.requests[0]["kind"] == "openai_gen"   # shot 1 people="none" -> /generations JSON!
            assert mock_state.requests[1]["kind"] == "openai_edits" and mock_state.requests[1]["n_refs"] == 2  # shot 2 -> /edits multipart!
            with Image.open(Path(proj_now["illust_dir"]) / "scene_02.png") as im:
                assert im.size == (1920, 1080)  # 3:2 cleanly fitted to 16:9!
            # Every picture costs money: a second batch draws only what is missing, and says so before it starts
            batch = {"slug": slug, "provider": "openai", "source": "director", "use_refs": True}

            def cloud(**kw):
                st, data, _ = cli.request("POST", "/api/mv/cards/cloud", dict(batch, **kw))
                assert st == 200, data
                return data

            mock_state.requests.clear()
            plan = cloud(plan_only=True)
            assert (plan["total"], plan["have"]) == (0, 2), plan
            assert cloud()["total"] == 0 and not mock_state.requests
            assert cloud(plan_only=True, redraw_all=True)["total"] == 2
            shot1, shot2 = (Path(proj_now["illust_dir"]) / f"scene_0{i}.png" for i in (1, 2))
            shot2.unlink()
            plan = cloud(plan_only=True)
            assert (plan["total"], plan["have"]) == (1, 1) and not mock_state.requests
            cloud()
            assert not _wait_ai_idle(cli, slug).get("error") and shot2.is_file() and len(mock_state.requests) == 1
            # one refused picture: the other one is drawn, the refused one is named, the next batch is only that one
            shot1.unlink()
            shot2.unlink()
            mock_state.refuse = "misty mountain"
            cloud()
            end_o = _wait_ai_idle(cli, slug)
            assert end_o["done"] == 1 and "第 1 張" in end_o["error"] and "內容審查" in end_o["error"], end_o
            assert shot2.is_file() and not shot1.exists()
            mock_state.refuse = ""
            # no credit: stops at once, without trying again
            mock_state.no_credit = True
            cloud()
            end_o = _wait_ai_idle(cli, slug)
            assert end_o["done"] == 0 and "沒有餘額" in end_o["error"], end_o
            mock_state.no_credit = False
            cloud()
            assert not _wait_ai_idle(cli, slug).get("error") and shot1.is_file()
            print("  PASS Test 4: Route A OpenAI /images/generations + /images/edits multipart refs + 16:9 fit")

            # ---- 5. Route B: Local GPU (fake worker) with use_refs=True + _load_ref_images VRAM cap ----
            st, loc, _ = cli.request("POST", "/api/mv/director/draw_ai", {"slug": slug, "tone": "fresh", "use_refs": True})
            assert st == 200 and loc["total"] == 2, loc
            end_loc = _wait_ai_idle(cli, slug)
            assert not end_loc.get("error"), end_loc
            # Verify card_sana._load_ref_images resizes large images <= 768px
            sys.path.insert(0, str(REPO / "workers"))
            old_stdout = sys.stdout
            try:
                import card_sana
            finally:
                sys.stdout = old_stdout
            big_ref = tmp / "big.jpg"
            Image.new("RGB", (2400, 1600), (90, 90, 90)).save(big_ref)
            loaded_refs = card_sana._load_ref_images([str(big_ref)], max_side=768)
            assert len(loaded_refs) == 1 and max(loaded_refs[0].size) == 768
            print("  PASS Test 5: Route B local GPU director draw with use_refs + VRAM ref resize")

            # ---- 6. Route C: Rule export + External Director Import + Incremental Hot-Sync ----
            st, rule_data, _ = cli.request("GET", "/api/mv/director/rule")
            assert st == 200 and "sign2mv.director.v1" in rule_data["rule"] and "1920x1080" in rule_data["rule"]
            assert "Automatic focus" in rule_data["rule"] and "other_xy" in rule_data["rule"]
            st, attachment, hdr = cli.request("GET", "/api/mv/director/rule?download=1")
            assert st == 200 and "SIGN2MV_DIRECTOR_RULE.md" in hdr["Content-Disposition"]
            assert attachment.decode("utf-8") == rule_data["rule"] == (REPO / "DIRECTOR_JSON_SPEC.md").read_text(encoding="utf-8")

            ext_dir = tmp / "ext_photos"
            ext_dir.mkdir()
            (ext_dir / "01-intro.png").write_bytes(_png_bytes((200, 30, 30), (1920, 1080)))
            (ext_dir / "02-verse.png").write_bytes(_png_bytes((30, 30, 200), (1920, 1080)))
            ext_plan = {
                "schema": "sign2mv.director.v1",
                "title": "TestSongABC",
                "mode": "external",
                "shots": [
                    {"scene": 1, "start": 0.0, "end": 5.0, "type": "intro", "text": "", "photo": "01-intro.png"},
                    {"scene": 2, "start": 5.0, "end": 10.0, "type": "lyric", "text": "測試", "photo": "02-verse.png"},
                ],
            }
            st, imp_e, _ = cli.request("POST", "/api/mv/director/import", {
                "slug": slug, "plan": ext_plan, "source_dir": str(ext_dir), "sync_timeline": True,
            })
            assert st == 200 and imp_e["imported_photos"] == 2, imp_e

            # Use the same image across two phrases, independent of subtitle timing.
            preview = dict(imp_e["project"], cinema_mode=True, cinema_mood_auto=True, render_fps=30)
            preview["timeline"] = [{"scene": 2, "type": "lyric", "start": t, "end": t+5, "text": ""}
                                   for t in (0, 5)]
            st, timing, _ = cli.request("POST", "/api/mv/karaoke_times", {"slug": slug, "project": preview})
            assert st == 200 and list(timing["camera_hints"]) == ["0"]
            move, pivot = timing["camera_hints"]["0"]
            assert move == ["breathe", 0] and abs(pivot - .5) < .01

            # First hot-sync with no changes -> updated == 0, unchanged == 2
            st, rs0, _ = cli.request("POST", "/api/mv/director/resync_photos", {"slug": slug})
            assert st == 200 and rs0["updated"] == 0 and rs0["unchanged"] == 2, rs0

            # Modify ONLY 01-intro.png on disk (change color to bright green + bump mtime)
            time.sleep(0.05)
            p1 = ext_dir / "01-intro.png"
            p1.write_bytes(_png_bytes((20, 220, 40), (1920, 1080)))
            os.utime(p1, (time.time() + 5, time.time() + 5))

            st, rs1, _ = cli.request("POST", "/api/mv/director/resync_photos", {"slug": slug})
            assert st == 200 and rs1["updated"] == 1 and rs1["unchanged"] == 1, rs1
            with Image.open(Path(proj_now["illust_dir"]) / "scene_01.png") as im:
                px = im.getpixel((960, 540))
                assert px[1] > 180 and px[0] < 60, f"expected green after resync, got {px}"

            # Switch bound external folder to a brand-new folder (old folder still exists on disk)
            ext_dir_v2 = tmp / "ext_photos_v2"
            ext_dir_v2.mkdir()
            (ext_dir_v2 / "01-intro.png").write_bytes(_png_bytes((240, 210, 30), (1920, 1080)))
            # Test scene_02 prefix fallback even when filename changed from 02-verse.png
            (ext_dir_v2 / "scene_02.png").write_bytes(_png_bytes((180, 40, 220), (1920, 1080)))
            st, rs2, _ = cli.request("POST", "/api/mv/director/resync_photos", {
                "slug": slug, "source_dir": str(ext_dir_v2),
            })
            assert st == 200 and rs2["updated"] == 2 and rs2["missing"] == 0, rs2
            assert Path(rs2["source_dir"]).resolve() == ext_dir_v2.resolve(), rs2
            assert Path(rs2["project"]["director_plan"]["resolved_source_dir"]).resolve() == ext_dir_v2.resolve()
            with Image.open(Path(proj_now["illust_dir"]) / "scene_01.png") as im:
                px = im.getpixel((960, 540))
                assert px[0] > 200 and px[1] > 180 and px[2] < 60, f"expected yellow from v2 dir, got {px}"
            with Image.open(Path(proj_now["illust_dir"]) / "scene_02.png") as im:
                px = im.getpixel((960, 540))
                assert px[0] > 150 and px[2] > 180 and px[1] < 80, f"expected purple from v2 dir, got {px}"

            # Non-existent folder returns 400
            st, rs_bad, _ = cli.request("POST", "/api/mv/director/resync_photos", {
                "slug": slug, "source_dir": str(tmp / "does_not_exist"),
            })
            assert st == 400, rs_bad
            print("  PASS Test 6: Route C Rule export, external import, incremental hot-sync & folder rebinding")

            # ---- 7. AI Casting Reference Generation (Cloud Gemini 1:1 + Cloud OpenAI 1:1 + Local GPU + Max-3 Guard) ----
            # Clear existing 2 refs first so we can test generating all 3 slots cleanly
            st, cur_refs, _ = cli.request("GET", f"/api/mv/refs/{slug}")
            for rf in cur_refs["refs"]:
                cli.request("DELETE", f"/api/mv/refs/{slug}/{rf['name']}")

            mock_state.requests.clear()
            st, gen_g, _ = cli.request("POST", "/api/mv/refs/generate", {
                "slug": slug, "engine": "cloud", "provider": "gemini",
                "role": "female", "look_style": "cinema_real", "desc": "white sweater",
            })
            assert st == 200 and gen_g["engine"] == "cloud" and len(gen_g["refs"]) == 1, gen_g
            assert mock_state.requests[-1]["kind"] == "gemini"
            assert mock_state.requests[-1]["aspect"] == "1:1"
            assert "bottom 18%" not in mock_state.requests[-1]["prompt"].lower()

            st, gen_o, _ = cli.request("POST", "/api/mv/refs/generate", {
                "slug": slug, "engine": "cloud", "provider": "openai",
                "role": "male", "look_style": "cinema_ancient", "desc": "dark robe",
            })
            assert st == 200 and gen_o["engine"] == "cloud" and len(gen_o["refs"]) == 2, gen_o
            assert mock_state.requests[-1]["kind"] == "openai_gen"
            assert mock_state.requests[-1]["size"] == "1024x1024"

            st, gen_loc, _ = cli.request("POST", "/api/mv/refs/generate", {
                "slug": slug, "engine": "local", "role": "couple", "look_style": "cinema_film",
            })
            assert st == 200 and gen_loc["engine"] == "local" and len(gen_loc["refs"]) == 3, gen_loc

            # 4th casting generation blocked by max-3 guard
            st, gen_full, _ = cli.request("POST", "/api/mv/refs/generate", {
                "slug": slug, "engine": "cloud", "provider": "gemini", "role": "female",
            })
            assert st == 400, gen_full
            print("  PASS Test 7: AI casting reference generation (Gemini 1:1 + OpenAI 1:1 + Local GPU + max-3 guard)")

            # A new project starts on the left. The old minimal timeline has
            # no interlude, and uses the exact same slot numbers as the script.
            st, created, _ = cli.request("POST", "/api/mv/project/create", {
                "title": "BoardSwitch", "song_id": song["song_id"], "scene_count": 2})
            assert st == 200, created
            sid = created["project"]["slug"]

            def post(route, **kwargs):
                st, data, _ = cli.request("POST", "/api/mv/" + route, dict(slug=sid, **kwargs))
                assert st == 200, (route, st, data)
                return data

            def draw_empty():
                slots = [c["slot"] for c in post("cards/plan")["empty"]]
                for slot in slots:
                    post("cards/draw", slot=slot, tone="fresh", style="simple")
                assert not post("cards/plan")["empty"]
                return slots

            def state(board):
                return [(s["type"], s["scene"], s["start"], s["end"],
                         core._photo_print(core.seg_photo_path(board, s))) for s in board["timeline"]]

            first = post("paste_lyrics", lyrics_text="[00:06] A\n[00:12] B", mode="lrc_or_even",
                         apply_lead_lrc=False)["project"]
            assert draw_empty() == ["inst:intro", "scene:1", "scene:2", "inst:outro"]
            simple = state(core.load_project_dict(sid))
            assert simple[0][-1] != simple[1][-1]
            plan = {"shots": [dict(scene=i, type=tp, text=txt, start=(i-1)*4, end=i*4, photo=fn)
                              for i, (tp, txt, fn) in enumerate([
                                  ("intro", "", "01-intro.png"), ("lyric", "A", "02-verse.png"),
                                  ("interlude", "", "01-intro.png"), ("lyric", "B", "02-verse.png"),
                                  ("outro", "", "01-intro.png")], 1)]}
            direct = post("director/import", project=first, plan=plan, source_dir=str(ext_dir))["project"]
            directed = state(direct)
            assert [s[0] for s in directed] == ["intro", "lyric", "interlude", "lyric", "outro"], directed
            assert all(s[-1] for s in directed) and directed[0][-1] != directed[1][-1]
            assert not core.seg_photo_path(direct, direct["timeline"][0]).endswith("inst_intro.png")
            for _ in range(5):
                back = post("storyboard/switch", project=direct, target="simple")["project"]
                assert not back.get("director_plan") and state(back) == simple
                assert len(post("cards/plan")["cards"]) == 4
                direct = post("storyboard/switch", project=back, target="director")["project"]
                assert state(direct) == directed and direct["director_plan"]
                assert not post("cards/plan")["cards"]
                assert "storyboard_other" not in direct["storyboard_other"]
            st, _, _ = cli.request("POST", "/api/mv/project/save", back)
            assert st == 409 and state(core.load_project_dict(sid)) == directed

            # Reverse order, no existing minimal board. Derive five slots from
            # the director clock without accidentally using director photos.
            st, created, _ = cli.request("POST", "/api/mv/project/create", {
                "title": "DirectorFirst", "song_id": song["song_id"], "scene_count": 0})
            assert st == 200
            sid = created["project"]["slug"]
            direct = post("director/import", plan=plan, source_dir=str(ext_dir))["project"]
            back = post("storyboard/switch", project=direct, target="simple")["project"]
            assert len(draw_empty()) == 5
            drawn = state(core.load_project_dict(sid))
            assert len({s[-1] for s in drawn}) == 5
            assert state(post("storyboard/switch", target="director")["project"]) == directed
            assert state(post("storyboard/switch", target="simple")["project"]) == drawn
            print("  PASS Test 8: LRC, real cards, repeated swaps in both directions and stale save rejection")
        finally:
            uv_srv.should_exit = True
            th.join(timeout=5)
            fastapi_app.state.warmup.stop()
            fastapi_app.state.jobs.stop(wait_s=5)
            if old_root is None:
                os.environ.pop("SIGN2MV_ROOT", None)
            else:
                os.environ["SIGN2MV_ROOT"] = old_root
            if old_fake is None:
                os.environ.pop("SIGN2MV_CARD_AI", None)
            else:
                os.environ["SIGN2MV_CARD_AI"] = old_fake
            mock_srv.shutdown()
            mock_srv.server_close()

    print("ALL 8 ROUTE A/B/C END-TO-END TESTS PASSED!")


if __name__ == "__main__":
    test_storyboard_routes_abc_end_to_end()
