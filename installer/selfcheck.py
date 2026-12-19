"""Engine environment self-check. Prints one JSON line (last line of stdout)."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.paths import Paths  # noqa: E402
from workers.common import add_torch_dll_dir  # noqa: E402


def main() -> None:
    out: dict = {"checks": {}}
    c = out["checks"]
    try:
        import torch
        out["torch"] = torch.__version__
        out["cuda"] = bool(torch.cuda.is_available())
        if out["cuda"]:
            out["gpu_name"] = torch.cuda.get_device_name(0)
            x = torch.randn(512, 512, device="cuda")
            float((x @ x).sum())
            out["gpu_mem_gb"] = round(torch.cuda.get_device_properties(0).total_memory / 2**30, 1)
        c["torch"] = True
    except Exception as exc:  # noqa: BLE001
        c["torch"] = False
        out["torch_error"] = str(exc)[:300]
    for mod in ("demucs", "audio_separator", "faster_whisper", "soundfile", "librosa", "yt_dlp", "PIL",
                "pretty_midi", "tinysoundfont"):
        try:
            __import__(mod)
            c[mod] = True
        except Exception:  # noqa: BLE001
            c[mod] = False
    try:
        add_torch_dll_dir()
        import ctranslate2
        n = ctranslate2.get_cuda_device_count()
        out["whisper_gpu"] = n > 0
        c["whisper"] = True
    except Exception as exc:  # noqa: BLE001
        c["whisper"] = False
        out["whisper_error"] = str(exc)[:300]
    try:
        import logging
        logging.getLogger().setLevel(logging.ERROR)
        from basic_pitch.inference import predict  # noqa: F401
        import onnxruntime  # noqa: F401
        c["basic_pitch"] = True
    except Exception:  # noqa: BLE001
        c["basic_pitch"] = False
    ffmpeg = shutil.which("ffmpeg")
    try:
        res = subprocess.run([ffmpeg or "ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=60)
        c["ffmpeg_rubberband"] = "rubberband" in res.stdout
        enc = subprocess.run([ffmpeg or "ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=60)
        out["nvenc_listed"] = "h264_nvenc" in enc.stdout
    except Exception:  # noqa: BLE001
        c["ffmpeg_rubberband"] = False
    paths = Paths(ROOT)
    models = paths.models
    out["local_root"] = str(paths.local_root)
    out["split_onedrive"] = paths.is_split
    try:
        import moderngl
        gl_ctx = moderngl.create_standalone_context(require=330)
        out["opengl_renderer"] = str(gl_ctx.info.get("GL_RENDERER", ""))
        gl_ctx.release()
        out["gpu_mv_render"] = True
    except Exception:  # noqa: BLE001
        out["gpu_mv_render"] = False
    try:
        import mediapipe  # noqa: F401
        out["mediapipe_ok"] = True
    except Exception:  # noqa: BLE001
        out["mediapipe_ok"] = False
    out["cinema_depth_model"] = (models / "depth/depth-v2.onnx").is_file()
    out["cinema_face_model"] = (models / "face/face_landmarker.task").is_file()
    c["models"] = all((models / p).exists() for p in (
        "torch/hub/checkpoints/955717e8-8726e21a.th",
        "separation/model_bs_roformer_ep_317_sdr_12.9755.ckpt",
        "separation/vocals_mel_band_roformer.ckpt",
        "separation/mel_band_roformer_karaoke_aufr33_viperx_sdr_10.1956.ckpt",
        "separation/bs_roformer_male_female_by_aufr33_sdr_7.2889.ckpt",
        "soundfonts/GeneralUser-GS.sf2",
        "rmvpe/rmvpe.pt",
        "whisper/medium/model.bin",
        "whisper/small/model.bin",
    ))
    print(json.dumps(out))


if __name__ == "__main__":
    main()
