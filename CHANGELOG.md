# Changelog

## Unreleased

### Changed
- **Library (`歌曲庫`) UI/UX redesign** (`web/index.html`, `web/js/library.js`, `web/js/lyric-video.js`, `web/css/style.css`, `web/js/i18n.zh-TW.js`, `web/js/i18n.en.js`, `tests/test_ui_ux_improvements.py`):
  - Full-height sticky left sidebar with song count badge, compact search bar with clear button, 4 live-counted quick-filter pills (`全部` / `待匯入` / `待做 MV` / `已有 MV`), smart empty-search 1-click add-song button, slim themed scrollbar (`scrollbar-color` + WebKit fallback), and compact footer popover for the library folder path.
  - Right song detail upgraded with a Hero overview card (meta chips + 3 workspace launch cards with live completion badges, plus an MV shortcut on unimported songs for `director.json`), an accessible 3-tab import panel (`YouTube 連結` / `本機音檔／影片` / `分軌輸入` with keyboard navigation & `hidden="until-found"`), unified `.lib-card` / `.lib-fold` collapsible cards with smooth chevron disclosure, folded secondary help notes inside stem/shift sections, and a cleaner 2-column form grid in Lyric Picture step ②.
  - Calm dark-studio motion across all 3 themes (`studio` / `classic` / `day`): removed vertical jump on `.panel:focus-within` and `.item:hover` in favor of subtle border/surface highlights.
  - Upgraded `手動調整字幕時間（N 句）` (`web/js/qmv-lyrics.js`) into a clearly clickable expandable bar with an accent border and dynamic `點擊展開` / `點擊收合` pill badge.
- **Library lyric picture larger overlay default & subtitle size selector** (`workers/lyric_video.py`, `app/api_lyricvideo.py`, `web/js/lyric-video.js`, `web/js/i18n.zh-TW.js`, `web/js/i18n.en.js`, `web/manual/manual.zh-TW.html`, `web/manual/manual.en.html`, `tests/test_lyric_video.py`): enlarged default subtitle size for `"overlay"` (`字幕疊在原本的畫面上`) by ~52% (`h * 0.05` → `0.076`, `54 px` → `82 px` at 1080p; portrait cap `w * 0.048` → `0.072`, `29 px` → `44 px` on `608x1080`) while keeping `"plain"` at `92 px` default, and added a remembered `font_size` selector (`small` / `medium` / `large` / `xlarge`, scales `0.8` / `1.0` / `1.2` / `1.4`) with full backward compatibility for existing lyric pictures without `font_size`.

## v1.4.0 (2026-12-28)

Update: copy the files over as in *Updating* in the README. No need to re-run `install.bat`.

### Added
- **MV `director.json` per-character karaoke timings (`shots[].char_times`)** (`app/mvstudio/director.py`, `app/mvstudio/subtitles.py`, `app/api_mv.py`, `web/mv/lyric-motion.js`, `web/mv/index.html`, `web/mv/i18n.en.json`, `DIRECTOR_JSON_SPEC.md`, `tests/test_mv_char_times.py`): optional strictly increasing absolute timestamps (in seconds, excluding spaces and punctuation) on `lyric` shots are validated on import and preserved across save, reload, board switching, template export, project export/import, live preview, and GPU/CPU rendering. Line appearance keeps the `director_subtitle_lead` (`0.50` s default), while character highlights follow `char_times` directly without subtracting `karaoke_advance` (`0.30` s default). Added defensive length validation in `subtitles.authored_times()`, `/api/mv/karaoke_times` coverage metadata (`has_char_times`, `char_times_lines`, `lyric_lines`), independent subtitle tracking in Live Preview even when `lead=0` and `lyric_animation='off'`, and `#directorCharTimesNotice` UI status (hiding the false "no word timings" notice when all lyric lines are authored).
- **MV `director.json` no-audio-required hint callout** (`web/mv/index.html`, `web/mv/i18n.en.json`, `tests/test_ui_ux_improvements.py`): added a high-contrast amber callout (`.mv-no-audio-tip`) noting that a song title created in the Library is enough to create an MV project and import `director.json` without importing audio first, shown consistently under the master audio deck, in the director import modal, in the Director external-script pane, and in the new-project modal.

### Changed
- **MV GPU subtitle texture upload cache** (`app/mvstudio/gpu_render.py`, `tests/test_mv_char_times.py`): `GpuFrameSession.upload_karaoke()` now tracks the last uploaded source `PIL.Image` by strong reference (`_kara_src`) and skips redundant `tobytes()` + GPU texture uploads when consecutive frames share the same `subtitles.Track` strip instance (also avoiding redundant `.convert("RGBA")` calls when already RGBA).
- **Library upload dropzone border visibility** (`web/css/style.css`, `tests/test_ui_ux_improvements.py`): strengthened `.dropzone` dashed border contrast and vertical spacing across dark and light themes so drag-and-drop areas stand out clearly.

### Fixed
- **Sing post-production preset loudness matching (`levelMatch`)** (`web/sing/recording-soften.mjs`, `web/sing/recording-process.mjs`, `web/sing/recording-stages.mjs`, `web/sing/recording-scenes.mjs`, `web/sing/recording-post.mjs`, `web/sing/recording-stage-ui.mjs`, `web/sing/i18n-catalog.mjs`, `tests/test_sing_presets.py`, `tests/test_sing_segment_ui.py`): added opt-in K-weighted dry-vocal level matching (`levelMatch: true`) so built-in presets change timbre without pushing vocals +7–12 dB louder or pulling the backing track down after loudness normalization, while keeping legacy saved recipes without `levelMatch` bit-for-bit unchanged. Includes a clean dry-tone cache key with baseline `raw` caching and 0-render dry fast-path, a `-50 dBFS` secondary gate fallback for very quiet vocals, `levelMatch` preservation across `setEffects()` / `readEffects()` / `#post-effects-reset` / `stageRecipe()` / `applyPackage()` / A-B switching, and an advisory volume-reset notice (without altering user sliders) when upgrading a legacy non-100% mix to a new preset.

## v1.3.0 (2026-12-27)

Update: copy the files over as in *Updating* in the README. No need to re-run `install.bat`.

### Added
- **Sing unscored-region mask panel moved to scoring section** (`web/sing/index.html`, `web/sing/mask-editor.mjs`, `web/sing/style.css`, `web/sing/i18n-catalog.mjs`, `tests/test_ui_ux_improvements.py`): moved `#mask-panel` (`不計分區間遮罩（選用）`) out of `#prepare-settings` into `#score-section` as a collapsed-by-default `<details>` card with a live `已設 N 段` count badge and `避免和聲與誤判人聲列入計分` hint (preserving all existing saved masks).
- **MV jump & library loading speedup** (`tests/test_ui_ux_improvements.py`):
  - **Single-pass MV iframe boot & lightweight refresh** (`web/js/mv.js`, `web/js/main.js`, `web/mv/sign2mv-mv.js`, `web/mv/index.html`): passing `songId`/`renderId` via iframe query params eliminates 2–3× redundant `initStudio()` / `loadProject()` calls on entry, `sign2mv:refresh` now refreshes only project/audio lists (`refreshOnly: true`), and Home recent workspace buttons dispatch `open-workspace` so switching to another song works immediately.
  - **Media probe cache** (`app/mvstudio/core.py`): `probe_media_file()` caches successful `ffprobe` / WAV-intro results by `(path, mtime_ns, size)` (LRU max 512; errors are never cached).
  - **Persistent recordings summary index** (`app/renders.py`, `app/sing_archive.py`): `saved_takes()` adds a short-lived in-memory snapshot invalidated by an archive revision counter plus a compact `.takes_index.json` on disk (storing relative audio filenames) so restarts skip re-parsing unchanged `metadata.json` files across large recording archives.
  - **Sing recordings ETag / `304 Not Modified` cache** (`app/api_sing.py`, `web/sing/recording-store.mjs`, `web/sing/recording.mjs`): `GET /sr/recordings` returns a revision-based `ETag` and `304 Not Modified` when unchanged, and mutation endpoints return `X-Archive-Prev-ETag` / `X-Archive-ETag` for safe in-place client updates without stripping any fields or re-downloading the full archive on every song load.
  - **Fix `GET /sr/library` N+1 song scan & cache `reference.json` summaries** (`app/api_sing.py`): eliminated re-reading every `song.json` inside the per-reference loop (`O(N²)` → `O(N)`) and cached lightweight `reference.json` summary fields by `(mtime_ns, size)`, cutting `/sr/library` on a 60-song / 79-ref library from ~2 s/call to ~15 ms.
- **UI/UX improvements, phase 3 (Home quick-resume, clean Jobs view, native dialogs, compact help)** (`tests/test_ui_ux_improvements.py`):
  - **Home recent work panel** (`web/index.html`, `web/js/main.js`, `web/css/style.css`): displays the 5 most recently updated songs with `分軌 / 唱錄 / 翻唱 / MV` stage badges and one-click jump buttons to Sing, MV, Cover, or the song in Library.
  - **Hide dev test-job controls**: the demo job row in `#page-jobs` is now hidden by default and revealed only with `?debug=1`.
  - **Unified native `<dialog>` modals** (`web/js/ui.js`, `library.js`, `cover.js`, `qmv-lyrics.js`, `web/mv/index.html`): added `promptDialog()` and `mvConfirmDialog()` with modal overscroll containment and safe Cancel focus, removing all bare `prompt()`/`confirm()` calls in `web/js/` and upgrading MV's main destructive actions (`deleteSelectedProjects`, `resetCleanWorkspace`, director re-align, `clearAllSceneImages`, `deleteScenesShift`).
  - **Collapsible secondary help disclosures** (`web/sing/index.html`, `web/sing/style.css`, `web/sing/i18n-catalog.mjs`, `web/mv/index.html`, `web/mv/i18n.en.json`): folded verbose multi-line `.help` blocks behind `<details class="help-fold">` / `<details class="mv-help-fold">` while keeping all DOM IDs and existing i18n strings intact.
- **UI/UX improvements, phase 2 (theme sync, cross-page MV progress, Library indicators)** (`tests/test_ui_ux_improvements.py`):
  - **Unified theme sync & compact iframe chrome**: switching the shell theme (`studio`/`classic`/`day`) now syncs live into both the Sing and MV iframes (with full light `day` themes added to both); embedded Sing hides its duplicate `<header>` and `.studio-intro` banner, and MV Studio's topbar collapses its 4 permanent rule pills into a compact `ℹ️ 使用須知` popover.
  - **Cross-page MV render progress**: full MV Studio renders now report live progress via `postMessage` to a clickable `#mv-progress-pill` in the main header (with `/api/jobs` fallback), and display a completion toast with a `去看成品` button when rendering finishes while browsing another tab.
  - **Library sort, filter & stage indicators** (`app/api_songs.py`, `web/index.html`, `web/js/library.js`): `/api/songs` now returns `stages` (`stems`/`sing`/`cover`/`mv`) and `updated_at`; the song list adds sorting (newest imported / recently updated / largest size / title), MV-status filtering (`全部歌曲` / `尚未做 MV` / `已有 MV`), and 4 compact stage status pills per song.
- **UI/UX improvements (MV Studio & Sing workspace)** (`tests/test_ui_ux_improvements.py`):
  - **Searchable MV project picker & manage mode** (`app/api_mv.py`, `web/mv/index.html`, `web/mv/i18n.en.json`): `/api/mv/projects` now returns `board` (`director`/`simple`) and `has_other_board` sorted newest-first by `mtime`; the top bar replaces the flat checkbox wall with a searchable `📂 全部專案` popover (filter by `導演版`/`極簡版`/`已出片`, sort by recent/title), 5 quick-switch chips with board/rendered badges, and a dedicated `🗂️ 管理專案` batch-delete mode.
  - **Double-board render guard** (`app/api_mv.py`, `web/mv/index.html`): `/api/mv/project/{slug}` returns `board_guard` (`active_board`, `active_photos`, `other_board`, `other_photos`, `rendered_board`); pressing render opens a native confirmation `<dialog>` if the active board has no photos while the other board has photos, or if the active board differs from the existing rendered MP4 (offering a one-click switch back).
  - **MV Studio editing QoL**: added optional floating `📌 釘選預覽` mini-preview when scrolling the gallery/timeline, visible `#saveStatusBadge` autosave indicator (click to retry on error), 40-step timeline/metadata Undo/Redo (`Ctrl+Z` / `Ctrl+Y`), and global playback/edit shortcuts (`Space`, `←/→`, `Shift+←/→`, `Ctrl+S`, `Esc`).
  - **3-tab Sing workspace** (`web/sing/index.html`, `style.css`, `navigation.mjs`, `sign2mv-embed.mjs`, `recording-post.mjs`, `i18n-catalog.mjs`): split the long vertical page into `🎤 練唱與錄音`, `🎚️ 錄音後製與 A/B 精修` (with a `新錄音` badge when a new take is saved), and `🎙️ 收音與延遲校正` while keeping all DOM IDs, `.layout` direct children, and workflow auto-jumping intact (and always keeping `#local-section[data-state="warning"]` visible).
- MV, **per-shot transition parameters** (`duration`, `strength`, `softness`): customize each boundary's transition style, duration (`0.05`–`3.00` s), intensity (`0.0`–`2.0`), and edge/easing softness (`0.0`–`1.0`) via the new `🎛️ 逐鏡轉場` modal (with looping live preview canvas) or per-row `🎞️` buttons in the timeline editor, and via object syntax in `director.json` (`"transition": {"style": "filmburn", "duration": 1.1, "strength": 0.75, "softness": 0.6}`).
  - Implemented consistently across `app/mvstudio/core.py` (`normalize_transition_spec`, `transition_specs`, per-boundary `frame_bounds`), `app/mvstudio/transitions_more.py`, `app/mvstudio/shaders/transitions.frag`, `app/mvstudio/shaders/transitions_more.glsl`, `app/mvstudio/gpu_render.py`, `app/mvstudio/director.py`, `app/api_mv.py`, `web/mv/transitions-gl.js`, and `web/mv/index.html` (`tests/test_mv_transition_params.py`). Default `(strength=1.0, softness=0.0)` matches prior renders identically.
- `DIRECTOR_JSON_SPEC.md` §0 & §2.2.1: clarified that `transition` is selectable across all 32 names and should match each scene's mood/context while maintaining variety across the film (avoiding monotonous repeated `fade` joins).
- `DIRECTOR_JSON_SPEC.md` §2.3: added a validator-verified **118-recipe Parameter Variations table** (`參數變身配方`) showing how `color`, `size`, `density`, `speed`, `direction`, `region`, and `on`/`off` transform the 40 GPU effects into 100+ distinct looks, backed by `test_rule_parameter_variations_all_validate()` in `tests/test_mv_shot_effects.py`.
- MV, **22 more GPU shot effects** (40 in all; `app/mvstudio/shaders/shot_effects_more.glsl`): 極光 `aurora`, 閃電 `lightning`,
  星光閃爍 `starlight`, 煙火 `fireworks`, 彩虹 `rainbow`, 天燈 `sky_lanterns`, 螢火蟲 `fireflies`, 火星 `embers`, 泡泡 `bubbles`,
  散景光斑 `bokeh_lights`, 煙霧 `smoke`, 彩紙 `confetti`, 愛心 `hearts`, 蒲公英 `dandelion`, 燭火光 `candlelight`,
  水光波影 `caustics`, 熱浪 `heat_haze`, 鏡頭眩光 `lens_flare`, 掠過車燈 `passing_light`, 霓虹光 `neon_glow`,
  玻璃雨珠 `glass_rain`, 老電影 `old_film`. All take a region and a speed. The first 18 render exactly as before.
  - Director Rule 2.3 lists them, and now tells the AI director to use effects wherever a picture supports one
    and to plan every picture from its lyrics and its effects together.
  - Effects take optional `color` (one to three), `size` and `density` where they suit; leaving them out keeps the built-in
    look. The effects panel has the same controls, and the Rule has a table of pairings by mood.
- MV, **ten more photo transitions** (30 in all): 快速甩鏡 `whippan`, 衝刺變焦 `crosszoom`, 數位故障 `glitch`, 水波漣漪 `ripple`,
  漩渦扭轉 `swirl`, 像素方塊 `pixelate`, 水墨暈染 `ink`, 底片漏光 `filmburn`, 翻頁 `pageturn`, 愛心展開 `heart`
  (`app/mvstudio/shaders/transitions_more.glsl`, `app/mvstudio/transitions_more.py`, `web/mv/transitions-gl.js`). The live
  preview runs the render's own shader; the CPU render draws the same pictures.
  - A project made before keeps drawing "in order" / "random" from the first 20 (`transition_pool`), so rendering it again
    gives the same video. Choosing the mode again or 🎲 重新抽 draws from all 30; new projects do from the start.
  - Director Rule: new Section 2.2.1 lists every transition name and when to use it.

### Fixed
- Fixes from a review of the whole program (`tests/test_review_fixes.py`):
  - MV timeline: a gap (after deleting a line, or an edited time) no longer makes everything after it come early: the picture before it is held, in the render and in the live preview; overlaps are cut. Deleting a line gives its time to a neighbour.
  - MV editing: lyric text, notes, inserted and deleted lines are saved by themselves; a save that fails is said and tried again, and a waiting one is sent before the project is switched or the page is left. Pasted lyrics that were not aligned yet are kept over a reload. Cancelling the LRC / library-times question no longer clears the 🔒 anchors.
  - MV photos: a `photos.json` that cannot be read for a moment, or is damaged, no longer moves every photo to `not_imported/`. Renumbering photos is all or nothing. Anchored lines are matched by their words, so a line put in before them does not shift them.
  - MV AI cards: one run at a time (two requests could both draw, and pay twice); a finished cloud picture is put in place again after a file lock, and kept in `<project>/not_placed/` if it cannot be; a project with work in progress is not deleted, imported over or stripped of its cards. Restyled or converted director photos stay on their own board.
  - MV project import: importing a project over itself works, and photos go to the storyboard they came from.
  - MV render: warnings from ffmpeg can no longer stall the GPU render, an encoder that ends early hands over to the next one, a GPU error is told with the result (the CPU version has no cinema lighting or shot effects), and a `'` in the library path works.
  - Quick MV and transcription: words heard belong to the audio they were heard in; switching songs while Whisper listens no longer writes into the other song.
  - Songs from tracks (分軌): importing other tracks again makes new covers, keys and sing references instead of reusing the old ones; an offset typed by hand is kept when a role changes or a file is added.
  - AI cover: a change made just before switching songs is saved, to the right song; retraining a voice keeps the old model until the new one is in place; importing instrument sounds likewise.
  - Settings are never reset or overwritten when `settings.json` is locked; the JSON files written by the server and workers wait for OneDrive and antivirus locks.
  - Uploads that were refused, cancelled or cut off are removed from the temporary folder. A YouTube video over 15 minutes, or a live one, says so. The microphone of the 本機相容收音 mode is given up after 25 seconds of silence instead of waiting for ever. The folder dialog opens once.
  - Installer: a download that was complete but not renamed is used, a part file that does not fit is started over, and the MV page is told what the self-check found.
  - English: 23 texts of the per-shot transition panel were never translated; new messages added.
- MV Studio, director script import & credits (`DIRECTOR_JSON_SPEC.md` §5):
  - Outro shots with a usable designated photo now default to `display: "photo_text"` (`照片＋字`) on import and external photo resync instead of a name card; explicit user choices (`display_user: true`) on the same outro scene are preserved, while legacy unflagged `"card"` defaults do not mask the photo.
  - Added independent `arranger` (`編曲` / `Arrangement`) credit end-to-end across director JSON import/export (`credits.arranger`), project create/save/load/board switching, MV UI form & new-project modal, live preview, rendered overlay/title card, render cache key (`header_sig`), and `web/mv/i18n.en.json` (`app/mvstudio/core.py`, `app/mvstudio/director.py`, `app/api_mv.py`, `web/mv/index.html`, `web/mv/sign2mv-mv.js`, `tests/test_mv_photos.py`).
  - Director-board subtitle lead (`字幕提前顯示` / `director_subtitle_lead`) now defaults to `0.50` s (explicit `0.00` still disables it; simple boards stay at `0.0`) (`app/mvstudio/lyric_style.py`, `app/mvstudio/director.py`, `web/mv/lyric-motion.js`, `web/mv/index.html`, `tests/test_mv_subtitles.py`).
- MV, cloud AI pictures (`app/mvstudio/cloud_image.py`, `workers/card_cloud.py`, `app/api_mv.py`, `web/mv/index.html`):
  - Google shut down two of the three offered Gemini models on 2026-06-25, the default among them. The list now has
    `gemini-nano-banana-2.1` (default), `gemini-3-pro-image` and `gemini-2.5-flash-image`; saved old names are replaced.
  - A batch says how many pictures it will draw before it starts, and draws only the shots without a picture (a
    director script used to be drawn and charged from the start again). Redrawing all is asked for separately.
  - A request that got no answer is no longer sent again by itself (it may have been charged); the wait is 300 s.
  - One refused picture no longer stops the batch: the others are drawn and the refused ones are named.
  - Keys are kept in `<local root>/config/api_keys.json`, outside OneDrive when the application is inside it; an
    existing file is moved there.
  - Clear messages for a wrong key (Google answers HTTP 400), no credit, too many requests, a retired model.
- Windows / OneDrive file-lock resilience: centralized `atomic_replace()` in `app/settings.py` (exponential-backoff retry on `WinError 5/32/33`, in-place copy fallback for regular files, and `.tmp` cleanup) and applied it across server and worker JSON/media atomic writes (`app/settings.py`, `app/library.py`, `app/cover.py`, `app/api_sing.py`, `app/api_cover.py`, `app/api_lyricvideo.py`, `app/api_quickmv.py`, `app/mvstudio/core.py`, `app/mvstudio/director.py`, `app/api_mv.py`, `workers/common.py`); batched `core.accept_photos()` so director script import, external photo resync, and project import update `photos.json` at most once per batch (`tests/test_mv_photos.py`).
  - `project.json` is never overwritten in place: when it stays locked after the retries, saving reports the error and the
    saved project is left as it was.

### Removed
- MV Studio: removed the top-left red badge feature (`badge` / `badge_enabled` fields, drawing code, cache key, UI checkbox/input, live preview badge, and i18n strings) from `app/mvstudio/core.py`, `app/api_mv.py`, `web/mv/index.html`, and `web/mv/i18n.en.json`. Legacy `project.json` files containing those keys load cleanly with the keys stripped and no longer draw the badge.

## v1.2.0 (2026-12-20)

Run `install.bat` once after updating if you want the optional hair and clothing mask model (it is also offered by
the MV page's model button). Nothing else needs reinstalling.

### Added / Changed
- MV, **storyboard picture studio** with three routes (`web/mv/index.html`, `app/api_mv.py`):
  - **A, cloud AI (bring your own key)**: Google Gemini image models and the OpenAI Images API, with up to three
    character reference photos (`app/mvstudio/cloud_image.py`, `workers/card_cloud.py`; standard library and
    Pillow only, runs on the CPU lane). Keys are kept only in `config/api_keys.json` (git-ignored, shown masked;
    `GEMINI_API_KEY` / `GOOGLE_API_KEY` / `OPENAI_API_KEY` also work) and a free connection test is offered.
  - **B, local and free**: the CPU styles, and FLUX.2 klein on the GPU, which can now take the reference photos
    (`workers/card_sana.py`, scaled to 768 px for 8 GB cards, falls back to text only).
  - **C, an outside AI**: download or copy the AI Rule (`GET /api/mv/director/rule`), import its director JSON,
    pick or change the picture folder (Windows folder dialog) and re-sync changed pictures
    (`POST /api/mv/director/resync_photos`).
  - Per-project character / costume reference photos (`<project>/refs/`, up to 3), which can also be generated
    (`POST /api/mv/refs/generate`, cloud or local).
- MV, **simple and director boards**: one project keeps two storyboards and switches between them without losing
  either one's timing or pictures (`director.switch_board`, second board under `alternate/`). With timeline sync
  the director board takes its timing and text from the script, so no lyric import or Whisper pass is needed.
- MV, **GPU per-shot effects** (`app/mvstudio/shot_effects.py`, `shaders/shot_effects.glsl`, `web/mv/shot-effects.js`):
  moving light, bloom, lens breathing, rain, snow, petals, leaves, dust, water, mist, curtain, foliage,
  foreground, spatial camera, breathing, hair and gaze; set by the director JSON (`shots[i].effects`), by hand per
  picture, or suggested automatically. Optional MediaPipe Selfie Multiclass model (~16 MB) for hair and clothing.
- MV, **scene and object focus pulls** for any song (`app/mvstudio/scene_focus.py`, `focus.py`): with GPU
  Cinema Mode and rack focus on, focus can move between textured near and far details, not only faces; the
  sharpness of intended targets is checked after rendering (`focus_checks` in `verify/verify_report.json`).
- MV, **lyric colours** (`app/mvstudio/lyric_style.py`): fixed, unsung and sung colours, each solid or a two-colour
  gradient (horizontal, vertical, diagonal), saved per project.
- `DIRECTOR_JSON_SPEC.md`: rewritten AI Rule (delivery contract, focus intents, effects table); still
  `sign2mv.director.v1`, old scripts keep working.
- English interface strings and both manuals updated.
- `installer/requirements/engine.lock.txt` now pins `moderngl`, `glcontext` and `mediapipe` (as installed by
  v1.1.0's fallback), so a fresh install gets the GPU Cinema packages from the lock file.

## v1.1.0 (2026-12-19)

Run `install.bat` once after updating: it adds `moderngl` and `mediapipe` to the engine environment and, inside
OneDrive, moves where the runtime lives (see the first entry).

### Added / Changed
- Inside OneDrive, the large re-downloadable or fast-changing folders no longer sit in the synced folder:
  `runtime\`, the downloadable `models\` and `logs\` go to `<OneDrive parent>\SIGN2MV_runtime` (for
  `D:\OneDrive\SIGN2MV` that is `D:\SIGN2MV_runtime`). Code, `library\`, `config\` and trained voices
  (`models\voices`) stay in the OneDrive folder. The place can be set with `SIGN2MV_LOCAL_DIR` or a
  `local_data_dir.txt` next to `install.bat`; outside OneDrive everything stays in the one folder as before.
  `app/paths.py` (`Paths.local_root`), `install.bat`, `start.bat`, `installer/`, `workers/common.py`;
  `tests/test_onedrive_paths.py`.
- MV, **GPU Cinema Mode** (`app/mvstudio/gpu_render.py`, `cinema.py`, `shaders/`): 1080p 60 fps compositing on the
  GPU (OpenGL 3.3 via `moderngl`, 16-bit), with camera motions, transitions, haze and light looks; optional rack
  focus, dynamic occlusion and 2.5D parallax from a depth model (`depth.py`, Depth Anything V2 Small, ~99 MB) and
  safety-gated portrait micro-expressions from face landmarks (`micro_expr.py`, MediaPipe FaceLandmarker,
  ~3.7 MB). Both models are optional; the MV page has a button to download them (`installer/fetch_models.py
  --only-cinema`). Self-check reports `gpu_mv_render`, `mediapipe_ok` and the two models.
  `tests/test_gpu_mv_render.py` (needs an OpenGL 3.3 GPU).
- MV, **Director JSON** (`app/mvstudio/director.py`, `DIRECTOR_JSON_SPEC.md`, `sign2mv.director.v1`): import a
  storyboard (shots with timing, picture, camera and cinematography fields, credits, cinema settings) written by an
  AI or by hand; a template and the rule text can be copied from the MV page for an AI to follow.

## v1.0.0 (2026-12-18)

First release of **SIGN2MV_OneDrive**, the copy of SIGN2MV that is installed and runs entirely inside a OneDrive
folder (here `D:\OneDrive\SIGN2MV`). Based on SIGN2MV v1.1.1; versions of this copy start again at v1.0.0. Updating
an existing install: copy the files over as in *Updating* in the README, then run `install.bat` once (Python is now
pinned to 3.12.16).

### Added / Changed
- Install fully inside a OneDrive folder, with no links or junctions (OneDrive cannot sync them): Python is pinned
  to 3.12.16 (`installer/manifest.json`, `install.bat`) so every environment points at uv's real
  `cpython-3.12.16` folder; the installer repoints existing environments there and removes uv's `cpython-3.12`
  junction on every run; the self-check reports any link or junction left in the folder.
  `tests/test_onedrive_links.py`.
- AI picture model (`workers/card_sana.py`): where Windows allows links, Hugging Face links the snapshot files to
  its blobs; after the model is found or downloaded each blob is moved (or copied, when two links share one) into
  its link's place, the layout Hugging Face itself uses where links are not allowed.
- Sing page, post-production split into **stages 1-6 plus FX** (`web/sing/recording-stages.mjs`,
  `web/sing/recording-stage-ui.mjs`); each stage can be auditioned or exported as the result up to that stage.
  13 more one-click packages (vocal fixes; Mandarin and Taiwanese songs) with intensity levels, locks, personal
  presets (kept in the browser) and conflict warnings. A/B: an "adjusting group A/B" bar, and reset only the
  current group. A bypass switch for the creative FX; FX tails count in the preview length. Local region volume
  and voice volume are applied in the PCM pass; an error when the preview start is past the end of the recording.
- Update check, README and manual: point at this repository (`nilson0606/SIGN2MV_OneDrive`) instead of SIGN2MV.

### Fixed
- Sing & record: after the lyric picture is made again (a new file, the old one deleted) the player follows the
  new file when the page is shown again or the song changes, instead of needing F5 before
  「從頭開始唱且評分」 could play.
- Song media (`/media`) is sent with `Cache-Control: no-cache`, so the browser never plays a kept copy of a file
  that has since been replaced.

## v1.1.1 (2026-12-13)

### Added / Changed
- Library, lyric picture: **🎧 Transcribe the lyrics** (「自動聽寫歌詞」) for a song without lyrics. What Whisper
  heard goes into the lyrics box, one line a segment, for the user to correct there before timing the lines; the
  box is replaced only after asking. It is the same Whisper result as the timing (`whisper.json`, made first when
  the song has none, after the same question about the audio shift). Whisper writes Mandarin in Simplified,
  Traditional or both (measured on the 22 songs heard so far: 872 Simplified-only and 755 Traditional-only
  characters), so the text is put into Traditional the way OpenCC's s2tw does (`app/s2t.py`, OpenCC's own
  dictionaries in `app/opencc/`); characters already Traditional stay, songs with kana are left as heard.
  `POST /api/songs/{id}/quickmv/lyrics/heard`, `tests/test_lyric_dictation.py`.

### Removed
- The temporary stall report from the library page (`web/js/diag.js`, `POST /api/diag`, the `diag:` lines in
  `server.log`), added 11-12 to find a freeze of the SIGN2MV window during the audio-shift preview. The freeze has
  not come back. Closing the preview's audio device when it stops (the fix found then) stays.

## v1.1.0 (2026-12-11)

### Added / Changed
- Sing page, post-production (`web/sing/recording-store.mjs`, `web/sing/recording-post.mjs`, `web/sing/recording.mjs`,
  `web/sing/style.css`, `web/sing/i18n-catalog.mjs`): highlight the currently selected recording and all versions
  sharing its original clean vocal lineage (`recordingLineageRoot()` + `rootId` persistence on remixes) with a unified
  golden highlight and status badge across the recording selectors and saved takes list (`tests/test_sing_presets.py`).
- Sing page, post-production (`web/sing/recording-repair.mjs`, `web/sing/index.html`, `web/sing/recording-audition.mjs`,
  `web/sing/recording-post.mjs`, `web/sing/i18n-catalog.mjs`): add an adaptive **Auto Phlegm / Throat-Rattle Cleanup**
  (`phlegmClean` / 「卡痰／喉嚨呼嚕聲自動淨化」) toggle in `🩺 常見瑕疵自動補救` that detects glottal subharmonic rattle (`0.5×` pitch /
  half-integer diplophonia) and 1.1–5.6 kHz inter-harmonic mucus rasp on voiced vowels, suppressing subharmonics and
  inter-harmonic valleys with period-doubling octave protection while sparing clean notes, vibrato, and unvoiced
  consonants (`tests/test_sing_presets.py`).
- Sing page, segments: boundaries on the timeline can no longer be dragged or moved with the arrow keys; a small
  slip of the mouse (or an arrow key after a click) moved them. Clicking a boundary still selects it, and its time
  is changed under **Edit boundaries / Segment names** (time field, Earlier / Later). `tests/test_sing_segment_ui.py`.
- Sing page, post-production: ten more **✨ one-click studio presets** (20 in all), by genre and venue: Acoustic Folk,
  Smooth R&B, Rock Power, Jazz Lounge, K-Pop Shine, Late-Night Love Song, Classic Oldies, Live Concert, Hymn Choir,
  Dream Pop (`studioMasterPresets` in `recording-scenes.mjs`; the existing slider round-trip and uniqueness tests
  cover them).
- Sing page, **🎛️ vocal special FX**: ten more (30 in all, 6 groups): 🧸 Toy Speaker and 📟 Walkie-Talkie (a burst of
  static when each line ends, from the PCM pass like AM radio's static) in *Vintage & Devices*; a new *Echoes &
  Venues* group (🎤 Karaoke Echo, 🛁 Bathroom, 🏟️ Stadium, 🕳️ Cave, 🎸 1950s Slapback) and *Modulation & Filters*
  group (👥 Choir, 🌀 Phaser, 🦆 Auto-Wah that opens with the voice's loudness). All Web Audio except the squelch;
  no compressor, the dry voice is never delayed, rooms and echoes are DelayNode feedback loops with Butterworth
  filters (Web Audio reads a low/high-pass Q in dB, so 0 dB already peaks and long loops grew instead of fading).
  `tests/test_sing_presets.py`: counts, i18n, graph invariants for all 30, the squelch's timing.
- Sing page, 7th auto-rescue toggle (`web/sing/recording-repair.mjs`, `web/sing/recording-repair-client.mjs`,
  `web/sing/index.html`, `web/sing/recording-post.mjs`, `web/sing/recording-audition.mjs`, `web/sing/i18n-catalog.mjs`,
  `web/sing/manual*.html`, `web/manual/manual.*.html`): add **走音／偏音自動微調修正** (`pitchDrift`,
  `#post-rescue-pitch`) to `rescueOptions` / **🩺 Auto-Rescue Fixes**, using zero-lag note-centered alignment to
  the song reference (with chromatic fallback when unreferenced, `±18`-cent deadzone sparing in-tune phrases,
  natural vibrato/octave preservation, and automatic yield when manual pitch correction or Auto-Tune is active),
  verified in `tests/test_sing_presets.py`.
- Sing page, inline editable A/B differences table (`web/sing/recording-audition.mjs`, `web/sing/index.html`,
  `web/sing/style.css`, `web/sing/i18n-catalog.mjs`, `web/sing/manual*.html`, `web/manual/manual.*.html`): turn
  `#post-audition-differences-table` into an interactive, two-way synced inline mixing console where every
  global A/B parameter renders matching range sliders, grouped dropdowns, number boxes, or toggles directly inside
  both A and B columns; new differences created in `#post-ab-editor` appear automatically, inline-edited rows stay
  pinned (`is-same` badge) when adjusted to match until cleared via `#post-audition-differences-prune`, and keyed
  DOM reconciliation preserves open dropdowns and slider focus (`tests/test_sing_segment_ui.py`).
- Sing page, creative vocal special FX (`web/sing/recording-special-fx.mjs`, `web/sing/recording-repair.mjs`,
  `web/sing/recording-repair-client.mjs`, `web/sing/recording-soften.mjs`, `web/sing/recording-audition.mjs`,
  `web/sing/recording-post.mjs`, `web/sing/index.html`, `web/sing/style.css`, `web/sing/i18n.mjs`,
  `web/sing/i18n-catalog.mjs`, `web/sing/manual*.html`, `web/manual/manual.*.html`): add a collapsible
  **🎛️ Creative Vocal Special FX** panel near the bottom of `#post-ab-editor` (off by default, single-select
  across **20 effects** grouped into 4 `<optgroup>` categories with a 0–100% mix slider, A/B independent,
  zero-latency dry/wet routing, and per-region overrideable in `effectRegions`), running as the final dry-vocal
  stage before spatial reverb/echo: **Pitch & Synth** (⚡ Auto-Tune, 🤖 Robot Ring-Mod, 👹 Demon -1 Octave,
  🐿️ Chipmunk +1 Octave, 🎙️ Deep Warm Baritone, 🎵 +5th Harmony Duet via phase-locked TD-PSOLA),
  **Vintage & Devices** (☎️ Vintage Telephone, 📢 Megaphone, 📻 Vinyl Turntable w/ voice-gated crackle,
  📡 AM Radio w/ voice-gated static, 📼 Retro Cassette wow/flutter, 🚉 Station Intercom), **Grit, Digital &
  Rhythm** (👾 8-Bit Bitcrusher, 🎸 Rock Overdrive, 〰️ 6 Hz Tremolo Gate, 🌬️ Airy Whisper), and **Space &
  Ethereal** (🌌 Space Flanger, ✨ Angelic +1 Octave Shimmer, 🌊 Underwater, 🎧 8D Auto-Pan), verified in
  `tests/test_sing_presets.py`.
- Sing page, post-production play bar visibility (`web/sing/index.html`, `web/sing/style.css`,
  `web/sing/recording-post.mjs`, `web/sing/i18n-catalog.mjs`): wrap `#post-audio` in `#post-audio-box` with a
  distinct border, status badge (`✨ 合成完成 · 立即試聽成品`), track title, inline result summary
  (`#post-audio-note`), active-play ring (`is-playing`), and subtle pulse (`is-fresh`, respecting
  `prefers-reduced-motion`), and smoothly scroll/focus the player box into view right after post-production
  remixing (`#post-remix`) completes (`tests/test_sing_segment_ui.py`).
- MV picture cards (`極簡_SVG` & `card_gemini`): enrich element density, storytelling props, and character
  expressiveness across all 4 vector styles (`svg_modern`, `svg_ancient`, `svg_cute`, `svg_scifi`) and all 16 shared
  architectural worlds (`card_gemini_svg_worlds.py`), while preserving Gemini's signature lighting and gradient
  polish: expanded `NATIVE_SVG_PROPS` (notes, paper planes, kites, four-leaf clovers, hanging Polaroids, cats,
  light rays, speech/dream bubbles, hourglasses, keys, phones, diaries, doors), full pose/arm rendering for
  `duo_hands`/`duo_hug`/`duo_sit`/`duo_lean`/`solo_pray`/`solo_wave`/`solo_dance` with song-consistent hairstyle
  variety, style-matched benches & ambient edge enrichment, and upgraded `still`, `over`, `mirror` (true rippled
  water reflection), `window`, `photo`, `globe`, `split`, and `memory` frames (`tests/test_mv_cards.py`).
- Sing page, offline post-production bus: sum vocals and backing linearly in 32-bit float (`offline: true` in
  `createRecordingMix` and `fixedRecordingMix`), removing the shared `-2 dBFS / 20:1` compressor from offline renders so
  loud vocal peaks no longer pump the backing track; `normalizeAudioBuffer()` now handles up to `24 dB` attenuation and
  `softLimitAudioBuffer()` transparently protects unnormalized renders (`tests/test_sing_presets.py`).
- Sing page, post-production presets & ducking: disable automatic backing ducking (`ducking: 0`) across all
  `studioMasterPresets` so backing levels stay steady by default, and upgrade the manual `#post-ducking`
  envelope (`nextDuckingState()` in `recording-process.mjs`) to a vocal-loudness-proportional,
  phrase-bridging smooth glide (`0.28 s` onset, `0.30 s` breath hold, `0.65 s` release, gentle `-3 dB`
  1.8 kHz pocket / `-1 dB` max broadband dip; `tests/test_sing_presets.py`).
- Sing page, browser mic permissions in `--app` mode: add `POST /sr/microphone/permissions` (`app/browser.py`,
  `app/api_sing.py`) and one-click buttons in both `#sign2mv-mic-note` and `#voice-settings` (`sign2mv-embed.mjs`)
  to open Microsoft Edge's site-permissions page for SIGN2MV's isolated `runtime/browser` profile (plus quick
  switching to native capture), so both browser and native capture modes are usable inside the standalone app
  window (`tests/test_sing_presets.py`).
- Sing page, native capture & recordings list: stop `recording.referenceChanged()` from re-fetching
  `/sr/recordings` on every UI control refresh (re-render the cached list synchronously instead), and add
  per-record JSON caching plus chunked streaming (`StreamingResponse`) to `GET /sr/recordings`
  (`RecordingArchive.list_encoded()`) so large recording archives do not stall the event loop / GIL during
  native WASAPI microphone capture (`tests/test_sing_presets.py`).
- Sing page, post-production: filter `#post-recording`, `#score-recording`, action buttons, `#post-delete-all`
  ("Clear this track"), and `#recording-list` to the currently loaded song and key by default (`#post-filter-current`,
  untick to view all songs), updating automatically when switching songs (`matchesRecordingReference()`).
- Sing page, post-production: set **🎧 Intimate Clean (Default)** (`intimate_clean`) as the initial B-slot preset
  whenever opening an unedited recording (set A keeps the pure dry original for instant A/B comparison, saved
  remixes retain their own settings, and files stay untouched until rendered; `tests/test_sing_presets.py`).
- Sing page, post-production: add independent 6th auto-rescue toggle **高頻噴麥／氣爆聲自動消除** (`hfPlosives`
  in `recording-repair.mjs`, `#post-rescue-hf-plosives`) targeting unvoiced 2.5–12 kHz air-blast bursts with fast
  3 ms attack while sparing sung vowels; tested in `tests/test_sing_presets.py`.
- Sing page, post-production: raise singer and backing/harmony volume sliders (`#post-voice-level`,
  `#post-backing-level`) and local vocal volume regions from `200%` to `300%` (`recordingVolume()`, `vocalEffects()`);
  live-capture balance remains `0–200%` and existing peak protection keeps mixes below clipping.
- MV picture cards: a new style, **極簡_claude・SVG** (Simple (Claude · SVG)). The same cards as 極簡_claude (the
  same places, people, plan and song look), painted as vector shapes and drawn by resvg-py (already installed for
  the 極簡_SVG styles): smooth gradients for sky, ground and water, soft shading on outlined shapes and round
  trees, soft glows for the sun, the moon and the rings around them, lit windows and lamps glowing at night, soft
  shadows. About 0.5–1.5 s a card (極簡_claude: 0.2–0.4 s). `app/mvstudio/card_claude_svg.py`; cardworld paints
  through a canvas class that can now be swapped. Without resvg-py the option is greyed out like the other SVG
  styles. Tested in `tests/test_mv_cards.py`.
- Library, lyric picture: the song title on the lyrics-only picture is bigger (72 px instead of 44 on the 1920×1080
  card), and the title and the subtitle lines each get a colour picker (defaults: the previous grey-blue title and
  white lines; the title colour applies to lyrics only, the line colour to both kinds). The colours are remembered
  and kept with the lyric picture; an invalid colour is refused (`lyricvideo_color`). Tested in
  `tests/test_lyric_video.py`.
- Colour picker (`web/js/color-pick.js`) instead of the browser's: 16 common colours, a hue strip, a light strip and
  the colour code. The browser's picker kept white white however its hue strip was dragged (white has no
  saturation), so the white subtitle colour could not be changed; here the hue strip always gives that hue.
- Sing page, post-production: fix A/B clip audition "Approximate loudness matching" (audition preview only; saved
  renders unchanged) to pre-render the paired slot on first playback and align using ITU-R BS.1770 K-weighted
  gated loudness (`tests/test_sing_presets.py`).
- Sing page, post-production: add collapsible **🩺 Auto-Rescue Fixes** checkbox panel (`#post-rescue-panel`) with 5
  adaptive offline vocal fixes in `recording-repair.mjs` (`harshHighs` with 1.0–2.1 kHz throat-squeeze relief,
  2.2–5.2 kHz de-harsh, and momentary `-1.6 dB` diffuse cushion; plus `loudPeaks`, `weakNotes`, `muddyBoxy`, and
  `plosives`) that leave well-sung phrases untouched and stack cleanly with presets; tested in
  `tests/test_sing_presets.py`.
- Tests: `tests/test_sing_presets.py` (run with Node) checks the sing page modules' syntax, that every studio preset
  and space scene round-trips through the page's sliders and stays selected, and the vocal DSP graphs.

### Fixed
- Sing page, manual pitch correction (`web/sing/recording-repair.mjs`): replace the causal double-EMA (`220 ms` +
  `speedMs`) tracker in `correctionCurve()` / `correctPitch()` with zero-lag note-centered median evaluation and
  zero-phase forward-backward smoothing, and pass a continuous voiced `activeMask` to `applyPitchCurve()` to
  eliminate ~340 ms overshoot into adjacent notes and zero-crossing dropouts (`tests/test_sing_presets.py`).
- Sing page, Auto-Tune special FX (`web/sing/recording-repair.mjs`, `web/sing/recording-repair-client.mjs`,
  `web/sing/recording-special-fx.mjs`): fix choppy phase-cancellation dropouts and mid-word vibrato chatter by
  tracking a smoothed pitch center (`base`) with `0.68`-semitone hysteresis, 60 ms min-hold, and reference-melody
  tie-breaking so vibrato never flips adjacent notes while still snapping output flat; bridging 1–4 frame vocal-scoop
  gaps; replacing single-peak pitch-mark picking with a phase-locked cycle-correlation tracker (`900 Hz` guide);
  keeping TD-PSOLA active across the continuous voiced phrase mask (`activeMask`); scaling retune speed/pull smoothly
  (17–55 ms); and removing uncompensated 6 ms lookahead `DynamicsCompressorNode` stages from `autotune` and
  `telephone` (`tests/test_sing_presets.py`).
- Sing page, segment recording UI (`web/sing/recording-segment-ui.mjs`, `web/sing/style.css`,
  `web/sing/i18n-catalog.mjs`): synchronize selected segment (`#segment-part` / `.segment-block` / persisted
  selection) and fine-tune boundary (`#segment-boundary` / `#segment-boundary-time` / `.segment-marker`)
  bidirectionally so switching segments updates the boundary selector and switching boundaries jumps to the
  corresponding segment; highlight the active `.segment-marker.selected` on the timeline; cache
  `#segment-boundary` `<option>` nodes to avoid resetting an open native dropdown during renders; and show
  adjacent segment numbers (`6（第 6／7 段）｜mm:ss.sss`, English template `6 (Seg 6/7) | mm:ss.sss`), verified by
  `tests/test_sing_segment_ui.py`.

## v1.0.1 (2026-12-06)

- Sing page, post-production: fix `vocalEffects()` default-echo normalization and align HTML slider `step` increments
  (`#post-hpf`, `#post-reverb-decay`, `#post-reverb-brightness`, plus `studio_silky_gemini` `deessHz`) so all 10 studio
  mastering presets and all 7 spatial scenes stay selected in their dropdowns cleanly instead of snapping back to
  custom. In v1.0.0, 9 of these 17 choices snapped back to custom right after being picked.

## v1.0.0 (2026-12-06)

First official release; the dated releases before it (2026.11.12 to 2026.12.02) led up to it.

- README and manual: training a voice model needs an NVIDIA graphics card in practice; AMD, Intel and other graphics
  cards are not used for AI work, so training runs on the CPU and may be too slow to finish.
- Library, lyrics over the original picture: the lines were drawn at the picture's own size, so over a 320x240
  picture they were 12 pixels tall and blurred together with the picture when the player enlarged it. A picture
  smaller than 1920x1080 is now enlarged to fit it first (aspect kept, square pixels, so DVD-style wide pixels no
  longer stretch the lines) and the lines are drawn sharp at that size. Larger pictures are unchanged. Remake an
  existing lyric picture to get the sharp lines; files get bigger (a 4.6-minute 320x240 song: 12 MB -> about 54 MB).
- Sing page, post-production: add a 4-preset dry-studio Gemini suite — **💎 Studio Bright (Gemini)**
  (`studio_bright_gemini`), **🔥 Studio Warm & Rich (Gemini)** (`studio_warm_gemini`), **⚡ Modern Tight
  Pop (Gemini)** (`studio_punch_gemini`), and **🫧 Silky Smooth Highs (Gemini)** (`studio_silky_gemini`) — expanding
  the mastering preset list to 10 presets backed by four new DSP modules in `recording-soften.mjs`: `clarity` (280 Hz
  mud cut, 3.6 kHz presence lift, 4.8–15 kHz harmonic exciter, 8.5 kHz shimmer), `warmth` (185 Hz chest body,
  even-harmonic tube saturation, 2.9 kHz de-harsh), `deharsh` (3.1 kHz glare dip, 220 Hz velvet body, parallel
  symmetrical waveshaper rounder, 11 kHz silky shelf), and `punch` (NY 10:1 parallel compression + invisible 19/29 ms
  stereo micro-space), with `post-clarity`, `post-warmth`, `post-deharsh`, `post-punch` sliders, A/B diffs, i18n, and
  manuals.
- MV picture cards (`極簡_SVG` & `極簡_gemini`):
  - Add 16 full-canvas architectural/environmental scene worlds (`card_gemini_svg_worlds.py`, `card_gemini_worlds.py`)
    stylised across modern, ancient, cute, and scifi engines (`amusement`, `observatory`, `lighthouse_cliff`,
    `shrine_torii`, `conservatory`, `sakura_crossing`, `concert_stage`, `aquarium`, `hotair_sky`, `alley_shops`,
    `windmill_valley`, `cathedral_hall`, `camp_bonfire`, `metro_platform`, `autumn_gorge`, `rooftop_skyline`).
  - Expand `classify_scene()` to 36+ granular worlds, map landmarks (`ferris`, `lighthouse`, `torii`, `windmill`, etc.)
    and all 31 `cardworld` terrains including `peaks` and `reeds`, and distribute repeated/broad scenes inside each MV.
  - Increase single-MV variety in `cardworld.make_world()` (up to 9 distinct terrains) and `cardstory.plan_premium()`
    (shorter verse/bridge stay runs), plus rotate `look` re-rolls cleanly via `cycle_variant()`.
- Sing page, recording post-production overhaul:
  - Fixed spectral noise reduction (`recording-repair.mjs`) skipping leading digital silence/trim padding (`rms < 3e-4`)
    and using 20th–70th percentile median + decision-directed a-priori SNR Wiener gain with 3-bin frequency smoothing
    (fixes 0 dB no-op failures on padded/live-trimmed takes and reduces musical-noise ringing).
  - Fixed split-band de-esser comparing vocal body (`150–3000 Hz`) vs. sibilant (`0.65 * deessHz`–`12 kHz`) RMS
    energy so voiced "s/sh/ch" syllables are attenuated proportionally rather than under-triggering at ~`-0.3 dB`.
  - Fixed TD-PSOLA `prevAt` epoch pointer drift, gap phase resumption, and hard `weights > 0.15` step clicks in
    `correctPitch` via a 15 ms eroded raised-cosine crossfade, plus 2-frame pitch-tracking hysteresis (`confidence <
    0.76`, CMND `< 0.24`).
  - Upgraded reverb (`recording-soften.mjs`) with progressive time-varying high-frequency air absorption, perceptual
    decay normalization, 250 Hz Abbey Road high-pass filter, and **post-fader** (`mix.postVoice -> mix.bus`) routing
    in `remixRecording` so tails stay clean and never pump when auto-balance fades the dry vocal.
  - Added mixing/mastering studio modules: 24 dB/oct HPF (`hpfHz`), parallel harmonic saturation (`oversample = '4x'` +
    25 Hz DC-blocking high-pass) + 10 kHz Air exciter (`air`), stereo 300 Hz–6 kHz vocal Doubler (`doubler`), `strong`
    compressor tier, `1.8 kHz` vocal-pocket Backing Ducking (`ducking`), about -14 dBFS average-level normalization
    (50 ms active-window RMS above -45 dBFS) with a `-0.5 dBFS` soft peak clipper (`normalizeAudioBuffer`), and fast
    `previewWindow` clip rendering for A/B audition.
  - Streamlined the UI (`index.html`, `recording-scenes.mjs`, `recording-post.mjs`) with one-click Studio Master
    Presets (`studioMasterPresets`, including Studio Clear & Tight low-reverb pop), 6 high-contrast tonal emotions, 7
    curated reverb/scene presets, collapsed secondary fine knobs and legacy `vocalSoftening`, approximate A/B loudness
    matching kept on by default (hinting to uncheck when comparing level changes from compression), and an unsaved-edits
    indicator (`#post-dirty-hint`). Saved settings from older takes still load, though re-rendering older takes will
    sound different due to the updated EQ centers/Q (`180 / 1800 / 5500 Hz`), compression tiers, reverb impulse + 250 Hz
    high-pass, auto-balance `voiced` raw RMS fallback (`0.018`), and YIN (`0.24`) / confidence (`0.76`) thresholds.

- Sing page, segment recording: each segment now has a **Use segment X original audio** (`使用第 X 段原音檔`) button
  right below **Record segment X** to use the original full song audio (instrumental, original lead vocal, and
  harmonies) for that segment without recording it. Choosing original audio and completing a recording for that
  segment overwrite each other cleanly while keeping all saved takes; segments using original audio are marked
  on the timeline, previewable on their own, and crossfaded cleanly into the full assembled mix (served via
  `/sr/library/<cacheId>/original` for original key, or summed from separated stems on shifted keys).

- MV subtitle timeline (the table at the bottom of the MV page) now works like the song library's manual timing:
  one time box per start and end (type `02:29.50`, `149.5` or `149.5s`; a typo is refused instead of becoming 0 s),
  **−0.5 / +0.5** on both the start and the end (the joint with the neighbouring line moves too, as on the photo
  cards; locked rows are greyed), **▶** on each row plays only that line and stops at its end, and a small player
  bar above the table (play/pause, ±3 s, seek; the same audio as the master player) so nothing needs scrolling up.
- MV picture cards: eight new no-GPU original styles with 16 expressive facial features — four Pillow-rendered
  「極簡_gemini」 engines (現代, 古風, 可愛, 科幻) and four Bezier-vector + glow 「極簡_SVG」 engines powered by
  `resvg-py` (現代, 古風, 可愛, 科幻, placed under 「極簡_claude」 and marked recommended). The original 「極簡」
  engine is renamed to 「極簡_claude」. Updating from an earlier install requires running `install.bat` again to
  install `resvg-py`; if it has not been installed yet, the four SVG choices are shown disabled in the menu with
  an `install.bat` hint while the other styles continue to work.
- MV camera motion: enabled by default for new MV projects (Random, Strong 20%); existing projects keep their
  saved setting.
- MV title & intro cards: English song titles and titles over 8 characters no longer widen letter spacing;
  intro card titles automatically scale down when needed to fit without clipping.
- MV render speedup & incremental cache (zero quality loss): Stage 1/2 frame and transition generation run
  multithreaded, transitions use NumPy compositing, Stage 3 runs adaptive multi-process chunked encoding
  across GPU/CPU sessions, and ~10 s line-aligned segment MP4s are cached in `frames/seg_cache/`. Re-rendering
  after replacing a few photos or tweaking a couple of lines reuses unchanged segments losslessly (`-c:v copy`)
  and shows `⚡ 沿用 X/Y 段視訊快取` in progress and completion messages (`SIGN2MV_RENDER_WORKERS`,
  `SIGN2MV_ENCODE_CHUNKS`, and `SIGN2MV_SEG_CACHE` allow manual overrides).
- MV photo cards: replacing a single scene photo updates only that scene card instead of rebuilding the whole list;
  the file picker restricts selection to image files.
- Server (`server.py`): preserve an existing `Cache-Control` response header instead of overwriting it.

## 2026.12.02

- Sing page, segment takes: the take count no longer says there is no three-take limit (zh/en).
- Sing page: rescoring only scores again. The next takes always use the input latency (the value the latency
  check saved) instead of the rescore delay standing in for this song until another song or a reload; the
  status line ends with the current calibrated latency. The note under the original-vocal test is gone
  (the manuals keep it). Tooltip, both manuals (zh/en) and English strings updated.

- MV camera motion: four more kinds and 「緩起緩停」 (ease in and out). Pan corner to corner, pull out from a corner,
  push in while turning (the turn follows the amount: about 1.4, 2.6, 4.8 degrees, small enough for the turned
  window to stay inside the photo) and push in then pull back; nine kinds in all, 「依序」 takes all nine in turn and
  random draws from the nine (projects set to these two get other kinds than before; one fixed kind and each photo's
  own kind stay). With ease in and out each photo's motion starts and ends slowly. The window is now four corners
  (turned or not), written once in motion.corners(): with the frame counter it gives ffmpeg's expressions (exact
  sin/cos), with a number the corners the transition frames and tests use; motion.warp samples turned windows where
  perspective does. The live subtitle check draws the same window. Manuals (zh/en) updated.
- MV camera motion renders faster: each moving photo gets its own short perspective filter (split, trim, concat)
  instead of one expression for the whole song. perspective reads its expressions again on every frame, so a
  long song's single expression (30–140 KB) made every frame slower; 600 frames with 60 photos took 14.5 s
  (straight pan) and 22.9 s (turning, eased) before, 12.2 s and 13.6 s now.
- MV output size and frame rate: two menus by the render button, 1080p or 720p and 60 or 30 fps, kept per
  project (1080p 60 fps by default, old projects unchanged). The pictures are still made at 1920x1080; 720p
  is scaled down (lanczos) just before encoding. 30 fps runs the whole render at 30: 30 transition pictures a
  second (0.4 s = 12, one per frame), camera motion on 30 fps frames, every list read at 30, the spectrum at
  30. Video bit rate follows the choice: 8 / 6 / 5 / 4 Mbit/s for 1080p60 / 1080p30 / 720p60 / 720p30.
  Progress, finish messages and the download name say the size and rate. Manuals (zh/en) updated.
- MV transitions move on every frame: a transition draws one picture per frame it covers (0.4 s: 24 at
  60 fps, 12 at 30) and every picture of every list starts on a whole frame (`frame_bounds`). Before, 16
  pictures covered the 24 frames at 60 fps, so every third frame repeated the one before (a stop-start
  rhythm, also in the camera motion during transitions); at 30 fps the lists gave seconds (0.0333 for a
  frame, holds of any length) and now and then two pictures landed on one frame and one was lost (the
  whole picture jumped). The gold text strip uses the same frames. The live subtitle check steps its
  transitions the same way. Drawing transitions at 60 fps takes about half as long again.
- MV with camera motion at 30 fps: no more dark frame at the start of each transition and white flash
  after it. Out of the moving-photo chain the frame times were in microseconds and a fraction early (1/30 s
  does not divide), so the text layer (text and vignette) went on a frame late. The moving photos are put
  back on exact frame times before the text layer goes on (`core.motion_head`).

## 2026.11.28

- MV render: the encoding step shows how far it is. The bar stood at 70 % for the whole step (minutes with camera
  motion); ffmpeg now reports its progress (`-progress pipe:1`) and about once a second the bar moves towards 91 % and
  the detail line says 「已編碼 1:23／3:49（36%）· 速度 1.8 倍 · 約再 1 分 10 秒」, also when it falls back to another
  encoder. The stage line stays the same, so the job log is not filled with updates. Stopping still stops at once.

- MV page: the name-card fields (歌名, 作詞人, 作曲人, 原唱人, 翻唱者 …) take Zhuyin and other IME input again. Every
  keystroke there (and the autosave 0.45 s later) ran syncProjectFields(), which first took the focus away from the
  field being typed in, so an IME composition ended at its first key and only pasting worked. A text box being typed
  in now keeps the focus; number boxes, menus and buttons lose it as before.

- MV page: 「🎥 運鏡」 (camera motion), an option, off by default. Ticked, the photos of a full MV move slowly (push
  in, pull out, pan left/right, pan up/down, push in and drift) while the title, subtitles, karaoke strip and spectrum
  stay still. Chosen like the transitions (one kind / the five in turn / random, 🎲 draws another set), amount light 5 %
  / medium 10 % / strong 20 %; each photo card (and an intro or interlude's own photo) can give its photo its own kind
  or none, kept under the photo's fingerprint, so the choice follows the photo and is dropped when it is replaced. A
  photo shown for several lines moves from the transition that brings it in to the one that takes it away; the
  transition frames draw both photos at their pose, so nothing jumps. The render moves the photos with ffmpeg's
  perspective filter (sub-pixel; zoompan moves by whole pixels and stutters at these speeds) under the still text
  layer; each piece starts on a whole frame at 60 fps. The live subtitle check moves the same way. Off, the render
  takes the same path as before. Manuals (zh/en) updated.

- MV render: every picture list is read at 60 fps (「option framerate 60」 on each file of the photo, text and karaoke
  lists). The concat input kept the picture reader's 1/25 s time base, so every start was rounded to 40 ms: of the
  16 frames drawn for a 0.4 s transition only about 10 reached the video (pictures falling on the same tick were
  dropped), and each line changed up to 20 ms off its time. Now every transition frame is shown and every change is
  within half a frame (8 ms) of its time. Old projects render slightly differently for that reason.

- Segment recording and keys: the first time a key with no segment draft is opened, it starts from the boundaries and
  part names of another key of the same version (same separation, same length) — the one changed last, or the
  original key for drafts saved before this change. Takes are not carried (each key has its own recordings); the
  status line says which key the boundaries came from, and 「復原分界」 goes back to one part. A key that already has a
  draft is left as it is. Drafts now keep when they were saved. Sing manual (zh/en) updated.

- Lyric timing panel (quick MV and lyric video, 「手動調整字幕時間」): the start and the end of a line are fine-tuned on
  their own. The −0.5／+0.5 beside the start move only the start, and a new −0.5／+0.5 beside the end move only the end
  (before, the one pair moved the whole line). Each side stops 0.3 s from the other and never pushes it; the start
  stops at 0. 📍 is unchanged (it moves the line to the player time and keeps its length). Manuals updated.

## 2026.11.24

- MV page: the 「這首歌的音檔」 menu also lists the song's saved takes of the sing page (the list of its 錄音後處理:
  whole takes, segment mixes, versions saved from post-production; not single segments, not takes waiting in 待確認),
  newest first, as 「後處理：11-22 15:28 · 降 1 Key · 分段合成」 (the time first: takes often share a title). Picking one
  binds the song's copy of it (`renders/`, made once and the same copy the sing page's 「完整 MV」 makes), so the MV keeps
  its sound when the take is deleted later; a take already copied is listed once. Choosing a take's file by hand does
  the same. A refused file now says why instead of leaving 「正在載入」 on screen, and the menu goes back to the audio in use.
- Manuals brought in line with the pages. Main manual (zh/en): 「人聲保留原唱音色」 is ticked by default (it only
  matters for a key version); the full MV section now describes 「🎵 即時對字幕」, 「🔍 自動找間奏」 / 「＋ 新增間奏」 and
  「🔁 只換音軌」. Sing page manual (zh): the selected-recording buttons are 試聽／只聽人聲／快速 MV／完整 MV／下載／後處理／刪除
  and 「清除全部」 (it clears the whole post-production list, other songs included); the render button is
  「重新合成（音量／延時／音色／剪輯）」; the A/B sets are taken with 「前往 A／B 後製設定」 or 「A 設定」／「B 設定」;
  「還原 A／B 預設設定」 puts the correction back to the recording's own value and turns cleanup and pitch correction off;
  「04 延遲校正」 replaces the removed 「看節拍調延遲」 in the layout and contents; a few other labels follow the page
  (「目前位置設為起點／終點」, 「試合完整一版／滿意後保存」, 「存到錄音後處理」, 「用目前播放位置」, 「重設剪輯與淡入淡出」,
  「片段試聽目前設定」). Sing page manual (en): rewritten as a full translation of the zh manual, same sections, anchors
  and contents, with the labels of the English page.

## 2026.11.20

- Sing page, recording post-production: **vocal fade out / in** ranges under Region volume. 「淡出至 0」 takes the
  singer's vocal down to 0 over its range and keeps it at 0 until the next 「從 0 淡入」, which brings it back; any number
  of ranges, no overlap, they alternate (a first fade-in starts the song at 0). Equal-power curve; only the vocal, before
  the reverb/echo sends, so tails ring out naturally. Saved with the effects, listed in the A/B differences and the name.
- Sing page: 「04 延遲校正」 (optional) takes the place of 「看節拍，調延遲」, which is no longer shown (its code and
  the input latency slider stay; the beat lights and the five-note test were never relied on). The singer sings
  Twinkle Twinkle Little Star (public domain), built into the page: rendered from its notes (a 5-4-3-2-1 count-in, a soft
  beat, chord roots, an optional melody cue); its reference is the melody alone analysed with the same RMVPE and
  put on 100 ms cells like a prepared song (RMVPE hears a note start a little early, so a reference written from
  the notes would make the delay found about 30 ms too small), so no song has to be prepared. Two rows of note
  names (this line and the next); the next note is announced with an outline half a beat early and lights on its
  beat, so the cue never pulls the singer ahead of the music. It is played through a media element and recorded with the take's own microphone, capture and PCM
  recorder (song time noted when playback starts, as a take does), analysed with RMVPE and marked with the
  take's own rhythm rule. Only 進拍 counts: change the delay and 「重新評分」, or 「自動找」 (0–900 ms; at each delay the share of
  10 ms RMVPE frames on the melody's note, octave folded; the middle of the best run; the rhythm curve is drawn), then 「套用並結束」 saves it as the input
  latency. The reference is the melody 41 ms later than it is played (`HUMAN_ONSET_LAG`): songs are scored against
  the original singer, whose note starts (RMVPE) sit 41 ms later against the beat than the calibration tone's (one
  studio ballad, 187 note starts, beats from the accompaniment's spectral flux, measured on the user's PC); the
  singer hears the tone on the beat as before. The calibration panel and its tab in the nav are bright green (the input
  latency is a key setting; the cards' edge is already gold). 「自動找」 runs by itself once a calibration is analysed: the
  rhythm score every 10 ms from 100 to 500 ms, and the middle of the stretch with the top score (a note when the top
  touches the edge of the range). The first line is a warm-up, marked 「暖身 · 不計分」: the reference is empty up to the first note of line
  2, and 「自動找」 leaves it out. 「開始校正」 opens a closed microphone itself, the way 「從頭開始唱且評分」 does (the
  device and capture mode chosen in 03); if it cannot, the reason is shown in the calibration panel.
  The step guide has a new step 3 of 9, 延遲校正, with 「略過」; done or skipped is remembered
  (`sign2mv.latency-check.v1`). `web/sing/latency-check.mjs`. In the browser, the song itself delayed by 260, 300,
  330 and 380 ms inside the page (pitch answered by a simple tracker standing in for RMVPE) was found at 270, 310,
  340 and 390 ms, rhythm 100.
- Sing page: the 「原唱延後」 field is gone; the original-vocal test comes in the input latency later, so it always
  lines up with the scoring.

- Sing page: 「人聲保留原唱音色」 is ticked by default: when the page opens, for a new song, and whenever an
  original-key version is loaded (loading one used to untick it, so the key picked next started unticked); a
  loaded key version still shows its own setting.

- MV page: 「🔁 只換音軌」 beside the render button. The finished MV gets the audio chosen now in 「選音檔」
  without a render: the picture is copied as it is (`-c:v copy`), the sound is encoded as a render does
  (AAC 320k, ending with the shorter of the two), a second or so. The page asks first and says both
  lengths; more than 0.5 s apart it warns (the subtitles were timed for the rendered audio). The spectrum
  bars stay those of the rendered audio. `core.audio_swap_check` / `core.swap_mv_audio`,
  `POST /api/mv/swap_audio` (`check: true` only measures); not while the MV renders.
- Picture cards: 「排法」 menu beside 「畫風」 — 照歌詞 (the default) or 故事線 (as before). With 照歌詞
  the time of day a line names is its card's time, earlier or later, in a chorus too, and the place a
  line names is its place in a chorus too; lines that name neither follow the story. Only words that name a
  time count (`cardstory.FOLLOW_TIME`; not moods such as rain or tears); 夜／晚／夢／星／晨／晴 count only as
  whole words (jieba), so 太晚了, 夢想 and 星期 are no night. The choice goes into the song's world
  (`world["follow"]`, cards.json) when its cards are planned, so cards added later and single redraws keep
  it; the page notes when the menu differs from the song's cards (draw them again to change). Songs that
  already have cards keep theirs (cards drawn before have no `follow`: 故事線). A request without
  `follow` plans 照歌詞. Story-line plans are unchanged (1,135 cards of 40 songs compared card by card).

## 2026.11.18

- Picture cards, a second style: 「畫風：AI 繪圖」 beside 「極簡」 (which stays the default and is unchanged).
  The plan of a card is the same (where, in what light, who does what, what else is there);
  `app/mvstudio/cardprompt.py` says it as one English prompt, the song's two people described the same way
  on every card, and an image model (Sana 1600M, not quantized, its parts on the graphics card one after
  the other: about 10 s a card and 5 GB of graphics memory on an RTX 4060 Laptop) draws it
  (`workers/card_sana.py`, one job in the GPU lane for the cards of a run). Each finished card goes into its
  slot while the job runs; a photo put there in the meantime stays. An AI card has a 「🎨 重畫」 of its own
  (another picture of the same plan). The model (about 10 GB, `models/sana`) and its libraries (0.3 GB,
  `runtime/sana/pkgs`, beside the engine environment whose torch they use; `installer/requirements/sana.lock.txt`)
  are fetched the first time the style is used, after a question; a computer without an NVIDIA card of 6 GB
  or more is not offered the style. Tried first as a script outside the app (three ways of loading, then
  the 23 cards of one song; a language model reading the lyrics was tried too and not kept:
  `claude/sana_trial_2026-11-16.md` in the project notes).
- AI picture cards, faces: asked for "crying" or "a sad face" the model drew faces strong enough to frighten,
  and a face that is small in the picture came out bent. Now a feeling is said quietly (a mood, where the
  eyes look), every card that shows a face asks for a calm, simple one, and the negative prompt names
  distorted faces and exaggerated expressions. The first way of drawing (20 plain steps) is gone; the style
  menu has two AI ways, both tried beside it on eight cards with odd faces: 「AI 繪圖・加強引導」
  (perturbed-attention guidance, `SanaPAGPipeline`, pag 2.0 with guidance 5.0) and 「AI 繪圖・30 步」
  (30 steps), each about 13 s a card. A card remembers the way it was drawn; its 「🎨 重畫」 uses the way
  chosen in the menu, or its own while the menu says 「極簡」.
- MV page: 「👁️ 預覽」 on a photo also scrolls up to the player, where the preview is shown.
- MV page: the card row says that one AI card can be drawn again on its own (the 「🎨 重畫…」 menu under the picture).
- MV page: the small buttons of a photo card (重畫, 預覽, 🎧, 換圖, 刪圖) are a row of their own under the
  picture; they covered the top of it.
- AI picture cards, two more modes (asked for by the user), four in all in the style menu: 「不露臉」 (everyone
  seen from behind, from the side or with the face turned away, in every shot: faces are what the model draws
  worst) and 「純風景」 (the place of the card with its light, its weather and its thing fills the picture and
  nobody is in it; on one scene in four, fewer than a third of the cards, the people of the card are there as
  small figures far away, where a bad face or limb does not show);
  both are drawn the 「加強引導」 way. The 「🎨 重畫…」 of a card is a menu: 「原模式」 (once more as that card
  was drawn), 「不露臉」, 「純風景」, for that one card. A card remembers how it was drawn.
- MV page: a click on a photo opens it big (it started an upload; changing the photo is the 「📤 換圖」 button or a
  drop); ‹ › and the arrow keys go to the previous and the next photo; closing (✕, Esc, a click beside the
  picture) scrolls back to the card of the photo that was on show and lights it up for a moment.
- MV page: while cards are drawn or redrawn (AI or simple) every control of the page is off, as during a
  render, and comes back as it was afterwards; what stays on is 「停止」 and the big photo view. Cards and
  tables rebuilt while the cards come in are off too (asked for by the user).
- MV page: 「分鏡美學主題描述」 says the style and the tone of the picture cards (asked for by the user). A new
  project starts with 「極簡清新」; choosing a style or a tone, or starting a draw, writes them in (an AI style
  alone: the tone is for the simple cards only). A field that is empty or still holds the old fixed sentence is
  filled when the project is opened; words typed by the user stay.
- MV page: the render button (「🎬 啟動 1080p 60fps NVENC 極速渲染」) moved from the bar at the top to the player,
  beside play, export and open-folder; the export button of the top bar is gone, the one of the player stays
  (asked for by the user).
- AI picture cards, how many people (asked for by the user: one or two as on the simple cards, and two are
  plainly a man and a woman): a card with one person says "alone, only one person in the picture", the pair
  of the song says "a couple, exactly two people, one man and one woman" first; each card has a negative
  prompt of its own by its number of people (no second person; no third, no two women, no two men; nobody).
  A man is said to be tall and wears no pink or purple (the simple cards' world gives either of them any
  colour; a man in pink trousers came out as a second woman).
- AI picture cards: 「小人物」 (small figures) is a mode of its own, the fifth, in the style menu and in the redraw
  menu of a card. 「純風景」 is scenery with nobody on every card (it had small figures on one scene in four).
- Lyrics timing (快速 MV): a stretch whose lines were not placed is listened to again by Whisper with those lines
  as the hint, without the user locking lines first, and again when its lines change. Before, a second press of
  「自動對時間」 only matched the same recognized words again (the first listening has only the title as a hint),
  so changing the line breaks of a Taiwanese song with 15 of 24 lines placed changed nothing.
- Lyrics timing: a 「🔄 重新辨識」 button makes Whisper listen to the whole song again (the API's `refresh`, which no
  button asked for) and then to the unplaced stretches with the lyrics as they are now.
- MV page: the player's controls (play, pause, seek, replay) stay usable while AI cards are drawn; the player's
  buttons sit in one left-aligned row at one size.
- MV: the style of the picture cards (極簡 or AI 繪圖, the user's two words) and the tone are written on the first
  name card's bottom line (「極簡清新 · 立體聲珍藏母帶」), and the theme field says the same; both follow the menus
  when a project opens, unless the user typed a text of their own. "AI 繪圖" / "AI drawing" pass the no-"AI" rule,
  which is about the singing.
- AI picture cards are drawn by FLUX.2 klein 4B alone: Sana (the first painter, never released) is taken out, with
  its two ways of drawing and its five menu entries. The style menu is 極簡 and four AI modes (plain, no faces,
  scenery, small figures); a card drawn by Sana is drawn again by klein. The entries about Sana below are how it
  got here.
- AI picture cards: a second painter, FLUX.2 klein 4B (way `klein`; four entries in the style menu: plain, no
  faces, scenery, small figures). Picked from a night of trials on the user's card against seven other models
  (`claude/model_trials_2026-11-18.md`): 8.9 s a picture and 6.0 GB of the card against Sana's 13.1 s and 6.8 GB,
  the same two people on every card. Loaded in 4 bits (bitsandbytes, new in `sana.lock.txt`), about 15 GB to
  download. Sana and its five entries stay; the simple style stays the default.
- AI picture cards: a woman always has long hair and a dress or a skirt in the words, and two people alike are
  refused (a woman with a bob and shorts beside a man in a hoodie came out as a second man in a hoodie).
- AI small figures: a figure is told by its outline (two came out as two men, both in hoodies, from behind): a
  woman by her hair and by her skirt, dress or shorts, a man by short hair, and the man the taller of a pair.
- Picture cards: ten tones (four before). New: 老照片棕褐, 褪色底片, 粉彩柔和, 鮮豔, 青橘電影感, 紫粉夢幻; each a change
  of the colours of the finished picture, the same on simple cards and on AI cards.
- AI picture cards take the tone of the cards (they ignored it: 黑白漫畫 was chosen and the pictures came in
  colour). A finished AI picture gets the same change of colours as a simple card (`cards.toned`); the
  black-and-white tone is also drawn as one (ink lines and screentone asked for, colour refused). The theme
  field says the tone after an AI style too (「AI 繪圖・純風景・黑白漫畫」).
- AI picture cards: the six hair colours of a card world are said by name: the blue-grey and the wine-red of
  the simple cards are dark hair ("black", "dark auburn"), where "dark blue" made the model paint bright blue hair.
- MV page: 「🎵 即時對字幕」 and 「🎬 播放成品 MV」 start playing when pressed (they only changed the view).
- MV: a new project starts with 「轉場變化：隨機」 (it was 「固定一種」), with a seed of its own. Projects made
  before keep what they have.
- Simple cards: a second way of drawing, 「畫法：標準」, beside the first (「簡易」, unchanged). A standard
  world has ten places, six of them put together from a terrain (12), a landmark (45: lighthouse, Ferris wheel,
  chapel, phone booth, campfire, castle, ...) and a foreground (9), 392 fitting terrain and landmark pairs in
  all, besides twelve more painted places (café, library, train, night market, ...). 24 more things for the
  words (the other person in a thought bubble, suitcase, phone, ring, candles, wine glass, guitar,
  fireworks, ...), two more stances (running, a hug), faces with moods, taller people, a bright edge against
  the light. About one card in four is another kind of shot: against the light, over a shoulder, two hands,
  things on a table, with the place out of focus behind. Glow and a little grain on every card. The word
  table is about three times as large and a line's feeling decides light and stance when it names nothing.
  The page remembers the way chosen last; cards of the other way are removed (after a question) and drawn anew.
  163 small icons (`app/mvstudio/card_icons.py`, one line of shapes and words each: flowers, gifts, animals,
  instruments, vehicles, furniture, food, symbols) bring the things a line can call for to more than 200;
  an icon goes in the sky, beside the person, in the hand, in a thought cloud, in the air, or on the table
  of a still life. A line sung again shows another of the things its words name.
- Simple cards: a third way of drawing, 「畫法：高級」 (`app/mvstudio/cardstory.py`): the whole song told as
  one story, drawn with the standard grade's parts. The sections (verse, the lines leading into the chorus,
  the chorus and each time round, the bridge) are found from how the lines repeat and where the title is
  sung. One person in the verses, the two of them in the choruses (nearer each time round, closest in the
  last), apart in the bridge; a line's own words still win, and a sad line in a chorus keeps both people but
  apart. The day only goes on: each chorus keeps one light, later than the one before. Every chorus goes back
  to the song's one chorus place. One thing of the song's own (an umbrella, a letter, a cat, ... from the
  words it sings most; else a red scarf on the lead) comes back at the start of every section, in one colour,
  and is kept in the project's cards.json. The last card goes back to the first place, at night. A word right
  after 沒有 / 不再 / 別 ... is not drawn.
- Picture cards, five times the parts (standard and premium; the simple way is unchanged, and cards drawn
  before come out the same): more than 1000 things a line can call for (800 more icons in
  `app/mvstudio/card_icons_more.py`: food, animals, plants, clothes, the house, tools, music, school, machines,
  travel, sport, toys, feelings and signs, festivals, stories, work), 150 landmarks (100 more, one line of shapes
  each in `app/mvstudio/card_parts.py`: pagoda, torii, tree house, water wheel, wishing tree, hot spring, tram,
  cable car, ...), 31 terrains (lake, terraces, harbour, canyon, bamboo, orchard, lavender, rooftops, island,
  waterfall, savanna, aurora, reeds, railway, old town, park, highway, boardwalk, sea of clouds) and 25
  foregrounds: more than 2800 fitting terrain and landmark pairs. Landmarks such as a hospital, a grave or a
  dinosaur are only there when the words ask for them. Of the words a line says the longest now wins ("鯊魚"
  is the shark, not "魚" the fish).
- Premium cards, more variety inside one song: every chorus still goes back to its one landmark, now seen from
  near, far or straight on and with changing foregrounds; nine more kinds of shot (small people in a wide
  view, the view mirrored in water, small and dark against a huge moon, two halves for two people apart, through
  a window, photos lying on the view, a snow globe, a faded memory, a tilted camera), chosen by the words (回憶,
  月光, 窗, 亂 ...) and by the section; thirty more ways to stand (46 in all); a card with nothing of its own
  takes something that belongs to the place (a dog in town, gulls by the sea, fireflies at night); a premium
  song has sixteen places instead of ten. The last card is the first place again, small against the moon.
- Manual (zh-TW and en): the simple cards section says what the three ways of drawing are and what Premium does.
- Library lyric timing (lyric picture, quick MV subtitles): lines can be anchored (🔒) as on the MV page. Timing the
  lines again keeps the anchors and matches the lines between two anchors, word by word, only to what was heard
  between them. Where Whisper heard none of the lines between two placed lines, it listens again to just that
  stretch of the separated voice, with those lines as its prompt and without its silence filter (once per
  stretch; `app/relisten.py`, `workers/mv_whisper.py` input "windows"); the MV page does the same between its
  anchors. What is heard again is kept apart (`<whisper json>.relisten.json`) and only used with anchors:
  without anchors both pages time the lines exactly as before.
- MV page: 「產生簡易圖卡」 is now 「🎲 圖卡抽抽樂」 (Card lottery). With cards already there it asks whether to clear
  them and draw a new set (in the drawing and tone now chosen); the separate remove button is gone.
- Library lyric timing: 「⬇ 下載 LRC」 saves the timed lines as an LRC file (named after the song). MV page Step 3:
  「📚 從歌曲庫帶入調好的時間」 takes over the library timing (of the MV's cover or take if it has its own, else
  the original's) through the LRC path (early start, intro/outro and the user's interludes as usual), keeps each
  line's photo when the line count is the same, and anchors the lines anchored in the library.
- MV page: on wide screens Step 3 (lyrics) is on the left and Step 2 (photo cards) on the right, under the preview,
  for timing; the messages that said left/right say so the other way round. The live subtitles have their own seek
  bar with the time (still the master player's sound, which is now labelled as such).
- MV page: the 「合成單幀預覽」 button is gone (a card's 👁️ 預覽 shows the composed frame by itself); 「🎵 即時對字幕」 is
  a solid cyan button that lights up while it is on.
- New MV project: the project code is filled in from the song name's pinyin (`web/mv/pinyin.json`, made with
  pypinyin, MIT; your own code is kept), and photo slots default to 0: no empty slots until the lyrics are aligned,
  then one per line (`slots_follow_lines`; projects with a number keep the old 12-slot minimum).
- MV page: 「🔒 LRC 時間全部定錨」 (on by default, remembered) anchors every line parsed from pasted LRC timecodes, so
  a later Whisper alignment keeps those times; without timecodes (even split) nothing is anchored. The last LRC line no
  longer ends past the song.
- Picture cards (standard and premium): the song's name comes first: when it names a thing (〈彩虹〉: a rainbow,
  〈小雨〉: an umbrella), that is the premium song's thing and what a standard line that says the name shows.
  About 500 more things from Fluent Emoji Flat with Chinese words from Unicode CLDR (`card_emoji`), used only when
  nothing hand-drawn has a line's word; a line that says 雲／陰天 has a cloudy sky; 有沒有／能不能 … is a question,
  not a no. No sun or rainbow in a dusk or night card. The simple cards are as before; drawn cards stay as they are.
- MV page: no more 「畫法」 menu; the card lottery always draws the former premium way (one song-long storyboard).
  The server still knows the simple and standard ways, so cards drawn with them stay as they are.
- Picture cards: what a line does with its thing (`cardphrase`): a verb and the thing near it (送你／給妳／把…給, 拿著／抱著,
  看著／望著, 等, 騎／搭, 寫, 聽, 追／走向／往), a thing before 下 (星空下), 和你／跟你／與你 (the two of them) and
  從…到… (a way to go). Three new layouts: handing the thing to the other one, the thing large over their heads,
  and the thing on the horizon they walk towards. Only nearby words in the same clause count; 看不見, 往事 and
  feelings (勇氣, 幸福 …) do not. Emoji shapes take their group's colour (the glowing star was black).
- Picture cards: a line's grammar (`cardgrammar`, with jieba, MIT, new in the server's requirements; without it
  the cards are as before): who does it (我 when the line leaves it out; a noun can), to whom, the verbs, the nouns
  with their number and what they are like, where, how, when, the tone and the face. First use in the cards, as an
  optional tenth field of a card ("face.count.who"): sixteen faces instead of four (laughing, wry, a tear, crying,
  angry, shy, in love, worried, missing someone, lonely, sleepy, firm …), several of a thing (兩顆星 is two stars),
  and the other one alone when the line is about 你／她 only.
- Picture cards, who a line is about: more than one doer in a line (我走回從前你往未來飛, 聽你分享, 你和我), the
  one before 是 (你是我最想留住的幸運) and after it (是你給我勇氣, 是誰…); a thing with only an adverb hands itself to
  what follows (雨漸漸 大到…, 風漸漸 把距離吹得好遠); 就／才／也／又 go on with the last one (我們… 就走到…). Not who
  does it: whose (我們的阻礙), where (風裏雨裏), with or for whom (與你相遇, 為妳翹課: 我, to 你).
- Picture cards, which words of a line are nouns: jieba gives a word one tag wherever it stands (願望 and 解藥 as
  verbs, 幸運 an adjective, 張開 and 鐘聲 names). A word is now a noun by where it stands as well: after 的 (我的願望,
  妳的笑), after a number and its counter (一種解藥), after 把, before 是 or after a verb when the cards have a thing
  for it (回憶都是我, 遇見愛), and a "name" only with such a sign (拍著沙灘; 張開了雙翼 is done). 飛, 問, 淋, 流,
  記, 藏, 等 are verbs. The cards' own words that jieba does not know are things unless made like something done
  (不要了, 等了, 敬你).
- Picture cards, a line that names nothing (in 100 sampled songs: 43% of the lines): its card no longer takes any
  thing of the place (a road sign, a puppy, a lamb said things the words did not). It takes the song's own thing
  again (three in ten, not when it was in one of the last cards), or air and sky of the place (birds, clouds,
  butterflies, leaves, fireflies, stars; four in ten), or nothing. A line with two doers (我走回從前你往未來飛,
  聽你分享, 是你給我勇氣) has both people in the card, apart when the line is sad. 默默／悄悄／緩緩 give a calm face,
  獨自 a lonely one, 忽然 a surprised one.
- MV page: the panels are no longer numbered Step 1 to 4 (with lyrics on the left and photos on the right, and
  lyrics usually done before photos, the numbers no longer said the order). Messages name the panel instead:
  「🎵 母帶音源」, 「🖼️ 分鏡照片」, 「📝 歌詞／字幕區」.
- Picture cards, more words and more than one picture for a word (`app/mvstudio/cardwords.py`): the commonest
  nouns, verbs, adjectives and adverbs of 500 sampled songs that had no picture, about 850 words in 137 groups
  (時光, 青春, 生命, 感覺, 靈魂, 理由, 謊言, 天空, 水, 火, 光, 手, 眼, 歌, 話…; 忘記, 尋找, 改變, 吹, 流, 醒來, 放棄,
  開始, 明白, 面對, 唱, 說…; 冷, 暖, 永遠, 匆匆, 舊, 紅, 白, 朦朧, 自由…). Each has several pictures and takes the next
  one every time it comes in a song; the things the cards knew already do the same (hearts, stars, a letter, a
  clock, a ring… 45 of them). The song's own thing never changes. These words are a second choice (a card that
  had a thing keeps it), and a word of one character counts only as a whole word (手 is not in 分手). New stances
  (朋友: two people, 相逢: face to face, 分開: apart, 躲: crouching, 望: looking…), 遙遠 seen from far, 臉／眼前 close,
  黑暗／黃昏／天明 move the light. About a hundred more words give a face.
- Picture cards, more people than the song's two: a mother, a father, a grandmother, a grandfather and a child
  (媽媽, 爸爸, 奶奶, 爺爺, 孩子／童年; 父母: both). They stand where the other one stands, beside the lead when the line
  has 我 (媽媽牽著我的手), alone otherwise; the child is the lead made small, so 童年 is the lead as a child. 女孩／姑娘
  and 男孩／男人 show the girl or the boy of the two. A card's tenth field says who (`-.1.a`); a version before this
  one does not read such a card, so after going back to an older version the cards are drawn again.
- Picture cards are drawn faster: a song was planned again for every single card (a hundred cards: a hundred
  plans, some four seconds each, on the server's main loop). The plan is kept while the song's lines, seed and
  world stay what they are, it is made off the main loop, and making it takes an eighth of the time.
- Picture cards: a one-character word no longer counts inside a longer word where it means something else
  (抱 in 抱歉 drew two people in each other's arms, 海 in 腦海 a shore, 手 in 手機 two hands held; 389 such words
  for 54 characters, from the 500 sampled songs). 她／他 and 我 in one line: both people, not the other one's
  back alone. The first line of a section keeps a thing of its own instead of the song's thing.
- MV page: the photo wall, the intro/outro panel and the timeline table show small pictures (`thumb=480`, loaded
  as they come into view) instead of every photo at 1920x1080, which kept the page busy for a second or two.
- A window of under a tenth of a second is skipped when gaps are listened to again; in the lyric picture a line's
  shortest time on screen stops where the next line comes (two lines 0.2 s apart stood on top of each other).
- Picture cards, a second round of words (62 more groups: 床, 病, 壓力, 婚禮, 城堡…; 帶, 藏, 停, 穿越, 轉, 破, 守, 盛開,
  握, 慶祝…; 清楚, 滿, 小, 傻, 荒涼, 短暫, 繁華, 坎坷, 到底, 漸漸, 完全, 最後…): about 1,200 words in 199 groups now.

## 2026.11.15

- Full MV: 「🎨 產生簡易圖卡」 (simple cards) in the photo step, for an MV without photos. For every part of
  the timeline that shows no photo (lyric lines, intro, interludes, outro) the app draws a 1920x1080
  comic-style picture card itself (`app/mvstudio/cardworld.py`, Pillow only, nothing fetched; about a third
  of a second a card). A card is put together from parts: one of 16 places, a light (dawn to night) and
  weather, who is in the picture and how (15 ways), a small thing that goes with the words (27), and how
  close the picture is; Chinese keywords and a few English ones in the line decide what they can, the rest
  follows the song. Each song has a world of its own (five places, the lights it moves through, palette,
  line, border, and its two people), chosen away from the worlds of the songs before it, which the library
  remembers in `cards_history.json`; no two cards of a song are the same. Only empty parts are filled and a
  photo is never written over; cards are made only when the button is pressed, and each is a photo like any
  other afterwards. One tone per song (清新／暖色復古／夜藍／黑白漫畫): choosing another tone asks before
  redrawing the cards that are there. 「🧹 移除簡易圖卡」 takes out the cards only (photos and the timeline
  stay), and making them again gives another set. Which photos are cards is kept in the project's
  `cards.json` by content fingerprint, so a photo put over a card is never taken for one.
- Library: a YouTube import whose video could not be downloaded (the audio arrived, the video did not) used
  to end as a plain "done" with an audio-only song. It now says so, and the song shows a notice with
  「重新下載影片」: only the picture is fetched and put beside the audio the song already has, so stems,
  timed lyrics and takes stay as they are. Under a lyric picture the fetched picture becomes its remembered
  original. A failed attempt leaves the song as it was.
- Library: 「字幕（二選一）」. The audio shift and the lyric picture are now two blocks of their own below
  「原曲」, the shift (yellow) above the lyric picture (cyan), each with a tick box, unticked and folded at
  first. Ticking one opens it and greys the other, so both can never be ticked; a tick that was only tried
  (a preview, nothing applied) can be taken away, which frees the other; once one is applied (the audio is
  shifted, or the lyric picture is the song's picture) the other stays grey, and the applied one says how to
  undo it. A song whose audio is already separated has the shift block grey and folded. The first
  「自動對時間」 of the lyric picture asks before it separates the vocals while the song can still be shifted
  (not for LRC lines, which separate nothing). The audio shift moved out of 「原曲」 and previews on its own
  copy of the picture; applying it lets go of every player of the song.
- Quick MV (studio look): the lyric subtitles are twice as large (ASS size 92 instead of 46 at 1080p; they
  read as small print before), and a line too long for the picture is put in rows of about the same width
  instead of running off both sides. Same place as before (above the spectrum). Videos already made do not
  change. The row wrapping is shared with the library's lyric picture (`workers/sub_wrap.py`).
- Quick MV: a song starts with the studio look (the one that can carry lyric subtitles) instead of the card,
  and the look is remembered per song instead of once for the program, so a new song never opens as a card
  because another song was made as one.
- Library: 「字幕畫面」 (lyric picture) for a song whose picture has no lyrics, or that is audio only. Paste the
  lyrics, time them (the quick MV's editor, matching and saved lines), choose 「純歌詞畫面」 (a dark card with the
  line in the middle) or 「字幕疊在原本的畫面上」 (along the bottom of the imported picture), and the result becomes
  the song's picture, so that Sing & Record shows the words. One line shows at a time, 0.7 s before it is sung
  (the full MV's lead; 0 to 3 s). Only the picture is new: `source/audio.wav` is not touched, so stems, key
  versions, covers and takes stay valid (over the original picture the sound stream is copied as it is). The
  imported picture is kept and can be put back; the lyric picture is kept too and can be used again. It lives in
  `songs/<id>/lyricvideo/`; `source.json` points `video` at it and remembers the imported one. A lyric picture
  that is gone from the disk, or made for a source that has since been replaced, is ignored. The audio cannot
  be shifted while it is in use. The per-line timing panel starts folded, there and in the quick MV (「手動調整字幕時間」).
- Library and Sing & Record: an audio-only song says that lyrics can be added this way (a notice under the
  song's title with a button to the section, and a line in the waveform view).
- MV: a project without any photo is rendered as a plain lyric video: one dark background for every line (no
  "Scene 05 · title" placeholder in the middle, which also showed a leftover line of text) and no transition
  frames, each line simply follows the last. Transitions between identical backgrounds were 77 % of a render
  (3 min 41 s of 4 min 46 s for a 4:23 song on an RTX 4060). With even one photo nothing changes.
- MV: after the first render of a project, 「播放成品 MV」 stayed off until the project was opened again. During
  a render every control is switched off and gets its earlier state back at the end; the button had been off
  (no MV yet) and was switched off again right after the render had enabled it.
- MV: a project uses only the photos that came in through the page (upload, insert, project import). Until now a
  photo was "whatever file is called scene_NN.png in the project's scenes folder", so files written there by
  another program appeared on the page and in the render although the user had placed nothing. The project now
  keeps a list of its photos (`photos.json`, a fingerprint of each file's content, so moving and swapping slots
  needs no update). A file that is not on it is not shown, rendered or counted; it is moved to the project's
  `not_imported` folder (kept, never overwritten) and the page says how many are there. A project from an
  earlier version starts with the photos it has.
- MV and quick MV, lyric timing: the pasted lines are now matched to the words Whisper recognized one character
  at a time (one word at a time for other languages), and each line starts with its own first word
  (`app/lyric_align.py`). The clause matching this replaces gave a line to one to four whole recognized clauses;
  Whisper's clauses often hold two lines or half of one, and those lines were then placed by guessing (on a test
  song with every word recognized, 38 of 46 lines started more than 0.6 s off; now none). The quick MV's
  segment packing, which did not compare text at all, is replaced by the same matching. A few misheard words
  do not move a line; a line that was not heard is placed between its neighbours, inside the unmatched singing
  when there is some. Anchors, interludes, intro/outro and the early lead work as before.
- MV and quick MV: a notice lists stretches of singing that no pasted line accounts for (typically a repeated
  verse or chorus pasted only once), with their times. Of equally good placements the earliest is taken, so a
  missing last chorus is left over at the end.
- `app/t2s_chars.txt`: Traditional → Simplified characters from OpenCC (Apache-2.0), only for comparing lyrics
  with recognized text (see THIRD_PARTY.md).

## 2026.11.13

- Library: 「準備分軌」 stops a running 「音軌平移」 preview first (on the GPU machine the window's drawing stopped
  the moment a separation started while the preview played, until the window was hidden and shown again). When a
  shift was previewed but not applied it asks before separating, since separating locks the shift:
  「先套用 …秒，再分軌」 (applies, then separates with the chosen model and options), 「不平移，直接分軌」 or
  「取消」; a value that was typed but not previewed only gets the warning. The preview also stops when the video
  is no longer on screen (another page of the app, 「原曲」 folded), and pressing 「準備分軌」 while the audio is
  still being read no longer lets the preview start afterwards.
- Sing, 「錄音後處理」: reverb and echo now start at 0% for every recording without saved effects (new or old)
  and for 「還原 A／B 預設設定」 (was hall reverb 20% + echo 10%). The space type, tail and pre-delay still start as
  hall, so raising a slider gives the hall sound. A new first scene 「不加殘響與回聲（預設）」 matches this state and
  turns both off in one click; 「大廳 · 一般流行」 is no longer marked as the default. Saved copies keep their settings.

## 2026.11.12.2

- Library, 「音軌平移」: a second highlighted line explains 「套用」 (only it changes the files, the originals are
  deleted; separate and sing afterwards, after which the song can no longer be shifted), in the box and both manuals.

## 2026.11.12

- Releases: SIGN2MV is published as GitHub releases named by date (e.g. 2026.11.12) with **SIGN2MV.zip**
  attached; the README and the manual download it from `releases/latest/download/SIGN2MV.zip`, and GitHub counts
  the downloads. The ZIP holds a `SIGN2MV` folder (extract to D:\ → D:\SIGN2MV, no renaming). 「檢查更新」 compares
  with the latest release and links to its ZIP. `tools/release.py` publishes a release.
- Library, 「音軌平移」: a song not shifted yet opens at +1.00 (lyrics 1 s ahead); a shifted one at its value.
  「套用」 lights up yellow when it can be used.
- Library, 「音軌平移」: a highlighted line says what it is for (lyrics in the video a little before the singing, for
  singing along and recording; + makes them earlier), in the box and both manuals. The box asks the server again
  before previewing and when the window comes back to the front: a song separated after the box was drawn still
  showed it as usable (applying was already refused by the server).
- Library, 「音軌平移」: the value is now the total against the originally imported audio (the box opens at the
  current value; 0 goes back), and `POST …/audio-shift` takes `{"target": s}`. 「試播音量」 sets the preview's
  loudness; the video stays muted while previewing (its own volume control unmuted it and added the video's sound
  on top). A refused apply gives the players their files back and shows the reason. The temporary diagnosis no
  longer reports a covered window's once-a-second timer as a stall. Checked with 31 browser cases.
- Library, 「音軌平移」 preview: the audio device is closed when the preview stops or the song is left (it was kept
  open, with the decoded song, each time the page was drawn again). TEMPORARY: `web/js/diag.js` + `POST /api/diag`
  write `diag:` lines to `server.log` when the page stops for over a second during the preview or apply, to find a
  freeze seen only in the SIGN2MV (Edge) window.
- Library, 「音軌平移」 preview: pops while previewing. The preview kept nudging the audio's playback speed (logged:
  1.00 ↔ 1.10 every 0.1–0.2 s) to chase a coarse position, and each change was audible. It now plays the song
  audio with Web Audio, scheduled once at the offset (allowing for the output latency), and only starts again
  after a pause, a seek or a new value, with 5 ms fades. The applied file was never affected.
- Library: 「音軌平移」 / *Audio shift* in 「原曲」 moves the song audio −2.00 to +2.00 s against the picture
  (+ = later: silence at the start, the end cut; the length stays). Only for a song nothing has been made from
  yet: any other folder in the song (stems, keys, sing, cover, MV, renders, ...) or a sing & record take blocks it.
  「試播」 plays the muted video with the shifted audio live; 「套用」 is offered only for the previewed value, asks,
  then rebuilds `source/` like a re-import: the audio is shifted sample-exact with ffmpeg, the picture is copied
  into the new video.mp4 (not encoded again), the old audio, video and upload copy are deleted. `source.json`
  records `audio_offset_s` and gets a new `source_hash` (`…#shift+300ms`) so caches never take the old audio.
  About 3 s for a 228 s song on the PC (measured on a copy).
- Docs (both manuals, both languages): the three guide choices, the trial mix without backing vocals, the
  automatic draft save, the backing-vocal filter for lead references and their one-time rebuild, 「重新匯入（換來源）」
  and the rebuilt references after it, and the 「保留原唱音色（舊做法）」 versions.
- Library: 「下載 MP3」 / *Download MP3* under the video in 「原曲」 saves the song's original audio as a 192 kbps
  MP3, made for that click from the lossless `source/audio.wav` (the video's AAC is itself encoded from it, so this
  compresses once, not twice). Nothing is added to the library; the temporary file is removed after sending.
- Home: 「檢查更新」 / *Check for updates* under the system status asks GitHub whether this copy is the latest and
  how many newer changes there are, with links to the update steps and to GitHub. It only asks: nothing is
  downloaded or replaced.
- Sing & record, segment recording: the 「重新讀取錄音版本」 and 「保存草稿」 buttons are gone. Every change already
  saved the draft; the take list is now read again whenever the sing page is shown or gets focus.
- Sing & record: the guide choice (「演唱時帶唱」 and, for segments, 「錄音時帶唱」) has 「原唱＋伴樂（不含和音）」 for
  versions with separate lead and backing vocals: the lead singer and the accompaniment, played from the separated
  tracks. The default now reads 「原唱＋和音＋伴樂」 there (it always included the backing vocals); a plain version
  keeps 「原唱＋伴樂」 and does not offer the new choice.
- Sing & record, lead/backing versions: backing vocals that leaked into the lead track are no longer scored as
  the melody. When the reference is made, a run of melody where the backing-vocal track is clearly louder
  (by 6 dB or more, median over the run) or the lead track is nearly silent (below -45 dBFS) becomes a rest.
  On 〈心所愛的人〉 this removes the intro harmony (10.9–15.9 s) that showed as an E5 melody line. Existing
  lead/backing references are made again the next time they are loaded (pitch analysis only, about a minute).
- Sing & record, segment recording: 「試合內容」 has 「人聲＋伴樂（不加和音）」 for versions with separate lead and
  backing vocals: the backing-vocal track is left out of the trial mix and of the saved recording, so
  post-processing leaves it out too. In a plain version the choice reads 「人聲＋伴樂」: its backing vocals are
  part of the vocal track, so the accompaniment never had them.
Three outside reviews (Claude, Gemini, Astro) on 11-08, merged and checked against the code:

- Sing & record: key versions made with the old "keep the singer's timbre" method (R2, 11-07) were no longer
  recognised after the switch to R3, so recordings made on them could not read their reference or backing in
  post-processing. They are recognised again, listed as 「保留原唱音色（舊做法）」, and load as they are; they
  are never made again.
- Library: 「重新匯入（換來源）」 deleted the old source before the new one was in place, so a failure at that
  moment left the song without audio. The old one is now kept until the new one is in place, put back if that
  fails, and put back at the next start if the program was stopped in between.
- Sing & record: after replacing a song's source, its sing references kept the old pitch, beats and backing,
  and the "first N seconds" clip kept the old audio. References remember the source they were made from; an
  outdated one is made again (marked 「來源已更換，載入時會重新建立」 in the list), and clips follow the source.
- Sing & record: a local-microphone capture whose page was reloaded or closed while it was opening kept the
  microphone; every later request said it was used by another tab until SIGN2MV was restarted. Fixed.
- Jobs: cancel and the time limit did not reach a worker that was still loading its libraries when its input
  was large. Fixed.
- Live pitch (RMVPE scoring): a worker stuck while loading is stopped after 3 minutes.
- `server.log`: the harmless "[WinError 10054]" tracebacks (a browser closing a connection) are no longer logged.
- AI cover: the trained model's info names the feature model actually used; a temporary index copy is removed
  when a conversion fails; versions record the key copies they use; less memory for the room effect.
- YouTube link lookup ends yt-dlp's helper processes on a timeout; the library-folder picker waits for its
  process after closing it.
- `start.bat` returns Python's exit code (it always returned 0).
- Sing & record: 「保留原唱音色」 is dimmed at the original key, where it does nothing.
- Docs: check for updates by the 7-character code after the code date, not only the date.
- Installer: also downloads the feature model chinese-hubert-base (about 360 MB, MIT), offered when training a
  voice, so it works without the internet. Before, Applio downloaded it the first time it was used. An earlier
  install can get it by running `install.bat` again (optional; only this step runs).

- Home, system status: new row 「程式日期」 / *Code date*: the date and short commit of the code
  (`app/BUILD.txt`, filled in by GitHub's Download ZIP), to compare with the latest change on GitHub. The version
  number alone did not change between updates.
- Docs: README (both languages) and the manual have an 「更新到新版」 / *Updating* section, step by step: shut down,
  download, unblock, extract, copy over the old folder, start, check the code date; when `install.bat` is needed.
- Sing & record, 「人聲保留原唱音色」: now made with Rubber Band's newer R3 engine (already inside SIGN2MV's ffmpeg)
  instead of R2. Measured on a vocal lowered 4 semitones, the spectral centroid moves −3% from the original
  instead of −11% (without the option: −16%), so the voice keeps much more of the singer's timbre. Key versions
  made with the old method (2026-11-07) are not reused: the new ones are separate (`_t`), and the old vocal copies
  are marked 「舊做法，已不使用，可刪」 in 「已存的分軌」. Without the option nothing changes.
- Sing & record: 「送出音量」 meters next to the ear switches show what the page really sends to each ear. When
  Windows 「單聲道音訊」 / *Mono audio* is on (read from the registry, never changed), a note under the switches says
  that Windows mixes left and right after SIGN2MV, so the ear switches and headphone mono cannot work. Shutting
  SIGN2MV down reminds you to switch Mono audio back if it differs from when SIGN2MV started.
- Sing & record: 「耳機單聲道」 / *Headphone mono*, off by default (stereo as before). When on, everything you hear
  while singing (the song, backing only, key versions, the segment monitor) plays as the same sound in both ears,
  for singing with one earcup off. The headphone hint says so. The choice is remembered on this computer.
- Sing & record: 「耳機聲音：左耳／右耳」 / *Headphone sound: Left ear / Right ear*, both on by default. Untick one to
  mute that ear (for the same audio as above), e.g. the earcup you took off, so nothing leaks into the microphone.
  Not remembered: both ears are on again when the page opens.
- Sing & record: new option under the key, 「人聲保留原唱音色」 / *Keep the singer's timbre in the vocals*, off by
  default. When on, a key version shifts the original vocals (and lead / backing vocals) with Rubber Band's
  formant preservation, so they sound more like the singer in that key instead of higher / lower-voiced; the
  accompaniment is shifted as before. It can add some artefacts, which is why it is off by default. On and off are
  separate key versions (their own vocal copies under `keys/`, marked in 「已存的分軌」), so switching never
  reuses the other kind. Also: the 「正在準備 …」 message now shows the key in English too.
- Home: 「開始」 shows a card for each page (Library, Sing & Record, MV, AI Cover) with a small screenshot and one
  line on what it does; a click opens the page. The screenshots follow the interface language. They were taken
  with an invented demo song (「Morning Light」, generated for this), not with real songs.
- Home, system status: a SIGN2MV banner at the top, and the component checks shown as one group of small tags
  instead of one row each, so the panel is about as tall as 「開始」.
- Docs: the installer asks about the optional Sucial model at the very start, before anything is downloaded (the
  manual said it asks partway through). After an import the original player is inside the folded 「▸ 原曲」
  section; the manual now says so.
- Cover, warm-up fix: the Applio warm-up failed every time with `AssertionError: Invalid device id`. It imported
  Applio's own inference code, which checks the graphics card on import, while the warm-up hides the card. It now
  loads only the libraries Applio uses (PyTorch, librosa, faiss, transformers and the rest), one by one, and names
  any that fail in `logs\jobs.log`. The separation warm-up loads its libraries the same way.
- Job queue: writing `logs\jobs.log` can no longer stop the queue. A song title with a broken character (for
  example half of an emoji) made the write fail inside the queue: the job stayed 「執行中」 and every later
  graphics-card job waited until SIGN2MV was restarted. Any error there is now ignored, and such characters are
  written as escape codes.
- Cover and separation, warm-up: right after start-up and then every 15 minutes, SIGN2MV loads the Applio and
  separation libraries in a background process at low priority, without the graphics card and without models.
  When those files (several GB) have left the Windows file cache, the first cover afterwards spent 89–165 s
  loading Applio instead of a few seconds. The warm-up reads them back while nobody is waiting, skips while a
  graphics-card job runs, and logs how long it took to `logs\jobs.log`. Set `SIGN2MV_NO_WARMUP=1` to turn it off.
- Separation progress: a cover that first separated and then split lead and backing vocals logged 「lead」 and
  「separate」 in turn for every chunk of the second split. The first split's progress reporter leaked into the
  second one. Display only; the separation itself was not affected.
- Cover: the Applio load is timed in parts (PyTorch, librosa, Applio's code, the converter) in the job log, and a
  load that runs past 30 s writes where it is waiting every 30 s, so a slow load can be explained afterwards.
- Long graphics-card jobs show every step. Steps without a percentage (reading the audio, loading the model,
  writing the stems; for the sing reference, loading the pitch model and finding the beat) are named and the bar
  moves; before, nothing moved for a long time and the job looked hung. A queued job says which job it is waiting
  for (job boxes, the jobs page and the sing page). The jobs page shows the step and running time of a running
  job. A cancelled job box shows only 「已取消」.
- New `logs\jobs.log`: when each job was queued, started, changed step, was cancelled and ended, with the
  seconds. It is kept after SIGN2MV is closed (about 2 MB, then the older part moves to `jobs.previous.log`).
- Sing & record: the backup link for an unsaved recording has a 「✕ 不需要了」 button; it could only be removed by
  reloading the page.
- Cover training: the feature model can be chosen: contentvec (default) or chinese-hubert-base (trained on
  Chinese speech, about 361 MB, downloaded the first time). Conversion now uses the feature model the voice model
  was trained with; Applio stores it in the `.pth`. Before, conversion always used contentvec, so a model trained
  with another one sounded wrong without any error. A model that needs a feature model Applio cannot load stops
  with a message. Models that do not use contentvec are labelled in the model list and menus. In one A/B test,
  chinese-hubert-base did not articulate more clearly; it is kept as an option.
- README: tick 「解除封鎖」 / *Unblock* in the ZIP's Properties before extracting.
- Cover training: the curve panel follows deleted models and epochs (it kept showing them). The manual says up to
  four saved epochs are kept.
- Cover: the per-song clean-up button is named 「🧹 清理這首歌的中間檔」 / *Clean up this song's unused files*, so it
  is not taken for the training clean-up.
- Cover training: the uploaded training files are listed by name (the file box only showed how many).
- Docs: notes that pitch 0 and Key 0 are left out of version names, and that only Traditional Chinese Windows
  opens SIGN2MV in Chinese. The record-button hint reads 「完成後再按一次錄音按鈕」.
- MV, render lock follow-up (outside review of the previous change, Gemini): the project tabs at the top left can no
  longer be clicked during a render (they switched project, and the finished MV then showed on the wrong project).
  After a reload, the end of a render is taken from the job queue: success, failure (with the error), cancel,
  time-out, or 「渲染已中斷（伺服器已重新啟動）」; it used to report 「✔ 已結束」 at 100% in some of these cases. A
  refresh held during the render no longer switches the player back to a single frame when the MV finishes.
  Reloading during a render no longer shows the 「完成前不會切換專案」 note when 「製作 MV」 was not pressed. A
  render request that breaks (server unreachable) now stops the progress polling.
- MV: the page stays locked for the whole render. Reloading it (F5) during a render used to unlock every button
  while the render went on, so Whisper could be started and the render dropped off the page's progress and stop
  button (outside review, Gemini P5). The page now asks the server when it opens: a running render locks it
  again, shows the progress and the stop button, and when the render ends the page unlocks and reopens the
  project with the new MV. During a render, 「製作 MV」 from another page no longer switches project (a note
  says so; the finished MV used to show on the wrong project), and a refresh from the other pages waits until
  the render has ended.
- MV: 「🎬 播放成品 MV (.mp4)」 can only be pressed once the project has a finished MV (greyed out, with
  「尚未渲染成品 MV」 on hover, until then). It used to switch to an empty player. It follows the same rule as
  the download and open-folder buttons, so it turns on when a project with an MV is opened or a render ends.
- Docs: `MANUAL.html` next to `install.bat` opens the manual in the browser's language (Chinese or English,
  with links to both), so the manual can be read right after extracting the ZIP, before installing.
- Sing & record: the RMVPE scoring worker is stopped when one piece gets no answer within 120 s (the page
  has given up by then). Before, a worker that stopped answering kept the lock: every later scoring
  request waited behind it and the idle clean-up never ran, until SIGN2MV was closed. The next piece now
  starts a new worker. Found by an outside review (Gemini, P2); no such hang had been seen.
- MV: photos 37 to 99 are counted again when lyrics are pasted and when a render builds its own timeline.
  The photo count still stopped at the old limit of 36 (`count_existing_scene_images`), so a project with
  more photos was treated as having 36 there. Found by an outside review (Gemini, P1).
- Docs, for open-sourcing: the manual (English and Chinese) has a new step-by-step getting-started chapter
  (download, extract to an English path, install, start, import a song, sing, get a voice model, first
  cover, first video, shut down), button names that match the screen, rescoring, the original-vocal test
  and segment takes closing the input, and a section on reporting problems through GitHub Issues. Wording
  about the older programs this replaced is gone. The Sing & Record guide (「說明 ↗」) no longer describes
  the stand-alone sign_record (local tools, GitHub Pages, YouTube player, library folder, diagnostics,
  the 「vedio」 folder) and no longer says "non-commercial use only", which contradicted the MIT licence.
  New README.zh-TW.md; the README has a quick start. Three interface hints no longer mention the old
  AI cover program.
- Sing & record, segment mode: a saved 分段合成 rescored far too low (for example total 14, pitch 0, rhythm 0)
  because it was saved without the scoring choices, so 「允許高／低八度」 was off and an octave-down voice
  scored as off-key. A segment mix now stores 音域比對, 評分範圍 and 評分難度 like a whole-song take; segment
  mixes saved earlier take the octave choice from the 音域比對 setting shown when they are rescored (both
  「重新評分」 on the sing page and 錄音重新評分 in post-production). Checked on a real 哭沙 segment mix: 14 → 81.
- Sing & record, segment mode: 「試合完整一版」 no longer gets stuck on 「正在讀取各段乾淨人聲並試合…」. The input
  stayed open after a segment was recorded; when it stopped during the trial (native capture interrupted while
  the trial loaded the computer, or 「停止收音」) the running trial was dropped without a message. Each segment
  now closes the input once it is saved, like a whole-song take (「錄這一段」 opens it again), and the input
  stopping no longer cancels a trial.
- Sing & record: capture is no longer stopped when the window is covered, minimised or in the background
  while a take starts, runs or is being finished (recording and RMVPE scoring do not need the page in front);
  an idle microphone is released after a minute in the background, and leaving the page still stops
  everything. A device change elsewhere (Bluetooth headset, HDMI monitor waking, a new Windows default) no
  longer stops capture: browser capture stops only when the microphone in use is gone, native capture
  ignores it (the capture process and the page's reserve report real failures).
- Sing & record 「重新評分」 of a saved recording no longer writes back the whole record it read when the
  button was pressed. Only the RMVPE analysis is stored, merged with the record as it is at that moment
  (new POST /sr/recordings/{id}/patch, merged under the archive lock; browser-held takes in one IndexedDB
  transaction). Before, saving the take to post-production while it was being analysed was undone and the
  take went back to 「待確認」. Needs the local tools restarted.
- Sing & record: a whole-song take that did not end normally (page reloaded or closed, capture cut off) no
  longer stays stuck in the browser where it could only be previewed or deleted. The next time the page lists
  recordings it writes the WAV headers from the audio actually stored, marks the take complete and 「中斷後救回」
  and moves it to the library as a pending take. A take still being recorded or saved (this tab or another one)
  holds a Web Lock and is never touched. The pending-take panel gets 「下載這一版」, the page asks the browser for
  persistent storage, and leaving the page while a take is being finished and saved asks first.
- Sing & record: 「從頭開始唱且評分」 can no longer stay greyed out. It works at any time, also during a take
  or while a start is in progress: the running take is ended first (its recording kept as a pending take, not
  scored), then a new take starts. A start that loses the microphone, or a step that takes too long (each step
  has its own limit: microphone 120 s, recording 90 s, sing-along track 60 s, seek 45 s), ends with a message
  naming the step. A failed start goes back to ready instead of a paused state without a take.
- Sing & record: 「結束並結算」 can no longer hang in 「結算中」. The video pauses at once; every RMVPE request
  has its own time limit (30 s live, 120 s for saved recordings and AI covers) and the final RMVPE settle stops
  after 20 s even if the server never answers, falling back to the browser estimate. An error while scoring
  ends the take instead of leaving the page in 「結算中」.
- Sing & record 「評分對象」 also lists the AI cover versions of the loaded song and key: the converted vocal
  (cover/rvc, on the song's own timeline, scoring delay starts at 0 and does not change the input latency) is
  RMVPE-analysed once per page (nothing written into the cover) and scored as a whole-song take, with the
  version's own pitch (e.g. -12) taken out. 童話 cover #1 (pitch 0): standard 95 at 0 ms, 96 at -20 ms.
- Sing & record 「重新評分」: new 「評分對象」 menu. Besides the take just sung it lists the saved whole-song
  recordings of the loaded song and key (pending or saved to post-production), so after a reload a take can be
  rescored at another delay or difficulty without singing again. The first rescore of a saved recording runs
  RMVPE on its clean vocal and keeps the result with the recording (as post-production does); it is scored on
  the loaded reference with the difficulty chosen now. Rescoring is off while a take runs.
- Sing & record rhythm score: note starts are no longer cut separately in the reference and in the take
  (two independent cuts at the 0.75-semitone line flipped on a few cents, so even the original vocal of
  the song lost up to 10 rhythm points). For every note start of the reference, the cell where the voice
  arrives on that note is found the same way in both, and the two are compared. Original-vocal test
  (童話, standard): rhythm 97 -> 100 in the original key, 90 -> 98 four keys down; rhythm now moves by
  1-4 points instead of 10-20 when the delay is 10-30 ms off. A take sung on time but up to 150 cents
  off still gets its rhythm marks; the pitch score marks the pitch.
- Standard and strict pitch limits +5 cents (standard 30 / 105, strict 20 / 55): the measurement margin
  at which the original vocal of 童話 (original key, at its own delay) reaches pitch 100. Rhythm limits
  and relaxed unchanged. Manuals updated.
- Manuals (Chinese and English) brought up to date: Windows 10/11 only; NVENC needs driver 570+ and the
  installer logs the working encoder; FFmpeg pinned and checksum-checked; Shut down closes the console;
  segment takes are saved before the next part; converted backing vocals get the key in their conversion;
  job log names each conversion and hides harmless separator notices; new troubleshooting rows (CPU MV
  encoding, capture broke off, console left open); MIT licence and use-responsibly note. The sing &
  record guide's SIGN2MV note says the install step is skipped and which features were removed.
- AI cover job line and log name each conversion: 「1/2 主唱 · CUDA」, 「2/2 和聲 · CUDA」, 「✔ 已轉換主唱（28.1 秒）」
  (also 人聲, 和聲 2, 男聲, 女聲, 分段 a–b 秒, 外部音檔 …; English in the English UI). They used to show the
  internal keys (main, backing).
- AI cover: 「原唱和聲混進成品」 is now 「和聲混進成品」 (the backing may be the converted one); its note says
  which backing goes in, and the volume sections say 「和聲」.
- AI cover: new option 「和聲也轉成我的聲音」 (off by default) under 「原唱和聲混進成品」. With the lead split
  off, the backing vocals are converted too, with the lead's model and pitch (+ key), and replace the
  original backing in the mix; quick remix reuses the converted backing. Versions made with it are named
  "… · Backing VC". New feature (the old AI cover had no such option).
- Job log: audio-separator's 「CUDAExecutionProvider not available in ONNXruntime」 and 「Using soundfile for
  writing」 are no longer shown. They are not problems: the separation models are PyTorch files and run on
  CUDA through PyTorch, ONNX Runtime is not used for them.
- Open-source groundwork: MIT licence (`LICENSE`); README gains requirements and limits (Windows only,
  NVIDIA CUDA for AI work, NVIDIA/AMD/Intel/CPU for MV encoding) and a "use responsibly" note;
  THIRD_PARTY lists each separation model with its download page (licence marked "not verified" where
  the author's terms were not checked), where the carried-over code comes from, and the FFmpeg GPL note.
- Installer: FFmpeg is pinned to the BtbN build `autobuild-2026-10-31-12-59` (8.1.3, NVENC needs driver
  570+) and checked by size and SHA-256, instead of the moving "latest" file. The male/female separation
  models (aufr33, Sucial) and the becruily karaoke model now have size and SHA-256 too (computed from the
  downloaded files). The next install.bat run fetches FFmpeg again and re-checks the models.
- Personal names and paths of the author's older setup removed from hints, comments, tests and the
  manual (model import example is now `D:\voice-models`; guzheng/dizi hint describes the folder layout).
- Cover: the spectrum bars of a playing version froze after switching to another page and back (the
  animation stopped while the page was hidden and nothing started it again).
- 全部關閉 now closes the black window: the server waited forever for connections the open page keeps
  (a paused video, the microphone stream). It now gives them 3 seconds and then ends, also when a worker
  thread is stuck.
- Segment recording: pressing 錄製 while the last take was still being saved did nothing (the button was
  disabled without a word until the save ended). The panel now says 「正在保存本段錄音…」 as soon as a
  take ends, and a press during that time says to wait instead of being ignored.
- Sing & record: loading a song that is already in the player no longer leaves 「正在載入本機媒體…」 on screen
  (it says the song is loaded); 「已有歌唱基準…，正在載入…」 changes to 「已載入歌唱基準（…）。」 when it is in.
- Finished folder (review of 2026-11-01): shortcuts are recorded before they are made, so one made just
  before closing is never taken for the user's file; a file in the way of a song folder no longer stops
  the folder for every other song; failing shortcuts wait before the next try (30 s, doubling, up to an
  hour) instead of starting PowerShell on every click; PowerShell errors are readable (UTF-8 from the
  first line, exit code checked); two songs can swap names; a same-title song without an import time
  gets (2) instead of "（ 匯入）"; sing & record requests made while recording no longer trigger it (only
  a saved version does).
- Whisper: reading the audio stops after 10 minutes instead of waiting forever on a stuck ffmpeg.
- Library: a Finished folder (成品資料夾; the folder name is English in every UI language) inside the library, kept in step with the songs: one
  folder per song named by its title, with shortcuts to every cover version, saved sing & record version,
  quick MV and full MV (the song folders themselves are named by id). Same titles get the import date
  (and time); renaming a song renames its folder; deleting work deletes its shortcuts. Only shortcuts
  SIGN2MV made are removed, never the user's own files. Buttons: 📂 成品資料夾 (library), 📂 成品 (song).
- Cover: 「原唱和聲混進成品」 moved from the folded 「分離與和聲」 block to the mix block (under the accompaniment
  volume), like the old 🎶 混入原唱和聲: it is a mix option that quick remix switches.
- Cover: a song covered for the first time starts from the default settings; only the last cover's voice model
  is kept. It used to take everything from the last song, including its accompaniment key (a new song got
  the previous song's −4 key).
- Cover speed: Python no longer recompiles torch, transformers, librosa… on every job. Child processes ran with
  PYTHONDONTWRITEBYTECODE=1 and the installer never compiled the environments, so Applio took 89–100 s to
  start (5.8 s when the files happened to be in memory) and covers were slow off and on; the old programs keep
  the compiled files. The setting is gone and the installer compiles every environment once (new step).
- Cover: the finished box keeps a Log button with the whole run (it disappeared with the progress box).
- Sing & record: the segment mode button is bright pink-orange; 「歌聲輸出到喇叭」 (live voice to the speakers)
  and recording diagnostics are removed (diagnostics was on by default and could affect recording timing).
- Settings: the library note no longer widens the label column and pushes the inputs past the panel.
- Sing & record: the song menu lists every Key version that already has a singing reference
  (「童話 · 降 4 Key」). Loading a song or Key version with a reference loads it right away (with the
  settings it was built with, nothing is rebuilt); without one, the song loads, the Key is selected and a
  note asks to press 「準備歌曲基準」.
- MV encoding (full and quick) tries the graphics card encoders in turn, NVIDIA (NVENC), AMD (AMF), Intel
  (Quick Sync), then the CPU, so PCs without an NVIDIA card also encode on their graphics card. Every
  failure's reason is shown and kept (encoder_errors.log next to the MV, the quick MV list); the installer
  reports which one works. Windows only for now (no macOS build).
- ffmpeg: the installer now takes the BtbN build of the 8.1 release (NVENC API 13.0, NVIDIA driver 570+)
  instead of the master build. Master needed NVENC API 13.1 (driver 610+, newer than the current 592), so
  the graphics card never encoded: every full MV and quick MV fell back to the CPU. The installer now tries
  NVENC once and writes the result to the install log. When NVENC fails, the full MV shows ffmpeg's reason
  (and keeps it in nvenc_error.log next to the MV); the quick MV says so on its job line and in the list.
- Full MV: the lyric list on each card names a line by its Scene number (「[Scene 22 02:09.14] …」) instead of
  its line number (「[第22段 …]」), which stopped matching the cards once photos were inserted.
- Full MV: 「＋ 插入照片」 on each card inserts as many cards as photos chosen (or dropped on the button) in
  front of it, in file-name order; the cards behind move back with their lyrics. 「＋ 前面插一張」 is now
  「＋ 空白」 (one empty card).
- Full MV: up to 99 photo cards (was 36, the old MV studio's number), so long lyrics can get more
  "insert before" slots; drag a photo onto another card to move it there (the photos in between shift
  by one, lyrics and timing stay with their positions), besides ◀ / ▶.
- Whisper (full MV timing and quick MV lyrics) failed on every song with "open() got an unexpected keyword
  argument 'metadata_errors'": the installed faster-whisper 1.2.1 decodes files with an option PyAV 19
  removed. The audio is now decoded by SIGN2MV's FFmpeg and handed to Whisper as samples. The test double
  for faster-whisper refuses file paths the same way, so the tests would catch this again.
- English UI: switching the language while the app is open now also switches the sing & record page
  (it waited for a reload that was skipped whenever a take was pending), the library location and
  storage line, the job log buttons and the dates. Server and worker messages of the sing & record and
  MV parts (errors, queue and progress lines, job logs) are shown in English; the MV transition names
  and the lyrics placeholder too.
- Segment recording: when the audio capture breaks off (the old timeline check stops the take so it
  cannot drift), the segment panel says why and asks to record the part again; it said "no new recording".
- Full MV: after a render the line under the player shows the finished MV (size, resolution, fps); it
  kept saying "no MP4 rendered yet" until the project was opened again.
- Cover: separation runs in its own process that ends before the voice conversion, so Applio gets all
  the graphics memory back. Measured on an RTX 4060 Laptop (8 GB): conversion after a separation took
  82.6 s instead of 19.2 s (the card fell back to system memory). The old AI cover program also
  separated in its own script.
- Sing & record: a clear notice while the browser asks for microphone permission (recording and
  playback wait for it) and when the microphone is blocked; messages of the version / trial panel
  of segment recording also appear under the button that was pressed.
- Sing & record: listening to a take of the last part failed with "backing too short" when the
  recording ran a fraction of a second past the end of the song; only the song has to be covered.
- New start (start.bat) opens on Home; the MV page no longer opens the new-project dialog by itself.

Parity with the three old programs (every small tuning, preview and check they had):

- Quick MV studio look: optional lyric subtitles (old AI cover lyric MV): LRC times, Whisper timing once per
  song (covers and takes reuse it), even spread, per-line timing panel (play, ±0.5 s, start = player time,
  edit, delete, add), saved per audio.
- Look switcher in the top bar: console / classic (old AI cover green) / day (light), remembered.
- Cover voice pitch back to the old −12..+12 (re-converted sections keep −24..+24).
- Sing & record: first 15 / 30 / 60 s trial (separated on its own), keep-separated-tracks
  option, deleting a prepared song frees its unused stems, real environment check, playback
  trace, mask rules exactly as sign_record, MP3 export stops when the page leaves, one render
  per sent take, the sing manual is reachable, shutdown asks about the native microphone.
- Jobs: a log viewer (the old terminal) on every job box and on the Jobs page, a cancel
  button everywhere, elapsed time; MV renders run on their own lane.
- Cover training: 6-step dashboard with status light and epoch / step / best-loss cards,
  convergence panel (5-epoch average, grid values, hover, verdict, live badge, kept epochs
  with size, use / delete), presets 30 / 100 / 200, default name, this song's vocals as
  training material, cleanup shows free disk space, new or imported models are selected.
- Cover form: "this run uses" summary with back-to-original-key, key badge, same-second
  A/B key preview, pitch and volume presets, restore-defaults buttons, separate-again switch,
  separation and rubberband availability, duet status and warnings, per-section preview and
  edit, autotune / denoise per re-converted section, clip end from its length, full-width
  colon in times, lead split model aufr33 or becruily (optional hand download).
- Cover versions: select all / delete selected, format and size, show in Explorer, watch the
  quick or full MV made from a version, now-playing text, busy note, tab title on finish,
  live spectrum bars, every song's versions in one list, 🧹 clean up unused files (listed
  first), a warning naming the MV projects that use a
  version before it is deleted.
- Quick MV: every song's list with search, select, delete; the old AI cover look ("studio":
  subtitle, badge, credits line, 60 fps) as a second style; 720p for both styles; open folder.
- MV workspace: project import copies photos, Whisper result, finished MV and outside audio
  and asks before replacing a project of the same name; any audio format can be dropped in
  (converted to FLAC when the browser cannot play it); open folder; paste lyrics from the
  clipboard; new projects start with the old picture style; a project whose audio was deleted
  says so.
- Library: link preview before importing (thumbnail, title, length, page link, player), paste
  button, drop a file to upload with a progress bar, clickable source link; library location
  picked with a folder dialog and checked.

- Quick MV (sing_record's audio-reactive title card, same filter and layout): MV page tabs
  "Quick MV" / "Full MV"; Quick MV / Full MV buttons on cover versions and sing & record takes;
  any of the song's audio as source; NVENC with libx264 fallback; stored in songs/<id>/quickmv/.
- Library: stem / key copy delete routes are explicit (/stems/{name}, /keys/{name}).
- Engine environment moves to PyTorch 2.11 (CUDA 12.8), the same build as Applio: both
  environments now share one copy of the PyTorch files (uv hard links), so Windows keeps one
  set warm instead of loading two 4 GB sets in turn. Re-run install.bat to update.
- Cover: PyTorch is loaded only when a cover actually has to separate; progress shows while
  programs and models load and the elapsed time during voice conversion; the finished line
  splits voice conversion into start-up and conversion, with the mix steps on hover.
- Library: *Saved stems* lists every separation layer and key copy of a song as a
  tree, with size, date and the cover versions / sing references that use it; each
  can be deleted (with everything made from it). Users separate again when needed.
- Library: storage overview per song (original, stems, covers, cover cache, sing &
  record, MV, other), song sizes in the list, library total and free disk space.
- Key copies are shared: one folder per track and key (`keys/<track hash>_p2/`), made
  by whichever of library, sing & record or AI cover needs it first and reused by the
  others. Each records the stem it was made from. Older key folders are still listed
  and can be deleted; they are no longer reused.
- Manual: how originals, caches and your work relate.
- Library song page: sections fold (remembered), with one-line summaries; saved-stem rows
  fold their children; long "used by" lists are shortened.

## 0.1.0 — first complete version

- One program and one song library for sing & record, AI cover and lyric MV.
- Installer that keeps everything inside the application folder (uv, Python
  3.12, three environments: server / engine / Applio), resumable, with checksums.
- Job queue: one GPU job at a time, two general jobs; cancel, timeouts,
  process-tree kill.
- Library: YouTube and file import, layered stem cache shared by every workspace,
  key versions.
- Sing & record: the sign_record app embedded, with the library as its source.
- MV: the MV studio embedded; projects per song; Whisper and rendering as GPU
  jobs; covers and recordings as MV audio; English page translation.
- AI cover: Applio 3.7.1 conversion; versions as song renders; quick remix in
  place or as a new version; vocal sections (mute, original, re-convert with
  own separation, external clip with optional conversion); volume sections;
  male/female duet; key change; melody instrument (GeneralUser GS, imported
  guzheng/dizi); voice model import (including whole old model folders),
  upload, epochs, loss curves; training with Applio.
- Interface in Traditional Chinese and English (follows Windows), manuals in
  both languages (English is the master).
