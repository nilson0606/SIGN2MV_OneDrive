# SIGN2MV AI Storyboard & Director JSON Rule (`sign2mv.director.v1`)

Give this same Rule to the AI director **before** generating images for each song. Supply the exact recording to be rendered, its title and any confirmed lyrics, timings, creative brief or existing artwork. A SIGN2MV template is optional. No prior lyric import or Whisper pass is needed.

**Creative freedom.** Choose the visual language, story or abstraction, casting, locations, rhythm, framing, focus and effects within the user's brief. A chorus can revisit an image or transform it. An instrumental can feature a face. A single image can carry several lines. There are no quotas for cuts, faces, scenery or camera moves. Use the GPU effects wherever a picture supports one (Section 2.3). Examples illustrate the format and optional techniques only.

**Delivery contract.** In the usual `external` workflow the AI director leads analysis, design, image production, inspection and script delivery. SIGN2MV assembles the supplied material. Deliver the actual images inside `分鏡/` (or the named `source_folder`) and a UTF-8 `<song_title>_director.json` alongside that folder. Save only valid `sign2mv.director.v1` JSON in the file, without Markdown or commentary. The user may load the master separately or put it beside the folder and supply its filename in `audio`. Use `prompt` or `hybrid` when local generation is requested.

---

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
  - Protect important details from the bottom 18% and top-left overlay when visible.
  - Micro-expressions (`micro_expr: true`) work best on a clear front-to-3/4 portrait with open eyes.
  - For a dual-screen memory echo (`echo`), leave space for the overlay and keep faces clear of the seam.
  - `transition` names the change from this shot into the next picture (Section 2.2.1 lists all 32 names, among them `whippan`, `crosszoom`, `glitch`, `ripple`, `swirl`, `pixelate`, `ink`, `filmburn`, `pageturn` and `heart`). Choose it for a musical reason and keep most joins quiet.
  - Each uninterrupted image has one camera clock. Keep the same cues across its lyric rows. Choose `"camera_intent":"static"` for stillness, or omit both `camera_intent` and `movement` for automatic motion. Never add `via` or duplicate subtitles.
  - Automatic focus: omit `rack`, `focus_xy`, `other_xy`, `second_xy`, `focal_z` and `other_z`. Textured near and far details help when a pull is intended. Use `"rack":false` for a deliberate hold.
  - Manual focus: inspect the final photo first. For a pull, pair `focus_xy` and `other_xy` with `rack`. With `reverse:false` focus moves from other to primary, and with `reverse:true` it moves from primary to other. Use normalized times over the full photo run. Check the intended sharp phase after accounting for dissolves.
  - Preserve bright reflections. Avoid sweeping shadows, dark veils and horizontal wipes on memory overlays. Use a fixed feathered seam and keep both faces away from it.
- JSON output: save UTF-8 pure JSON as `<song_title>_director.json` with `"schema": "sign2mv.director.v1"`, `"title"`, `"mode"` (`"external"` | `"prompt"` | `"hybrid"`), and `"shots"[]`. Optional top-level: `source_folder`, `audio`, `credits`, `ai_style`, `tone`, `cinema`.
- Per-shot required keys: `scene` (1..99), `start`, `end` (seconds, `end > start`), `type` (`"intro"` | `"lyric"` | `"interlude"` | `"outro"`), `text` (lyric line; `""` for non-lyric), plus `photo` (external mode) or `prompt` (English cinematic still description for prompt mode).
- Strict prohibitions: NEVER invent field names; put lyrics ONLY in `shots[i].text` (no `cue`, `board`, or top-level `lyrics[]`); use ONLY `start`/`end` in seconds (no `time`-only or frame indices); use ONLY `camera_intent` or 2x4 `movement` (no `A`/`B` or `move`); use transition name strings (no numbers); put dual-screen overlays ONLY in `shots[i].echo` (no top-level `echoes[]`); omit uncertain coordinates so SIGN2MV's GPU depth/face analyzer computes them automatically.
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
  - `transition`: how this shot changes into the next picture. One name string from the table in Section 2.2.1. Do NOT use numeric codes.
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

`transition` on a shot is the change **from this shot to the next one**. It applies only where the picture changes: put it on the last row that holds an image. The last shot of the film has none. All changes share the project's transition length (0.4 s by default). Omit the field to leave the choice to the project setting. Use the exact lowercase names below; an unknown name is drawn as `fade`.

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

Most joins read best with a quiet transition. Save the strong ones (`whippan`, `crosszoom`, `glitch`, `swirl`, `pixelate`, `pageturn`, `heart`) for a musical reason such as a chorus entry, a break or a change of place, and do not use them inside a tender line. Check that the join does not cross an `echo` overlay or the sharp phase of a `rack` pull.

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
