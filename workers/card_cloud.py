"""Cloud AI picture cards worker (Route A: BYOK Gemini Nano Banana / OpenAI GPT-Image).

Runs inside the lightweight `server` environment on the `cpu` lane so cloud API calls never
block local NVIDIA GPU rendering, Whisper alignment, or Applio voice conversion.

Input (stdin JSON):
  provider   "gemini" | "openai"
  model      model identifier
  base_url   optional custom REST base URL
  quality    "medium" | "high" (OpenAI)
  size       [1920, 1080]
  items      [{"slot": ..., "prompt": ..., "out": ..., "ref_images": [...]}, ...]

API keys are read directly from api_keys.json (or env vars) by this worker so secrets
never appear in job records or command lines.

A picture the service refuses is left out and reported in result["failed"]; the others are still drawn. Anything
that would go wrong for every picture (key, credit, model, no answer) stops the batch at once.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

CODE_ROOT = Path(__file__).resolve().parent.parent
ROOT = Path(os.environ.get("SIGN2MV_ROOT") or CODE_ROOT)
for _p in (str(CODE_ROOT), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from protocol import fail, log, progress, read_input, result  # noqa: E402
from app.paths import get_paths  # noqa: E402
from app.mvstudio import cloud_image  # noqa: E402

sys.stdout = sys.stderr


def save(img, out: str) -> None:
    part = out + ".part"
    os.makedirs(os.path.dirname(out), exist_ok=True)
    img.save(part, format="PNG", compress_level=1)
    os.replace(part, out)


def main() -> None:
    job = read_input()
    items = [i for i in job.get("items") or [] if i.get("prompt") and i.get("out")]
    if not items:
        fail("cloud_nothing_to_draw", "沒有需要繪製的分鏡項目")

    paths = get_paths()
    provider = str(job.get("provider") or "gemini").strip().lower()
    cfg = cloud_image.load_raw_config(paths)
    api_key, _src = cloud_image.resolve_api_key(paths, provider)
    if not api_key:
        fail("cloud_missing_key", f"尚未設定 {provider.upper()} API Key")

    model = str(job.get("model") or cfg.get(f"{provider}_model") or "").strip()
    base_url = cloud_image.resolve_base_url(paths, provider, str(job.get("base_url") or ""))
    quality = str(job.get("quality") or "medium").strip().lower()
    if quality not in ("low", "medium", "high"):
        quality = "medium"
    size = tuple(int(v) for v in (job.get("size") or (1920, 1080)))[:2]

    n = len(items)
    seconds: list[float] = []
    failed: list[dict] = []
    for idx, item in enumerate(items, 1):
        t0 = time.time()
        progress(5 + 95 * (idx - 1) / n, "draw", f"{idx}/{n}")
        refs = item.get("ref_images") or []
        try:
            img = cloud_image.generate_image(
                provider=provider,
                api_key=api_key,
                model=model,
                prompt=str(item["prompt"]),
                ref_images=refs,
                base_url=base_url,
                quality=quality,
                size=size,
            )
        except cloud_image.CloudImageError as exc:
            if exc.code in ("refused", "no_image"):
                failed.append({"slot": str(item.get("slot") or ""), "message": str(exc)[:300]})
                log(f"cloud[{provider}/{model}] {item.get('slot')}: {exc}")
                progress(5 + 95 * idx / n, "draw", f"{idx}/{n}")
                continue
            fail(f"cloud_{exc.code}", str(exc))
        except Exception as exc:  # noqa: BLE001
            fail("cloud_draw_failed", f"{item.get('slot')}: {type(exc).__name__}: {str(exc)[:300]}")
        save(img, str(item["out"]))
        elapsed = round(time.time() - t0, 1)
        seconds.append(elapsed)
        log(f"cloud[{provider}/{model}] {item.get('slot')} (refs={len(refs)}): {elapsed} s")
        progress(5 + 95 * idx / n, "draw", f"{idx}/{n}")

    result({"drawn": n - len(failed), "failed": failed, "provider": provider, "model": model, "seconds": seconds})


if __name__ == "__main__":
    main()
