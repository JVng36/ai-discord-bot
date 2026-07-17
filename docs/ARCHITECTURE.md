# aiDiscorder — Architecture Plan

An AI VTuber (Neuro-sama-like) that lives in **Discord** instead of Twitch chat: reads server channels and DMs, replies in text, and (later) speaks in voice channels.

> **Status**: Phases 1–4 complete and live-verified as of 2026-07-15 — she talks (triggers + Claude brain), chooses (Ollama router, per-persona instincts), remembers (SQLite facts), and speaks (three TTS engines: edge-tts / Chatterbox / GPT-SoVITS, one per current persona). 2026-07-16: the brain is provider-pluggable — Anthropic (default) or any OpenAI-compatible API (OpenAI / Grok / Gemini / local Ollama / custom server) via `BRAIN_PROVIDER` or `!model`. All deferred/future work is tracked in **[ROADMAP.md](ROADMAP.md)** — headline item: voice input (her hearing the VC).

---

## Decision Log

| Decision | Choice | Rationale |
|---|---|---|
| Account type | **Bot account** (never a user/self-bot) | Automating a user account violates Discord ToS → account ban. A bot covers everything needed: reads channels with the Message Content intent, and has its own DM inbox anyone can message. Trade-off: it cannot read *your* personal DMs with other people (which is the right trade anyway). |
| Primary output | **Discord-native first** | Text replies + speaking in voice channels. Discord bots cannot stream video, so a visible avatar requires an external stream (VTube Studio + OBS → Twitch/YouTube) — deferred to a later phase. Brain stays decoupled from outputs so this can be added without rework. |
| Language/stack | **Python + discord.py 2.x** | Fast iteration; huge AI/ML ecosystem if local models, vision, or audio processing move in-process later. Voice playback supported (PyNaCl + FFmpeg). |
| LLM strategy | **Hybrid** | Local model (Ollama) as the free high-volume "should I respond?" gate; Claude API (`claude-opus-4-8`) for the responses people actually see. |
| Brain providers (2026-07-16) | **Two engines: Anthropic-native + one OpenAI-compatible client** | Every non-Anthropic target — OpenAI, Grok (xAI), Gemini, local Ollama, LM Studio/vLLM — speaks the same de-facto-standard `/chat/completions` HTTP format, so ONE aiohttp class covers them all (no per-provider SDKs, no new dependencies). Anthropic keeps a native SDK path because `cache_control` and adaptive thinking don't exist in the compat dialect. Selected by `BRAIN_PROVIDER` (or `!model` at runtime, `--brain` per-run); misconfig fails fast at startup with a fix-it message, while runtime API failures map to in-character fallback lines. The router/extractor stay on Ollama regardless — the free judgment layer is independent of which brain writes replies. |

---

## Architecture

```
Discord Gateway (discord.py, Message Content intent)
        │ every message in visible channels + bot DMs
        ▼
Safety pre-filter ──── per-user rate limits, blocklist, ignore other bots
        ▼
Router (LOCAL, free) ─ small model via Ollama scores each message:
        │              respond / ignore / react-only
        │              (always respond: direct @mention, reply-to-bot, or DM)
        ▼ only messages worth answering
Brain (Claude API) ─── personality prompt + channel history + user memory
        ▼
   ┌────┴────────────┐
Text reply        [Phase 2] TTS → voice channel playback
```

**Why the router matters:** in a busy channel, 90%+ of messages get classified locally for free, and only the interesting ones hit the paid API. It's also the personality mechanism — *choosing* what to react to is what makes her feel alive instead of a reply-to-everything bot. The respond/ignore threshold is effectively her "social awareness" dial.

---

## Components

### Ears — discord.py
- Enable the **Message Content** privileged intent in the [Discord Developer Portal](https://discord.com/developers/applications) (checkbox; no approval needed under 100 servers).
- `on_message` feeds everything into the pipeline. DMs arrive through the same event and get a "private, always respond" fast-path past the router.

### Router — Ollama + small local model
- Candidate models: `qwen2.5:3b` or `llama3.2:3b` — strict classification prompt returning `respond | ignore | react` plus an interest score.
- Runs fine on a modest GPU; even CPU is acceptable (~1s) for a gate.
- Hard rules bypass the model entirely: @mentions of her name, DMs, and replies to her own messages always go to the brain.

### Brain — Claude API (`claude-opus-4-8`) by default, provider-pluggable
- **Pluggable engines** (`make_brain()` in bot/brain.py): `anthropic` (native SDK — the notes below) or any OpenAI-compatible endpoint (`openai` / `grok` / `gemini` / `ollama` / `custom`). The compat engines put persona + facts in a single system message; those providers cache long prompt prefixes automatically, no marker needed.
- **Personality = one big cached system prompt.** Gotcha: Opus 4.8's minimum cacheable prefix is **4096 tokens** — a short persona prompt silently won't cache. A rich character sheet (backstory, speech patterns, running bits, example exchanges) easily clears 4K and then costs ~0.1× per request via `cache_control: {"type": "ephemeral"}`. Keep it byte-stable — no timestamps or per-request values interpolated into it.
- **Adaptive thinking** (`thinking={"type": "adaptive"}`) — thinks a little on hard questions, not at all on banter.
- Opus 4.8 does not accept `temperature` — personality variance comes from the prompt, which works better for a consistent character anyway.
- **History**: per-channel rolling window (~30 messages), including messages she didn't respond to — context on the conversation, not just her own thread.

### Memory — two layers
1. **Short-term**: in-process per-channel deques.
2. **Long-term**: SQLite storing learned facts about users ("Jay mains warrior"), keyed by user ID, injected into the prompt when those users are present. Disproportionately what makes people love these bots.

### Safety — day one, not later
- Per-user cooldowns (e.g., max 1 response per user per 20s).
- Global responses-per-minute cap (wallet protection).
- Input filtering for slurs / jailbreak bait.
- Owner-only kill-switch command.

### Voice — Phase 2
- Bot joins a VC and speaks responses (discord.py voice: PyNaCl + FFmpeg).
- TTS options (quality vs. cost): **ElevenLabs** (best character voices, ~$5+/mo) · **Azure / OpenAI TTS** (good, cheap) · **edge-tts** (free, decent) · **local Piper/Kokoro** (free, runs on the GPU next to Ollama).
- Note: Neuro-sama's deliberately robotic voice is part of the bit — the expensive option isn't required.

---

## Cost estimate

~200 Claude responses/day with a cached persona prompt ≈ **$1–1.50/day** on Opus 4.8 ($5/$25 per MTok, cache reads ~0.1×). If usage grows uncomfortable: Sonnet 5 ($3/$15) or Haiku 4.5 ($1/$5) are cheaper tiers — decide when real usage data exists. The local router keeps the response count bounded regardless of channel traffic.

---

## Project structure

```
aiDiscorder/
├── bot/
│   ├── main.py        # discord.py client + event handlers
│   ├── router.py      # Ollama gate: respond/ignore/react
│   ├── brain.py       # Claude API, history assembly, caching
│   ├── memory.py      # per-channel deques + SQLite user facts
│   ├── safety.py      # rate limits, filters, kill switch
│   ├── voice.py       # Phase 2
│   └── config.py
├── persona/
│   └── system_prompt.md   # the character sheet (aim for 4K+ tokens)
├── .env                   # DISCORD_TOKEN, ANTHROPIC_API_KEY
└── pyproject.toml
```

---

## Milestones

| Phase | Deliverable | Notes |
|---|---|---|
| 1 | **Walking skeleton** | Bot connects; responds to @mentions and DMs only; straight Claude call; basic persona. Mentions-only *is* the gate — no router yet. ~a weekend. |
| 2 | **Router + safety** | Ollama gate; let her loose on open channels; tune the awareness threshold. |
| 3 | **Memory** | SQLite user facts injected into context — she starts remembering people. |
| 4 | **Voice** | TTS + voice channel presence. |
| 5 | **Extras** | Image reactions (Claude vision — trivial add), VTube Studio avatar + OBS stream if the Twitch/YouTube route is ever wanted. |

---

## Prerequisites (user-side, before Phase 1)

- [ ] Create the bot in the Discord Developer Portal; enable **Message Content** intent; grab the token.
- [ ] Install Ollama and pull a small model (`ollama pull qwen2.5:3b`).
- [ ] Anthropic API key in `.env`.

## Open questions — resolutions (2026-07-15)

- [x] Persona/character design — **still open, but unblocked**: Byte (placeholder chatty), Wren (shy), and Echo (theatrical mimic) exist; the format carries voice + personality + social instincts per file. Designing the "real" main character is [ROADMAP.md](ROADMAP.md) §2.
- [x] Server access — private test server (2 guilds), as recommended.
- [x] Router threshold philosophy — resolved *per-persona*: each character's `--- router ---` section defines its own eagerness (Byte pounces, Wren lurks).
- [x] Long-term memory scope — user facts only for v1; server lore deferred.
