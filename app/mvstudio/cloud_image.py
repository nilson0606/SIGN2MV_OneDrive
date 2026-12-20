"""BYOK Cloud Image Generation client (Route A) and shared character-reference store for SIGN2MV.

Supports:
  - Google Gemini native image generation (Nano Banana 2 / Nano Banana Pro / 2.5 Flash Image)
    via REST `:generateContent` with multi-reference `inline_data` character conditioning.
  - OpenAI Images API (GPT-Image 2.6 Flare / Sunburst / OpenAI-compatible gateways)
    via REST `/images/generations` and `/images/edits` with multi-reference `multipart/form-data`.

Uses only the Python standard library (`urllib.request`) + Pillow so it runs directly inside
SIGN2MV's lightweight `server` environment with zero extra packages.
API keys live exclusively in `<root>/config/api_keys.json` (never written into project.json,
never returned in plaintext after saving, never committed to git).
"""
from __future__ import annotations

import base64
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

KEYS_FILENAME = "api_keys.json"
MAX_REFS = 3
DEFAULT_GEMINI_BASE = "https://generativelanguage.googleapis.com"
DEFAULT_OPENAI_BASE = "https://api.openai.com/v1"

GEMINI_PRESET_MODELS: Tuple[Tuple[str, str], ...] = (
    ("gemini-3.1-flash-image-preview", "Gemini Nano Banana 2 (Fast · Multi-Ref · Recommended)"),
    ("gemini-3-pro-image-preview", "Gemini Nano Banana Pro (Studio Quality · Multi-Ref)"),
    ("gemini-2.5-flash-image", "Gemini 2.5 Flash Image (Classic Nano Banana)"),
)

OPENAI_PRESET_MODELS: Tuple[Tuple[str, str], ...] = (
    ("gpt-image-2.6-flare", "OpenAI GPT-Image 2.6 Flare (Fast · High Quality)"),
    ("gpt-image-2.6-sunburst", "OpenAI GPT-Image 2.6 Sunburst (Flagship Precision)"),
    ("gpt-image-2", "OpenAI GPT-Image 2 (Auto Latest)"),
)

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

_KEYS_LOCK = threading.Lock()
_SAFE_REF_NAME = re.compile(r"^ref_[a-zA-Z0-9_-]{1,40}\.(?:jpg|jpeg|png)$")


class CloudImageError(RuntimeError):
    """User-facing cloud image API error with concise diagnostic code."""

    def __init__(self, message: str, code: str = "cloud_error", status: int = 0):
        super().__init__(message)
        self.code = code
        self.status = status


# ------------------------------------------------------------------ API key storage
def keys_file(paths: Paths) -> Path:
    return paths.config / KEYS_FILENAME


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
    fp = keys_file(paths)
    try:
        stored = json.loads(fp.read_text(encoding="utf-8"))
        if isinstance(stored, dict):
            for k in cfg:
                if isinstance(stored.get(k), str):
                    cfg[k] = stored[k].strip()
    except (OSError, ValueError):
        pass
    if cfg["default_provider"] not in ("gemini", "openai"):
        cfg["default_provider"] = "gemini"
    if not cfg["gemini_model"]:
        cfg["gemini_model"] = GEMINI_PRESET_MODELS[0][0]
    if not cfg["openai_model"]:
        cfg["openai_model"] = OPENAI_PRESET_MODELS[0][0]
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

        fp = keys_file(paths)
        fp.parent.mkdir(parents=True, exist_ok=True)
        tmp = fp.with_name(fp.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, fp)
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
    os.replace(tmp, dst)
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


def _http_error_message(provider: str, code: int, body_text: str) -> CloudImageError:
    detail = ""
    try:
        obj = json.loads(body_text)
        err = obj.get("error")
        if isinstance(err, dict):
            detail = str(err.get("message") or err.get("status") or "")
        elif isinstance(err, str):
            detail = err
    except ValueError:
        detail = body_text[:240]
    detail = detail.strip()[:260]
    if code in (401, 403):
        return CloudImageError(f"{provider} API Key 無效或權限不足（HTTP {code}）：{detail}", code="auth_error", status=code)
    if code == 404:
        return CloudImageError(f"找不到指定的模型或端點（HTTP 404）：{detail}", code="not_found", status=code)
    if code == 429:
        return CloudImageError(f"{provider} API 額度不足或觸發限流（HTTP 429）：{detail}", code="rate_limit", status=code)
    if code == 400:
        return CloudImageError(f"{provider} 請求參數或內容被拒（HTTP 400）：{detail}", code="bad_request", status=code)
    return CloudImageError(f"{provider} 伺服器錯誤（HTTP {code}）：{detail}", code="server_error", status=code)


def _request_with_retry(req_fn, *, provider: str, timeout_s: float = 120.0, retries: int = 2) -> bytes:
    last_exc: Optional[Exception] = None
    for attempt in range(retries + 1):
        req = req_fn()
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", errors="replace")
            except Exception:
                pass
            err = _http_error_message(provider, exc.code, body)
            if exc.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(1.5 * (attempt + 1))
                last_exc = err
                continue
            raise err from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_exc = CloudImageError(f"無法連線到 {provider} API：{exc}", code="network_error")
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise last_exc from exc
    assert last_exc is not None
    raise last_exc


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
    timeout_s: float = 120.0,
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
    url = f"{base_url.rstrip('/')}/v1beta/models/{model}:generateContent"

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

    raw_resp = _request_with_retry(_mk, provider="Gemini", timeout_s=timeout_s)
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
    raise CloudImageError(f"Gemini 未產生圖片（{reason}）", code="no_image")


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
    timeout_s: float = 120.0,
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

    raw_resp = _request_with_retry(_mk, provider="OpenAI", timeout_s=timeout_s)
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
    timeout_s: float = 120.0,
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
        mdl = (model or cfg["gemini_model"] or GEMINI_PRESET_MODELS[0][0]).strip()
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
