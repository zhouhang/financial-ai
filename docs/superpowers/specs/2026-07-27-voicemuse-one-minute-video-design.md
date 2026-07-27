# VoiceMuse One-Minute Product Video Design

## Purpose

Create a visually striking, approximately 60-second vertical product video for
VoiceMuse. The video must explain the complete creation workflow:

1. Character creation
2. Character background image generation
3. Animated loop generation
4. Copy and voice generation
5. Finished video output

The result is intended for WeChat Channels, Bilibili, Xiaohongshu, WeChat
Official Accounts, and YouTube Shorts.

## Success Criteria

- The video is 1080 x 1920 and approximately 60 seconds long.
- All five workflow stages are clearly named and visually demonstrated.
- Product claims come from the current public VoiceMuse website and gallery.
- Public VoiceMuse character images, loop videos, voice samples, and finished
  videos appear in the composition.
- The first four seconds communicate the product promise on a phone screen.
- The final frame combines a brand statement with a clear action:
  `立即体验 VoiceMuse · voicemuse.app`.
- HyperFrames lint, validation, and layout inspection pass without errors.
- The final handoff includes a working HyperFrames Studio project URL.

## Product Truth Sources

The video must use the current public product as its source of truth:

- Homepage title: `VoiceMuse · AI 角色视频创作工具`
- Hero promise: `一句台词，生成你的角色短片`
- Supporting promise:
  `AI 生成角色底图、语音与竖屏短视频，一分钟成片，发布到社交平台`
- Public gallery API: `/api/v1/gallery`
- Public media endpoint: `/api/v1/media/<media-id>`
- Gallery sections:
  `今晚听这一段`, `成片放映`, `角色视觉作品`, `底图`, `循环动图`

Representative public characters include 江野, 沈叙白, 沈砚辞, and 獠牙.
Their published images and videos may be used to show the range of character
styles.

Do not invent model names, controls, editing features, or workflow steps that
are not supported by the website or public gallery.

## Capture Reliability

The VoiceMuse origin is healthy and uses a valid Google Trust Services
certificate behind Cloudflare. Public A records resolve to:

- `104.21.95.171`
- `172.67.146.58`

The local Clash Verge TUN configuration maps the domain to a fake IP in
`198.18.0.0/16`. The currently selected automatic proxy node fails the TLS
handshake for VoiceMuse, while a direct connection succeeds.

Capture requests must therefore bind to the physical `en6` interface and use a
real Cloudflare address. This avoids changing the user's global proxy selection
and ensures that downloaded HTML, CSS, JavaScript, and media are authentic.

## Format And Distribution

- Canvas: 1080 x 1920
- Frame rate: 30 fps for preview and final unless motion inspection shows that
  60 fps materially improves the result
- Duration target: 58-62 seconds
- Language: Simplified Chinese narration and on-screen copy
- Safe zones: keep essential text away from the top and bottom platform UI
  regions
- Captions: concise phrase-level captions with animated keyword emphasis

The visual rhythm must work without sound, but narration, music, and effects
should substantially improve the experience.

## Creative Direction

### Concept

Use a "Neon Creation Chamber" concept. The viewer travels through a continuous
creative space where one line of dialogue becomes a character, a visual, a
moving scene, a voice, and finally a finished short video.

The presentation should feel like a broadcast channel coming online, echoing
the site's `ON AIR`, channel, and screening language. Transitions should
transform existing scene elements into the next production stage instead of
using unrelated cuts.

### Brand Palette

Use the current website colors:

- Near black: `#050309`
- Deep violet black: `#100b20`
- Primary light text: `#efe9ff`
- Pink accent: `#f88dba`
- Teal accent: `#6edfd4`
- Coral accent: `#ff9f89`
- Supporting purple: `#dca6ff`

The visual should not become a generic blue-purple technology gradient. Pink,
teal, coral, warm character lighting, and the source artwork provide color
contrast.

### Typography

Use a bold Chinese sans-serif for primary messages and a clean system sans-serif
stack for supporting information:

`-apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif`

Primary feature names must remain legible on a phone screen. Headlines should
be at least 60 px in the rendered composition, with smaller supporting text
used sparingly.

### Motion Language

- Sound waves activate scenes.
- Scan lines reveal generation results.
- Character cards move with shallow parallax.
- Copy appears in controlled typing bursts.
- Audio waveforms respond to narration and character voice samples.
- Timeline tracks converge to represent final output.
- Scene transitions use light sweeps, card transformations, and full-frame
  covers; scenes must not jump-cut.

Motion must be deterministic and follow HyperFrames timeline rules.

## Story Structure

### Beat 1: Hook, 0-4 seconds

Start almost black. A voice waveform lights up and reveals a real VoiceMuse
character image.

On-screen message:

`一句台词，生成你的角色短片`

Narration asks how quickly one idea can become a speaking character video.

### Beat 2: Character Creation, 4-12 seconds

Show character traits and names assembling around real published character
portraits. Use 江野, 沈叙白, 沈砚辞, and 獠牙 to communicate stylistic range.

Primary label:

`01 角色建立`

### Beat 3: Background Image Generation, 12-21 seconds

Focus on one selected character. Prompt fragments and visual references converge
into real public background images. Use a scan reveal to compare more than one
published result without implying controls that do not exist.

Primary label:

`02 底稿生成`

### Beat 4: Animated Loop Generation, 21-30 seconds

Transition from the static image into the corresponding public loop video. Use
motion trails and a subtle frame-within-frame treatment to make the difference
between still and motion unmistakable.

Primary label:

`03 动图生成`

### Beat 5: Copy And Voice, 30-40 seconds

Display a short excerpt from an actual public character copy item. Animate the
text in sync with a real published character voice sample and its waveform.

Primary label:

`04 文案 + 语音`

Supporting message:

`写出来，也说出来`

### Beat 6: Finished Video Output, 40-51 seconds

Bring the character image, loop, copy, voice, and timeline tracks together.
Reveal a real published final video playing inside the vertical output frame.

Primary label:

`05 成片输出`

Supporting message:

`1 分钟成片`

### Beat 7: Brand Close, 51-60 seconds

Fan several authentic finished outputs across the creation chamber, then settle
on the VoiceMuse wordmark.

Brand statement:

`让每个灵感都有角色、有声音、有成片`

Final action:

`立即体验 VoiceMuse · voicemuse.app`

## Audio Direction

- Narration: youthful, confident, neutral Chinese voice
- Music: electronic pulse with a restrained opening and a clear build
- Sound effects: activation pulse, scan rise, text ticks, waveform accents,
  track convergence, and a final resolved impact
- Character audio: use brief excerpts from the public gallery, mixed below the
  main narration and only where it demonstrates copy-to-voice output

Narration remains the timing source. Generate narration first, transcribe it to
word-level timestamps, then update beat durations before building final
compositions.

## Composition Structure

The HyperFrames project should use:

- One root `index.html`
- Seven scene compositions matching the seven beats
- A separate narration track
- A separate music track
- Optional effects tracks
- Authentic media stored locally in a dedicated asset directory
- A transcript file used for caption timing

Each scene is responsible for its own layout and entrance animation. Transitions
carry the outgoing frame into the next scene. Only the final scene may use an
explicit exit fade.

## Verification

Before delivery:

1. Verify every visible product claim against the captured homepage or gallery.
2. Verify representative images, loops, audio, and finished videos load locally.
3. Run `npx hyperframes lint`.
4. Run `npx hyperframes validate`.
5. Run `npx hyperframes inspect` with explicit samples at each hero frame.
6. Review snapshots for text overflow, platform safe zones, blank frames,
   unintended overlap, and asset cropping.
7. Preview the full timeline in HyperFrames Studio.

Rendering an MP4 is not required unless explicitly requested after Studio
review.

## Out Of Scope

- Inventing or redesigning the VoiceMuse product interface
- Showing authenticated account or billing workflows
- Claiming unsupported generation models or export formats
- Editing the financial-ai application services
- Changing the user's global Clash Verge proxy selection

