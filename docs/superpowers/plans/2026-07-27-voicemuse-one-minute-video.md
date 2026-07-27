# VoiceMuse One-Minute Product Video Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build an authentic 1080 x 1920, approximately 60-second HyperFrames product video that demonstrates VoiceMuse character creation, background generation, animated loop generation, copy and voice generation, and final video output.

**Architecture:** Create an isolated HyperFrames project under `videos/voicemuse-one-minute/`. A reproducible capture script downloads the public VoiceMuse page and selected gallery media over the physical `en6` interface, while seven focused scene compositions consume only those local assets. Narration and its word-level transcript determine the root timeline, transitions, captions, and final duration.

**Tech Stack:** HyperFrames CLI, HTML, CSS, GSAP, Node.js 23, FFmpeg 7, shell/curl, JSON, Chinese TTS and transcription.

---

## File Map

- `videos/voicemuse-one-minute/DESIGN.md` - brand colors, type, layout, motion, and prohibited patterns.
- `videos/voicemuse-one-minute/SCRIPT.md` - approved narration text and intended phrase breaks.
- `videos/voicemuse-one-minute/STORYBOARD.md` - beat timing, camera, assets, transitions, SFX, and hero frames.
- `videos/voicemuse-one-minute/asset-manifest.json` - source URL, media ID, role, character, MIME type, and local path for every product asset.
- `videos/voicemuse-one-minute/scripts/fetch-public-assets.sh` - reproducible direct capture over `en6` without changing Clash.
- `videos/voicemuse-one-minute/capture/` - HyperFrames site capture and extracted design evidence.
- `videos/voicemuse-one-minute/assets/characters/` - authentic published background images.
- `videos/voicemuse-one-minute/assets/loops/` - authentic published loop videos.
- `videos/voicemuse-one-minute/assets/voices/` - authentic published character audio samples.
- `videos/voicemuse-one-minute/assets/final/` - authentic published final videos.
- `videos/voicemuse-one-minute/assets/audio/` - narration, music, and licensed/generated SFX.
- `videos/voicemuse-one-minute/compositions/01-hook.html` - hero promise and broadcast activation.
- `videos/voicemuse-one-minute/compositions/02-character.html` - four-character range and character selection.
- `videos/voicemuse-one-minute/compositions/03-background.html` - real background image generation reveal.
- `videos/voicemuse-one-minute/compositions/04-loop.html` - still-to-loop transformation.
- `videos/voicemuse-one-minute/compositions/05-copy-voice.html` - authentic copy and voice demonstration.
- `videos/voicemuse-one-minute/compositions/06-output.html` - media-track convergence and final video playback.
- `videos/voicemuse-one-minute/compositions/07-close.html` - brand statement and CTA.
- `videos/voicemuse-one-minute/index.html` - root composition, media tracks, scene order, and transitions.
- `videos/voicemuse-one-minute/narration.txt` - plain TTS input.
- `videos/voicemuse-one-minute/narration.wav` - generated narration.
- `videos/voicemuse-one-minute/transcript.json` - word-level narration timestamps.

### Task 1: Scaffold And Verify The HyperFrames Project

**Files:**
- Create: `videos/voicemuse-one-minute/`
- Create: `videos/voicemuse-one-minute/compositions/`
- Create: `videos/voicemuse-one-minute/assets/{characters,loops,voices,final,audio}/`

- [ ] **Step 1: Verify runtime prerequisites**

Run:

```bash
node --version
ffmpeg -version
npx hyperframes doctor
```

Expected: Node is at least 22, FFmpeg is available, and HyperFrames reports a usable browser and renderer.

- [ ] **Step 2: Initialize a blank project**

Run:

```bash
npx hyperframes init videos/voicemuse-one-minute --non-interactive
```

Expected: the directory contains a valid root `index.html` and project metadata without modifying any finance service.

- [ ] **Step 3: Create focused media directories**

Run:

```bash
mkdir -p videos/voicemuse-one-minute/compositions
mkdir -p videos/voicemuse-one-minute/assets/characters
mkdir -p videos/voicemuse-one-minute/assets/loops
mkdir -p videos/voicemuse-one-minute/assets/voices
mkdir -p videos/voicemuse-one-minute/assets/final
mkdir -p videos/voicemuse-one-minute/assets/audio
```

Expected: every directory in the file map exists.

- [ ] **Step 4: Confirm the blank composition lints**

Run:

```bash
npx hyperframes lint videos/voicemuse-one-minute
```

Expected: zero errors.

- [ ] **Step 5: Commit the scaffold**

```bash
git add -f videos/voicemuse-one-minute
git commit -m "chore: scaffold VoiceMuse HyperFrames project"
```

### Task 2: Capture Authentic VoiceMuse Assets

**Files:**
- Create: `videos/voicemuse-one-minute/scripts/fetch-public-assets.sh`
- Create: `videos/voicemuse-one-minute/asset-manifest.json`
- Create: `videos/voicemuse-one-minute/capture/`
- Create: selected files under `videos/voicemuse-one-minute/assets/`

- [ ] **Step 1: Write the public asset fetch script**

Create `scripts/fetch-public-assets.sh` with this contract:

```bash
#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
HOST="voicemuse.app"
IP="104.21.95.171"
CURL=(curl --fail --silent --show-error --interface en6 --resolve "$HOST:443:$IP")

mkdir -p "$ROOT/capture/source/assets" "$ROOT/capture/source/api/v1"
"${CURL[@]}" "https://$HOST/" -o "$ROOT/capture/source/index.html"
"${CURL[@]}" "https://$HOST/api/v1/gallery" -o "$ROOT/capture/source/api/v1/gallery.json"
"${CURL[@]}" "https://$HOST/assets/index-DZ3pInu1.css" -o "$ROOT/capture/source/assets/index.css"
"${CURL[@]}" "https://$HOST/assets/index-Bo8jUJen.js" -o "$ROOT/capture/source/assets/index.js"
```

Append explicit `curl` entries for every ID in `asset-manifest.json`; do not discover or download private/authenticated media.

- [ ] **Step 2: Define the selected authentic media manifest**

Create `asset-manifest.json` with at least:

```json
{
  "site": "https://voicemuse.app",
  "captureInterface": "en6",
  "captureIp": "104.21.95.171",
  "assets": [
    {"id":"b25317bc-fc47-59f1-9b6c-f69658f50799","character":"江野","role":"background","mime":"image/png","path":"assets/characters/jiangye.png"},
    {"id":"f8f12d0e-ecb2-5fb3-aeed-9fa46affa41f","character":"沈叙白","role":"background","mime":"image/png","path":"assets/characters/shenxubai.png"},
    {"id":"daf4f8f5-27ba-5083-8b93-1ad7a6569dc1","character":"沈砚辞","role":"background","mime":"image/png","path":"assets/characters/shenyanci.png"},
    {"id":"7cdb4455-bfb2-5d4a-b2c8-6129809a453c","character":"獠牙","role":"background","mime":"image/png","path":"assets/characters/liaoya.png"},
    {"id":"19a00b19-cbb9-5b06-938d-b65bcc2381c0","character":"江野","role":"loop","mime":"video/mp4","path":"assets/loops/jiangye.mp4"},
    {"id":"e408c914-a782-5bee-9d06-bbf5ddddcec6","character":"江野","role":"voice","mime":"audio/mpeg","path":"assets/voices/jiangye.mp3"},
    {"id":"ee4aa82c-3095-53b9-89c2-cea6e16075e0","character":"江野","role":"final","mime":"video/mp4","path":"assets/final/jiangye.mp4"}
  ]
}
```

- [ ] **Step 3: Download and validate every selected asset**

Run:

```bash
bash videos/voicemuse-one-minute/scripts/fetch-public-assets.sh
jq -e '.assets | length >= 7' videos/voicemuse-one-minute/asset-manifest.json
ffprobe -v error -show_entries stream=codec_type,width,height -of json videos/voicemuse-one-minute/assets/loops/jiangye.mp4
ffprobe -v error -show_entries stream=codec_type,width,height -of json videos/voicemuse-one-minute/assets/final/jiangye.mp4
```

Expected: downloads succeed; the manifest has seven or more public assets; both MP4 files contain video streams.

- [ ] **Step 4: Produce the HyperFrames capture**

Serve the downloaded source mirror locally, then run:

```bash
npx http-server videos/voicemuse-one-minute/capture/source -p 4178
npx hyperframes capture http://localhost:4178 -o videos/voicemuse-one-minute/capture
```

Expected: `capture/screenshots/`, `capture/assets/`, and `capture/extracted/` exist. Record the screenshot, asset, section, and font counts in `STORYBOARD.md` during Task 3.

- [ ] **Step 5: Commit the authentic capture inputs**

```bash
git add -f videos/voicemuse-one-minute/scripts videos/voicemuse-one-minute/asset-manifest.json videos/voicemuse-one-minute/assets videos/voicemuse-one-minute/capture
git commit -m "feat: capture authentic VoiceMuse media"
```

### Task 3: Lock Brand, Narration, And Real Timing

**Files:**
- Create: `videos/voicemuse-one-minute/DESIGN.md`
- Create: `videos/voicemuse-one-minute/SCRIPT.md`
- Create: `videos/voicemuse-one-minute/STORYBOARD.md`
- Create: `videos/voicemuse-one-minute/narration.txt`
- Create: `videos/voicemuse-one-minute/narration.wav`
- Create: `videos/voicemuse-one-minute/transcript.json`

- [ ] **Step 1: Write `DESIGN.md` from captured evidence**

Include these exact palette roles:

```markdown
## Colors
- Canvas: #050309
- Deep panel: #100b20
- Primary text: #efe9ff
- Character and voice accent: #f88dba
- Generation accent: #6edfd4
- Result accent: #ff9f89
- Supporting glow: #dca6ff

## Typography
- Chinese: PingFang SC, Microsoft YaHei, sans-serif
- Headline minimum: 60px
- Body minimum: 20px
- Data label minimum: 16px

## What NOT to Do
- Do not invent application screens or model names.
- Do not use generic full-screen blue-purple gradients.
- Do not crop faces under platform UI safe zones.
- Do not show non-public or authenticated content.
```

- [ ] **Step 2: Write the 58-62 second narration**

Use this narration as the initial timing source:

```text
一个灵感，要多久才能变成一支会说话的角色短片？
在 VoiceMuse，先建立你的角色。名字、性格、世界观，让想象拥有清晰的身份。
一句描述，生成角色底稿。现代、古风、危险或温柔，每一种气质，都能成为画面。
选定底稿，让静态角色开始呼吸。表情、光影和环境，被生成连续的循环动图。
接着生成属于角色的文案与声音。写出来，也说出来，让每一句台词都有性格。
底稿、动图、文案和语音自动汇合，输出可以直接发布的竖屏成片。
从一句台词，到一个完整的角色频道。让每个灵感都有角色、有声音、有成片。
立即体验 VoiceMuse，voicemuse.app。
```

- [ ] **Step 3: Generate and transcribe narration**

Run:

```bash
npx hyperframes tts videos/voicemuse-one-minute/narration.txt --voice zf_xiaobei --output videos/voicemuse-one-minute/narration.wav
npx hyperframes transcribe videos/voicemuse-one-minute/narration.wav --language zh
```

Expected: narration is natural Chinese, total audio duration is 58-62 seconds, and `transcript.json` contains word-level timings. If TTS duration falls outside the range, adjust punctuation and regenerate without adding unsupported claims.

- [ ] **Step 4: Write the timestamped storyboard**

For all seven beats record: exact start, exact duration, narration range, hero frame, source asset path, entrance motions, transition name, depth layers, captions, and SFX. Use transcript timestamps rather than the provisional ranges from the design document.

- [ ] **Step 5: Commit the production contract**

```bash
git add -f videos/voicemuse-one-minute/DESIGN.md videos/voicemuse-one-minute/SCRIPT.md videos/voicemuse-one-minute/STORYBOARD.md videos/voicemuse-one-minute/narration.txt videos/voicemuse-one-minute/narration.wav videos/voicemuse-one-minute/transcript.json
git commit -m "docs: lock VoiceMuse video timing and storyboard"
```

### Task 4: Build The Root Timeline And Scene Contract

**Files:**
- Modify: `videos/voicemuse-one-minute/index.html`
- Create: `videos/voicemuse-one-minute/compositions/scene-base.css`

- [ ] **Step 1: Define shared scene layout styles**

Create a full-canvas `.scene-content` with `width:100%`, `height:100%`, `box-sizing:border-box`, responsive padding, and platform safe zones. Add reusable `.feature-label`, `.kicker`, `.caption-line`, `.media-frame`, and `.glow-line` classes using only `DESIGN.md` tokens.

- [ ] **Step 2: Replace the root composition with seven sub-compositions**

Use this root contract, substituting the exact transcript-derived starts and durations from `STORYBOARD.md`:

```html
<div data-composition-id="voicemuse-one-minute" data-width="1080" data-height="1920">
  <div id="scene-01" data-composition-id="hook" data-composition-src="compositions/01-hook.html" data-start="0" data-duration="4" data-track-index="1"></div>
  <div id="scene-02" data-composition-id="character" data-composition-src="compositions/02-character.html" data-start="4" data-duration="8" data-track-index="1"></div>
  <div id="scene-03" data-composition-id="background" data-composition-src="compositions/03-background.html" data-start="12" data-duration="9" data-track-index="1"></div>
  <div id="scene-04" data-composition-id="loop" data-composition-src="compositions/04-loop.html" data-start="21" data-duration="9" data-track-index="1"></div>
  <div id="scene-05" data-composition-id="copy-voice" data-composition-src="compositions/05-copy-voice.html" data-start="30" data-duration="10" data-track-index="1"></div>
  <div id="scene-06" data-composition-id="output" data-composition-src="compositions/06-output.html" data-start="40" data-duration="11" data-track-index="1"></div>
  <div id="scene-07" data-composition-id="close" data-composition-src="compositions/07-close.html" data-start="51" data-duration="9" data-track-index="1"></div>
  <audio id="narration" src="narration.wav" data-start="0" data-duration="60" data-track-index="10" data-volume="1"></audio>
</div>
```

- [ ] **Step 3: Add root-level transitions**

Add one transition between every adjacent scene. Use scan cover, luminous push, card-scale, and radial light transitions; no jump cuts and no pre-transition exit tweens.

- [ ] **Step 4: Lint the root timeline**

Run:

```bash
npx hyperframes lint videos/voicemuse-one-minute
```

Expected: zero errors for clip attributes, track overlap, IDs, and timeline registration.

- [ ] **Step 5: Commit the root timeline**

```bash
git add -f videos/voicemuse-one-minute/index.html videos/voicemuse-one-minute/compositions/scene-base.css
git commit -m "feat: add VoiceMuse root video timeline"
```

### Task 5: Implement Hook Through Animated Loop Scenes

**Files:**
- Create: `videos/voicemuse-one-minute/compositions/01-hook.html`
- Create: `videos/voicemuse-one-minute/compositions/02-character.html`
- Create: `videos/voicemuse-one-minute/compositions/03-background.html`
- Create: `videos/voicemuse-one-minute/compositions/04-loop.html`

- [ ] **Step 1: Build the hook hero frame before animation**

Place a real 江野 image, `AI CHARACTER VIDEO CREATION`, `VoiceMuse`, and `一句台词，生成你的角色短片` inside safe zones. Add waveform decor behind, not over, the title.

- [ ] **Step 2: Animate every hook element in**

Register a paused GSAP timeline named `hook`. Use at least three entrance patterns: waveform scaleX, character parallax scale, and title y/opacity. Do not add an exit tween.

- [ ] **Step 3: Build the character scene**

Create a four-image depth stack using 江野, 沈叙白, 沈砚辞, and 獠牙. Each card includes only its real character name. End on one selected character centered for the next transition.

- [ ] **Step 4: Build the background generation scene**

Use the selected authentic background image as the hero frame. Animate real character descriptors as short surrounding fragments, then reveal the image with a teal scan line. Avoid fake controls and fake prompts.

- [ ] **Step 5: Build the loop generation scene**

Use muted `assets/loops/jiangye.mp4` with `playsinline`. Animate a wrapper, never the video dimensions. Show the authentic still frame first, then use the transition to reveal the real loop.

- [ ] **Step 6: Inspect the first four hero frames**

Run:

```bash
npx hyperframes inspect videos/voicemuse-one-minute --at 2,8,16,25
```

Expected: zero text overflow and no face cropped by the top or bottom safe zones.

- [ ] **Step 7: Commit scenes 1-4**

```bash
git add -f videos/voicemuse-one-minute/compositions/01-hook.html videos/voicemuse-one-minute/compositions/02-character.html videos/voicemuse-one-minute/compositions/03-background.html videos/voicemuse-one-minute/compositions/04-loop.html
git commit -m "feat: animate VoiceMuse creation journey"
```

### Task 6: Implement Copy, Voice, Output, And Brand Close

**Files:**
- Create: `videos/voicemuse-one-minute/compositions/05-copy-voice.html`
- Create: `videos/voicemuse-one-minute/compositions/06-output.html`
- Create: `videos/voicemuse-one-minute/compositions/07-close.html`
- Modify: `videos/voicemuse-one-minute/index.html`

- [ ] **Step 1: Build the copy and voice hero frame**

Use an excerpt from the public 江野 copy beginning `姐姐我跟你说啦` and the public `assets/voices/jiangye.mp3`. Display only the excerpt needed for the beat. Animate a deterministic waveform and emphasize `写出来，也说出来`.

- [ ] **Step 2: Add character audio as a separate root track**

Add a dedicated `<audio>` clip in `index.html` at the transcript-derived demonstration time. Keep the narration track separate and duck narration/music during the sample; never embed audio in the video element.

- [ ] **Step 3: Build the output scene**

Create four labeled tracks: `底稿`, `动图`, `文案`, `语音`. Animate them converging into a centered vertical frame that plays muted `assets/final/jiangye.mp4`; pair it with a separate audio element only if the authentic final audio is intentionally used.

- [ ] **Step 4: Build the final brand close**

Fan authentic character outputs behind the VoiceMuse wordmark. Show `让每个灵感都有角色、有声音、有成片` followed by `立即体验 VoiceMuse · voicemuse.app`. This is the only scene allowed to fade to black.

- [ ] **Step 5: Add phrase-level captions**

Use `transcript.json` to time short captions. Keep one or two lines maximum and emphasize only the five feature names and final brand phrase.

- [ ] **Step 6: Inspect the final hero frames**

Run:

```bash
npx hyperframes inspect videos/voicemuse-one-minute --at 35,46,56
```

Expected: zero overflow, CTA fully visible, and no captions covering character faces or the final video frame.

- [ ] **Step 7: Commit scenes 5-7**

```bash
git add -f videos/voicemuse-one-minute/compositions/05-copy-voice.html videos/voicemuse-one-minute/compositions/06-output.html videos/voicemuse-one-minute/compositions/07-close.html videos/voicemuse-one-minute/index.html
git commit -m "feat: complete VoiceMuse output and brand close"
```

### Task 7: Validate And Deliver The Studio Project

**Files:**
- Modify only files reported by validation under `videos/voicemuse-one-minute/`
- Create: `videos/voicemuse-one-minute/snapshots/`

- [ ] **Step 1: Run structural validation**

Run:

```bash
npx hyperframes lint videos/voicemuse-one-minute --verbose
npx hyperframes validate videos/voicemuse-one-minute
```

Expected: both commands complete with zero errors.

- [ ] **Step 2: Run dense layout inspection**

Run:

```bash
npx hyperframes inspect videos/voicemuse-one-minute --samples 20 --strict
```

Expected: zero unintended overflow or clipping warnings.

- [ ] **Step 3: Generate and review snapshots**

Capture each storyboard hero frame and verify: source assets are nonblank, text is readable at phone scale, faces remain visible, transitions have populated outgoing frames, and the final CTA stays within platform safe zones.

- [ ] **Step 4: Start the Studio preview**

Run:

```bash
npx hyperframes preview videos/voicemuse-one-minute --port 3017
```

Expected Studio URL:

```text
http://localhost:3017/#project/voicemuse-one-minute
```

- [ ] **Step 5: Verify the complete playback**

Watch from 0 to the final frame. Confirm narration sync, authentic character audio sync, all six transitions, music ducking, and total duration between 58 and 62 seconds.

- [ ] **Step 6: Commit validation fixes**

```bash
git add -f videos/voicemuse-one-minute
git commit -m "fix: finalize VoiceMuse video validation"
```

- [ ] **Step 7: Deliver Studio, not MP4**

Provide the active Studio URL first. Render an MP4 only after the user explicitly requests it following Studio review.

