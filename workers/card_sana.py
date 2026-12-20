"""AI picture cards: an image model (FLUX.2 klein 4B; Sana at first, hence the names) draws the cards of a song
from their prompts.

Input (stdin, one JSON document):
  items     [{"slot": ..., "prompt": ..., "seed": int, "out": path of the PNG to write,
               "negative": what this picture must not show (by how many people the card has)}, ...]
  negative  what the pictures must not show, for an item that says nothing of its own
  width, height, steps, guidance   how the model draws (1280x720)
  size      [w, h] of the card that is written (1920x1080)
  pkgs      folder of the libraries (runtime/sana/pkgs); installed there on first use
  lock      the libraries' lock file (installer/requirements/sana.lock.txt)
  repo, revision   the model on Hugging Face; downloaded on first use into HF_HOME (models/sana)
  fake      true: no model, flat pictures (the tests, and a computer without a graphics card)

Every finished card is written as <out>.part and then renamed, so the server can pick the cards up one
by one while the job runs. Result: {"drawn": n, "seconds": [...]}.

The model is not quantized: its three parts go to the graphics card one after the other
(enable_model_cpu_offload), which keeps the peak near 5 GB and was the fastest way that fits 8 GB
(4-bit: 6.4 GB, 8-bit: over 8 GB and half the speed; measured 2026-11-16 on an RTX 4060 Laptop).
"""
from __future__ import annotations

import hashlib
import inspect
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from protocol import Heartbeat, fail, log, progress, read_input, result

sys.stdout = sys.stderr          # libraries print progress bars and notes; the server reads only protocol lines

LIBS = ("diffusers", "transformers", "accelerate")


def lock_mark(pkgs: Path, lock: Path) -> Path:
    """The file that says the libraries of this lock file are in place."""
    digest = hashlib.sha256(lock.read_bytes()).hexdigest()[:16]
    return pkgs / f".installed-{digest}"


def ensure_libs(pkgs: Path, lock: Path) -> None:
    mark = lock_mark(pkgs, lock)
    if mark.exists():
        return
    pkgs.mkdir(parents=True, exist_ok=True)
    cmd = ["uv", "pip", "install", "--python", sys.executable, "--target", str(pkgs), "--no-deps",
           "-r", str(lock)]
    with Heartbeat(2, "install", "安裝 AI 繪圖需要的程式庫（約 0.3 GB，只有第一次）"):
        done = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                              encoding="utf-8", errors="replace")
    if done.returncode != 0:
        print(done.stdout, file=sys.stderr)
        fail("sana_install_failed", (done.stdout or "")[-600:])
    for old in pkgs.glob(".installed-*"):
        old.unlink()
    mark.write_text("ok", encoding="utf-8")


def model_dir(repo: str, revision: str):
    """The folder of the model: what is on the disk (no network asked), else downloaded."""
    from diffusers import Flux2KleinPipeline
    try:
        path = Flux2KleinPipeline.download(repo, revision=revision or None, local_files_only=True)
    except Exception as exc:  # noqa: BLE001 - not there yet (or not all of it)
        log(f"model not on the disk yet: {type(exc).__name__}: {str(exc)[:200]}")
        with Heartbeat(5, "download", "下載 AI 繪圖模型（約 15 GB，只有第一次；中斷了再按一次會接著下載）"):
            path = Flux2KleinPipeline.download(repo, revision=revision or None)
    real_files(Path(path))
    return path


def real_files(snapshot: Path) -> int:
    """Hugging Face links the files of a snapshot to hub/.../blobs where Windows allows links (developer
    mode). OneDrive cannot sync links, so put the real file in the link's place: the layout Hugging Face
    itself uses where links are not allowed. A blob that two links share is copied for the second one.
    Returns how many links were replaced."""
    groups: dict[Path, list[Path]] = {}
    for link in sorted(p for p in snapshot.rglob("*") if p.is_symlink()):
        blob = Path(os.path.realpath(link))
        if blob.is_file():                # a broken link is left: Hugging Face downloads it again
            groups.setdefault(blob, []).append(link)
    done = 0
    for blob, links in groups.items():
        for i, link in enumerate(links):
            part = link.with_name(link.name + ".part")
            if i < len(links) - 1:
                shutil.copyfile(blob, part)
            else:
                os.replace(blob, part)        # same drive: a move, no extra space
            os.unlink(link)
            os.replace(part, link)
            done += 1
    if done:
        log(f"replaced {done} links with the real files (OneDrive cannot sync links)")
    return done


def fake_card(item: dict, size: tuple) -> None:
    """A flat picture that says which card it is: for the tests."""
    from PIL import Image, ImageDraw
    h = int(hashlib.sha256(f"{item['prompt']}|{item['seed']}".encode("utf-8")).hexdigest()[:6], 16)
    img = Image.new("RGB", size, (60 + h % 120, 60 + (h >> 8) % 120, 60 + (h >> 16) % 120))
    pen = ImageDraw.Draw(img)
    pen.rectangle((80, 80, size[0] - 80, size[1] - 80), outline=(255, 255, 255), width=6)
    n_refs = len(item.get("ref_images") or [])
    pen.text((120, 120), f"{item['slot']}  seed {item['seed']}  refs {n_refs}", fill=(255, 255, 255))
    save(img, item["out"])


def _load_ref_images(paths, max_side: int = 768):
    """Load up to 2 character reference images resized for 8 GB VRAM FLUX.2 klein conditioning."""
    from PIL import Image
    loaded = []
    for rp in (paths or [])[:2]:
        if not rp or not os.path.isfile(rp):
            continue
        try:
            with Image.open(rp) as im:
                rgb = im.convert("RGB")
                if max(rgb.size) > max_side:
                    rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
                loaded.append(rgb)
        except OSError:
            continue
    return loaded


def save(img, out: str) -> None:
    part = out + ".part"
    os.makedirs(os.path.dirname(out), exist_ok=True)
    img.save(part, format="PNG", compress_level=1)
    os.replace(part, out)


def main() -> None:
    job = read_input()
    items = [i for i in job.get("items") or [] if i.get("prompt") and i.get("out")]
    if not items:
        fail("sana_nothing_to_draw", "no cards")
    size = tuple(int(v) for v in (job.get("size") or (1920, 1080)))[:2]
    n = len(items)
    seconds = []
    if job.get("fake"):
        for i, item in enumerate(items, 1):
            time.sleep(float(job.get("fake_wait") or 0))
            fake_card(item, size)
            seconds.append(0.0)
            progress(100 * i / n, "draw", f"{i}/{n}")
        result({"drawn": n, "seconds": seconds})
        return

    pkgs, lock = Path(job["pkgs"]), Path(job["lock"])
    ensure_libs(pkgs, lock)
    sys.path.insert(0, str(pkgs))
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    progress(4, "load", "載入 AI 繪圖模型…")
    try:
        import torch
    except Exception as exc:  # noqa: BLE001
        fail("sana_no_torch", f"{type(exc).__name__}: {exc}")
    if not torch.cuda.is_available():
        fail("sana_no_gpu", "AI 繪圖需要 NVIDIA 顯示卡")
    try:
        path = model_dir(str(job["repo"]), str(job.get("revision") or ""))
        with Heartbeat(6, "load", "載入 AI 繪圖模型…"):
            # [2026-11-18] FLUX.2 klein 4B (Sana, the first painter, was taken out: app/api_mv.py says why). Its
            # 4B transformer and its 4B text encoder do not fit an 8 GB card as they are, so both are loaded in
            # 4 bits; with the parts taking turns on the card (offload) a picture takes 8.9 s and 6.0 GB, with all
            # of it on the card 13.9 s and 7.1 GB.
            from diffusers import Flux2KleinPipeline
            from diffusers.quantizers import PipelineQuantizationConfig
            quant = PipelineQuantizationConfig(
                quant_backend="bitsandbytes_4bit",
                quant_kwargs={"load_in_4bit": True, "bnb_4bit_quant_type": "nf4", "bnb_4bit_compute_dtype": torch.bfloat16},
                components_to_quantize=["transformer", "text_encoder"])
            pipe = Flux2KleinPipeline.from_pretrained(path, torch_dtype=torch.bfloat16, quantization_config=quant)
            pipe.enable_model_cpu_offload()
    except Exception as exc:  # noqa: BLE001
        fail("sana_load_failed", f"{type(exc).__name__}: {str(exc)[:500]}")

    from PIL import Image
    width, height = int(job.get("width") or 1280), int(job.get("height") or 720)
    steps, guidance = int(job.get("steps") or 4), float(job.get("guidance") or 1.0)
    supports_image_cond = "image" in inspect.signature(pipe.__call__).parameters
    for i, item in enumerate(items, 1):
        t0 = time.time()
        progress(8 + 92 * (i - 1) / n, "draw", f"{i}/{n}")
        ref_imgs = _load_ref_images(item.get("ref_images")) if supports_image_cond else []
        try:
            gen = torch.Generator(device="cpu").manual_seed(int(item.get("seed") or 0))
            # klein is distilled: it has no second guidance, so there is no negative prompt to give it
            kwargs = dict(prompt=str(item["prompt"]), width=width, height=height,
                          num_inference_steps=steps, guidance_scale=guidance, generator=gen)
            if ref_imgs:
                try:
                    img = pipe(image=ref_imgs, **kwargs).images[0]
                except Exception as ref_exc:  # noqa: BLE001
                    log(f"card {item.get('slot')}: reference conditioning fallback to text-only ({type(ref_exc).__name__}: {str(ref_exc)[:160]})")
                    if torch.cuda.is_available():
                        torch.cuda.empty_cache()
                    gen = torch.Generator(device="cpu").manual_seed(int(item.get("seed") or 0))
                    kwargs["generator"] = gen
                    img = pipe(**kwargs).images[0]
            else:
                img = pipe(**kwargs).images[0]
        except Exception as exc:  # noqa: BLE001
            fail("sana_draw_failed", f"{item.get('slot')}: {type(exc).__name__}: {str(exc)[:400]}")
        if img.size != size:
            img = img.convert("RGB").resize(size, Image.LANCZOS)
        save(img, item["out"])
        seconds.append(round(time.time() - t0, 1))
        log(f"card {item.get('slot')} (refs={len(ref_imgs)}): {seconds[-1]} s")
        progress(8 + 92 * i / n, "draw", f"{i}/{n}")
    result({"drawn": n, "seconds": seconds,
            "peak_mb": round(torch.cuda.max_memory_allocated() / 2 ** 20)})


if __name__ == "__main__":
    main()
