"""Regression tests for the 2026-12-27 MV Studio & Sing workspace UI/UX improvements."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from conftest import *  # noqa: F401,F403
from app.mvstudio import core
from test_mv_photos import png, project

ROOT = Path(__file__).resolve().parents[1]
MV_HTML = ROOT / "web" / "mv" / "index.html"
MV_I18N = ROOT / "web" / "mv" / "i18n.en.json"
SING_HTML = ROOT / "web" / "sing" / "index.html"
SING_CSS = ROOT / "web" / "sing" / "style.css"
SING_DIR = ROOT / "web" / "sing"


def test_mv_projects_api_returns_board_and_newest_first(client, root):
    _, slug_a, pdir_a = project(client, root, 10)
    _, slug_b, pdir_b = project(client, root, 10)
    p_b = client.get(f"/api/mv/project/{slug_b}").json()["project"]
    p_b["director_plan"] = {"schema": "sign2mv.director.v1", "shots": []}
    p_b["storyboard_other"] = {"timeline": [], "director_plan": None}
    # Write directly because /api/mv/project/save intentionally protects storyboard metadata from stale saves
    (pdir_b / "project.json").write_text(json.dumps(p_b, ensure_ascii=False), encoding="utf-8")

    # Ensure deterministic mtime ordering: A older than B
    now = time.time()
    os.utime(pdir_a / "project.json", (now - 100, now - 100))
    os.utime(pdir_b / "project.json", (now, now))

    rows = client.get("/api/mv/projects").json()["projects"]
    by_slug = {r["slug"]: r for r in rows}
    assert by_slug[slug_a]["board"] == "simple"
    assert by_slug[slug_a]["has_other_board"] is False
    assert by_slug[slug_b]["board"] == "director"
    assert by_slug[slug_b]["has_other_board"] is True
    assert rows.index(by_slug[slug_b]) < rows.index(by_slug[slug_a])


def test_mv_project_api_board_guard_detects_empty_active_board(client, root):
    _, slug, pdir = project(client, root, 10)
    scenes = pdir / "scenes"
    scenes.mkdir(parents=True, exist_ok=True)
    for i in range(2):
        (scenes / f"scene_{i + 1:02d}.png").write_bytes(png((i * 80, 90, 120), size=(64, 36)))
    core.accept_photos(str(scenes), sorted(scenes.glob("*.png")))

    p = client.get(f"/api/mv/project/{slug}").json()["project"]
    # Simulate user switched to empty alternate simple board while director photos remain in scenes/
    p["storyboard_alt"] = True
    p.pop("director_plan", None)
    p["storyboard_other"] = {"timeline": p.get("timeline") or [], "director_plan": {"schema": "sign2mv.director.v1", "shots": []}}
    (pdir / "project.json").write_text(json.dumps(p, ensure_ascii=False), encoding="utf-8")

    res = client.get(f"/api/mv/project/{slug}").json()
    guard = res["board_guard"]
    assert guard["active_board"] == "simple"
    assert guard["active_photos"] == 0
    assert guard["other_board"] == "director"
    assert guard["other_photos"] == 2


@pytest.mark.skipif(not shutil.which("node"), reason="node not available")
def test_mv_html_inline_scripts_syntax_and_controls(tmp_path):
    html = MV_HTML.read_text(encoding="utf-8")
    for elem_id in (
        "btnProjectPicker",
        "projectPickerPopover",
        "inpProjectSearch",
        "selProjectSort",
        "projectPickerList",
        "btnManageProjects",
        "projManageBar",
        "renderGuardDialog",
        "btnRenderGuardSwitch",
        "btnRenderGuardCancel",
        "btnRenderGuardProceed",
        "btnPinPreview",
        "previewSentinel",
        "previewPanelSpacer",
        "previewFloatBar",
        "saveStatusBadge",
        "btnUndoMv",
        "btnRedoMv",
    ):
        assert f'id="{elem_id}"' in html, f"Missing #{elem_id} in web/mv/index.html"

    # Native <dialog> accessibility rules: no role="dialog"/aria-modal, mandatory scroll containment
    m_dlg = re.search(r"<dialog\b[^>]*id=\"renderGuardDialog\"[^>]*>", html)
    assert m_dlg is not None
    tag = m_dlg.group(0)
    assert "role=" not in tag and "aria-modal=" not in tag
    assert "overscroll-behavior: contain" in html
    assert "overflow: hidden;" in html
    assert "@supports (position-area: block-end)" in html
    assert "popovertarget=\"projectPickerPopover\"" in html

    # Syntax-check every inline non-src <script> block in web/mv/index.html
    scripts = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)</script>", html, flags=re.IGNORECASE)
    assert scripts, "No inline scripts found in web/mv/index.html"
    for idx, code in enumerate(scripts):
        if not code.strip():
            continue
        js = tmp_path / f"mv_inline_{idx}.js"
        js.write_text(code, encoding="utf-8")
        proc = subprocess.run(["node", "--check", str(js)], capture_output=True, text=True, encoding="utf-8")
        assert proc.returncode == 0, f"Inline script #{idx} syntax error:\n{proc.stderr}"

    # Verify EN i18n keys exist for new MV controls
    en = json.loads(MV_I18N.read_text(encoding="utf-8"))
    for key in (
        "搜尋與切換全部 MV 專案",
        "📌 釘選預覽",
        "✔ 已儲存",
        "↩ 復原",
        "↪ 重做",
        "🗂️ 管理專案",
        "⚠️ 目前分鏡沒有照片，確定要渲染純歌詞版嗎？",
    ):
        assert key in en["exact"], f"Missing MV i18n key: {key}"


def test_sing_three_tab_structure_and_i18n():
    html = SING_HTML.read_text(encoding="utf-8")
    css = SING_CSS.read_text(encoding="utf-8")
    for elem_id in ("sing-tab-sing", "sing-tab-post", "sing-tab-setup", "sing-tab-post-badge"):
        assert f'id="{elem_id}"' in html, f"Missing #{elem_id} in web/sing/index.html"

    for sec_id, tab in (
        ("player-section", "sing"),
        ("segment-side", "sing"),
        ("voice-section", "sing"),
        ("prepare-section", "sing"),
        ("library-section", "sing"),
        ("recording-post", "post"),
        ("voice-settings", "setup"),
        ("local-section", "setup"),
        ("latency-check", "setup"),
        ("recording-section", "setup"),
    ):
        pat = rf'id="{sec_id}"[^>]*data-sing-tab="{tab}"'
        assert re.search(pat, html), f"#{sec_id} missing data-sing-tab=\"{tab}\""

    assert 'html[data-sing-tab] #local-section[data-state="warning"]{display:block !important}' in css
    assert 'border-block-end:3px solid var(--accent)' in css

    if shutil.which("node"):
        for mjs in ("navigation.mjs", "sign2mv-embed.mjs", "recording-post.mjs", "i18n-catalog.mjs"):
            proc = subprocess.run(["node", "--check", str(SING_DIR / mjs)], capture_output=True, text=True, encoding="utf-8")
            assert proc.returncode == 0, f"{mjs}: {proc.stderr}"

        check_i18n = subprocess.run(
            [
                "node",
                "--input-type=module",
                "-e",
                (
                    "import assert from 'node:assert/strict';"
                    "import { pathToFileURL } from 'node:url';"
                    f"const cat = await import(pathToFileURL({str(SING_DIR / 'i18n-catalog.mjs')!r}).href);"
                    "for (const k of ['唱錄工作區','🎤 練唱與錄音','🎚️ 錄音後製與 A/B 精修','🎙️ 收音與延遲校正','新錄音'])"
                    " assert.equal(typeof cat.messages[k], 'string', k);"
                ),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert check_i18n.returncode == 0, check_i18n.stderr
