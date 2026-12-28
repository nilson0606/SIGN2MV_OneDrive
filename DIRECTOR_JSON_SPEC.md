# SIGN2MV AI Storyboard & Director JSON Rule (`sign2mv.director.v1`)

Give this same Rule to the AI director **before** generating images for each song. Supply the exact recording to be rendered, its title and any confirmed lyrics, timings, creative brief or existing artwork. A SIGN2MV template is optional. No prior lyric import or Whisper pass is needed.

**Creative freedom.** Choose the visual language, story or abstraction, casting, locations, rhythm, framing, focus and effects within the user's brief. A chorus can revisit an image or transform it. An instrumental can feature a face. A single image can carry several lines. There are no quotas for cuts, faces, scenery or camera moves. Use the GPU effects wherever a picture supports one (Section 2.3). Examples illustrate the format and optional techniques only.

**Delivery contract.** In the usual `external` workflow the AI director leads analysis, design, image production, inspection and script delivery. SIGN2MV assembles the supplied material. Deliver the actual images inside `分鏡/` (or the named `source_folder`) and a UTF-8 `<song_title>_director.json` alongside that folder. Save only valid `sign2mv.director.v1` JSON in the file, without Markdown or commentary. The user may load the master separately or put it beside the folder and supply its filename in `audio`. Use `prompt` or `hybrid` when local generation is requested.

---

**特效只增不減，向下相容。** 擴充 `sign2mv.director.v1` 時，保留所有既有特效及其欄位名稱、可用參數、有效範圍、預設值與時間語意。新特效與新參數均為選填。舊稿省略新欄位時，維持原有畫面行為，明確設為 `0` 或 `false` 的停用設定仍須生效。舊導演 JSON 和已存專案無須改檔即可繼續使用。

每次擴充前後比對特效清單，以舊稿驗證匯入、儲存重開、再匯出與渲染。核對原特效的啟用狀態、參數、時機與畫面，並確認未加特效的鏡頭維持原樣。保留舊版測試案例，為新增功能補上案例。

## 0. Quick AI Agent Rule (Copy-Paste Ready)

```markdown
## SIGN2MV Storyboard & Director JSON Rule (sign2mv.director.v1)
- Direct this recording in your own visual language. Choose story, style, subjects, pacing, image reuse and effects freely within the brief. Read this Rule before generating images.
- Listen to the entire final master. Verify vocal entries, repeats, pauses, instrumentals and ending against this version. If you cannot hear it, request verified timed cues and exact duration. Never invent timestamps or lyrics.
- For external delivery, make or use actual 16:9 pictures (recommended 1920x1080 PNG) without baked-in titles, subtitles, logos or watermarks. Place them in `source_folder` (default `分鏡/`). Open and inspect every final image before deciding camera, focus and overlays. Deliver both pictures and JSON.
- Before delivery, parse the file and check every cue, scene and filename. Cover 0 seconds through master end continuously. Each end equals the next start. Instrumentals have empty text. An intentional hold can span many cues with the same scene and photo.
- **Plan every picture from its lyrics and its GPU effects together (分鏡生成要同時考慮歌詞與特效).** For each shot decide, before generating: what the line means and feels like, which effects from Section 2.3 will carry it, and what the picture must contain for them (open sky, a window, a flame, water, dark areas, free space around the face). Write that into the image prompt, generate, then set `shots[i].effects` on the finished picture. Never finish the pictures first and add effects afterwards.
- Framing and GPU effects
  - Inspect each finished scene and direct appropriate GPU effects in `shots[i].effects` (Section 2.3). Use an effect whenever the picture supports one (能用則用), choosing among all 40: light, lens, particles, environment, sky, floating accents, atmosphere, spatial and portrait. Leave `effects` out only when nothing fits or stillness is a deliberate choice. Weather must fit the picture, never the lyrics alone.
  - Tailor `color`, `size`, `density`, `speed`, `direction`, `region`, and `on`/`off` to each shot instead of leaving stock defaults — Section 2.3 includes a 100+ Parameter Variations recipe table (參數變身配方) turning 40 keys into 100+ distinct looks.
  - Protect important details from the bottom 18% and top-left overlay when visible.
  - Micro-expressions (`micro_expr: true`) work best on a clear front-to-3/4 portrait with open eyes.
  - For a dual-screen memory echo (`echo`), leave space for the overlay and keep faces clear of the seam.
  - `transition` is optional and selectable across all 32 names in Section 2.2.1 (among them `whippan`, `crosszoom`, `glitch`, `ripple`, `swirl`, `pixelate`, `ink`, `filmburn`, `pageturn` and `heart`). Choose transitions to fit the scene, mood and musical phrasing while also maintaining variety across the song — avoid repeating `fade` on every join; rotate among fitting soft, scenic and expressive transitions. Pass either a name string or an object `{"style", "duration", "strength", "softness"}` (`duration`: `0.05`–`3.0` s, `strength`: `0.0`–`2.0`, `softness`: `0.0`–`1.0`) to fine-tune per-shot pacing, intensity and edge feathering.
  - Each uninterrupted image has one camera clock. Keep the same cues across its lyric rows. Choose `"camera_intent":"static"` for stillness, or omit both `camera_intent` and `movement` for automatic motion. Never add `via` or duplicate subtitles.
  - Automatic focus: omit `rack`, `focus_xy`, `other_xy`, `second_xy`, `focal_z` and `other_z`. Textured near and far details help when a pull is intended. Use `"rack":false` for a deliberate hold.
  - Manual focus: inspect the final photo first. For a pull, pair `focus_xy` and `other_xy` with `rack`. With `reverse:false` focus moves from other to primary, and with `reverse:true` it moves from primary to other. Use normalized times over the full photo run. Check the intended sharp phase after accounting for dissolves.
  - Preserve bright reflections. Avoid sweeping shadows, dark veils and horizontal wipes on memory overlays. Use a fixed feathered seam and keep both faces away from it.
- JSON output: save UTF-8 pure JSON as `<song_title>_director.json` with `"schema": "sign2mv.director.v1"`, `"title"`, `"mode"` (`"external"` | `"prompt"` | `"hybrid"`), and `"shots"[]`. Optional top-level: `source_folder`, `audio`, `credits`, `ai_style`, `tone`, `cinema`.
- Per-shot required keys: `scene` (1..99), `start`, `end` (seconds, `end > start`), `type` (`"intro"` | `"lyric"` | `"interlude"` | `"outro"`), `text` (lyric line; `""` for non-lyric), plus `photo` (external mode) or `prompt` (English cinematic still description for prompt mode).
- Optional per-character karaoke timing (`char_times`, 選填——導演可用、可不用): on `type: "lyric"` shots, you may optionally include `char_times` (strictly increasing absolute seconds from song start, `start <= t < end`, one per singable character excluding spaces and punctuation). Omit it whenever you do not have verified per-character vocal onsets (never guess or fabricate); SIGN2MV falls back to its built-in follow timing. When supplied, SIGN2MV uses `char_times` directly for highlights (no 0.3 s deduction) while keeping whole-line subtitle lead (default 0.5 s).
- Strict prohibitions: NEVER invent field names; put lyrics ONLY in `shots[i].text` (no `cue`, `board`, or top-level `lyrics[]`); use ONLY `start`/`end` in seconds (no `time`-only or frame indices); use ONLY `camera_intent` or 2x4 `movement` (no `A`/`B` or `move`); use transition name strings or `{"style", "duration", "strength", "softness"}` objects (no numeric codes); put dual-screen overlays ONLY in `shots[i].echo` (no top-level `echoes[]`); omit uncertain coordinates so SIGN2MV's GPU depth/face analyzer computes them automatically.
```

---

## 0.5 From recording to delivery

1. **Map the performance.** Listen from the first sample through the tail. Identify sung lines, pickups, repetitions, breaks, solos, tempo changes and dynamics. Preserve confirmed words and timing anchors. Resolve conflicts with the master before finalizing. If audio access is unavailable, use a verified cue sheet with the exact duration or request the missing information. Never substitute another recording or evenly distribute guessed times.
2. **Design the film.** The lyric clock tells you when words appear. Choose independently when the picture changes. Hold a frame, return to it, introduce contrast or cut wherever it serves the song. Give changing lyrics and instrumental passages distinct timing rows even when the picture holds. Plan lyrics, picture and effects as one decision for each shot (see "Lyrics and effects shape the picture" below).
3. **Make and inspect the images.** Open every final file and review the sequence, including planned crops and transitions. Check for unintended character drift, malformed details, occlusion and accidental softness. Deliberate silhouettes, defocus and changes of identity or style are valid. If a reveal is intended, verify detail exists at its sharp phase. Revise the image or shot when needed. Decide manual motion, focus targets and overlays from the finished pixels. Recheck after replacing a file.
4. **Assemble and verify.** Write the JSON, then run the checklist in Section 3.1 against the actual files and song. If assets or inspection tools are missing, state what remains outside the JSON and label partial output as a draft. Never claim an unperformed check.

### Lyrics and effects shape the picture (分鏡生成要同時考慮歌詞與特效)

**分鏡生成時，必須同時考慮歌詞與特效，不可先把圖全部畫完，再回頭加特效。** Work through these steps for every shot before generating its image, in every mode (`external`, `prompt` and `hybrid`):

1. **Lyric.** Read the line in its context. Note its meaning, feeling, time and place, and its role in the song. Instrumental rows take theirs from the music and the neighbouring lines.
2. **Effect.** Choose one to three keys from Section 2.3 that express that feeling and could exist in that place. A lyric is a reason to consider an effect, the picture is what allows it. If the line speaks of rain, plan an outdoor or window picture that can hold rain, or choose another effect.
3. **Picture.** Compose for the chosen effects and write their needs into the image prompt. Generate the setting, not the effect itself: painted streaks, drops, sparks, lanterns or meteors stay frozen beside the moving ones.
4. **Check.** Open the finished image. Confirm it serves the lyric and leaves the effect its place, then set `region`, `light_xy`, timing and amount from the actual pixels. If the effect has no room, change the effect or generate the image again.

| Planned effects | What the picture needs |
|---|---|
| `aurora`, `starlight`, `fireworks`, `sky_lanterns`, `meteor`, `lightning` | A wide, open sky in the upper part, dark and free of painted stars, fireworks or bolts. Subject low or to one side. |
| `rainbow` | Open daylight sky after rain, without a painted rainbow. |
| `glass_rain`, `rain`, `passing_light` | A large window or a clear outdoor area. For `glass_rain` keep the pane free of painted drops. |
| `candlelight`, `embers`, `smoke`, `lens_flare` | A visible source: flame, fire, cup, incense or low sun, with darker space around or above it. |
| `fireflies`, `bokeh_lights`, `neon_glow` | A dim scene with dark areas beside the subject. |
| `petals`, `leaves`, `snow`, `dust`, `bubbles`, `confetti`, `hearts`, `dandelion` | Free air around the face and a calm background so the small shapes read. |
| `water`, `caustics`, `mist`, `foliage`, `curtain`, `hair`, `heat_haze` | The material itself, large enough to see: water, distance, leaves, hanging cloth, loose hair, hot ground. |

### Image preparation and effect guidance

Use the framing suggestions for the effects you choose.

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
   - **Continuity**: check recurring characters, wardrobe and lighting against the intended continuity, including deliberate changes of time, place or identity.
4. **Local Generation Tips (`prompt` / `hybrid` mode with FLUX.2 klein 4B)**
   - Write `shots[i].prompt` in concise, vivid **English** describing subject, lens, lighting, weather, and mood (never include text/subtitle words). Derive it from the lyric **and** the effects planned for the shot: describe the sky, window, flame, water, dark area or free space those effects need.
   - Choose `people` for the intended composition. Omit it for an unrestricted subject.

---

## 1. Top-Level Object

| Field | Required | Type | Description |
|---|---|---|---|
| `schema` | **Yes** | `string` | MUST be `"sign2mv.director.v1"`. |
| `title` | **Yes** | `string` | Song title (also used for sibling folder auto-discovery). |
| `mode` | **Yes** | `string` | `"prompt"` (local FLUX.2 klein 4B generation) \| `"external"` (pre-made images) \| `"hybrid"` (mix). |
| `shots` | **Yes** | `array<Shot>` | Ordered, continuous timing rows for the entire recording. Multiple rows may share a scene slot. |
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

### 逐字變色時間（選填）

在 type 為 lyric 的鏡頭可提供 char_times。此欄位為選填，導演可用、可不用；沒有已核對的逐字實唱唱點時請直接省略，切勿推測補填。每個可唱字依序填入從全曲開頭算起的絕對秒數，需符合 start ≤ 時間 < end，並嚴格遞增。漢字、英數字母、假名及韓文音節各算一字，空格和標點不占位。歌詞仍只填 text。例，start 為 10、end 為 13、text 為「看 海」時，可填 "char_times": [10.08, 11.54]。

整句顯示依專案的字幕提前量。指定的逐字時間直接用於變色，不再扣除金色提前量。未提供時沿用既有人聲辨識或均分。關閉跟字時維持關閉。編輯後若文字、起訖時間與原分鏡不符，取消該段指定時間，以免舊字套到新詞。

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
| `char_times` | No | `array<number>` | Optional (導演可用、可不用). Strictly increasing absolute seconds (`start <= t < end`) for each singable character on `type: "lyric"` shots (spaces & punctuation excluded). Omit when unavailable. |

Optional prompt-generation helpers (only used in `prompt` / `hybrid` mode):
- `people`: `"none"` (pure scenery/object) | `"away"` (back/side silhouette, no front face) | `"small"` (distant small figure) | `""` (normal subject)
- `look_style`: per-shot override of `ai_style` (`"cinema_real"` | `"cinema_film"` | `"cinema_ancient"`)
- `seed`: positive integer for deterministic generation
- `negative`: optional extra negative prompt

### 2.2 Cinematography Layer (All Optional)

**Camera and focus are independent.** Set `cinema_mode` and `cinema_rack_focus` to true for GPU focus. The local scene-focus switch controls optional prop and scenery pulls. Keep that switch and diagnostic data out of the director JSON.

| Intent | What to write on the shot |
|---|---|
| Let SIGN2MV select the subject | Omit all focal coordinates, depth overrides and `rack`. Camera cues may still be supplied. Use this for prompt-only images. |
| Keep a subject steady | Use `"rack":false`. Optional `focus_xy` locks a point. Coordinates alone also select a static focus unless a rack is supplied. |
| Reveal an eye from a detail | After viewing the photo, choose a sharp foreground detail as `other_xy` and the eyes as `focus_xy`. Set `reverse` to false. |
| Move from a prop to the distance | Place `focus_xy` on the prop and `other_xy` on a textured distant feature. Set `reverse` to true, often during a pullback or outro. |
| Keep a pair together | Prefer automatic focus for adjacent faces at similar depth. `second_xy` identifies a secondary subject and does not define the other end of a pull. |

**Framing and timing**

- Give each distinct image a stable scene number, including the intro, every interlude and the outro. Use the same scene only for deliberate reuse of one image. Keep the first vocal shot distinct from the intro unless a continuous shot is intended.
- With timeline sync enabled, a complete script supplies the timing and text. Include the entire song in playback order. Instrumental shots use empty text, even if a source cue repeats the preceding lyric. The soundtrack and timed script are sufficient for playback without a second lyric import.
- The GPU checks fine detail against the same frame with optical blur disabled. If an intended sharp target is soft, it can widen the depth of field for that shot after a successful recheck. The authored targets, direction and timing stay intact. Coordinates belong to the selected photo, so update them when replacing it.

- Use source-image coordinates. Check both targets at the beginning, quarter, middle, three-quarter, end and tightest crop. Keep clear of titles, subtitles, credits and echo seams. A blank sky, clipped highlight, or depth edge makes a poor endpoint. Avoid baked-in blur on either target.
- One uninterrupted photo has one clock, including the entry and exit dissolves. Keep camera and focal settings consistent across rows. Preserve confirmed timing anchors. Subtitle lead does not shift camera time.
- `rack.on` and `rack.off` are fractions of this clock, with `0 <= on < off <= 1`. The director determines the speed and holds. As a starting point for a gentle reveal over 6 seconds with two 0.5 s dissolves, try `"rack":{"on":0.20,"off":0.508333,"reverse":false}`. Check the result in the visible interval.
- Use `"camera_intent":"static"` to hold the framing. Omit camera cues for automatic movement. Manual movement takes exactly two poses. At 1× zoom, changing crop anchors has no visible effect. A steady host and moving donor can help keep a memory echo readable.
- A director cue takes priority. For two explicitly marked targets at similar depth, the renderer can use a continuous focus gradient only when the depth map separates them into distinct regions and both pass a detail check. It keeps the authored direction and timing. If the report still shows weak separation or an obscured target, choose another pair of identifiable features or hold. Recheck the coordinates whenever an image is replaced.

- **Camera Motion (pick at most one)**:
  - `camera_intent`: `"slow_push"` | `"slow_pull"` | `"pan_left"` | `"pan_right"` | `"tilt_push"` | `"static"`
  - `movement`: exact start/end poses `[[zoom0, x0, y0, tilt0], [zoom1, x1, y1, tilt1]]`
    - `zoom`: magnification (`>= 1.0`, typically `1.00`–`1.25`)
    - `x`, `y`: normalized crop-margin anchor (`0.0`–`1.0`, top-left origin)
    - `tilt`: camera roll in degrees (typically `-0.6` to `+0.6`)
- **Focus & Lighting** (normalized `[0..1, 0..1]`, top-left origin, omit absent points):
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
  - `transition`: how this shot changes into the next picture. Either one name string from the table in Section 2.2.1 (e.g. `"filmburn"`), OR an object with optional per-shot parameters: `{"style": "filmburn", "duration": 1.1, "strength": 0.75, "softness": 0.60}` (`duration`: `0.05`–`3.0` s, default project `trans_duration`; `strength`: `0.0`–`2.0`, default `1.0`; `softness`: `0.0`–`1.0`, default `0.0`). Do NOT use numeric codes.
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

### 2.2.1 Choosing a transition

`transition` on a shot is the change **from this shot to the next one**. It applies only where the picture changes: put it on the last row that holds an image. The last shot of the film has none. By default, changes share the project's transition length (`0.4` s by default). To fine-tune a single boundary, pass an object instead of a string—for example `{"style": "filmburn", "duration": 1.1, "strength": 0.75, "softness": 0.6}`—where any omitted key falls back to the project setting:

- `style`: lowercase name from the table below (an unknown name is drawn as `fade`).
- `duration`: transition length in seconds (`0.05`–`3.0`; clamped to `shot_duration - 0.05` so holds never collapse and audio timing never drifts). Default: project `trans_duration`.
- `strength`: transition effect intensity (`0.0`–`2.0`; default `1.0`). Lower values soften toward a clean dissolve; higher values accentuate flash/zoom/blur/ripple/glow/wipe contrast.
- `softness`: edge feathering & ease smoothing (`0.0`–`1.0`; default `0.0`). Raises edge softness on wipes/shapes/slides/blinds and applies smoother quintic easing.

Omit `transition` entirely to leave the choice to the project setting. Use the exact lowercase names below; an unknown name is drawn as `fade`.

| Name | What the viewer sees and when it suits |
|---|---|
| `fade`, `warmfade`, `blur` | Cross-dissolve, with a warm glow, or through soft focus. Quiet joins, ballads. |
| `fadeblack`, `fadewhite` | Through black or white. A pause, a chapter, a flash of memory. |
| `softwipe`, `wipe_lr`, `wipe_rl`, `wipe_tb`, `diagonal` | A soft edge, or a hard edge to the right, left, down or from the corner. |
| `slideleft`, `slideright`, `slideup`, `slidedown` | The next picture pushes the old one away. |
| `zoomin`, `zoomout` | Dissolve while moving in or settling back. |
| `circleopen`, `circleclose`, `radial`, `dooropen`, `hblinds`, `vblinds` | Iris, clock sweep, opening doors, blinds. Playful or retro. |
| `whippan` | Fast sideways camera whip with motion blur. Beat hits, energetic cuts between places. |
| `crosszoom` | Rush forward through a radial blur. The lift into a chorus, a drop. |
| `glitch` | Torn bands and split colours. Electronic, rock, broken memory. Avoid in gentle songs. |
| `ripple` | Rings of water spread from the centre and uncover the next picture. Rain, sea, reflection, dreams. |
| `swirl` | The picture twists around the centre and untwists as the next. Dizziness, time travel, fantasy. |
| `pixelate` | Breaks into large blocks and resolves again. Games, retro digital, playful pop. |
| `ink` | Ink bleeds over the old picture and the next one appears in it. Chinese, historical or literary songs. |
| `filmburn` | Orange light leak sweeps across. Nostalgia, summer, old film. |
| `pageturn` | The picture curls away like a page. Stories, letters, albums, a new chapter. |
| `heart` | A glowing heart opens on the next picture. Love songs, weddings; best once or twice in a film. |

**轉場可主動選擇，配合情境並兼顧變化性（Choose transitions for the scene and vary them across the film）。**
- 32 種轉場皆可在每一處換鏡主動指定（不寫才交由專案預設）；不要整首歌從頭到尾都重複單一 `fade` 或 `warmfade`。
- **配合情境**：依畫面與歌詞挑選合拍的風格——例如雨／水／夢境用 `ripple`、古風／詩意用 `ink`、回憶／復古用 `filmburn` 或 `fadeblack`/`fadewhite`、故事翻篇用 `pageturn`、空間推進用 `zoomin`/`zoomout`/`slide*`、柔情段落輪換 `fade`、`warmfade`、`blur`、`softwipe`。
- **兼顧變化性**：避免連續多處換鏡重複同一個轉場名稱；柔和段落以多種合拍的溫和／情境轉場交替，把強烈轉場（`whippan`、`crosszoom`、`glitch`、`swirl`、`pixelate`、`pageturn`、`heart`）留給副歌進場、間奏轉折、換場或情緒高點，避免在柔情細語裡塞進格格不入的硬切或 `glitch`。
- Check that the join does not cross an `echo` overlay or the sharp phase of a `rack` pull.

---

### 2.3 Directing GPU effects by scene (use them wherever they fit)

**AI director, consider these techniques for every image.** Listen for a musical reason, inspect the finished picture and decide what should move, what should remain still and where the viewer should look. When an effect supports the scene, write it into `shots[i].effects` yourself. Do not leave all decisions to the renderer. You may carry a motif across shots, deliberately break realism, or build a contrast between verses. No prescribed genre, sequence or intensity applies.

**能用則用：畫面撐得起的特效，就主動用上。** Using effects is the default, leaving them out is the exception.

- Go through the whole table for every image and ask which keys the picture can carry: its light, air, water, sky, glass, fire, fabric, hair and depth. If at least one fits, write it. Leave `effects` out only when nothing fits, when the user asks for a still picture, or when a deliberate hold serves the music.
- One to three compatible effects usually make a rich shot: for example one light, one thing in the air and one small movement of the subject. Keep one of them leading and give the others lower amounts (`0.2` to `0.45`).
- Vary the choice over the film. Let quiet verses use gentle keys (`light_drift`, `dust`, `starlight`, `bokeh_lights`, `breathing`) and save the strong ones (`lightning`, `fireworks`, `confetti`, `old_film`, `neon_glow`) for a chorus, a break, a memory or a turn in the story.
- Fit each effect to its shot with `color`, `size` and `density`, and use the pairing table below for combinations.
- An effect must still make sense in the picture. No rain inside a room, no stars in daylight, no flare without a light. Stylised or surreal films may break this on purpose.

- Reconcile the song, the actual weather, available light, depth and subject. A lyric mentioning rain does not put rain inside a room. For example, frame a window and confine rain to the view through it. Follow the same wind across connected shots unless the story changes.
- Compose for the effect before generating, then inspect the actual files. Leave room for any moving foreground. Require visible material for water, fabric, hair or foliage. Protect eyes, mouth, subtitles and important details through the tightest crop. For a portrait reveal preserve a readable sharp phase. Do not add a blur patch to imitate a focus pull.
- Set `cinema.cinema_mode` to `true` for GPU effects. The normal director setting plays the listed effects. An omitted effect is eligible for local suggestions only if the user enables automatic selection. Use `0` to veto an effect. Manual choices override the director, then automatic suggestions fill unassigned effects. The user's master off switch and safety checks still apply.
- `effects` is an object keyed by the exact names below. Stack compatible keys in the same object. Timing uses the **entire continuous image run**, including dissolves. Repeat the same object for all lyric and instrumental rows holding that image. The first row supplies the run settings. A later return after a cut can have a different treatment.

| Family | Key | Direction and visual requirements |
|---|---|---|
| Light and optics | `light_drift` | Moving dappled light and shade from a plausible window, cloud or canopy. Use `light_xy` for its source when known. |
| | `bloom` | Halation around existing highlights such as a backlit edge, streetlight or reflection. |
| | `lens_breath` | Subtle change of framing linked to actual focus travel. Requires enabled depth focus and a focus change. Leave it out for an optically locked shot. |
| Air and particles | `rain` | Wind-driven rain streaks at multiple depths. Choose the visible outdoor area. |
| | `snow` | Drifting flakes with different sizes and speeds. |
| | `petals` | Light petals turning and floating in a breeze. |
| | `leaves` | Tumbling detached leaves. Match the season and setting. |
| | `dust` | Sparse motes drifting through lit air. |
| | `meteor` | Shooting stars streaking across a distant night sky, each a bright head with a fading tail, then a pause. Only distant areas (far depth) show them; people and the near scene are protected. Use a `region` to keep them in the visible sky, `direction` for the travel side (`-1` toward the left, `1` toward the right) and `speed` for how often they fly. |
| Environment | `water` | Ripples and reflections on a visible water surface. Mark the water region or supply the shot's `waterline`. |
| | `mist` | Slowly drifting haze, strongest in the distance. Keep the subject readable. |
| | `curtain` | Gentle anchored fabric movement. Mark the hanging cloth precisely, excluding frames and people. |
| | `foliage` | Wind through attached foliage. Mark the canopy or bushes, avoiding trunks and buildings. |
| Sky | `aurora` | Slowly folding green and violet curtains of light in a night sky. Dreams, longing, fantasy, northern landscapes. |
| | `lightning` | A distant bolt with branches, one weaker echo and light inside the clouds, about every 4 s at normal speed. Storms, conflict, a hard musical hit. Do not use it on quiet scenes or raise its speed for long stretches. |
| | `starlight` | Twinkling stars, only on dark sky. Quiet nights, wishes, memory. |
| | `fireworks` | Shells climb, burst in different colours and fall. Festivals, New Year, reunion, a final chorus. Needs open night sky. |
| | `rainbow` | A soft arc that gathers over a few seconds. After rain, hope, relief. The arc fills the `region`, so mark the sky area it should span. |
| | `sky_lanterns` | Glowing paper lanterns rising far away. Prayer, Lantern Festival, missing someone. |
| Floating accents | `fireflies` | Yellow-green points wander, glow and rest. Summer night, woods, riverside, childhood. |
| | `embers` | Orange sparks rise and die out toward the top. Campfire, forge, battlefield, burning letters. Start the `region` at the fire. |
| | `bubbles` | Transparent soap bubbles with rainbow rims float upward. Childhood, sweetness, underwater play. |
| | `bokeh_lights` | Large soft out-of-focus discs drift in front of the scene. City night, romance, memory. Best over dark or blurred areas. |
| | `smoke` | Curling wisps rise from the bottom of the `region` and thin out. Stage, incense, hot tea, aftermath. Use `mist` for haze in a landscape. |
| | `confetti` | Coloured paper turns and falls. Celebration, wedding, concert, victory. |
| | `hearts` | Small translucent hearts float upward. Love songs, confession, playful sweetness. Best on a few shots. |
| | `dandelion` | White seeds travel on the wind. Parting, longing, spring fields. |
| Atmosphere | `candlelight` | Warm light flickers around a flame. Candles, oil lamps, fireplace, period interiors. A `region` centres the light on the flame, otherwise `light_xy` is used. |
| | `caustics` | The bright net that moving water casts on walls, skin or the sea bed. Pool, seaside, underwater, boat cabin. |
| | `heat_haze` | Rising hot air bends the distance. Summer road, desert, above a fire. People and near objects hold still. |
| | `lens_flare` | Glow, rays and coloured rings along the line from `light_xy` through the centre. Backlight, sunset, stage lamps. Needs a visible or nearly visible light source. |
| | `passing_light` | Headlights sweep across a room or street about every 5 s. Late night, waiting, driving. `direction` sets the travel. |
| | `neon_glow` | Pink light from the left and cyan from the right breathe against each other. City night, retro, electronic songs. |
| | `glass_rain` | Drops sit on glass and run down, showing the scene upside down inside them. Rainy window, heartbreak. Mark the window, or omit `region` for glass in front of the lens. |
| | `old_film` | Faded warm print with scratches, dust, grain and slight flicker. Flashback, old photographs, history. Mark a TV or cinema screen to age only that part. |
| Spatial composition | `foreground` | A soft near layer moving across the edge of frame. Choose the side with free space. |
| | `spatial` | Depth-dependent camera travel. Leave framing margin and avoid edge tangencies. Omit for a locked viewpoint. |
| People | `breathing` | Subtle upper-body respiration on a suitable visible portrait. |
| | `hair` | Wind on visible hair around an identifiable head. Match wind direction in the surroundings. |
| | `gaze` | Small coordinated eye movement on a readable, unobstructed pair of open eyes. |

**Parameters.** Use a number from `0` to `1` for strength, or an object with `amount` in that range and the following optional controls. Numbers are finite. Use no additional keys.

- `on` and `off` are normalized fractions with `0 <= on < off <= 1`, default `0` and `1`. Boundaries inside a shot ease in or out. Use musical phrasing to choose the interval.
- `region` is an optional soft-edged rectangle `[left, top, right, bottom]` in the **original image**, from `0` to `1` with origin at top left. Require `left < right` and `top < bottom`. Use only for the particle, environment, sky, floating accent and atmosphere keys. The six sky keys and `meteor` draw on distant areas only, so mark the visible sky. For `curtain` always supply a region. If no image is available to inspect, omit precision-dependent effects until the image exists.
- `speed` from `0.25` to `2` (default `1`) is available for `light_drift`, particles, environment, sky, floating accents, atmosphere, `foreground`, `breathing` and `hair`. `direction` of `-1` (left) or `1` (right) is available for the same keys and for `spatial`, except `breathing`, `lightning`, `starlight`, `fireworks`, `rainbow`, `candlelight`, `caustics`, `heat_haze`, `lens_flare`, `neon_glow` and `old_film`. For `foreground` the sign chooses the occupied edge. The lens follows focus travel and gaze follows portrait timing.
- `size`, `density` and `color` fit an effect to the shot. All are optional: leave them out for the built-in look.
  - `size` from `0.5` to `2` (default `1`) scales the pieces. Available for `rain`, `snow`, `petals`, `leaves`, `dust`, `starlight`, `fireworks`, `sky_lanterns`, `fireflies`, `embers`, `bubbles`, `bokeh_lights`, `smoke`, `confetti`, `hearts`, `dandelion`, `caustics` and `glass_rain`. Larger pieces come somewhat fewer.
  - `density` from `0.25` to `2` (default `1`) scales how many there are. Available for the same keys except `smoke` and `caustics`.
  - `color` is one `"#RRGGBB"` or a list of one to three. Available for `petals`, `leaves`, `aurora`, `lightning`, `starlight`, `fireworks`, `sky_lanterns`, `fireflies`, `embers`, `bokeh_lights`, `smoke`, `confetti`, `hearts`, `candlelight`, `caustics`, `lens_flare`, `passing_light` and `neon_glow`. Particles share the listed colours among themselves. `aurora` reads them from the lower edge upward, `neon_glow` as left then right, `lens_flare` as the glow first and the rings in turn. `lightning`, `smoke`, `candlelight`, `caustics` and `passing_light` use the first one.
  - Take colours from the picture, the costume or the mood of the line. Glowing effects need bright colours, because a dark one gives no light. For gold use a warm tone such as `"#ffb84d"`; pure yellow turns green over a blue sky.
- `meteor` alone also accepts a **placed meteor** instead of the free-running shower: `from_xy` and `to_xy` (`[x, y]` in the original image, `-0.5` to `1.5` so it may enter or leave the frame; always both), `delay_s` (seconds after the start of the continuous image run, `0` to `600`, default `0`) and `duration_s` (flight time, `0.1` to `30`, default `1.2`). One streak flies once along that line, then the sky stays clear. `erase_head_xy` (`[x, y]`, `0` to `1`) hides a meteor head already painted into the picture by filling a soft disc from the surrounding sky, for the whole image run; `erase_radius` (`0.005` to `0.2` of picture height, default `0.03`) sizes the disc. A painted tail is not removed, so generate the picture without a meteor when possible. `speed` and `direction` do not change a placed meteor.
- Human motion is independent of optional expressive blinking and mouth movement. Unreliable facial landmarks, unsuitable crops or missing depth can suppress individual effects. Never assume a generated face can be animated. Use a still pose when that best conveys the emotion.

**參數變身配方（一招多用：40 種特效調出 100+ 種變化）。** 避免每次都用預設值；同一種特效靠調整 `color`、`size`、`density`、`speed`、`direction`、`region` 與 `on`/`off`，就能配合歌曲色調、季節與情緒變身成截然不同的視覺。下表每組 JSON 皆通過 `shot_effects.validate()`，可直接複製進 `shots[i].effects[key]` 後依實際構圖微調 `amount`、`region` 與 `direction`：

| Key | Visual look (變化名稱) | Parameters (copy into `shots[i].effects[key]`) |
|---|---|---|
| `petals` | 粉白櫻花雨 | `{"amount": 0.65, "color": ["#ffb7c5", "#fff0f5"], "size": 0.85, "density": 1.35, "speed": 1.2, "direction": 1}` |
| `petals` | 桃花粉瓣 | `{"amount": 0.6, "color": ["#ff9bb3", "#ffd1dc"], "size": 1.0, "density": 1.1, "speed": 0.9, "direction": -1}` |
| `petals` | 深紅玫瑰瓣 | `{"amount": 0.65, "color": ["#c81d3a", "#ff4d6d"], "size": 1.35, "density": 0.8, "speed": 0.7, "direction": -1}` |
| `petals` | 白茉莉／槐花 | `{"amount": 0.5, "color": ["#fffaf0", "#f0e6d2"], "size": 0.7, "density": 1.2, "speed": 0.85, "direction": 1}` |
| `petals` | 暖金花瓣（古風／典禮） | `{"amount": 0.55, "color": ["#ffb84d", "#ffe0a3"], "size": 0.95, "density": 1.0, "speed": 0.75, "direction": 1}` |
| `petals` | 紫藤飄瓣 | `{"amount": 0.55, "color": ["#b388ff", "#e8d5ff"], "size": 0.9, "density": 1.0, "speed": 0.8, "direction": 1}` |
| `leaves` | 翠綠新葉（春夏） | `{"amount": 0.5, "color": ["#52b788", "#95d5b2"], "size": 0.9, "density": 0.85, "speed": 0.9, "direction": 1}` |
| `leaves` | 金黃銀杏 | `{"amount": 0.65, "color": ["#ffb84d", "#e09f3e"], "size": 1.1, "density": 1.15, "speed": 0.8, "direction": -1}` |
| `leaves` | 深紅楓葉 | `{"amount": 0.7, "color": ["#b22222", "#e76f51", "#d62828"], "size": 1.2, "density": 1.1, "speed": 0.95, "direction": -1}` |
| `leaves` | 枯褐秋葉 | `{"amount": 0.55, "color": ["#8d5524", "#c68642"], "size": 1.05, "density": 0.75, "speed": 0.7, "direction": 1}` |
| `leaves` | 橘紅落羽松 | `{"amount": 0.6, "color": ["#d96b27", "#f4a261"], "size": 0.75, "density": 1.35, "speed": 0.85, "direction": 1}` |
| `snow` | 細雪微飄 | `{"amount": 0.45, "size": 0.65, "density": 1.2, "speed": 0.6, "direction": 1}` |
| `snow` | 鵝毛大雪 | `{"amount": 0.75, "size": 1.6, "density": 0.9, "speed": 0.55, "direction": -1}` |
| `snow` | 暴風斜雪 | `{"amount": 0.8, "size": 1.0, "density": 1.7, "speed": 1.8, "direction": -1}` |
| `snow` | 靜夜稀雪 | `{"amount": 0.35, "size": 1.1, "density": 0.45, "speed": 0.45, "direction": 1}` |
| `rain` | 細雨如絲 | `{"amount": 0.45, "size": 0.7, "density": 1.1, "speed": 0.85, "direction": -1}` |
| `rain` | 傾盆暴雨 | `{"amount": 0.85, "size": 1.35, "density": 1.75, "speed": 1.7, "direction": -1}` |
| `rain` | 窗外雨幕（限定左側窗） | `{"amount": 0.6, "region": [0.0, 0.0, 0.45, 0.82], "size": 0.85, "density": 1.2, "speed": 0.9, "direction": -1}` |
| `rain` | 斜風冷雨 | `{"amount": 0.65, "size": 1.0, "density": 1.35, "speed": 1.3, "direction": 1}` |
| `dust` | 晨光浮塵 | `{"amount": 0.38, "size": 0.85, "density": 1.1, "speed": 0.55, "direction": 1}` |
| `dust` | 舊屋金塵 | `{"amount": 0.45, "size": 1.25, "density": 0.9, "speed": 0.4, "direction": -1}` |
| `dust` | 舞台微塵 | `{"amount": 0.5, "size": 0.75, "density": 1.6, "speed": 0.8, "direction": 1}` |
| `dust` | 靜謐極稀浮塵 | `{"amount": 0.25, "size": 1.0, "density": 0.4, "speed": 0.35, "direction": 1}` |
| `meteor` | 自由流星雨 | `{"amount": 0.65, "region": [0.0, 0.0, 1.0, 0.55], "speed": 1.3, "direction": -1}` |
| `meteor` | 單顆劃過天際 | `{"amount": 0.8, "region": [0.0, 0.0, 1.0, 0.6], "from_xy": [0.85, 0.1], "to_xy": [0.22, 0.42], "delay_s": 1.0, "duration_s": 1.4}` |
| `meteor` | 遮除靜態流星頭並補動態 | `{"amount": 0.75, "region": [0.0, 0.0, 1.0, 0.55], "from_xy": [0.78, 0.12], "to_xy": [0.3, 0.45], "delay_s": 0.8, "duration_s": 1.2, "erase_head_xy": [0.62, 0.24], "erase_radius": 0.03}` |
| `starlight` | 清朗細星 | `{"amount": 0.55, "region": [0.0, 0.0, 1.0, 0.55], "size": 0.75, "density": 1.35, "speed": 0.85}` |
| `starlight` | 璀璨大星 | `{"amount": 0.7, "region": [0.0, 0.0, 1.0, 0.5], "size": 1.4, "density": 0.75, "speed": 1.1}` |
| `starlight` | 藍白冬星 | `{"amount": 0.6, "region": [0.0, 0.0, 1.0, 0.55], "color": ["#dcebff", "#9ec5ff"], "size": 0.9, "density": 1.15}` |
| `starlight` | 暖金許願星 | `{"amount": 0.6, "region": [0.0, 0.0, 1.0, 0.55], "color": ["#ffb84d", "#ffe3a8"], "size": 1.05, "density": 0.9, "speed": 0.7}` |
| `aurora` | 北極綠紫極光 | `{"amount": 0.65, "region": [0.0, 0.0, 1.0, 0.6], "color": ["#38ffb0", "#6a7bff", "#ff6ad5"], "speed": 0.75}` |
| `aurora` | 夢幻粉藍星雲帶 | `{"amount": 0.6, "region": [0.0, 0.0, 1.0, 0.58], "color": ["#7dd3fc", "#f472b6", "#c084fc"], "speed": 0.6}` |
| `aurora` | 琥珀極地晨曦 | `{"amount": 0.5, "region": [0.0, 0.0, 1.0, 0.55], "color": ["#ffb84d", "#ff6b6b"], "speed": 0.5}` |
| `aurora` | 深藍青微光極光 | `{"amount": 0.45, "region": [0.0, 0.0, 1.0, 0.55], "color": ["#2dd4bf", "#3b82f6"], "speed": 0.45, "direction": -1}` |
| `fireworks` | 金紅節慶煙火 | `{"amount": 0.75, "region": [0.0, 0.0, 1.0, 0.58], "color": ["#ffb84d", "#ff4d6d", "#ffe5b4"], "size": 1.1, "density": 1.0}` |
| `fireworks` | 冰藍銀白煙火 | `{"amount": 0.7, "region": [0.0, 0.0, 1.0, 0.58], "color": ["#7dd3fc", "#e0f2fe", "#a5b4fc"], "size": 1.2, "density": 0.85}` |
| `fireworks` | 粉紫浪漫煙火 | `{"amount": 0.65, "region": [0.0, 0.0, 1.0, 0.55], "color": ["#f472b6", "#c084fc", "#ffd6e7"], "size": 0.95, "density": 0.9}` |
| `fireworks` | 壓軸密集煙火 | `{"amount": 0.9, "region": [0.0, 0.0, 1.0, 0.62], "color": ["#ffb84d", "#ff6b6b", "#7dd3fc"], "size": 1.3, "density": 1.65, "speed": 1.25}` |
| `sky_lanterns` | 暖橘祈願天燈 | `{"amount": 0.7, "region": [0.0, 0.0, 1.0, 0.75], "color": ["#ffb84d", "#ff7f32"], "size": 1.0, "density": 1.0, "speed": 0.75}` |
| `sky_lanterns` | 遠山稀少天燈 | `{"amount": 0.5, "region": [0.1, 0.0, 0.9, 0.65], "color": ["#ffcf70"], "size": 0.65, "density": 0.45, "speed": 0.55}` |
| `sky_lanterns` | 元宵漫天天燈 | `{"amount": 0.8, "region": [0.0, 0.0, 1.0, 0.78], "color": ["#ffb84d", "#ff5e3a", "#ffe08a"], "size": 1.15, "density": 1.6, "speed": 0.85}` |
| `sky_lanterns` | 金紅祝福天燈 | `{"amount": 0.65, "region": [0.0, 0.0, 1.0, 0.72], "color": ["#ff6b4a", "#ffb84d"], "size": 1.25, "density": 0.8, "speed": 0.65, "direction": 1}` |
| `lightning` | 遠空冷白閃電 | `{"amount": 0.75, "region": [0.0, 0.0, 1.0, 0.55], "color": ["#dceeff"], "speed": 1.0}` |
| `lightning` | 暴雷紫藍電光 | `{"amount": 0.85, "region": [0.0, 0.0, 1.0, 0.6], "color": ["#b8aaff"], "speed": 1.35}` |
| `lightning` | 低頻壓迫微閃 | `{"amount": 0.45, "region": [0.0, 0.0, 1.0, 0.5], "color": ["#cfe4ff"], "speed": 0.55}` |
| `rainbow` | 雨後淡彩虹 | `{"amount": 0.4, "region": [0.05, 0.08, 0.95, 0.58], "speed": 0.6}` |
| `rainbow` | 高掛半空彩虹 | `{"amount": 0.6, "region": [0.15, 0.05, 0.85, 0.48], "speed": 0.85}` |
| `rainbow` | 轉折句漸現彩虹 | `{"amount": 0.65, "region": [0.0, 0.06, 1.0, 0.55], "on": 0.25, "off": 1.0, "speed": 0.8}` |
| `fireflies` | 夏夜黃綠螢火 | `{"amount": 0.6, "color": ["#d9ff66", "#a3ff4a"], "size": 0.95, "density": 1.35, "speed": 0.8}` |
| `fireflies` | 奇幻冰藍靈光 | `{"amount": 0.55, "color": ["#7dd3fc", "#38bdf8"], "size": 1.15, "density": 1.0, "speed": 0.65}` |
| `fireflies` | 暖金仙塵微粒 | `{"amount": 0.55, "color": ["#ffb84d", "#ffe08a"], "size": 0.8, "density": 1.4, "speed": 0.7}` |
| `fireflies` | 林間稀少微光 | `{"amount": 0.4, "color": ["#c8ff70"], "size": 0.75, "density": 0.45, "speed": 0.5}` |
| `embers` | 營火橘紅火星 | `{"amount": 0.7, "region": [0.25, 0.35, 0.75, 0.95], "color": ["#ff8c2b", "#ff4d1a"], "size": 1.0, "density": 1.2, "speed": 1.0}` |
| `embers` | 焚信暗紅餘燼 | `{"amount": 0.55, "region": [0.2, 0.25, 0.8, 0.9], "color": ["#d62828", "#ff7b54"], "size": 0.75, "density": 0.7, "speed": 0.65}` |
| `embers` | 舞台亮金火花 | `{"amount": 0.75, "color": ["#ffb84d", "#ffe29a"], "size": 1.15, "density": 1.65, "speed": 1.4}` |
| `embers` | 藍紫魔幻火星 | `{"amount": 0.6, "color": ["#60a5fa", "#c084fc"], "size": 0.9, "density": 1.1, "speed": 0.85}` |
| `bokeh_lights` | 城市紅藍霓虹散景 | `{"amount": 0.45, "color": ["#ff3d8b", "#29b6ff"], "size": 1.25, "density": 0.95, "speed": 0.7}` |
| `bokeh_lights` | 婚禮暖金燈串 | `{"amount": 0.5, "color": ["#ffb84d", "#ffe6b3"], "size": 1.45, "density": 0.6, "speed": 0.45}` |
| `bokeh_lights` | 夢幻粉紫柔光 | `{"amount": 0.45, "color": ["#f9a8d4", "#c4b5fd"], "size": 1.35, "density": 0.7, "speed": 0.55}` |
| `bokeh_lights` | 寒夜冷白光斑 | `{"amount": 0.35, "color": ["#e0f2fe", "#bae6fd"], "size": 0.9, "density": 0.85, "speed": 0.5}` |
| `bokeh_lights` | 節慶三彩散景 | `{"amount": 0.5, "color": ["#ffb84d", "#ff6b6b", "#4cc9f0"], "size": 1.15, "density": 1.25, "speed": 0.8}` |
| `smoke` | 杯口熱茶白氣 | `{"amount": 0.35, "region": [0.35, 0.38, 0.65, 0.72], "color": ["#f1f5f9"], "size": 0.6, "speed": 0.55}` |
| `smoke` | 古風線香細煙 | `{"amount": 0.4, "region": [0.42, 0.25, 0.58, 0.78], "color": ["#e2e8f0"], "size": 0.5, "speed": 0.45}` |
| `smoke` | 舞台乾冰白霧 | `{"amount": 0.6, "region": [0.0, 0.55, 1.0, 1.0], "color": ["#eef2ff"], "size": 1.7, "speed": 0.65}` |
| `smoke` | 戰場深灰硝煙 | `{"amount": 0.65, "region": [0.0, 0.2, 1.0, 1.0], "color": ["#4b5563"], "size": 1.5, "speed": 0.5, "direction": -1}` |
| `smoke` | 紫藍神秘煙靄 | `{"amount": 0.45, "region": [0.0, 0.4, 1.0, 1.0], "color": ["#7c83fd"], "size": 1.35, "speed": 0.55}` |
| `confetti` | 婚禮粉金紙花 | `{"amount": 0.65, "color": ["#ffb84d", "#f9a8d4", "#fff0f5"], "size": 1.0, "density": 1.1, "speed": 0.85}` |
| `confetti` | 演唱會霓虹彩紙 | `{"amount": 0.8, "color": ["#ff3d8b", "#38bdf8", "#ffb84d"], "size": 1.15, "density": 1.65, "speed": 1.35}` |
| `confetti` | 畢業藍白紙花 | `{"amount": 0.65, "color": ["#60a5fa", "#e0f2fe", "#ffb84d"], "size": 0.95, "density": 1.15, "speed": 1.0}` |
| `confetti` | 稀疏慢飄金箔 | `{"amount": 0.45, "color": ["#ffb84d", "#ffd98a"], "size": 0.75, "density": 0.55, "speed": 0.55}` |
| `hearts` | 告白粉紅愛心 | `{"amount": 0.55, "color": ["#ff8fab", "#ffc2d1"], "size": 1.1, "density": 0.85, "speed": 0.85}` |
| `hearts` | 稀疏大顆柔粉心 | `{"amount": 0.45, "color": ["#ffb3c6", "#ffe5ec"], "size": 1.55, "density": 0.5, "speed": 0.6}` |
| `hearts` | 熱戀桃紅愛心 | `{"amount": 0.65, "color": ["#ff4d6d", "#ff758f"], "size": 1.0, "density": 1.2, "speed": 1.1}` |
| `hearts` | 潔白純愛微心 | `{"amount": 0.4, "color": ["#fff5f7", "#ffd6e0"], "size": 0.75, "density": 0.7, "speed": 0.7}` |
| `dandelion` | 春風向右蒲公英 | `{"amount": 0.55, "size": 1.0, "density": 1.0, "speed": 0.9, "direction": 1}` |
| `dandelion` | 黃昏慢飄稀羽 | `{"amount": 0.4, "size": 1.3, "density": 0.5, "speed": 0.5, "direction": -1}` |
| `dandelion` | 離別密集齊飛 | `{"amount": 0.7, "size": 0.9, "density": 1.65, "speed": 1.35, "direction": 1}` |
| `dandelion` | 靜謐微動小絨球 | `{"amount": 0.35, "size": 0.7, "density": 0.65, "speed": 0.4, "direction": -1}` |
| `bubbles` | 童年大片彩泡 | `{"amount": 0.6, "size": 1.5, "density": 0.7, "speed": 0.75}` |
| `bubbles` | 細密夢幻泡沫 | `{"amount": 0.55, "size": 0.65, "density": 1.6, "speed": 0.9}` |
| `bubbles` | 緩升晶透小泡 | `{"amount": 0.4, "size": 0.85, "density": 0.6, "speed": 0.5}` |
| `bubbles` | 輕快風吹泡泡 | `{"amount": 0.65, "size": 1.1, "density": 1.15, "speed": 1.35, "direction": 1}` |
| `candlelight` | 暖黃燭火搖曳 | `{"amount": 0.6, "region": [0.35, 0.35, 0.65, 0.75], "color": ["#ffb84d"], "speed": 0.9}` |
| `candlelight` | 橘紅壁爐火光 | `{"amount": 0.7, "region": [0.2, 0.45, 0.8, 0.95], "color": ["#ff7b29"], "speed": 1.25}` |
| `candlelight` | 煤油燈微閃 | `{"amount": 0.45, "region": [0.3, 0.3, 0.7, 0.7], "color": ["#ffcf7a"], "speed": 0.6}` |
| `candlelight` | 鬼魅冷青燭光 | `{"amount": 0.5, "region": [0.35, 0.35, 0.65, 0.75], "color": ["#67e8f9"], "speed": 0.75}` |
| `caustics` | 泳池清透波影 | `{"amount": 0.5, "color": ["#8ff0ff"], "size": 1.0, "speed": 0.9}` |
| `caustics` | 陽光金波水影 | `{"amount": 0.45, "color": ["#ffe09e"], "size": 1.3, "speed": 0.7}` |
| `caustics` | 深海幽藍水紋 | `{"amount": 0.55, "color": ["#38bdf8"], "size": 1.5, "speed": 0.55}` |
| `lens_flare` | 夕陽暖金眩光 | `{"amount": 0.55, "color": ["#ffb84d", "#ff8c42"], "speed": 0.65}` |
| `lens_flare` | 烈日冷白光暈 | `{"amount": 0.45, "color": ["#f0f9ff", "#bae6fd"], "speed": 0.5}` |
| `lens_flare` | 舞台紫藍光環 | `{"amount": 0.6, "color": ["#c084fc", "#38bdf8"], "speed": 1.1}` |
| `lens_flare` | 柔和逆光微芒 | `{"amount": 0.3, "color": ["#ffe5b4"], "speed": 0.45}` |
| `passing_light` | 深夜冷白車燈 | `{"amount": 0.5, "color": ["#dbe8ff"], "speed": 0.8, "direction": 1}` |
| `passing_light` | 橘黃街燈掠過 | `{"amount": 0.45, "color": ["#ffb84d"], "speed": 0.6, "direction": -1}` |
| `passing_light` | 遠距慢速光影 | `{"amount": 0.35, "color": ["#e2e8f0"], "speed": 0.4, "direction": 1}` |
| `passing_light` | 急馳閃燈掠過 | `{"amount": 0.6, "color": ["#93c5fd"], "speed": 1.5, "direction": -1}` |
| `neon_glow` | 賽博粉藍霓虹 | `{"amount": 0.55, "color": ["#ff3d8b", "#29b6ff"], "speed": 0.9}` |
| `neon_glow` | 暖橘冷青電影撞色 | `{"amount": 0.45, "color": ["#ff7b29", "#06b6d4"], "speed": 0.65}` |
| `neon_glow` | 夜店紫金呼吸光 | `{"amount": 0.6, "color": ["#a855f7", "#ffb84d"], "speed": 1.25}` |
| `neon_glow` | 青綠微脈動霓虹 | `{"amount": 0.4, "color": ["#2dd4bf", "#60a5fa"], "speed": 0.55}` |
| `glass_rain` | 全畫面鏡頭雨珠 | `{"amount": 0.65, "size": 1.0, "density": 1.0, "speed": 0.9}` |
| `glass_rain` | 左窗密雨珠 | `{"amount": 0.7, "region": [0.0, 0.0, 0.5, 0.85], "size": 0.95, "density": 1.4, "speed": 1.0}` |
| `glass_rain` | 右側車窗稀雨 | `{"amount": 0.55, "region": [0.5, 0.0, 1.0, 0.8], "size": 1.35, "density": 0.65, "speed": 0.65}` |
| `glass_rain` | 暴雨急滑雨痕 | `{"amount": 0.85, "size": 1.2, "density": 1.75, "speed": 1.65}` |
| `old_film` | 全片懷舊老膠片 | `{"amount": 0.65, "speed": 0.9}` |
| `old_film` | 復古微褪色記憶 | `{"amount": 0.35, "speed": 0.6}` |
| `old_film` | 只框老電視／銀幕 | `{"amount": 0.8, "region": [0.25, 0.18, 0.75, 0.72], "speed": 1.0}` |
| `water` | 平靜湖面微瀾 | `{"amount": 0.4, "region": [0.0, 0.58, 1.0, 1.0], "speed": 0.55, "direction": 1}` |
| `water` | 強風急波水面 | `{"amount": 0.7, "region": [0.0, 0.55, 1.0, 1.0], "speed": 1.5, "direction": -1}` |
| `water` | 夜海緩慢反光 | `{"amount": 0.5, "region": [0.0, 0.62, 1.0, 1.0], "speed": 0.4, "direction": 1}` |
| `mist` | 山谷緩流薄霧 | `{"amount": 0.4, "region": [0.0, 0.3, 1.0, 0.85], "speed": 0.5, "direction": 1}` |
| `mist` | 濃霧森林深景 | `{"amount": 0.7, "region": [0.0, 0.15, 1.0, 0.95], "speed": 0.45, "direction": 1}` |
| `mist` | 向左橫流冷嵐 | `{"amount": 0.55, "region": [0.0, 0.25, 1.0, 0.9], "speed": 1.15, "direction": -1}` |
| `heat_haze` | 柏油路面熱浪 | `{"amount": 0.5, "region": [0.0, 0.45, 1.0, 0.95], "speed": 0.85}` |
| `heat_haze` | 火焰上方扭曲熱氣 | `{"amount": 0.65, "region": [0.3, 0.15, 0.7, 0.7], "speed": 1.35}` |
| `curtain` | 白紗窗簾微拂 | `{"amount": 0.45, "region": [0.0, 0.0, 0.28, 0.92], "speed": 0.65, "direction": 1}` |
| `curtain` | 落地窗簾明顯飄動 | `{"amount": 0.75, "region": [0.68, 0.0, 1.0, 0.95], "speed": 1.25, "direction": -1}` |
| `foliage` | 樹冠微風沙沙 | `{"amount": 0.45, "region": [0.0, 0.0, 1.0, 0.45], "speed": 0.75, "direction": 1}` |
| `foliage` | 灌木叢強風搖曳 | `{"amount": 0.75, "region": [0.0, 0.45, 0.45, 0.9], "speed": 1.4, "direction": -1}` |

> **調參防呆提醒**：`smoke` 與 `caustics` **不可填 `density`**；無方向特效（`breathing`、`lightning`、`starlight`、`fireworks`、`rainbow`、`candlelight`、`caustics`、`heat_haze`、`lens_flare`、`neon_glow`、`old_film`）**不可填 `direction`**；`curtain` **必填 `region`**；發光特效（星光、煙火、天燈、散景、眩光、燭火）的金色請優先用偏橘的 `"#ffb84d"`，避免純黃色疊在藍天／夜空偏綠。

**特效搭配建議。** Combinations that work well together. Treat them as starting points: the lead carries the higher amount, the others stay around `0.2` to `0.45`. Change colours, size and density between shots so a repeated pairing does not look copied.

| Lyric or mood | Lead | Partners | Suggested look |
|---|---|---|---|
| Rainy city night, missing someone | `glass_rain` | `neon_glow`, `bokeh_lights` | `neon_glow` `color` `["#ff3d8b","#29b6ff"]`; drops `density` `1.3` |
| Heartbreak by the window | `glass_rain` | `passing_light`, `breathing` | A slow `passing_light`, `speed` `0.6` |
| Waiting, driving late | `passing_light` | `bokeh_lights`, `dust` | Cool `color` `"#dbe8ff"` for the lamps |
| Quiet starry night, wishes | `starlight` | `meteor`, `mist` | Smaller stars, `size` `0.8` |
| Summer night, childhood | `fireflies` | `starlight`, `foliage` | `density` `1.4` |
| Prayer, festival, homesickness | `sky_lanterns` | `starlight`, `water` | Two warm colours, reflected in the water |
| Celebration, final chorus | `fireworks` | `confetti`, `bloom` | One colour family shared by both |
| Confession, sweetness | `hearts` | `bokeh_lights`, `bloom` | Pastel pinks, few large hearts: `size` `1.5`, `density` `0.6` |
| Playful, childlike | `bubbles` | `light_drift`, `foliage` | `size` `1.4` |
| Parting in spring | `dandelion` | `light_drift`, `hair` | The same wind `direction` for both |
| Autumn farewell | `leaves` | `mist`, `hair` | Colours of the trees in the picture |
| Historical or candlelit interior | `candlelight` | `smoke`, `dust` | A `region` on the flame, thin smoke |
| War, anger, burning the past | `embers` | `smoke`, `lightning` | Dark grey smoke, `density` `1.5` |
| Storm, conflict | `lightning` | `rain`, `mist` | Rain and mist share one wind |
| Sunset, backlight | `lens_flare` | `dust`, `light_drift` | Colour taken from the sun |
| Summer heat, road | `heat_haze` | `lens_flare` | Warm light only |
| Seaside, pool, underwater | `caustics` | `bubbles`, `water` | Aqua `color` `"#8ff0ff"` |
| Dream, fantasy | `aurora` | `starlight`, `mist` | `color` to suit the palette, such as `["#38ffb0","#6a7bff","#ff6ad5"]` |
| Old days, memory | `old_film` | `dust`, `light_drift` | Keep colourful effects out |
| Hope after hardship | `rainbow` | `light_drift`, `foliage` | Let it start with the turning line (`on`) |

Avoid pairs that fight each other: two strong leads in one shot (`fireworks` with `lightning`), two dense particle keys (`snow` with `confetti`), `old_film` with `neon_glow`, daylight `rainbow` with night skies, and `glass_rain` over a close face.

Example of a **shot fragment** for a sheltered portrait, with rain visible only through the left window. Adapt all values to the actual composition.

```json
{
  "effects": {
    "rain": {"amount": 0.58, "region": [0.02, 0.08, 0.42, 0.79], "direction": -1, "speed": 0.85},
    "bloom": 0.32,
    "breathing": 0.44,
    "gaze": {"amount": 0.35, "on": 0.15, "off": 0.92}
  }
}
```

---

## 3. Strict Prohibitions (Anti-Drift Rules)

1. **No invented field names**: Always use the exact canonical keys above.
2. **Lyrics live ONLY in `shots[i].text`**: Do NOT wrap lyrics in `cue.text`, `board.歌詞`, or a separate top-level `lyrics[]` array.
3. **Timing uses ONLY `start` and `end` (seconds)**: Do NOT omit `end`, use `time`-only entries, or use frame indices.
4. **Camera uses ONLY `camera_intent` or 2x4 `movement`**: Do NOT split into `A`/`B` keys or 3-element `move` arrays.
5. **Dual-screen overlays live ONLY in `shots[i].echo`**: Do NOT output a separate top-level `echoes[]` array.
6. **No fabricated precision or private build clutter**: Omit uncertain coordinates so SIGN2MV's GPU analyzer computes them; do NOT emit private render-script artifacts (`mask_widths`, `rebuild`, `sha256`, `frames`).

---

### 3.1 Final delivery checklist

- [ ] Parse the saved UTF-8 JSON. Check schema, mode, required fields, types and allowed values. Keep notes and this checklist outside the file.
- [ ] Check the full clock in seconds, preferably to milliseconds. Start at `0`, give every row positive duration, set each `end` equal to the next `start` and end at the measured master duration. No gaps or overlaps, including during dissolves. Account for any opening, silence, interludes and tail. Do not invent sections the recording lacks.
- [ ] Compare sung text in playback order with the performed version and confirmed lyrics, including repetitions and changed lines. Check that instrumental rows have `text: ""` and every vocal row has the correct words.
- [ ] If `char_times` is provided on any `lyric` shot (optional — omit freely when unavailable), verify every timestamp is strictly increasing within `start <= t < end`, matches the heard vocal onsets, and has exact length equal to the count of singable characters (spaces and punctuation excluded).
- [ ] Verify every `scene` is an integer from 1 through 99. Map each slot to one image. Check deliberate holds and returns separately from accidental duplicates, especially across the first vocal entrance. Count distinct files separately from timed rows.
- [ ] For external assets, resolve every `photo` by exact filename in the delivered folder, open each file and check that it shows the intended scene. Verify the stated master filename if included. For local generation, check each required prompt and leave unverified coordinates out.
- [ ] Check any manual movement and points against actual crops. Check rack direction and timing across a held image. For each echo verify the zero-based donor row, host interval, side and seam. Repeat after edits or reordering.
- [ ] For each shot, confirm that the picture serves its lyric and was composed for its effects, with visible room or material for each one.
- [ ] Review the effect choices in Section 2.3 for each image. Every shot without `effects` has a reason: nothing fits, or the stillness is deliberate. Check the directions, materials, regions, strength, continuous timing and face clearance. Use only the documented keys and remove any effects accidentally copied from another shot.

---

## 4. Minimal Valid Example

This fictional 12.2-second clip illustrates two rows. Replace all sample data, including names, times, coordinates and visual choices. Include only the optional settings you intend to direct.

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
    "cover_singer": "Cover Singer"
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
      "effects": {"light_drift": 0.35, "dust": 0.28},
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
      "effects": {"lens_breath": 0.35, "breathing": 0.4},
      "movement": [[1.02, 0.50, 0.42, 0.0], [1.16, 0.54, 0.38, 0.15]],
      "focus_xy": [0.58, 0.36],
      "other_xy": [0.26, 0.62],
      "light_xy": [0.22, 0.18],
      "rack": {"on": 0.18, "off": 0.62, "reverse": false},
      "micro_expr": true,
      "transition": "warmfade"
    }
  ]
}
```


---

## 5. 導演版匯入與驗收｜片尾照片與編曲署名

本節適用所有歌曲，沿用 `sign2mv.director.v1`。導演 JSON 負責交付分鏡和署名，SIGN2MV 專案負責顯示設定。每次匯入、重新匯入或切換分鏡後，都要核對以下兩項。若只交付 JSON，請把未能實測的項目告知接手者。

### 5.1 片尾有指定照片時，預設「照片＋字」

- 按播放順序找出實際的尾奏段，依 `scene` 和時間確認它對應的照片。不可固定使用第 49 鏡、最大鏡號或最後一句歌詞。多鏡尾奏保留各自的圖、順序與切點。沒有尾奏時不增設片尾。
- 片尾在導演 JSON 繼續使用 `type: "outro"`、`text: ""` 和實際的 `photo` 檔名。依第 2 節保留鏡號與時間。照片缺失或錯置時先回報鏡號與檔名，不用名牌卡掩蓋缺圖。
- 匯入後，該片尾有可用的指定照片時，將專案時間軸該段的 `display` 設為 `"photo_text"`（照片＋字）。使用者明確指定「名牌卡」時保留 `"card"`。只沿用同一段已確認的選擇，勿把舊版自動產生的預設名牌卡當成使用者指定。
- `display` 是 SIGN2MV 專案時間軸設定。不要把它寫進 v1 的 `shots[]`，也不要將「照片＋字」或「尾奏」寫入歌詞。修改顯示方式時保留原圖、運鏡、焦點、字幕時間和音軌。

### 5.2 編曲獨立保存，預覽與成片都要看得到

- 有已確認的編曲者時，在導演 JSON 的 `credits.arranger` 填姓名。作曲人仍單獨放在 `credits.composer`。不明時省略，不猜測，不沿用別首歌的姓名。
- 啟用署名匯入時，將 `credits.arranger` 帶入專案的 `arranger`。同曲重新匯入若未提供編曲，保留已確認的值。使用者關閉署名匯入時保留其原設定。
- 專案儲存、重新開啟、切換分鏡、匯出範本與再匯入都要保留獨立編曲欄。預覽與最終渲染共用署名內容，編曲有值時顯示一次「編曲：姓名」，空值時省略整個標籤。只改編曲也要更新畫面快取。
- 舊版相容做法：若目前的 SIGN2MV 尚未顯示獨立編曲欄，可在專案的可見署名列補上「編曲：姓名」。保留原始作曲與編曲資料，避免重複追加。匯出導演 JSON 時必須還原成兩個獨立欄位。

### 5.3 驗收

- [ ] 儲存並重開專案，核對尾奏鏡號、指定照片與「照片＋字」。在尾奏中段抽看輸出 MP4，確認照片可見且中央沒有誤加名牌卡。
- [ ] 對照原始署名、專案、預覽、成片與重新匯出的 JSON，確認作曲及編曲各自正確，沒有漏字或重複。再匯入一次，結果應相同。

**回歸案例《佳人相思情》**　此曲第 49 鏡從 265.510 秒起使用 `49.png`，應看見晨光石橋及片尾文字。作曲為王小明，編曲為陳小華。此鏡號、檔名、時間與人名只供本曲測試。
