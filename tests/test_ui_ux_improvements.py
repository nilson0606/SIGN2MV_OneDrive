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
        ("segment-section", "sing"),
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

    # #mask-panel lives collapsed by default inside #score-section (not #prepare-settings)
    score_block = html[html.index('id="score-section"'):html.index('id="segment-section"')]
    prep_block = html[html.index('id="prepare-settings"'):html.index('id="prepare-progress-panel"')]
    m_mask = re.search(r'<details\b[^>]*id="mask-panel"[^>]*>', score_block)
    assert m_mask, "#mask-panel must be a <details> inside #score-section"
    assert " open" not in m_mask.group(0), "#mask-panel must be collapsed by default"
    assert 'id="mask-panel"' not in prep_block
    assert 'id="mask-summary-count"' in score_block
    assert "避免和聲與誤判人聲列入計分" in score_block
    mask_js = (SING_DIR / "mask-editor.mjs").read_text(encoding="utf-8")
    assert "mask-summary-count" in mask_js

    if shutil.which("node"):
        for mjs in ("navigation.mjs", "sign2mv-embed.mjs", "recording-post.mjs", "mask-editor.mjs", "i18n-catalog.mjs"):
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
                    "for (const k of ['唱錄工作區','🎤 練唱與錄音','🎚️ 錄音後製與 A/B 精修','🎙️ 收音與延遲校正','新錄音','分離與音高設定 · 試聽','避免和聲與誤判人聲列入計分'])"
                    " assert.equal(typeof cat.messages[k], 'string', k);"
                ),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert check_i18n.returncode == 0, check_i18n.stderr


def test_songs_api_returns_stages_and_updated_at(client, root, monkeypatch):
    from app import api_sing, renders as renders_mod

    sid_a = client.post("/api/songs", json={"title": "Stage Song A"}).json()["song_id"]
    sid_b = client.post("/api/songs", json={"title": "Stage Song B"}).json()["song_id"]

    sdir_a = root / "library" / "songs" / sid_a
    # Add a fake stem directory + finished cover render + .rendering.mp4 (must NOT count as mv=True)
    (sdir_a / "stems" / "abc123").mkdir(parents=True, exist_ok=True)
    rd_dir = sdir_a / "renders" / "r111111111111"
    rd_dir.mkdir(parents=True, exist_ok=True)
    (rd_dir / "audio.wav").write_bytes(b"0")
    now = time.time() + 50
    (rd_dir / "render.json").write_text(
        json.dumps({"id": "r111111111111", "kind": "cover", "title": "v1", "audio": "audio.wav", "created_at": now}),
        encoding="utf-8",
    )
    out_a = sdir_a / "mv" / "proj_a" / "output"
    out_a.mkdir(parents=True, exist_ok=True)
    (out_a / "song.rendering.mp4").write_bytes(b"tmp")

    # Add a finished MV mp4 for song B + an older Sing take whose `created` is in milliseconds
    out_b = root / "library" / "songs" / sid_b / "mv" / "proj_b" / "output"
    out_b.mkdir(parents=True, exist_ok=True)
    (out_b / "song_MV.mp4").write_bytes(b"mp4")
    older_take_ms = (now - 30) * 1000
    monkeypatch.setattr(
        renders_mod,
        "saved_takes",
        lambda _ctx: [{"id": "take_b", "video_id": api_sing.video_id_for(sid_b), "created": older_take_ms}],
    )

    rows = {s["song_id"]: s for s in client.get("/api/songs").json()["songs"]}
    assert rows[sid_a]["stages"] == {"stems": True, "sing": False, "cover": True, "mv": False}
    assert rows[sid_a]["updated_at"] >= now - 1
    assert rows[sid_b]["stages"]["mv"] is True
    assert rows[sid_b]["stages"]["sing"] is True
    assert rows[sid_b]["updated_at"] < 1e11
    assert rows[sid_a]["updated_at"] > rows[sid_b]["updated_at"]


def test_section2_theme_sync_progress_and_library_controls():
    main_js = (ROOT / "web" / "js" / "main.js").read_text(encoding="utf-8")
    sing_js = (ROOT / "web" / "js" / "sing.js").read_text(encoding="utf-8")
    mv_js = (ROOT / "web" / "js" / "mv.js").read_text(encoding="utf-8")
    ui_js = (ROOT / "web" / "js" / "ui.js").read_text(encoding="utf-8")
    lib_js = (ROOT / "web" / "js" / "library.js").read_text(encoding="utf-8")
    shell_html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    sing_theme = (SING_DIR / "theme.mjs").read_text(encoding="utf-8")
    sing_embed_js = (SING_DIR / "sign2mv-embed.mjs").read_text(encoding="utf-8")
    sing_embed_css = (SING_DIR / "sign2mv-embed.css").read_text(encoding="utf-8")
    mv_glue = (ROOT / "web" / "mv" / "sign2mv-mv.js").read_text(encoding="utf-8")
    mv_html = MV_HTML.read_text(encoding="utf-8")
    zh = (ROOT / "web" / "js" / "i18n.zh-TW.js").read_text(encoding="utf-8")
    en = (ROOT / "web" / "js" / "i18n.en.js").read_text(encoding="utf-8")

    # Theme broadcast + iframe sync + embedded chrome cleanup
    assert "theme-change" in main_js
    assert "sign2mv:theme" in sing_js and "sign2mv:theme" in mv_js
    assert "mapShellTheme" in sing_theme and "day:" in sing_theme
    assert "sign2mv:theme" in sing_embed_js
    assert 'html[data-sign2mv] main > header' in sing_embed_css
    assert '[data-theme="day"]' in sing_embed_css
    assert "sign2mv:theme" in mv_glue and "sign2mv.theme" in mv_glue
    assert 'html[data-theme="day"]' in mv_html
    assert 'id="btnRuleInfo"' in mv_html and 'id="mvRuleInfoPopover"' in mv_html

    # Cross-page MV progress bridge + toast action
    assert "sign2mv:mv-progress" in mv_html and "sign2mv:mv-progress" in mv_js
    assert "notifyParentMvProgress" in mv_html
    assert 'id="mv-progress-pill"' in shell_html and "mv-progress-pill" in main_js
    assert "toast-action" in ui_js

    # Library sort, filter, stage dots + i18n coverage
    assert 'id="song-sort"' in shell_html and 'id="song-stage-filter"' in shell_html
    assert "stage-dots" in lib_js and "sign2mv.lib.sort" in lib_js
    for key in (
        "mv.prog_pill", "mv.prog_pill_noname", "mv.prog_hint", "mv.prog_done_pill",
        "mv.prog_done_toast", "mv.prog_done_btn",
        "lib.sort_label", "lib.sort_created", "lib.sort_updated", "lib.sort_size", "lib.sort_title",
        "lib.filter_label", "lib.filter_all", "lib.filter_no_mv", "lib.filter_has_mv",
        "lib.stage.stems", "lib.stage.sing", "lib.stage.cover", "lib.stage.mv",
        "lib.stage.done", "lib.stage.todo",
    ):
        assert f'"{key}"' in zh, f"Missing zh key {key}"
        assert f'"{key}"' in en, f"Missing en key {key}"

    if shutil.which("node"):
        for path in (
            ROOT / "web" / "js" / "main.js",
            ROOT / "web" / "js" / "sing.js",
            ROOT / "web" / "js" / "mv.js",
            ROOT / "web" / "js" / "ui.js",
            ROOT / "web" / "js" / "library.js",
            ROOT / "web" / "js" / "i18n.zh-TW.js",
            ROOT / "web" / "js" / "i18n.en.js",
            ROOT / "web" / "mv" / "sign2mv-mv.js",
            SING_DIR / "theme.mjs",
            SING_DIR / "sign2mv-embed.mjs",
        ):
            proc = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True, encoding="utf-8")
            assert proc.returncode == 0, f"{path.name}: {proc.stderr}"


def test_phase3_home_recent_dialogs_and_help_polish():
    import re
    import shutil
    import subprocess
    import tempfile

    shell_html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    shell_css = (ROOT / "web" / "css" / "style.css").read_text(encoding="utf-8")
    main_js = (ROOT / "web" / "js" / "main.js").read_text(encoding="utf-8")
    ui_js = (ROOT / "web" / "js" / "ui.js").read_text(encoding="utf-8")
    lib_js = (ROOT / "web" / "js" / "library.js").read_text(encoding="utf-8")
    cover_js = (ROOT / "web" / "js" / "cover.js").read_text(encoding="utf-8")
    qmv_js = (ROOT / "web" / "js" / "qmv-lyrics.js").read_text(encoding="utf-8")
    zh = (ROOT / "web" / "js" / "i18n.zh-TW.js").read_text(encoding="utf-8")
    en = (ROOT / "web" / "js" / "i18n.en.js").read_text(encoding="utf-8")
    mv_html = MV_HTML.read_text(encoding="utf-8")
    mv_i18n = json.loads((ROOT / "web" / "mv" / "i18n.en.json").read_text(encoding="utf-8"))
    sing_html = (SING_DIR / "index.html").read_text(encoding="utf-8")
    sing_css = (SING_DIR / "style.css").read_text(encoding="utf-8")
    sing_catalog = (SING_DIR / "i18n-catalog.mjs").read_text(encoding="utf-8")

    # 1. Home recent work panel + i18n
    assert 'id="home-recent-panel"' in shell_html and 'id="home-recent-list"' in shell_html
    assert "renderHomeRecent" in main_js and "selectSong" in main_js
    for key in ("home.recent", "home.recent_all", "home.recent_sing", "home.recent_mv", "home.recent_cover"):
        assert f'"{key}"' in zh, f"Missing zh key {key}"
        assert f'"{key}"' in en, f"Missing en key {key}"

    # 2. Dev demo job row hidden unless ?debug=1
    assert re.search(r'<div[^>]*class="row hidden"[^>]*id="jobs-demo-row"', shell_html)
    assert "debug" in main_js and "jobs-demo-row" in main_js

    # 3. Native <dialog> modals (no redundant role/aria-modal, overscroll containment)
    for html_text, dlg_id in ((shell_html, "prompt-dialog"), (shell_html, "confirm-dialog"), (mv_html, "mvConfirmDialog")):
        m = re.search(rf'<dialog\b[^>]*id="{dlg_id}"[^>]*>', html_text)
        assert m, f"Missing <dialog id={dlg_id}>"
        tag = m.group(0)
        assert 'role="dialog"' not in tag and 'aria-modal=' not in tag
    assert "dialog:modal { overscroll-behavior: contain; }" in shell_css
    assert "overscroll-behavior: contain;" in mv_html

    assert "export function promptDialog" in ui_js
    assert "promptDialog(" in lib_js and "promptDialog(" in cover_js
    assert "confirmDialog(" in qmv_js

    # Zero bare prompt() / confirm() calls in web/js/*.js (excluding window.prompt fallback in ui.js)
    for js_path in (ROOT / "web" / "js").glob("*.js"):
        if js_path.name == "ui.js":
            continue
        code = re.sub(r"//.*", "", js_path.read_text(encoding="utf-8"))
        assert not re.search(r"(?<!\.)\b(?:prompt|confirm)\s*\(", code), f"Bare prompt/confirm found in {js_path.name}"

    assert "async function mvConfirmDialog" in mv_html
    assert "mvConfirmDialog(" in mv_html
    assert "確定刪除勾選的專案？" in mv_html and "確定刪除勾選的專案？" in mv_i18n["exact"]
    assert "確定清空重置所有專案？" in mv_i18n["exact"]
    assert "確定重新對齊導演版？" in mv_i18n["exact"]
    assert "確定清空分鏡圖片？" in mv_i18n["exact"]
    assert "確定刪除勾選的分鏡照片？" in mv_i18n["exact"]

    # 4. Collapsible help disclosures in Sing & MV
    assert sing_html.count('class="help-fold') >= 7
    assert "details.help-fold" in sing_css
    for preserved_id in ("post-edit-start", "post-remix", "lc-start", "recording-mode", "windows-mono-warning"):
        assert f'id="{preserved_id}"' in sing_html
    for summary in (
        "左右耳靜音與送出音量說明",
        "分段暫存與存到後製說明",
        "主唱／和音分離說明",
        "剪輯與淡入淡出規則說明",
        "重新合成與保留原始歌聲說明",
        "戴上耳機、唱一段約 30 秒的《小星星》，自動測出收音延遲並套用。",
        "校正流程與計分細節",
        "自動選軌與延遲校正說明",
    ):
        assert summary in sing_html
        assert f'"{summary}"' in sing_catalog, f"Missing Sing i18n entry: {summary}"
    assert 'class="mv-help-fold"' in mv_html
    assert "💡 一行一句貼上歌詞（支援純文字、[Scene NN] 或 [MM:SS.xx] · 展開看前奏／間奏寫法）" in mv_i18n["exact"]
    assert 'id="mvDirectorNoAudioHint"' in mv_html
    assert 'id="mvAudioNoImportHint"' in mv_html
    assert 'id="mvDirectorModalNoAudioHint"' in mv_html
    assert mv_html.index('id="audioDropZone"') < mv_html.index('id="mvAudioNoImportHint"') < mv_html.index('class="board-switch"')
    assert "💡 歌曲庫只要先建歌名（不需先匯入音檔），就能直接建專案並匯入 director.json；JSON 有填音檔會自動帶入，沒填再拖音檔進播放器即可。" in mv_i18n["exact"]
    assert "📄 歌曲庫只建歌名（未匯入音檔）也能建專案並直接匯入 director.json；JSON 有填音檔會自動帶入，沒填再拖音檔進播放器即可。" in mv_i18n["exact"]

    # 5. Syntax check edited JS/MJS and MV inline <script>
    if shutil.which("node"):
        for path in (
            ROOT / "web" / "js" / "main.js",
            ROOT / "web" / "js" / "ui.js",
            ROOT / "web" / "js" / "library.js",
            ROOT / "web" / "js" / "cover.js",
            ROOT / "web" / "js" / "qmv-lyrics.js",
            ROOT / "web" / "js" / "i18n.zh-TW.js",
            ROOT / "web" / "js" / "i18n.en.js",
            SING_DIR / "i18n-catalog.mjs",
        ):
            proc = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True, encoding="utf-8")
            assert proc.returncode == 0, f"{path.name}: {proc.stderr}"
        scripts = re.findall(r"<script(?:\s+[^>]*)?>(.*?)</script>", mv_html, re.S)
        inline_js = max(scripts, key=len)
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
            tf.write(inline_js)
            tmp_name = tf.name
        try:
            proc = subprocess.run(["node", "--check", tmp_name], capture_output=True, text=True, encoding="utf-8")
            assert proc.returncode == 0, f"mv inline script syntax error: {proc.stderr}"
        finally:
            Path(tmp_name).unlink(missing_ok=True)


def test_mv_jump_single_pass_and_home_open_workspace():
    import re
    import shutil
    import subprocess
    import tempfile

    main_js = (ROOT / "web" / "js" / "main.js").read_text(encoding="utf-8")
    mv_js = (ROOT / "web" / "js" / "mv.js").read_text(encoding="utf-8")
    mv_glue = (ROOT / "web" / "mv" / "sign2mv-mv.js").read_text(encoding="utf-8")
    mv_html = MV_HTML.read_text(encoding="utf-8")

    # Home recent buttons dispatch open-workspace so switching songs works when iframe is already loaded
    assert "open-workspace" in main_js and "page: 'mv'" in main_js and "page: 'sing'" in main_js

    # mv.js passes songId via query params on initial boot and calls openSong before goto('mv')
    assert "params.set('songId'" in mv_js
    assert "setTab('full', { skipLoad: true }); openSong(" in mv_js

    # sign2mv-mv.js avoids redundant initStudio()+loadProject() and uses refreshOnly on background refresh
    assert "preferSongId: songId" in mv_glue and "reuseIfCurrent: true" in mv_glue
    assert "initStudio({ refreshOnly: true })" in mv_glue

    # MV index.html supports refreshOnly, preferSongId, and URL query boot params
    assert "opts.refreshOnly" in mv_html and "opts.preferSongId" in mv_html
    assert "qp.get('songId')" in mv_html

    # Bidirectional cross-page sync when MV projects or storage items change
    lib_js = (ROOT / "web" / "js" / "library.js").read_text(encoding="utf-8")
    assert "notifyParentMvProjectsChanged" in mv_html
    assert "sign2mv:mv-projects-changed" in mv_html and "sign2mv:mv-projects-changed" in mv_js
    assert "skipNextSongsRefresh" in mv_js
    assert "loadSongs();" in lib_js[lib_js.index("async function remove(it, byDir)"):]

    if shutil.which("node"):
        for path in (ROOT / "web" / "js" / "main.js", ROOT / "web" / "js" / "mv.js", ROOT / "web" / "js" / "library.js", ROOT / "web" / "mv" / "sign2mv-mv.js"):
            proc = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True, encoding="utf-8")
            assert proc.returncode == 0, f"{path.name}: {proc.stderr}"
        scripts = re.findall(r"<script(?:\s+[^>]*)?>(.*?)</script>", mv_html, re.S)
        inline_js = max(scripts, key=len)
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
            tf.write(inline_js)
            tmp_name = tf.name
        try:
            proc = subprocess.run(["node", "--check", tmp_name], capture_output=True, text=True, encoding="utf-8")
            assert proc.returncode == 0, f"mv inline script syntax error: {proc.stderr}"
        finally:
            Path(tmp_name).unlink(missing_ok=True)


def test_probe_media_file_cache_and_invalidation(tmp_path, monkeypatch):
    import types
    from app.mvstudio import core

    media = tmp_path / "sample.mp4"
    media.write_bytes(b"1234")
    calls = []

    def fake_run(cmd, **kwargs):
        if str(media) not in cmd:
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")
        calls.append(cmd)
        if media.read_bytes() == b"ERR":
            raise RuntimeError("transient lock")
        return types.SimpleNamespace(
            stdout=json.dumps({
                "format": {"duration": "12.5"},
                "streams": [{"codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080, "r_frame_rate": "60/1"}],
            })
        )

    monkeypatch.setattr(core.subprocess, "run", fake_run)
    r1 = core.probe_media_file(str(media))
    r2 = core.probe_media_file(str(media))
    assert r1["exists"] is True and r1["duration"] == 12.5
    assert r2["duration"] == 12.5
    assert len(calls) == 1

    # Changing content/size invalidates the cache
    media.write_bytes(b"12345678")
    r3 = core.probe_media_file(str(media))
    assert r3["size_bytes"] == 8
    assert len(calls) == 2

    # Transient errors are NOT cached
    media.write_bytes(b"ERR")
    r_err = core.probe_media_file(str(media))
    assert "error" in r_err
    assert len(calls) == 3
    r_err2 = core.probe_media_file(str(media))
    assert "error" in r_err2
    assert len(calls) == 4


def test_saved_takes_disk_index_and_invalidation(tmp_path, monkeypatch):
    import types
    import uuid
    from app import renders as renders_mod
    from app.sing_archive import FORMAT, RecordingArchive

    rec_root = tmp_path / "recordings"
    rec_root.mkdir()
    ctx = types.SimpleNamespace(settings=lambda: {"library_dir": str(tmp_path)})

    def make_rec(title: str, *, segment: bool = False, pending: bool = False) -> str:
        rid = str(uuid.uuid4())
        d = rec_root / rid
        d.mkdir()
        audio = d / "mix.wav"
        audio.write_bytes(b"RIFFdata")
        meta = {
            "id": rid,
            "title": title,
            "mime": "audio/wav",
            "created": int(time.time() * 1000),
            "seconds": 30,
            "bytes": audio.stat().st_size,
            "complete": True,
            "segmentTake": segment,
            "postPending": pending,
            "videoId": "song_vid_1",
            "mode": "mix",
        }
        (d / "metadata.json").write_text(json.dumps({"format": FORMAT, "recording": meta}), encoding="utf-8")
        return rid

    id_saved = make_rec("Saved Take")
    make_rec("Segment Draft", segment=True)
    id_pending = make_rec("Pending Review", pending=True)

    renders_mod.invalidate_takes_cache()
    rows = renders_mod.saved_takes(ctx)
    assert [r["id"] for r in rows] == [id_saved]
    assert (rec_root / ".takes_index.json").is_file()

    # Simulate process restart: clear in-memory caches while keeping .takes_index.json
    renders_mod.invalidate_takes_cache()
    get_calls = []
    orig_get = RecordingArchive.get

    def counting_get(self, rec_id):
        get_calls.append(rec_id)
        return orig_get(self, rec_id)

    monkeypatch.setattr(RecordingArchive, "get", counting_get)
    rows2 = renders_mod.saved_takes(ctx)
    assert [r["id"] for r in rows2] == [id_saved]
    assert get_calls == []

    # Promoting the pending take via RecordingArchive.update() bumps rev -> immediate visibility
    arc = RecordingArchive(rec_root)
    pending_meta = orig_get(arc, id_pending)
    pending_meta["postPending"] = False
    arc.update(id_pending, pending_meta)
    rows3 = renders_mod.saved_takes(ctx)
    assert {r["id"] for r in rows3} == {id_saved, id_pending}


def test_sing_recordings_etag_304_and_mutation_headers(client, root):
    import shutil
    import struct
    import subprocess
    import uuid

    tok = client.get("/sr/session").json()["token"]
    hdr = {"X-Karaoke-Token": tok}

    r1 = client.get("/sr/recordings", headers=hdr)
    assert r1.status_code == 200
    etag1 = r1.headers.get("ETag")
    assert etag1 and etag1.startswith('"') and etag1.endswith('"')
    archive_root = r1.json()["path"]

    # Unchanged archive returns 304 Not Modified with empty body
    r304 = client.get("/sr/recordings", headers={**hdr, "If-None-Match": etag1})
    assert r304.status_code == 304
    assert r304.content == b""
    assert r304.headers.get("ETag") == etag1

    # Import a binary bundle -> returns advancing X-Archive-Prev-ETag / X-Archive-ETag
    rec_id = str(uuid.uuid4())
    mix_bytes = b"RIFFdata"
    meta = {
        "id": rec_id,
        "title": "ETag Take",
        "mime": "audio/wav",
        "created": int(time.time() * 1000),
        "seconds": 10,
        "bytes": len(mix_bytes),
        "complete": True,
        "videoId": "vid_etag",
    }
    meta_bytes = json.dumps(meta).encode("utf-8")
    bundle = struct.pack("<I", len(meta_bytes)) + meta_bytes + mix_bytes
    r_imp = client.post(
        f"/sr/recordings/{rec_id}",
        params={"root": archive_root},
        headers={**hdr, "Content-Type": "application/octet-stream"},
        content=bundle,
    )
    assert r_imp.status_code == 200
    assert r_imp.headers.get("X-Archive-Prev-ETag") == etag1
    etag2 = r_imp.headers.get("X-Archive-ETag")
    assert etag2 and etag2 != etag1

    # Old ETag now returns 200 with the new recording; new ETag returns 304
    r2 = client.get("/sr/recordings", params={"root": archive_root}, headers={**hdr, "If-None-Match": etag1})
    assert r2.status_code == 200
    assert any(rec["id"] == rec_id for rec in r2.json()["records"])
    assert r2.headers.get("ETag") == etag2
    r304_2 = client.get("/sr/recordings", params={"root": archive_root}, headers={**hdr, "If-None-Match": etag2})
    assert r304_2.status_code == 304

    # Metadata update advances ETag
    meta["title"] = "ETag Take Updated"
    r_upd = client.post(
        f"/sr/recordings/{rec_id}/metadata",
        params={"root": archive_root},
        headers={**hdr, "Content-Type": "application/octet-stream"},
        content=json.dumps(meta).encode("utf-8"),
    )
    assert r_upd.status_code == 200
    assert r_upd.headers.get("X-Archive-Prev-ETag") == etag2
    etag3 = r_upd.headers.get("X-Archive-ETag")
    assert etag3 and etag3 != etag2

    # Delete advances ETag
    r_del = client.delete(f"/sr/recordings/{rec_id}", params={"root": archive_root}, headers=hdr)
    assert r_del.status_code == 200
    assert r_del.headers.get("X-Archive-Prev-ETag") == etag3
    etag4 = r_del.headers.get("X-Archive-ETag")
    assert etag4 and etag4 != etag3

    if shutil.which("node"):
        for mjs in ("recording-store.mjs", "recording.mjs"):
            proc = subprocess.run(["node", "--check", str(SING_DIR / mjs)], capture_output=True, text=True, encoding="utf-8")
            assert proc.returncode == 0, f"{mjs}: {proc.stderr}"


def test_sing_library_no_n_plus_one_song_list(client, root, monkeypatch):
    from app import api_sing
    from app.library import Library

    tok = client.get("/sr/session").json()["token"]
    hdr = {"X-Karaoke-Token": tok}

    songs = []
    for idx in range(2):
        sid = client.post("/api/songs", json={"title": f"NPlusOne Song {idx}"}).json()["song_id"]
        sdir = root / "library" / "songs" / sid
        src_dir = sdir / "source"
        src_dir.mkdir(parents=True, exist_ok=True)
        (src_dir / "audio.wav").write_bytes(b"RIFF0000")
        (src_dir / "source.json").write_text(
            json.dumps({"type": "audio", "audio": "source/audio.wav", "source_hash": f"h{idx}"}),
            encoding="utf-8",
        )
        vid = api_sing.video_id_for(sid)
        for shift in (0, 2):
            cid = api_sing.cache_key(vid, 0, "all", "demucs", "rmvpe", "single", shift, False, False)
            stem_rel = f"stems/s{shift}/vocals.wav"
            sp = sdir / stem_rel
            sp.parent.mkdir(parents=True, exist_ok=True)
            sp.write_bytes(b"123456")
            rdir = sdir / "sing" / cid
            rdir.mkdir(parents=True, exist_ok=True)
            (rdir / "reference.json").write_text(
                json.dumps({
                    "title": f"Ref {idx} key {shift}",
                    "baseTitle": f"Ref {idx}",
                    "pitchShift": shift,
                    "duration": 100.0,
                    "vocalMode": "all",
                    "separationModel": "demucs",
                    "pitchMethod": "rmvpe",
                    "separationMethod": "single",
                    "savedAt": f"2026-12-27T0{idx}:0{shift}:00Z",
                    "sourceHash": f"h{idx}",
                    "stems": {"vocals": stem_rel},
                }),
                encoding="utf-8",
            )
        songs.append((sid, vid, sdir))

    list_calls = []
    orig_list = Library.list

    def counting_list(self):
        list_calls.append(1)
        return orig_list(self)

    monkeypatch.setattr(Library, "list", counting_list)
    res = client.get("/sr/library", headers=hdr)
    assert res.status_code == 200
    rows = res.json()["songs"]
    assert len(rows) == 4
    assert len(list_calls) == 1
    assert all(r["hasPreview"] is True and r["bytes"] == 6 and r["stale"] is False for r in rows)

    # Verify summary cache invalidates when reference.json changes
    sid0, vid0, sdir0 = songs[0]
    cid0 = api_sing.cache_key(vid0, 0, "all", "demucs", "rmvpe", "single", 0, False, False)
    rf0 = sdir0 / "sing" / cid0 / "reference.json"
    updated = json.loads(rf0.read_text(encoding="utf-8"))
    updated["title"] = "Updated Ref Title"
    rf0.write_text(json.dumps(updated), encoding="utf-8")
    res2 = client.get("/sr/library", headers=hdr)
    assert res2.status_code == 200
    assert any(r["id"] == cid0 and r["title"] == "Updated Ref Title" for r in res2.json()["songs"])


def test_library_ui_redesign_structure_i18n_and_a11y():
    shell_html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    shell_css = (ROOT / "web" / "css" / "style.css").read_text(encoding="utf-8")
    lib_js = (ROOT / "web" / "js" / "library.js").read_text(encoding="utf-8")
    lv_js = (ROOT / "web" / "js" / "lyric-video.js").read_text(encoding="utf-8")
    qmv_js = (ROOT / "web" / "js" / "qmv-lyrics.js").read_text(encoding="utf-8")
    zh = (ROOT / "web" / "js" / "i18n.zh-TW.js").read_text(encoding="utf-8")
    en = (ROOT / "web" / "js" / "i18n.en.js").read_text(encoding="utf-8")

    # HTML IDs: new + preserved contracts
    for elem_id in (
        "lib-song-count", "song-search-clear", "lib-filter-chips", "lib-path-btn", "lib-path-popover",
        "new-song-title", "new-song-btn", "song-search", "song-sort", "song-stage-filter",
        "library-path", "library-usage", "open-finished", "song-list", "song-detail",
    ):
        assert f'id="{elem_id}"' in shell_html, f"Missing #{elem_id} in web/index.html"
    assert 'popovertarget="lib-path-popover"' in shell_html

    # Accessible 3-tab import panel & accordion semantics
    for token in ("role: 'tablist'", "role: 'tab'", "role: 'tabpanel'", "'until-found'", "'beforematch'", "'aria-selected'"):
        assert token in lib_js, f"Missing {token} in web/js/library.js"
    assert "el('summary', {}, el('h3'" not in lib_js
    assert "lv-panel-box" in lv_js and "lv-form-grid" in lv_js
    assert "qmv-adjust-summary" in qmv_js and "qmv-adjust-pill" in qmv_js
    assert "details.qmv-adjust" in shell_css

    # CSS modern patterns & calm motion (no -4px bounce)
    assert "scrollbar-color: var(--scrollbar-thumb) var(--scrollbar-track);" in shell_css
    assert "@supports not (scrollbar-color: auto)" in shell_css
    assert "border-block-end: 3px solid var(--accent);" in shell_css
    assert "details.lib-fold::details-content" in shell_css
    assert "transform: translateY(-4px)" not in shell_css
    assert "transform: translateY(-3px)" not in shell_css

    # i18n parity for all new Library & Lyric Video layout keys
    new_keys = (
        "lib.count", "lib.count_filtered", "lib.search_clear", "lib.sort_prefix",
        "lib.filter_no_source", "lib.path_btn", "lib.search_empty", "lib.search_add",
        "lib.filter_empty", "lib.filter_reset", "lib.pick_song_hint", "lib.ws_done",
        "lib.ws_mv_no_audio_hint", "lib.import_tabs_label", "lib.import_tab_yt",
        "lib.import_tab_file", "lib.import_tab_stems", "lib.import_yt_hint",
        "lib.import_file_hint", "lib.stems_help_toggle", "lib.shift_help_toggle",
        "lib.hero_lyric_on", "lib.hero_open_source",
        "lv.row_style", "lv.row_colors", "lv.row_size", "lv.row_lead",
        "qmvl.adjust_expand", "qmvl.adjust_collapse",
    )
    for key in new_keys:
        assert f'"{key}":' in zh, f"Missing zh key {key}"
        assert f'"{key}":' in en, f"Missing en key {key}"

    if shutil.which("node"):
        for path in (
            ROOT / "web" / "js" / "library.js",
            ROOT / "web" / "js" / "lyric-video.js",
            ROOT / "web" / "js" / "qmv-lyrics.js",
            ROOT / "web" / "js" / "i18n.zh-TW.js",
            ROOT / "web" / "js" / "i18n.en.js",
            ROOT / "web" / "js" / "main.js",
        ):
            proc = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True, encoding="utf-8")
            assert proc.returncode == 0, f"{path.name}: {proc.stderr}"
