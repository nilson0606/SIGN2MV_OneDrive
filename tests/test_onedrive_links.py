"""The install folder must hold no links or junctions, so it can live in OneDrive (which cannot sync them)."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "installer"))
import install  # noqa: E402

from app.paths import Paths  # noqa: E402


def test_python_version_is_pinned_to_a_patch_release():
    manifest = json.loads((REPO / "installer" / "manifest.json").read_text(encoding="utf-8"))
    assert re.fullmatch(r"\d+\.\d+\.\d+", manifest["python"])
    bat = (REPO / "install.bat").read_text(encoding="utf-8")
    assert f'set "PYVER={manifest["python"]}"' in bat
    assert "--python 3.12 " not in bat


@pytest.fixture()
def fake(tmp_path, monkeypatch):
    if sys.platform == "win32":
        pytest.skip("uses POSIX symlinks")
    paths = Paths(tmp_path)
    monkeypatch.setattr(install, "PATHS", paths)
    monkeypatch.setattr(install, "RT", paths.runtime)
    monkeypatch.setattr(install, "LOG_FILE", tmp_path / "install.log")
    real = paths.runtime / "python" / "cpython-3.12.16-linux-x86_64-gnu"
    (real / "bin").mkdir(parents=True)
    link = paths.runtime / "python" / "cpython-3.12-linux-x86_64-gnu"
    link.symlink_to(real, target_is_directory=True)
    return paths, real, link


def _cfg(paths: Paths, name: str, home: Path) -> Path:
    cfg = paths.envs / name / "pyvenv.cfg"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(f"home = {home}\nimplementation = CPython\nversion_info = 3.12.16\n", encoding="utf-8")
    return cfg


def test_envs_repointed_and_link_removed(fake):
    paths, real, link = fake
    old = _cfg(paths, "server", link / "bin")
    new = _cfg(paths, "engine", real / "bin")
    install.detach_python_links()
    assert not link.exists() and not link.is_symlink()
    assert real.is_dir()
    assert f"home = {real / 'bin'}\n" in old.read_text(encoding="utf-8")
    assert "version_info = 3.12.16" in old.read_text(encoding="utf-8")
    assert f"home = {real / 'bin'}\n" in new.read_text(encoding="utf-8")
    assert install.find_links(paths.root) == []


def test_link_kept_when_an_env_cannot_be_repointed(fake):
    paths, real, link = fake
    _cfg(paths, "server", link / "bin")
    real.rename(real.with_name("gone"))          # the link is broken: nothing to point at
    install.detach_python_links()
    assert link.is_symlink()


def test_find_links_reports_links_anywhere(fake):
    paths, real, link = fake
    (paths.root / "models").mkdir()
    (paths.root / "models" / "f.bin").symlink_to(real / "bin")
    found = install.find_links(paths.root)
    assert sorted(found) == sorted([str(Path("models") / "f.bin"), str(link.relative_to(paths.root))])
