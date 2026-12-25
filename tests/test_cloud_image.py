"""Cloud pictures: where the keys are, retired models, what is sent again, and what the user is told."""
from __future__ import annotations

import base64
import io
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from PIL import Image

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from app.mvstudio import cloud_image as ci  # noqa: E402
from app.paths import Paths  # noqa: E402

KEY = "AIzaTestSecretKey987654321"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for var in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "SIGN2MV_GEMINI_BASE_URL", "SIGN2MV_OPENAI_BASE_URL"):
        monkeypatch.delenv(var, raising=False)
    sleep = time.sleep
    monkeypatch.setattr(ci.time, "sleep", lambda s: sleep(0))


def _split(tmp_path: Path) -> Paths:
    root = tmp_path / "OneDrive" / "SIGN2MV"
    (root / "config").mkdir(parents=True)
    return Paths(root, local_root=tmp_path / "SIGN2MV_runtime")


def test_keys_are_saved_outside_onedrive(tmp_path):
    paths = _split(tmp_path)
    shown = ci.save_config(paths, {"gemini_api_key": KEY})
    assert KEY not in json.dumps(shown)
    assert KEY in (tmp_path / "SIGN2MV_runtime" / "config" / "api_keys.json").read_text(encoding="utf-8")
    assert not [p for p in (tmp_path / "OneDrive").rglob("*") if p.is_file()]


def test_old_key_file_is_moved(tmp_path):
    paths = _split(tmp_path)
    old = paths.config / "api_keys.json"
    old.write_text(json.dumps({"gemini_api_key": KEY, "openai_api_key": "sk-old"}), encoding="utf-8")
    new = ci.keys_file(paths)
    new.parent.mkdir(parents=True)
    new.write_text(json.dumps({"openai_api_key": "sk-new"}), encoding="utf-8")
    assert ci.resolve_api_key(paths, "gemini") == (KEY, "saved")
    assert ci.resolve_api_key(paths, "openai") == ("sk-new", "saved")
    assert not old.exists() and KEY in new.read_text(encoding="utf-8")


def test_unreadable_old_key_file_is_kept(tmp_path):
    paths = _split(tmp_path)
    old = paths.config / "api_keys.json"
    old.write_text("{broken", encoding="utf-8")
    assert ci.resolve_api_key(paths, "gemini") == ("", "")
    assert old.exists()


def test_not_split_keeps_the_same_file(tmp_path):
    paths = Paths(tmp_path, local_root=tmp_path)
    ci.save_config(paths, {"gemini_api_key": KEY})
    assert (tmp_path / "config" / "api_keys.json").is_file()
    assert ci.resolve_api_key(paths, "gemini") == (KEY, "saved")


def test_retired_models(tmp_path):
    paths = _split(tmp_path)
    ids = [m for m, _ in ci.GEMINI_PRESET_MODELS]
    assert not set(ids) & set(ci.RETIRED_MODELS)
    ci.save_config(paths, {"gemini_model": "gemini-3.1-flash-image-preview"})
    assert ci.public_config(paths)["gemini"]["model"] == "gemini-nano-banana-2.1" == ids[0]
    assert ci.current_model("my-own-model") == "my-own-model"
    assert ci.current_model("gemini-3-pro-image-preview", "https://gateway.example") == "gemini-3-pro-image-preview"


@pytest.mark.parametrize("provider,status,err,code,words", [
    ("Gemini", 400, {"message": "API key not valid. Please pass a valid API key.", "status": "INVALID_ARGUMENT",
                     "details": [{"reason": "API_KEY_INVALID"}]}, "auth_error", "API Key 無效"),
    ("OpenAI", 401, {"message": "Incorrect API key provided", "code": "invalid_api_key"}, "auth_error", "API Key 無效"),
    ("OpenAI", 429, {"message": "x", "code": "insufficient_quota"}, "no_credit", "沒有餘額"),
    ("Gemini", 402, {"message": "x", "status": "RESOURCE_EXHAUSTED"}, "no_credit", "沒有餘額"),
    ("Gemini", 429, {"message": "Your prepayment credits are depleted."}, "no_credit", "沒有餘額"),
    ("Gemini", 429, {"message": "Quota exceeded for metric: x, limit: 0, model: y"}, "no_credit", "方案"),
    ("Gemini", 429, {"message": "You exceeded your current quota, limit: 10"}, "rate_limit", "太頻繁"),
    ("OpenAI", 429, {"message": "Rate limit reached", "code": "rate_limit_exceeded"}, "rate_limit", "太頻繁"),
    ("OpenAI", 400, {"message": "x", "code": "moderation_blocked"}, "refused", "內容審查"),
    ("OpenAI", 400, {"message": "Invalid size", "code": "invalid_value"}, "bad_request", "設定"),
    ("Gemini", 404, {"message": "models/x is not found"}, "not_found", "已停用"),
    ("OpenAI", 403, {"message": "must be verified"}, "auth_error", "權限"),
    ("OpenAI", 500, {"message": "x"}, "server_error", "伺服器"),
])
def test_messages(provider, status, err, code, words):
    got = ci._http_error_message(provider, status, json.dumps({"error": err}))
    assert got.code == code and words in str(got) and err["message"] in str(got)


@pytest.fixture
def service():
    """answers: what the next requests get: a status, "hang", "drop", or a dict (HTTP 200)."""
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            srv.seen.append(self.path)
            what = srv.answers.pop(0)
            if what == "hang":
                srv.release.wait(5)
                return
            if what == "drop":
                self.close_connection = True
                return
            status, body = (200, what) if isinstance(what, dict) else (what, {"error": {"message": "x"}})
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.daemon_threads = True
    srv.seen, srv.answers, srv.release = [], [], threading.Event()
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.release.set()
    srv.shutdown()
    srv.server_close()


def _draw(srv, **kw):
    return ci.generate_gemini(api_key="k", model="m", prompt="p", base_url=f"http://127.0.0.1:{srv.server_address[1]}", **kw)


def _picture():
    buf = io.BytesIO()
    Image.new("RGB", (64, 36)).save(buf, "PNG")
    return {"candidates": [{"content": {"parts": [{"inlineData": {"data": base64.b64encode(buf.getvalue()).decode()}}]}}]}


@pytest.mark.parametrize("answer", ["hang", "drop"])
def test_no_answer_is_not_sent_again(service, answer):
    service.answers = [answer, _picture()]
    with pytest.raises(ci.CloudImageError) as e:
        _draw(service, timeout_s=0.5)
    assert e.value.code == "no_answer" and "可能已經計費" in str(e.value)
    assert len(service.seen) == 1


def test_busy_service_is_asked_again(service):
    service.answers = [429, 503, _picture()]
    assert _draw(service).size == (1920, 1080)
    assert len(service.seen) == 3


@pytest.mark.parametrize("reply,code", [
    ({"promptFeedback": {"blockReason": "PROHIBITED_CONTENT"}}, "refused"),
    ({"candidates": [{"finishReason": "IMAGE_SAFETY"}]}, "refused"),
    ({"candidates": [{"finishReason": "MAX_TOKENS"}]}, "no_image"),
])
def test_gemini_without_a_picture(service, reply, code):
    service.answers = [reply]
    with pytest.raises(ci.CloudImageError) as e:
        _draw(service)
    assert e.value.code == code
