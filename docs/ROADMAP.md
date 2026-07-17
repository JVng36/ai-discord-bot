# Roadmap — deferred work

Everything we decided to do *later*, with enough context to resume cold.
Current state: Phases 1–4 complete and live-verified (see
[ARCHITECTURE.md](ARCHITECTURE.md)); all three voice engines working.

---

## 1. Voice input — she hears the voice channel (next big thing)

The last piece of the original vision: per-user speech-to-text so spoken
conversation feeds the same pipeline as text.

**Planned architecture** (agreed 2026-07-15): Discord delivers separate audio
streams per speaker → utterance detection (silence = sentence over) → local
STT (faster-whisper on the GPU, same free-local pattern as the router) →
transcript enters `ChannelHistory` as `"Jay: <spoken text>"` → existing
pipeline handles everything (name trigger, router, memory, safety) → she
replies via TTS. Voice input is "just another way to fill the history."

**The risk to de-risk FIRST**: Discord enforced end-to-end encryption (DAVE)
on all voice channels in March 2026. Receiving audio means decrypting it.
discord.py needs the extension `discord-ext-voice-recv` (alpha, by the
discord.py voice maintainer) — whether it works under DAVE with our stack
(discord.py 2.7 + davey) is unproven; the discord.js ecosystem broke on this
transition.

**Agreed plan — the spike**: a 30-minute throwaway script: connect to a VC,
capture ~10s of per-user audio, dump to wav. If that works, build the real
pipeline. If DAVE blocks it, we've lost half an hour and know what we're
waiting on.

Also remember: mute her own stream (no self-transcription); expect 3–8s
turnaround; privacy heads-up for any server beyond the test one; both
personas' "you can't hear anyone yet" lines need updating when this lands.

## 2. Personas & voices — polish

- **Design the "real" main character** — Byte is an explicit placeholder
  (name + personality). The character-design session has been deferred since
  the original architecture doc. Persona format is ready for it: voice, body,
  router instincts all in one file.
- **Record real reference clips** — Byte (chatterbox) and Echo (gptsovits)
  are wearing test/default voices. 10–20s clip for Chatterbox, 3–10s +
  transcript for SoVITS, in `voices/` (see its README). Perform with the
  energy the character should have — clones inherit delivery.
- **ElevenLabs Voice Design** — if a character deserves a signature original
  voice: describe it in text, get a novel voice (~$5/mo). Integration = one
  engine class (pattern documented in CLAUDE.md).

## 3. Phase 5 extras (from the original plan)

- **Vision** — she reacts to posted images. Smallest lift: Claude accepts
  images natively; wire `message.attachments` into the brain call.
- **Games / toys** — undefined fun; was always "figure it out later."
- **The stream rig** — the original Neuro-sama dream: VTube Studio avatar
  with lip-sync + OBS → Twitch/YouTube, Discord as the chat source. Biggest
  build; the brain stays unchanged (outputs were kept decoupled for this).

## 4. Tuning levers (revisit after living with her)

- **Router judgment** — tune per-persona `--- router ---` examples against
  real chat; `--debug` shows IGNORE verdicts; `UNPROMPTED_COOLDOWN_SECONDS`
  is the frequency brake.
- **Memory extractor is conservative** — it took "owns a corgi" but missed
  "works as a nurse" in the same transcript. Lever: few-shot examples in
  `bot/extractor.py`. Facts accumulate over time, so only tune if she feels
  forgetful.
- **Chatterbox model reloads on every persona swap** (~13s first line after
  each `!persona`). Fix if annoying: cache the loaded model at module level
  instead of per-engine-instance.
- **Per-persona brains** — a character could pin its own brain via
  frontmatter (`brain: ollama` for a deliberately-scuffed local character,
  premium brain for the main one). The plumbing exists (`main.build_brain()`
  already takes provider+model; `!persona` would call it like `!model`
  does). Deferred until a character actually wants it.

## 5. Housekeeping

- `F:\Code\GPT-SoVITS\GPT-SoVITS-v2pro-20250604.7z` (7.6GB installer
  archive) is safe to delete — the extracted app is what runs.
- SoVITS server could auto-start with Windows (Task Scheduler →
  `tools/start-sovits.ps1`) if starting it manually gets old.
- `voice_samples/` audition files are disposable once voices are settled.
- Repo is committed on `main` (sensitive files verified gitignored). Still
  open: a LICENSE file (MIT?) if the GitHub repo is meant to be usable by
  others.
