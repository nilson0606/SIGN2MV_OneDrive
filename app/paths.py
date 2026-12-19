"""All filesystem locations used by SIGN2MV.

Outside OneDrive, everything lives under the application root (the folder that
contains install.bat). Nothing is written to the user profile on the system
drive, so the app can sit on D: (or wherever it was unzipped) without filling C:.

When the application root is inside a OneDrive sync folder (detected via Windows
OneDrive / OneDriveConsumer / OneDriveCommercial environment variables, or
overridden via SIGN2MV_LOCAL_DIR or <root>/local_data_dir.txt), large
re-downloadable or high-churn folders (runtime/, downloadable models/, logs/)
live outside OneDrive (default: <OneDrive parent>/SIGN2MV_runtime) while code,
library/, config/, and user-trained models/voices/ remain inside the application
root so OneDrive syncs them cleanly.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

LOCAL_DIR_FILE = "local_data_dir.txt"
DEFAULT_LOCAL_DIR_NAME = "SIGN2MV_runtime"
ONEDRIVE_ENV_VARS = ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")


def _norm_abs(path: Path | str) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _is_under(child: Path | str, parent: Path | str) -> bool:
    c = _norm_abs(child).rstrip("\\/")
    p = _norm_abs(parent).rstrip("\\/")
    if not p:
        return False
    return c == p or c.startswith(p + os.sep)


def detect_onedrive_root(root: Path, env: Mapping[str, str] | None = None) -> Path | None:
    """Return the enclosing OneDrive root if `root` sits inside a OneDrive sync folder."""
    src = os.environ if env is None else env
    for var in ONEDRIVE_ENV_VARS:
        val = (src.get(var) or "").strip()
        if not val:
            continue
        od = Path(os.path.abspath(val))
        if _is_under(root, od):
            return od
    return None


def _read_local_dir_file(root: Path) -> Path | None:
    ptr = root / LOCAL_DIR_FILE
    if not ptr.is_file():
        return None
    try:
        text = ptr.read_text(encoding="utf-8-sig")
    except OSError:
        return None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        p = Path(line).expanduser()
        if not p.is_absolute():
            p = root / p
        return Path(os.path.abspath(str(p)))
    return None


def resolve_local_root(root: Path, env: Mapping[str, str] | None = None) -> Path:
    """Resolve the non-synced local root holding runtime/, downloadable models/, and logs/.

    Priority:
      1. SIGN2MV_LOCAL_DIR environment variable
      2. <root>/local_data_dir.txt pointer file (first non-empty, non-# line)
      3. Automatic OneDrive detection -> <OneDrive parent>/SIGN2MV_runtime
      4. Default -> `root` (everything inside the application folder)
    """
    src = os.environ if env is None else env

    override = (src.get("SIGN2MV_LOCAL_DIR") or "").strip()
    if override:
        p = Path(override).expanduser()
        if not p.is_absolute():
            p = root / p
        cand = Path(os.path.abspath(str(p)))
        return root if _norm_abs(cand) == _norm_abs(root) else cand

    from_file = _read_local_dir_file(root)
    if from_file is not None:
        return root if _norm_abs(from_file) == _norm_abs(root) else from_file

    od = detect_onedrive_root(root, env=src)
    if od is not None:
        return od.parent / DEFAULT_LOCAL_DIR_NAME

    return root


def _default_root() -> Path:
    override = os.environ.get("SIGN2MV_ROOT")
    if override:
        return Path(override).resolve()
    return Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Paths:
    root: Path
    local_root: Path | None = None

    def __post_init__(self) -> None:
        if self.local_root is None:
            object.__setattr__(self, "local_root", resolve_local_root(self.root))

    @property
    def is_split(self) -> bool:
        assert self.local_root is not None
        return _norm_abs(self.local_root) != _norm_abs(self.root)

    @property
    def runtime(self) -> Path:
        assert self.local_root is not None
        return self.local_root / "runtime"

    @property
    def envs(self) -> Path:
        return self.runtime / "envs"

    def env_python(self, name: str) -> Path:
        """Python executable of one of the virtual environments."""
        if os.name == "nt":
            return self.envs / name / "Scripts" / "python.exe"
        return self.envs / name / "bin" / "python"

    @property
    def cache(self) -> Path:
        return self.runtime / "cache"

    @property
    def tmp(self) -> Path:
        return self.runtime / "tmp"

    @property
    def ffmpeg_bin(self) -> Path:
        return self.runtime / "ffmpeg" / "bin"

    @property
    def deno_dir(self) -> Path:
        return self.runtime / "deno"

    @property
    def applio(self) -> Path:
        return self.runtime / "applio"

    @property
    def browser_profile(self) -> Path:
        return self.runtime / "browser"

    @property
    def models(self) -> Path:
        """Downloadable AI models (separation, whisper, rmvpe, sana, torch, soundfonts, depth, face)."""
        assert self.local_root is not None
        return self.local_root / "models"

    @property
    def voices(self) -> Path:
        """User-trained RVC voice models: <root>/models/voices/<Name>/<file>.pth (+ .index, epochs/).

        Always stays under `root` so OneDrive keeps trained voices backed up even when
        downloadable models live in `local_root`.
        """
        return self.root / "models" / "voices"

    @property
    def soundfonts(self) -> Path:
        return self.models / "soundfonts"

    @property
    def config(self) -> Path:
        return self.root / "config"

    @property
    def settings_file(self) -> Path:
        return self.config / "settings.json"

    @property
    def logs(self) -> Path:
        assert self.local_root is not None
        return self.local_root / "logs"

    @property
    def web(self) -> Path:
        return self.root / "web"

    @property
    def workers(self) -> Path:
        return self.root / "workers"

    @property
    def install_report(self) -> Path:
        return self.runtime / "install_report.json"

    @property
    def default_library(self) -> Path:
        return self.root / "library"


def get_paths() -> Paths:
    return Paths(_default_root())
