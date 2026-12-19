"""OneDrive path-splitting rules: keep code, library, config and user voices in OneDrive
while keeping runtime/, downloadable models/ (including depth & face) and logs/ outside."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from app import childenv, settings  # noqa: E402
from app.paths import DEFAULT_LOCAL_DIR_NAME, LOCAL_DIR_FILE, Paths, resolve_local_root  # noqa: E402


def _clean_env(monkeypatch, **extra: str) -> None:
    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial", "SIGN2MV_LOCAL_DIR"):
        monkeypatch.delenv(var, raising=False)
    for k, v in extra.items():
        monkeypatch.setenv(k, v)


def test_outside_onedrive_keeps_everything_inside_root(tmp_path, monkeypatch):
    od = tmp_path / "OneDrive"
    app_root = tmp_path / "SIGN2MV"
    _clean_env(monkeypatch, OneDrive=str(od))

    p = Paths(app_root)
    assert not p.is_split
    assert p.local_root == app_root
    assert p.runtime == app_root / "runtime"
    assert p.models == app_root / "models"
    assert p.voices == app_root / "models" / "voices"
    assert p.soundfonts == app_root / "models" / "soundfonts"
    assert p.logs == app_root / "logs"


def test_sibling_prefix_is_not_treated_as_onedrive(tmp_path, monkeypatch):
    od = tmp_path / "OneDrive"
    app_root = tmp_path / "OneDriveBackup" / "SIGN2MV"
    _clean_env(monkeypatch, OneDrive=str(od))

    p = Paths(app_root)
    assert not p.is_split
    assert p.local_root == app_root


@pytest.mark.parametrize("var", ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"))
def test_inside_onedrive_splits_runtime_models_and_logs_but_keeps_voices(tmp_path, monkeypatch, var):
    od = tmp_path / "OneDrive - Work"
    app_root = od / "Apps" / "SIGN2MV"
    _clean_env(monkeypatch, **{var: str(od)})

    p = Paths(app_root)
    expected_local = tmp_path / DEFAULT_LOCAL_DIR_NAME
    assert p.is_split
    assert p.local_root == expected_local
    assert p.runtime == expected_local / "runtime"
    assert p.models == expected_local / "models"
    assert p.soundfonts == expected_local / "models" / "soundfonts"
    assert p.logs == expected_local / "logs"
    # User-owned data stays inside the OneDrive app root
    assert p.voices == app_root / "models" / "voices"
    assert p.config == app_root / "config"
    assert p.default_library == app_root / "library"


def test_local_dir_pointer_file_overrides_onedrive(tmp_path, monkeypatch):
    od = tmp_path / "OneDrive"
    app_root = od / "SIGN2MV"
    app_root.mkdir(parents=True)
    custom = tmp_path / "CustomLocal"
    (app_root / LOCAL_DIR_FILE).write_text(f"# custom location\n\n  {custom}  \n", encoding="utf-8")
    _clean_env(monkeypatch, OneDrive=str(od))

    p = Paths(app_root)
    assert p.is_split
    assert p.local_root == custom
    assert p.models == custom / "models"
    assert p.voices == app_root / "models" / "voices"

    # Explicit "." forces keeping everything inside root even inside OneDrive
    (app_root / LOCAL_DIR_FILE).write_text(".\n", encoding="utf-8")
    p_stay = Paths(app_root)
    assert not p_stay.is_split
    assert p_stay.local_root == app_root


def test_env_var_overrides_pointer_file_and_onedrive(tmp_path, monkeypatch):
    od = tmp_path / "OneDrive"
    app_root = od / "SIGN2MV"
    app_root.mkdir(parents=True)
    (app_root / LOCAL_DIR_FILE).write_text(str(tmp_path / "FromFile"), encoding="utf-8")
    from_env = tmp_path / "FromEnv"
    _clean_env(monkeypatch, OneDrive=str(od), SIGN2MV_LOCAL_DIR=str(from_env))

    assert resolve_local_root(app_root) == from_env


def test_childenv_and_settings_respect_split_paths(tmp_path, monkeypatch):
    od = tmp_path / "OneDrive"
    app_root = od / "SIGN2MV"
    app_root.mkdir(parents=True)
    _clean_env(monkeypatch, OneDrive=str(od))

    p = Paths(app_root)
    cv = childenv.cache_vars(p)
    assert Path(cv["SIGN2MV_ROOT"]) == app_root
    assert Path(cv["SIGN2MV_LOCAL_DIR"]) == p.local_root
    assert Path(cv["SIGN2MV_MODELS_DIR"]) == p.models
    assert Path(cv["TORCH_HOME"]) == p.models / "torch"
    assert Path(cv["AUDIO_SEPARATOR_MODEL_DIR"]) == p.models / "separation"
    assert Path(cv["TEMP"]) == p.tmp

    for forbidden in (p.local_root, p.runtime / "x", p.models / "depth", p.voices / "v1", app_root / "runtime" / "y"):
        with pytest.raises(settings.SettingsError) as exc:
            settings.check_library_dir(p, str(forbidden))
        assert exc.value.code == "library_dir_reserved"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows batch resolution test")
@pytest.mark.parametrize("bat_name", ("start.bat", "install.bat"))
def test_windows_batch_resolution_matches_python(tmp_path, bat_name):
    src = (REPO / bat_name).read_text(encoding="utf-8")
    sub = src[src.index("\n:resolve_local_root") + 1 :]
    harness = tmp_path / f"check_{bat_name}"
    harness.write_text(
        "@echo off\r\nsetlocal\r\n"
        'set "ROOT=%~1"\r\n'
        'if "%ROOT:~-1%"=="\\" set "ROOT=%ROOT:~0,-1%"\r\n'
        'cd /d "%ROOT%" 2>nul\r\n'
        "call :resolve_local_root\r\n"
        "echo LOCAL_ROOT=%LOCAL_ROOT%\r\n"
        "exit /b 0\r\n\r\n"
        + sub.replace("\r\n", "\n").replace("\n", "\r\n"),
        encoding="utf-8",
    )

    ptr_dir = tmp_path / "OneDrive" / "PtrApp"
    ptr_dir.mkdir(parents=True)
    (ptr_dir / LOCAL_DIR_FILE).write_text("# comment\n..\n", encoding="utf-8")

    stay_dir = tmp_path / "OneDrive" / "StayApp"
    stay_dir.mkdir(parents=True)
    (stay_dir / LOCAL_DIR_FILE).write_text(".\n", encoding="utf-8")

    cases = [
        (r"D:\OneDrive\SIGN2MV", {"OneDrive": r"D:\OneDrive"}, r"D:\SIGN2MV_runtime"),
        (r"C:\Users\Alice\OneDrive - Contoso\SIGN2MV", {"OneDriveCommercial": r"C:\Users\Alice\OneDrive - Contoso"}, r"C:\Users\Alice\SIGN2MV_runtime"),
        (r"D:\SIGN2MV", {"OneDrive": r"D:\OneDrive"}, r"D:\SIGN2MV"),
        (r"D:\OneDriveBackup\SIGN2MV", {"OneDrive": r"D:\OneDrive"}, r"D:\OneDriveBackup\SIGN2MV"),
        (r"D:\OneDrive\SIGN2MV", {"OneDrive": r"D:\OneDrive", "SIGN2MV_LOCAL_DIR": r"E:\CustomRT\\"}, r"E:\CustomRT"),
        (str(ptr_dir), {"OneDrive": str(tmp_path / "OneDrive")}, str(tmp_path / "OneDrive")),
        (str(stay_dir), {"OneDrive": str(tmp_path / "OneDrive")}, str(stay_dir)),
    ]
    for root_arg, extra, expected in cases:
        env = {"SystemRoot": r"C:\Windows", "PATH": r"C:\Windows\System32", "ComSpec": r"C:\Windows\System32\cmd.exe"}
        env.update(extra)
        res = subprocess.run(["cmd.exe", "/c", str(harness), root_arg], capture_output=True, text=True, env=env, timeout=10)
        assert res.returncode == 0, res.stderr
        got = res.stdout.strip().split("LOCAL_ROOT=", 1)[-1]
        assert got.lower() == expected.lower(), (bat_name, root_arg, got, expected)
