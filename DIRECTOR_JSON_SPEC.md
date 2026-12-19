# SIGN2MV AI Storyboard & Director JSON Rule (`sign2mv.director.v1`)

This document is the **single source of truth** for any AI tool or editor (Codex, Gemini, Claude, ChatGPT, image generators, or human editors) creating storyboard images and director scripts for SIGN2MV's 16-bit OpenGL GPU MV renderer.

> **How to use this file with any AI**: Drop this file into your project folder as `AGENTS.md` / `CLAUDE.md` / `GEMINI.md`, attach it directly to a chat, or paste the **Quick AI Agent Rule** block below into your AI's system instructions.

Any script intended for SIGN2MV **MUST** conform to `sign2mv.director.v1`.
File encoding: **UTF-8 pure JSON** (no Markdown fences or commentary).
Recommended filename: `<song_title>_director.json` placed in the song's root folder (next to the audio file and `分鏡/` subfolder).

---

## 0. Quick AI Agent Rule (Copy-Paste Ready)

```markdown
## SIGN2MV Storyboard & Director JSON Rule (sign2mv.director.v1)
- Storyboard images (`external` mode): generate 16:9 (recommended 1920x1080 lossless PNG) with NO text, subtitles, logos, or watermarks baked in. Name sequentially (`01-intro.png`, `02-...`) inside `source_folder` (default `分鏡/`).
- UI safe zones: keep the bottom 18% (`y > 0.82`) clear for subtitles & audio spectrum, and the top-left corner (`x < 0.25, y < 0.14`) uncluttered for the song title badge.
- GPU effect framing:
  - Micro-expressions (`micro_expr: true`): medium close-up front-to-3/4 portrait (`yaw <= 28 deg`, clear open eyes, inter-ocular >= 46 px at 1080p, avoid thick glasses rims over eyelids).
  - Dual-screen memory echo (`echo`): compose main subject off-center (`x < 0.36` or `x > 0.64`) so the opposite half is open for the overlay without slicing a face.
  - Continuity: keep consistent character appearance, wardrobe, and lighting arc across shots; use atmospheric scenery/object shots for intros, interludes, and outros.
- JSON output: save UTF-8 pure JSON as `<song_title>_director.json` with `"schema": "sign2mv.director.v1"`, `"title"`, `"mode"` (`"external"` | `"prompt"` | `"hybrid"`), and `"shots"[]`. Optional top-level: `source_folder`, `audio`, `credits`, `ai_style`, `tone`, `cinema`.
- Per-shot required keys: `scene` (1..99), `start`, `end` (seconds, `end > start`), `type` (`"intro"` | `"lyric"` | `"interlude"` | `"outro"`), `text` (lyric line; `""` for non-lyric), plus `photo` (external mode) or `prompt` (English cinematic still description for prompt mode).
- Strict prohibitions: NEVER invent field names; put lyrics ONLY in `shots[i].text` (no `cue`, `board`, or top-level `lyrics[]`); use ONLY `start`/`end` in seconds (no `time`-only or frame indices); use ONLY `camera_intent` or 2x4 `movement` (no `A`/`B` or `move`); use transition name strings (no numbers); put dual-screen overlays ONLY in `shots[i].echo` (no top-level `echoes[]`); omit uncertain coordinates so SIGN2MV's GPU depth/face analyzer computes them automatically.
```

---

## 0.5 Storyboard Image Generation Guidelines (For External & Local AI)

Follow these visual rules whenever generating storyboard images so SIGN2MV's GPU cinema lighting, rack focus, micro-expressions, and subtitle overlays work cleanly on the first render:

1. **Resolution & Format (`external` mode)**
   - Aspect ratio **16:9**, recommended **`1920x1080` RGB PNG** (lossless; JPEG/WebP also accepted and auto-converted).
   - **Never bake text, lyrics, timestamps, borders, or watermarks** into the image — SIGN2MV renders crisp vector subtitles, title cards, and badges dynamically.
   - Store images inside `source_folder` (default `"分鏡"`) with clear sequential filenames (`01-intro.png`, `02-verse1.png`, ...).
2. **UI Safe Zones (Normalized `[0..1, 0..1]`, Top-Left Origin)**
   - **Subtitle & spectrum band (`y > 0.82`)**: keep the bottom ~18% visually calm; do not place faces, eyes, or crucial storytelling details near the bottom edge.
   - **Title badge corner (`x < 0.25, y < 0.14`)**: avoid placing the main subject's head in the extreme top-left corner.
3. **Framing for GPU Cinema & Micro-Expressions**
   - **Auto micro-expressions (`micro_expr: true`)**: use a clear front-to-3/4 portrait (`|yaw| <= 28 deg`, `|roll| <= 22 deg`, inter-ocular distance >= 46 px at 1080p) with naturally open eyes and no heavy eyeglass rims crossing the upper eyelids. Back views, side profiles, small distant figures, and minimalist flat art are safely skipped automatically.
   - **Dual-screen memory echo (`echo`)**: on host shots >= 4.5 s that receive a memory overlay, place the main subject cleanly on one side (`x < 0.36` or `x > 0.64`) and avoid centered portraits (`0.36 <= x <= 0.64`) so the feathered seam never cuts across a face.
   - **Depth separation for rack focus (`rack`)**: give shots clear foreground, midground, and background layers (e.g., rain-streaked glass, lantern, shoulder, doorway) so Depth Anything V2 produces natural cinematic bokeh.
   - **Character & lighting continuity**: establish consistent protagonist appearance, clothing, and a coherent lighting progression across the song (e.g., cool blue night -> dawn mist -> warm golden sunset). Use atmospheric empty scenery or prop close-ups for intros, interludes, and outros instead of forcing a face into every shot.
4. **Local Generation Tips (`prompt` / `hybrid` mode with FLUX.2 klein 4B)**
   - Write `shots[i].prompt` in concise, vivid **English** describing subject, lens, lighting, weather, and mood (never include text/subtitle words).
   - Prefer `people: "none"` for instrumental/scenery shots and `people: "away"` (back/side silhouette) or `"small"` (distant figure) when maintaining character mood without face drift.

---

## 1. Top-Level Object

| Field | Required | Type | Description |
|---|---|---|---|
| `schema` | **Yes** | `string` | MUST be `"sign2mv.director.v1"`. |
| `title` | **Yes** | `string` | Song title (also used for sibling folder auto-discovery). |
| `mode` | **Yes** | `string` | `"prompt"` (local FLUX.2 klein 4B generation) \| `"external"` (pre-made images) \| `"hybrid"` (mix). |
| `shots` | **Yes** | `array<Shot>` | Ordered list of 1–99 shots covering the full song timeline. |
| `source_folder` | No | `string` | Subfolder holding external storyboard images (default: `"分鏡"`). |
| `audio` | No | `string` | Master audio filename or path (`.wav`/`.mp3`/`.m4a`/`.flac`/`.ogg`/`.aac`). Imported into the project automatically when found. |
| `credits` | No | `object` | Opening/closing credits imported directly into SIGN2MV project metadata (see Section 1.1). |
| `ai_style` | No | `string` | Default local AI look for `prompt` mode: `"cinema_real"` \| `"cinema_film"` \| `"cinema_ancient"`. |
| `tone` | No | `string` | Optional SIGN2MV color tone hint (default: `"fresh"`). |
| `cinema` | No | `object` | Global GPU cinema & micro-expression defaults (see Section 1.2). |

### 1.1 `credits` Object (Optional)

Omit unknown fields rather than guessing.

```json
"credits": {
  "lyricist": "Lyricist Name",
  "composer": "Composer Name",
  "arranger": "Arranger Name",
  "original_singer": "Original Artist",
  "cover_singer": "Cover Singer",
  "studio": "Studio Name"
}
```

### 1.2 `cinema` Object (Optional)

```json
"cinema": {
  "cinema_mode": true,
  "cinema_preset": "cinematic",
  "cinema_rack_focus": true,
  "cinema_light": true,
  "cinema_parallax": true,
  "cinema_dual_echo": true,
  "cinema_mood_auto": true,
  "cinema_micro_expr": false,
  "cinema_micro_strength": 0.85
}
```

- `cinema_preset`: `"subtle"` | `"cinematic"` | `"dramatic"`
- `cinema_micro_strength`: `0.6` | `0.85` | `1.1`

---

## 2. Per-Shot Object (`shots[i]`)

### 2.1 Core Layer (Required — Fixed Field Names)

| Field | Required | Type | Description |
|---|---|---|---|
| `scene` | **Yes** | `int` | 1-based scene slot (`1`–`99`). |
| `start` | **Yes** | `number` | Shot cut-in timestamp in seconds (`>= 0`). |
| `end` | **Yes** | `number` | Shot cut-out timestamp in seconds (`end > start`). |
| `type` | **Yes** | `string` | `"intro"` (first shot) \| `"lyric"` \| `"interlude"` (including multi-shot intros/instrumentals) \| `"outro"` (last shot). |
| `text` | **Yes** | `string` | Sung lyric line for this shot; MUST be `""` for non-lyric shots. |
| `photo` | Conditional | `string` | External image filename (e.g., `"01-opening.png"`). Required in `external` mode. |
| `prompt` | Conditional | `string` | Detailed English cinematic still prompt (lighting, lens, composition, mood; no text/subtitles). Required in `prompt` mode. |

Optional prompt-generation helpers (only used in `prompt` / `hybrid` mode):
- `people`: `"none"` (pure scenery/object) | `"away"` (back/side silhouette, no front face) | `"small"` (distant small figure) | `""` (normal subject)
- `look_style`: per-shot override of `ai_style` (`"cinema_real"` | `"cinema_film"` | `"cinema_ancient"`)
- `seed`: positive integer for deterministic generation
- `negative`: optional extra negative prompt

### 2.2 Cinematography Layer (All Optional)

Omit any field you cannot estimate reliably — SIGN2MV's GPU depth & face analyzers compute safe defaults automatically.

- **Camera Motion (pick at most one)**:
  - `camera_intent`: `"slow_push"` | `"slow_pull"` | `"pan_left"` | `"pan_right"` | `"tilt_push"` | `"static"`
  - `movement`: exact start/end poses `[[zoom0, x0, y0, tilt0], [zoom1, x1, y1, tilt1]]`
    - `zoom`: magnification (`>= 1.0`, typically `1.00`–`1.25`)
    - `x`, `y`: normalized crop-margin anchor (`0.0`–`1.0`, top-left origin)
    - `tilt`: camera roll in degrees (typically `-0.6` to `+0.6`)
- **Focus & Lighting** (normalized `[0..1, 0..1]`, top-left origin; omit or use `[-2, -2]` if absent):
  - `focus_xy`: primary subject `[x, y]`
  - `second_xy`: secondary subject `[x, y]`
  - `other_xy`: rack-focus foreground/prop target `[x, y]`
  - `light_xy`: key light source `[x, y]`
  - `focal_z`, `other_z`: optional normalized depth overrides (`0.0`–`1.0`)
  - `light_tone`: `"warm"` | `"cool"` | `"auto"`
  - `mood`: `"sad"` | `"warm"` | `"hopeful"` | `"tense"` | `"calm"` | `"neutral"`
  - `light_level`: volumetric light intensity (`0.0`–`1.5`)
  - `focus_range`: depth-of-field sharp band width (`0.25`–`0.70`)
  - `waterline`: normalized Y horizon for water reflection (`0.0` if none)
  - `face`: `true` | `false` (whether a clear portrait subject is present)
- **Transitions, Rack Focus & Micro-Expression**:
  - `transition`: transition name string (`"fade"` | `"warmfade"` | `"softwipe"` | `"circleopen"` | `"blur"` | `"fadeblack"` | any supported SIGN2MV transition name). Do NOT use numeric codes.
  - `rack`: `false` or `{"on": 0.14, "off": 0.54, "reverse": false}`
  - `micro_expr`: `true` | `false` (enable/disable safety-gated portrait micro-expression on this shot)
- **Dual-Screen Memory Overlay (`echo`)**:
  - Attached directly to the host shot (only on shots >= 4.5s where the main subject is not centered across `[0.36, 0.64]`):
  ```json
  "echo": {
    "donor_idx": 2,
    "side": -1,
    "seam": 0.46,
    "feather": 0.14,
    "start_rel": 0.8,
    "end_rel": 4.6,
    "fade": 0.72,
    "alpha": 0.96,
    "memory": 0.68,
    "camera": [[0.26, 0.36, 1.08], [0.20, 0.40, 1.22]],
    "focus": [0.5, 0.36]
  }
  ```
  - `donor_idx`: **0-based** index into `shots[]` (or provide `photo_path`).
  - `side`: `-1` (left half) or `1` (right half).
  - `start_rel`, `end_rel`: seconds relative to the host shot's `start`.

---

## 3. Strict Prohibitions (Anti-Drift Rules)

1. **No invented field names**: Always use the exact canonical keys above.
2. **Lyrics live ONLY in `shots[i].text`**: Do NOT wrap lyrics in `cue.text`, `board.歌詞`, or a separate top-level `lyrics[]` array.
3. **Timing uses ONLY `start` and `end` (seconds)**: Do NOT omit `end`, use `time`-only entries, or use frame indices.
4. **Camera uses ONLY `camera_intent` or 2x4 `movement`**: Do NOT split into `A`/`B` keys or 3-element `move` arrays.
5. **Dual-screen overlays live ONLY in `shots[i].echo`**: Do NOT output a separate top-level `echoes[]` array.
6. **No fabricated precision or private build clutter**: Omit uncertain coordinates so SIGN2MV's GPU analyzer computes them; do NOT emit private render-script artifacts (`mask_widths`, `rebuild`, `sha256`, `frames`).

---

## 4. Minimal Valid Example

```json
{
  "schema": "sign2mv.director.v1",
  "title": "Sample Song",
  "mode": "external",
  "source_folder": "分鏡",
  "audio": "Sample_Master.wav",
  "credits": {
    "lyricist": "Lyricist",
    "composer": "Composer",
    "original_singer": "Original Artist",
    "cover_singer": "Nilson"
  },
  "cinema": {
    "cinema_mode": true,
    "cinema_preset": "cinematic",
    "cinema_micro_expr": true,
    "cinema_micro_strength": 0.85
  },
  "shots": [
    {
      "scene": 1,
      "start": 0.0,
      "end": 6.5,
      "type": "intro",
      "text": "",
      "photo": "01-intro.png",
      "camera_intent": "slow_push",
      "light_tone": "cool",
      "transition": "fade"
    },
    {
      "scene": 2,
      "start": 6.5,
      "end": 12.2,
      "type": "lyric",
      "text": "Sample lyric line",
      "photo": "02-verse1.png",
      "movement": [[1.02, 0.50, 0.42, 0.0], [1.16, 0.54, 0.38, 0.15]],
      "focus_xy": [0.58, 0.36],
      "light_xy": [0.22, 0.18],
      "rack": {"on": 0.18, "off": 0.62, "reverse": false},
      "micro_expr": true,
      "transition": "warmfade"
    }
  ]
}
```
