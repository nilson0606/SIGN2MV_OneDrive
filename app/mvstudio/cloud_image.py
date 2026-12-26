"""BYOK Cloud Image Generation client (Route A) and shared character-reference store for SIGN2MV.

Supports:
  - Google Gemini native image generation (Nano Banana 2.1 / Nano Banana Pro / 2.5 Flash Image)
    via REST `:generateContent` with multi-reference `inline_data` character conditioning.
  - OpenAI Images API (GPT-Image 2.6 Flare / Sunburst / OpenAI-compatible gateways)
    via REST `/images/generations` and `/images/edits` with multi-reference `multipart/form-data`.

Uses only the Python standard library (`urllib.request`) + Pillow so it runs directly inside
SIGN2MV's lightweight `server` environment with zero extra packages.
API keys live exclusively in `<local root>/config/api_keys.json`: beside runtime/ and logs/, so outside
OneDrive when the application folder is inside it (never written into project.json, never returned in
plaintext after saving, never committed to git).
"""
from __future__ import annotations

import base64
import http.client
import io
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageOps

from app.paths import Paths
from app.settings import atomic_replace, atomic_write_json

KEYS_FILENAME = "api_keys.json"
MAX_REFS = 3
GENERATE_TIMEOUT_S = 300.0
DEFAULT_GEMINI_BASE = "https://generativelanguage.googleapis.com"
DEFAULT_OPENAI_BASE = "https://api.openai.com/v1"

GEMINI_PRESET_MODELS: Tuple[Tuple[str, str], ...] = (
    ("gemini-nano-banana-2.1", "Gemini Nano Banana 2.1 (Fast · Multi-Ref · Recommended)"),
    ("gemini-3-pro-image", "Gemini Nano Banana Pro (Studio Quality · Multi-Ref)"),
    ("gemini-2.5-flash-image", "Gemini 2.5 Flash Image (Classic Nano Banana)"),
)

OPENAI_PRESET_MODELS: Tuple[Tuple[str, str], ...] = (
    ("gpt-image-2.6-flare", "OpenAI GPT-Image 2.6 Flare (Fast · High Quality)"),
    ("gpt-image-2.6-sunburst", "OpenAI GPT-Image 2.6 Sunburst (Flagship Precision)"),
    ("gpt-image-2", "OpenAI GPT-Image 2 (Auto Latest)"),
)

# Shut down by Google -> what it says to use instead (ai.google.dev/gemini-api/docs/deprecations). Settings and
# picture records from before still carry the old names.
RETIRED_MODELS: Dict[str, str] = {
    "gemini-2.5-flash-image-preview": "gemini-nano-banana-2.1",
    "gemini-3.1-flash-image-preview": "gemini-nano-banana-2.1",
    "gemini-3-pro-image-preview": "gemini-3-pro-image",
}

SAFE_ZONE_SUFFIX = (
    "16:9 widescreen cinematic frame, edge-to-edge full bleed with no borders or letterbox, "
    "no text, no subtitles, no logos, no watermark. Keep the bottom 18% visually calm for subtitles "
    "and keep the top-left corner uncluttered."
)

REF_CONSISTENCY_PREFIX = (
    "Use the attached reference photo(s) strictly for consistent protagonist identity, facial features, "
    "hairstyle, and clothing. Place the subject naturally into the new scene and lighting described below "
    "without copying the reference photo's background: "
)

_KEYS_LOCK = threading.RLock()
_SAFE_REF_NAME = re.compile(r"^ref_[a-zA-Z0-9_-]{1,40}\.(?:jpg|jpeg|png)$")


class CloudImageError(RuntimeError):
    """User-facing cloud image API error with concise diagnostic code."""

    def __init__(self, message: str, code: str = "cloud_error", status: int = 0):
        super().__init__(message)
        self.code = code
        self.status = status


# ------------------------------------------------------------------ API key storage
def keys_file(paths: Paths) -> Path:
    assert paths.local_root is not None
    return paths.local_root / "config" / KEYS_FILENAME


def _read_keys(fp: Path) -> Dict[str, str]:
    try:
        stored = json.loads(fp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v.strip() for k, v in stored.items() if isinstance(v, str)} if isinstance(stored, dict) else {}


def _move_old_keys(paths: Paths) -> None:
    """Up to v1.2.0 the keys were in <root>/config, which OneDrive uploads when the application is inside it."""
    old, new = paths.config / KEYS_FILENAME, keys_file(paths)
    if not paths.is_split or not old.is_file():
        return
    with _KEYS_LOCK:
        before = _read_keys(old)
        if before:
            atomic_write_json(new, {**before, **{k: v for k, v in _read_keys(new).items() if v}})
        elif old.stat().st_size:
            return                      # not readable right now: leave it alone
        old.unlink(missing_ok=True)


def current_model(model: str, base_url: str = "") -> str:
    """The model to ask for: a retired Google name becomes its replacement (a gateway may still use the old one)."""
    if (base_url or DEFAULT_GEMINI_BASE).rstrip("/") != DEFAULT_GEMINI_BASE:
        return model
    return RETIRED_MODELS.get(model, model)


def _default_cfg() -> Dict[str, str]:
    return {
        "default_provider": "gemini",
        "gemini_api_key": "",
        "gemini_model": GEMINI_PRESET_MODELS[0][0],
        "gemini_base_url": "",
        "openai_api_key": "",
        "openai_model": OPENAI_PRESET_MODELS[0][0],
        "openai_base_url": "",
    }


def load_raw_config(paths: Paths) -> Dict[str, str]:
    cfg = _default_cfg()
    try:
        _move_old_keys(paths)
    except OSError:                     # locked by OneDrive: read it where it is, move it next time
        cfg.update({k: v for k, v in _read_keys(paths.config / KEYS_FILENAME).items() if k in cfg})
    cfg.update({k: v for k, v in _read_keys(keys_file(paths)).items() if k in cfg})
    if cfg["default_provider"] not in ("gemini", "openai"):
        cfg["default_provider"] = "gemini"
    if not cfg["gemini_model"]:
        cfg["gemini_model"] = GEMINI_PRESET_MODELS[0][0]
    if not cfg["openai_model"]:
        cfg["openai_model"] = OPENAI_PRESET_MODELS[0][0]
    cfg["gemini_model"] = current_model(
        cfg["gemini_model"], os.environ.get("SIGN2MV_GEMINI_BASE_URL") or cfg["gemini_base_url"])
    return cfg


def resolve_api_key(paths: Paths, provider: str) -> Tuple[str, str]:
    """Return (api_key, source) where source is 'saved', 'env', or ''."""
    cfg = load_raw_config(paths)
    if provider == "gemini":
        if cfg["gemini_api_key"]:
            return cfg["gemini_api_key"], "saved"
        for var in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
            val = (os.environ.get(var) or "").strip()
            if val:
                return val, "env"
        return "", ""
    if provider == "openai":
        if cfg["openai_api_key"]:
            return cfg["openai_api_key"], "saved"
        val = (os.environ.get("OPENAI_API_KEY") or "").strip()
        if val:
            return val, "env"
        return "", ""
    return "", ""


def resolve_base_url(paths: Paths, provider: str, override: str = "") -> str:
    cfg = load_raw_config(paths)
    raw = (override or "").strip()
    if not raw:
        if provider == "gemini":
            raw = (os.environ.get("SIGN2MV_GEMINI_BASE_URL") or cfg["gemini_base_url"] or DEFAULT_GEMINI_BASE).strip()
        elif provider == "openai":
            raw = (os.environ.get("SIGN2MV_OPENAI_BASE_URL") or cfg["openai_base_url"] or DEFAULT_OPENAI_BASE).strip()
    if raw and not (raw.startswith("http://") or raw.startswith("https://")):
        raise CloudImageError("API 端點網址必須以 http:// 或 https:// 開頭", code="invalid_url", status=400)
    return raw.rstrip("/")


def mask_key(key: str) -> str:
    k = (key or "").strip()
    if not k:
        return ""
    if len(k) <= 10:
        return "••••" + k[-2:] if len(k) >= 4 else "••••"
    return f"{k[:4]}••••{k[-4:]}"


def public_config(paths: Paths) -> Dict[str, Any]:
    """Return UI-safe configuration (masked keys only, never plaintext secrets)."""
    cfg = load_raw_config(paths)
    gk, gsrc = resolve_api_key(paths, "gemini")
    ok, osrc = resolve_api_key(paths, "openai")
    return {
        "default_provider": cfg["default_provider"],
        "key_file": str(keys_file(paths)),
        "gemini": {
            "configured": bool(gk),
            "source": gsrc,
            "masked": mask_key(gk),
            "model": cfg["gemini_model"],
            "base_url": cfg["gemini_base_url"],
            "presets": [{"id": mid, "label": lbl} for mid, lbl in GEMINI_PRESET_MODELS],
        },
        "openai": {
            "configured": bool(ok),
            "source": osrc,
            "masked": mask_key(ok),
            "model": cfg["openai_model"],
            "base_url": cfg["openai_base_url"],
            "presets": [{"id": mid, "label": lbl} for mid, lbl in OPENAI_PRESET_MODELS],
        },
    }


def save_config(paths: Paths, changes: Dict[str, Any]) -> Dict[str, Any]:
    """Persist API keys / model choices atomically. Omitting a key preserves the existing value."""
    with _KEYS_LOCK:
        cfg = load_raw_config(paths)
        if "default_provider" in changes:
            prov = str(changes["default_provider"] or "").strip().lower()
            if prov not in ("gemini", "openai"):
                raise CloudImageError("不支援的雲端供應商", code="invalid_provider", status=400)
            cfg["default_provider"] = prov

        for key_field in ("gemini_api_key", "openai_api_key"):
            if key_field in changes and changes[key_field] is not None:
                val = str(changes[key_field]).strip()
                if "••••" not in val:
                    cfg[key_field] = val

        for model_field in ("gemini_model", "openai_model"):
            if model_field in changes and changes[model_field] is not None:
                val = str(changes[model_field]).strip()
                if len(val) > 120:
                    raise CloudImageError("模型名稱過長", code="invalid_model", status=400)
                if val:
                    cfg[model_field] = val

        for url_field in ("gemini_base_url", "openai_base_url"):
            if url_field in changes and changes[url_field] is not None:
                val = str(changes[url_field]).strip().rstrip("/")
                if val and not (val.startswith("http://") or val.startswith("https://")):
                    raise CloudImageError("自訂端點必須以 http:// 或 https:// 開頭", code="invalid_url", status=400)
                cfg[url_field] = val

        atomic_write_json(keys_file(paths), cfg)
    return public_config(paths)


# ------------------------------------------------------------------ Character reference photos
def refs_dir_for(project_dir: str | Path) -> Path:
    return Path(project_dir) / "refs"


def list_refs(project_dir: str | Path) -> List[Dict[str, Any]]:
    rdir = refs_dir_for(project_dir)
    if not rdir.is_dir():
        return []
    out: List[Dict[str, Any]] = []
    for p in sorted(rdir.iterdir(), key=lambda x: x.name):
        if not p.is_file() or not _SAFE_REF_NAME.match(p.name):
            continue
        st = p.stat()
        out.append({
            "name": p.name,
            "path": str(p),
            "size": int(st.st_size),
            "mtime": int(st.st_mtime),
        })
    return out[:MAX_REFS]


def ref_paths_for(project_dir: str | Path) -> List[str]:
    return [r["path"] for r in list_refs(project_dir)]


def save_ref_image(project_dir: str | Path, raw_bytes: bytes, label: str = "") -> Dict[str, Any]:
    existing = list_refs(project_dir)
    if len(existing) >= MAX_REFS:
        raise CloudImageError(f"每個專案最多放 {MAX_REFS} 張定妝照，請先刪除一張再上傳", code="refs_full", status=400)
    try:
        with Image.open(io.BytesIO(raw_bytes)) as im:
            rgb = im.convert("RGB")
            if max(rgb.size) > 1280:
                rgb.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
    except Exception as exc:  # noqa: BLE001
        raise CloudImageError(f"讀不到這張圖片：{exc}", code="invalid_image", status=400) from exc

    rdir = refs_dir_for(project_dir)
    rdir.mkdir(parents=True, exist_ok=True)
    clean_lbl = re.sub(r"[^a-zA-Z0-9_-]+", "", str(label or ""))[:16]
    tag = clean_lbl or secrets.token_hex(4)
    idx = len(existing) + 1
    fname = f"ref_{idx:02d}_{tag}.jpg"
    while (rdir / fname).exists():
        fname = f"ref_{idx:02d}_{secrets.token_hex(3)}.jpg"
    dst = rdir / fname
    tmp = dst.with_suffix(".tmp.jpg")
    rgb.save(tmp, format="JPEG", quality=92)
    atomic_replace(tmp, dst)
    return {"name": dst.name, "path": str(dst), "size": int(dst.stat().st_size), "mtime": int(dst.stat().st_mtime)}


def delete_ref_image(project_dir: str | Path, name: str) -> bool:
    if not _SAFE_REF_NAME.match(str(name or "")):
        raise CloudImageError("不正確的定妝照檔名", code="invalid_ref_name", status=400)
    target = refs_dir_for(project_dir) / name
    if not target.is_file():
        return False
    target.unlink()
    return True


# ------------------------------------------------------------------ Cloud REST generation
def _encode_ref_jpeg(path: str, max_side: int = 1024) -> Tuple[bytes, str]:
    with Image.open(path) as im:
        rgb = im.convert("RGB")
        if max(rgb.size) > max_side:
            rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=90)
        return buf.getvalue(), "image/jpeg"


# Refused for its content: only that picture is affected, a batch goes on with the next one.
_REFUSED_CODES = {"moderation_blocked", "content_policy_violation", "image_other", "image_safety", "prohibited_content",
                  "safety"}
_REFUSED_WORDS = ("safety system", "content policy", "image generation blocked", "prohibited content")
# No money left or a spending limit reached: trying again never helps.
_NO_CREDIT_CODES = {"insufficient_quota", "credit_balance_exhausted", "billing_hard_limit_reached",
                    "organization_spend_limit_exceeded", "project_spend_limit_exceeded",
                    "api_key_spend_limit_exceeded", "organization_usage_limit_exceeded"}


def _http_error_message(provider: str, code: int, body_text: str) -> CloudImageError:
    detail, codes = "", set()
    try:
        obj = json.loads(body_text)
        if isinstance(obj, list) and obj:
            obj = obj[0]
        err = obj.get("error") if isinstance(obj, dict) else None
        if isinstance(err, dict):
            detail = str(err.get("message") or err.get("status") or "")
            codes = {str(err.get(k) or "").lower() for k in ("code", "type", "status")}
            for d in err.get("details") or []:
                if isinstance(d, dict):
                    codes.add(str(d.get("reason") or "").lower())
        elif isinstance(err, str):
            detail = err
    except ValueError:
        detail = body_text[:240]
    detail = detail.strip()[:260]
    low = detail.lower()
    said = f"（{provider} 回覆 HTTP {code}：{detail}）" if detail else f"（HTTP {code}）"

    def error(text: str, kind: str, status: int = code) -> CloudImageError:
        return CloudImageError(text + said, code=kind, status=status)

    # Google answers a wrong key with HTTP 400, not 401
    if code == 401 or "api_key_invalid" in codes or "api key not valid" in low:
        return error(f"{provider} API Key 無效，請檢查有沒有貼錯、貼漏，或 Key 是否已被刪除", "auth_error", 401)
    if code == 402 or codes & _NO_CREDIT_CODES or "prepayment credits" in low:
        return error(f"{provider} 帳號沒有餘額或已達用量上限，請到 {provider} 後台儲值或調整上限；重試沒有用", "no_credit")
    if code == 403:
        return error(f"這把 {provider} API Key 沒有使用權限，請到後台檢查帳號驗證、地區或 Key 的權限", "auth_error")
    if code == 404:
        return error("找不到這個模型，可能已停用或名稱打錯，請換一個模型", "not_found")
    if code == 429:
        if re.search(r"limit: 0(?!\d|\.)", low):
            return error(f"你目前的 {provider} 方案沒有這個模型的額度，可能要先在後台開啟付費", "no_credit")
        return error(f"{provider} 請求太頻繁，或目前的額度已用完，請等一下再試；一直出現就到後台看額度", "rate_limit")
    if code == 400:
        if codes & _REFUSED_CODES or any(w in low for w in _REFUSED_WORDS):
            return error(f"{provider} 的內容審查沒有通過，請修改這張的描述", "refused")
        return error(f"{provider} 不接受這個請求的設定", "bad_request")
    return error(f"{provider} 伺服器暫時有問題，請晚點再試", "server_error")


def _retry_wait(exc: urllib.error.HTTPError, attempt: int) -> float:
    try:
        asked = float((exc.headers or {}).get("Retry-After") or 0)
    except (TypeError, ValueError):
        asked = 0.0
    return min(30.0, max(asked, 1.5 * (attempt + 1)))


def _request_with_retry(req_fn, *, provider: str, timeout_s: float = GENERATE_TIMEOUT_S, retries: int = 2,
                        paid: bool = False) -> bytes:
    """paid: the request costs money. It is sent again only when the service said it did not do it, or it was
    never sent; after a timeout or a broken connection the picture may have been drawn (and charged) already."""
    for attempt in range(retries + 1):
        last = attempt >= retries
        try:
            with urllib.request.urlopen(req_fn(), timeout=timeout_s) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read().decode("utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                body = ""
            err = _http_error_message(provider, exc.code, body)
            again = err.code == "rate_limit" or exc.code in (500, 502, 503) or (exc.code == 504 and not paid)
            if not again or last:
                raise err from exc
            wait = _retry_wait(exc, attempt)
        except urllib.error.URLError as exc:          # not connected: nothing was sent
            if last:
                raise CloudImageError(f"無法連線到 {provider}，請檢查網路或自訂端點（{exc.reason}）",
                                      code="network_error") from exc
            wait = 1.5 * (attempt + 1)
        except (OSError, http.client.HTTPException) as exc:   # sent, but no (whole) answer
            if paid:
                what = f"等了 {int(timeout_s)} 秒沒有回應" if isinstance(exc, TimeoutError) else "回應到一半斷線"
                raise CloudImageError(f"{provider} {what}。為了避免重複收費，沒有自動重送；"
                                      f"這一張可能已經計費，請到 {provider} 後台確認用量", code="no_answer") from exc
            if last:
                raise CloudImageError(f"{provider} 沒有回應（{type(exc).__name__}）", code="network_error") from exc
            wait = 1.5 * (attempt + 1)
        time.sleep(wait)
    raise AssertionError("unreachable")


def _fit_target_image(raw_bytes: bytes, size: Tuple[int, int] = (1920, 1080)) -> Image.Image:
    with Image.open(io.BytesIO(raw_bytes)) as im:
        rgb = im.convert("RGB")
        if rgb.size != size:
            rgb = ImageOps.fit(rgb, size, method=Image.Resampling.LANCZOS)
        return rgb


def enrich_prompt(prompt: str, *, has_refs: bool = False, include_safe_zone: bool = True) -> str:
    txt = str(prompt or "").strip()
    if has_refs:
        txt = REF_CONSISTENCY_PREFIX + txt
    if include_safe_zone and "bottom 18%" not in txt.lower():
        txt = f"{txt}. {SAFE_ZONE_SUFFIX}"
    return txt


_CASTING_ROLES = {
    "female": (
        "solo studio casting portrait of an East Asian young woman in her mid-20s, "
        "clear natural front-to-three-quarter view of her face and shoulders, calm expressive eyes, "
        "natural realistic skin texture, timeless clean wardrobe"
    ),
    "male": (
        "solo studio casting portrait of an East Asian young man in his mid-20s, "
        "clear natural front-to-three-quarter view of his face and shoulders, steady gentle eyes, "
        "natural realistic skin texture, understated clean wardrobe"
    ),
    "couple": (
        "studio casting portrait of an East Asian young couple (one young man and one young woman) "
        "standing side by side, both faces clearly visible in front-to-three-quarter view, "
        "calm understated expressions, coordinated timeless wardrobe"
    ),
    "custom": (
        "studio character reference portrait, clear front-to-three-quarter view, "
        "head and shoulders well framed"
    ),
}

_CASTING_STYLES = {
    "cinema_real": (
        "cinematic 35mm movie still casting portrait, soft natural key light, realistic shallow depth of field, "
        "subtle film grain, plain uncluttered dark-neutral studio backdrop"
    ),
    "cinema_film": (
        "Taiwanese nostalgic 35mm film casting portrait, warm soft tungsten key light, poetic understated tone, "
        "plain uncluttered neutral studio backdrop"
    ),
    "cinema_ancient": (
        "classical Chinese historical drama casting portrait, refined traditional hanfu attire and period hairstyle, "
        "soft warm lantern key light, plain uncluttered misty backdrop"
    ),
    "anime": (
        "soft watercolor anime character reference portrait, clean lines, gentle colors, "
        "clear facial features, plain uncluttered neutral background"
    ),
}


def build_casting_prompt(role: str = "female", look_style: str = "cinema_real", desc: str = "") -> str:
    """Build a clean, plain-backdrop 1:1 studio casting portrait prompt for character consistency."""
    r_key = str(role or "female").strip().lower()
    s_key = str(look_style or "cinema_real").strip().lower()
    base = _CASTING_ROLES.get(r_key, _CASTING_ROLES["female"])
    style = _CASTING_STYLES.get(s_key, _CASTING_STYLES["cinema_real"])
    extra = str(desc or "").strip()
    parts = [base, style]
    if extra:
        parts.append(f"Additional character details: {extra}")
    parts.append("Centered head-and-shoulders reference photo, no text, no labels, no borders, no watermark.")
    return ". ".join(parts)


def generate_gemini(
    *,
    api_key: str,
    model: str,
    prompt: str,
    ref_images: Sequence[str] = (),
    base_url: str = DEFAULT_GEMINI_BASE,
    size: Tuple[int, int] = (1920, 1080),
    aspect_ratio: str = "16:9",
    include_safe_zone: bool = True,
    timeout_s: float = GENERATE_TIMEOUT_S,
) -> Image.Image:
    if not api_key:
        raise CloudImageError("尚未設定 Gemini API Key", code="missing_key", status=401)
    valid_refs = [p for p in ref_images if p and os.path.isfile(p)][:MAX_REFS]
    parts: List[Dict[str, Any]] = []
    for rp in valid_refs:
        raw, mime = _encode_ref_jpeg(rp)
        parts.append({"inline_data": {"mime_type": mime, "data": base64.b64encode(raw).decode("ascii")}})
    parts.append({"text": enrich_prompt(prompt, has_refs=bool(valid_refs), include_safe_zone=include_safe_zone)})

    payload = json.dumps({
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "responseModalities": ["IMAGE"],
            "imageConfig": {"aspectRatio": aspect_ratio},
        },
    }).encode("utf-8")
    url = f"{base_url.rstrip('/')}/v1beta/models/{current_model(model, base_url)}:generateContent"

    def _mk():
        return urllib.request.Request(
            url,
            data=payload,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
                "User-Agent": "SIGN2MV",
            },
        )

    raw_resp = _request_with_retry(_mk, provider="Gemini", timeout_s=timeout_s, paid=True)
    try:
        data = json.loads(raw_resp.decode("utf-8"))
    except ValueError as exc:
        raise CloudImageError("Gemini 回傳的 JSON 格式異常", code="bad_response") from exc

    candidates = data.get("candidates") or []
    for cand in candidates:
        content = cand.get("content") or {}
        for part in content.get("parts") or []:
            inline = part.get("inlineData") or part.get("inline_data")
            if isinstance(inline, dict) and inline.get("data"):
                img_bytes = base64.b64decode(inline["data"])
                return _fit_target_image(img_bytes, size)

    block = (data.get("promptFeedback") or {}).get("blockReason") or ""
    finish = (candidates[0].get("finishReason") if candidates else "") or ""
    reason = block or finish or "回應未包含圖片資料"
    if any(w in reason.upper() for w in ("SAFETY", "PROHIBITED", "BLOCKLIST", "RECITATION", "SPII", "IMAGE_OTHER")):
        raise CloudImageError(f"Gemini 的內容審查沒有通過，請修改這張的描述（{reason}）", code="refused", status=400)
    raise CloudImageError(f"Gemini 這次沒有畫出圖片，可以再試一次（{reason}）", code="no_image", status=502)


def _build_multipart(fields: Sequence[Tuple[str, str]], files: Sequence[Tuple[str, str, str, bytes]]) -> Tuple[bytes, str]:
    boundary = f"----SIGN2MV{secrets.token_hex(12)}"
    out = bytearray()
    for name, value in fields:
        out.extend(f"--{boundary}\r\n".encode("ascii"))
        out.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        out.extend(value.encode("utf-8"))
        out.extend(b"\r\n")
    for field_name, filename, mime, content in files:
        out.extend(f"--{boundary}\r\n".encode("ascii"))
        out.extend(
            f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
            f"Content-Type: {mime}\r\n\r\n".encode("utf-8")
        )
        out.extend(content)
        out.extend(b"\r\n")
    out.extend(f"--{boundary}--\r\n".encode("ascii"))
    return bytes(out), f"multipart/form-data; boundary={boundary}"


def generate_openai(
    *,
    api_key: str,
    model: str,
    prompt: str,
    ref_images: Sequence[str] = (),
    base_url: str = DEFAULT_OPENAI_BASE,
    quality: str = "medium",
    size: Tuple[int, int] = (1920, 1080),
    aspect_ratio: str = "16:9",
    include_safe_zone: bool = True,
    timeout_s: float = GENERATE_TIMEOUT_S,
) -> Image.Image:
    if not api_key:
        raise CloudImageError("尚未設定 OpenAI API Key", code="missing_key", status=401)
    valid_refs = [p for p in ref_images if p and os.path.isfile(p)][:MAX_REFS]
    full_prompt = enrich_prompt(prompt, has_refs=bool(valid_refs), include_safe_zone=include_safe_zone)
    base = base_url.rstrip("/")
    req_size = "1024x1024" if aspect_ratio == "1:1" else "1536x1024"

    if valid_refs:
        file_parts: List[Tuple[str, str, str, bytes]] = []
        for idx, rp in enumerate(valid_refs, 1):
            raw, mime = _encode_ref_jpeg(rp)
            file_parts.append(("image[]", f"ref_{idx:02d}.jpg", mime, raw))
        body, ctype = _build_multipart(
            [
                ("model", model),
                ("prompt", full_prompt),
                ("size", req_size),
                ("quality", quality),
            ],
            file_parts,
        )
        url = f"{base}/images/edits"
    else:
        body = json.dumps({
            "model": model,
            "prompt": full_prompt,
            "size": req_size,
            "quality": quality,
            "output_format": "png",
            "n": 1,
        }).encode("utf-8")
        ctype = "application/json"
        url = f"{base}/images/generations"

    def _mk():
        return urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers={
                "Content-Type": ctype,
                "Authorization": f"Bearer {api_key}",
                "User-Agent": "SIGN2MV",
            },
        )

    raw_resp = _request_with_retry(_mk, provider="OpenAI", timeout_s=timeout_s, paid=True)
    try:
        data = json.loads(raw_resp.decode("utf-8"))
    except ValueError as exc:
        raise CloudImageError("OpenAI 回傳的 JSON 格式異常", code="bad_response") from exc

    items = data.get("data") or []
    if not items or not isinstance(items[0], dict):
        raise CloudImageError("OpenAI 回應未包含圖片資料", code="no_image")
    first = items[0]
    if first.get("b64_json"):
        return _fit_target_image(base64.b64decode(first["b64_json"]), size)
    if first.get("url"):
        img_url = str(first["url"])
        img_bytes = _request_with_retry(
            lambda: urllib.request.Request(img_url, headers={"User-Agent": "SIGN2MV"}),
            provider="OpenAI",
            timeout_s=timeout_s,
            retries=1,
        )
        return _fit_target_image(img_bytes, size)
    raise CloudImageError("OpenAI 回應缺少圖片內容（b64_json/url）", code="no_image")


def generate_image(
    *,
    provider: str,
    api_key: str,
    model: str,
    prompt: str,
    ref_images: Sequence[str] = (),
    base_url: str = "",
    quality: str = "medium",
    size: Tuple[int, int] = (1920, 1080),
    aspect_ratio: str = "16:9",
    include_safe_zone: bool = True,
    timeout_s: float = GENERATE_TIMEOUT_S,
) -> Image.Image:
    prov = (provider or "gemini").strip().lower()
    if prov == "gemini":
        return generate_gemini(
            api_key=api_key,
            model=model or GEMINI_PRESET_MODELS[0][0],
            prompt=prompt,
            ref_images=ref_images,
            base_url=base_url or DEFAULT_GEMINI_BASE,
            size=size,
            aspect_ratio=aspect_ratio,
            include_safe_zone=include_safe_zone,
            timeout_s=timeout_s,
        )
    if prov == "openai":
        return generate_openai(
            api_key=api_key,
            model=model or OPENAI_PRESET_MODELS[0][0],
            prompt=prompt,
            ref_images=ref_images,
            base_url=base_url or DEFAULT_OPENAI_BASE,
            quality=quality,
            size=size,
            aspect_ratio=aspect_ratio,
            include_safe_zone=include_safe_zone,
            timeout_s=timeout_s,
        )
    raise CloudImageError(f"不支援的雲端供應商：{provider}", code="invalid_provider", status=400)


def test_connection(
    paths: Paths,
    *,
    provider: str,
    model: str = "",
    base_url: str = "",
    api_key_override: str = "",
) -> Dict[str, Any]:
    """Zero-cost connectivity & API key check against the provider's model metadata endpoint."""
    prov = (provider or "gemini").strip().lower()
    cfg = load_raw_config(paths)
    key = (api_key_override or "").strip()
    if not key or "••••" in key:
        key, _ = resolve_api_key(paths, prov)
    if not key:
        raise CloudImageError(f"尚未填入 {prov.upper()} API Key", code="missing_key", status=401)
    burl = resolve_base_url(paths, prov, base_url)

    if prov == "gemini":
        mdl = current_model((model or cfg["gemini_model"]).strip(), burl)
        url = f"{burl}/v1beta/models/{mdl}"
        raw = _request_with_retry(
            lambda: urllib.request.Request(url, headers={"x-goog-api-key": key, "User-Agent": "SIGN2MV"}),
            provider="Gemini",
            timeout_s=20.0,
            retries=0,
        )
        info = json.loads(raw.decode("utf-8", errors="replace") or "{}")
        return {"ok": True, "provider": "gemini", "model": mdl, "display_name": str(info.get("displayName") or mdl)}

    if prov == "openai":
        mdl = (model or cfg["openai_model"] or OPENAI_PRESET_MODELS[0][0]).strip()
        url = f"{burl}/models"
        _request_with_retry(
            lambda: urllib.request.Request(url, headers={"Authorization": f"Bearer {key}", "User-Agent": "SIGN2MV"}),
            provider="OpenAI",
            timeout_s=20.0,
            retries=0,
        )
        return {"ok": True, "provider": "openai", "model": mdl, "display_name": mdl}

    raise CloudImageError(f"不支援的雲端供應商：{provider}", code="invalid_provider", status=400)
