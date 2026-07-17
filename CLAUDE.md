# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

An AI VTuber that lives in Discord — reads channels/DMs and replies via the Claude API by default (the brain is provider-pluggable). Characters are self-contained files in `persona/` (frontmatter `name:` + personality body); `PERSONA` in `.env` selects which one boots (default `byte`, a temporary placeholder character). The name is intentionally hardcoded nowhere else. The decision log lives in **docs/ARCHITECTURE.md** (update its `Status` line when something big lands); deferred work is tracked in **docs/ROADMAP.md**. Phases 1–4 are complete: triggers + brain, router, long-term memory, voice (three TTS engines); the brain is multi-provider (Anthropic native + OpenAI-compatible engines).

**Hard constraint:** this is a bot account. Never implement or suggest user-account automation (self-bots) — it violates Discord ToS.

## Commands

Windows/PowerShell project. No linter is configured.

```powershell
# Run the bot (from repo root; requires .env — see docs/SETUP.md)
.venv\Scripts\python -m bot.main

# Offline smoke tests — run after any bot/ change (no Discord/Claude/Ollama
# needed; extend them when adding features)
.venv\Scripts\python tests\smoke_test.py

# Install/update dependencies (keep pyproject.toml's list in sync)
.venv\Scripts\python -m pip install "discord.py[voice]" anthropic python-dotenv aiohttp edge-tts
```

Live testing requires Discord credentials only the user has. Live-model test scripts (router A/B, TTS engines) exist only in past session scratchpads — recreate as needed against `bot/` interfaces.

## Architecture

Message pipeline, one direction (all wiring in `bot/main.py`):

```
on_message → owner cmds (!sleep/!wake/!status/!persona/!model/!facts/!forget) → history.record
  → is_hard_trigger (mention/DM/reply/name)? → respond_to
  → else router.decide (Ollama)  → RESPOND → respond_to(unprompted=True)
                                 → REACT   → add emoji reaction
                                 → IGNORE  → nothing
respond_to = safety.check [+ unprompted cooldown] → brain.respond(history, facts)
  → chunked reply → voicebox.say if in a VC (speech mirrors text, never replaces)
  → background _remember() (extractor.extract → facts.add)
```

Cross-file contracts that aren't obvious from any single file:

- **History format** (`bot/memory.py` ↔ persona): non-bot messages become `"Author: text"` user turns; the bot's own messages become assistant turns. The bot records its own outgoing messages via the `on_message` self-branch (Discord echoes them back), not at send time. `to_api_messages` trims leading assistant turns because the API requires the first turn to be `user`. The persona explicitly instructs the model to never prefix replies with its own name *because* of this log format — keep prompt and format in sync if either changes.
- **Persona = the product** (`persona/<PERSONA>.md`, loaded by `bot/persona.py`): read once at startup (restart to pick up edits) and sent as the cached system prompt. Each persona file is self-contained — frontmatter `name:` defines the character's name (drives the name trigger, `!status`, and chat-log identity), `{name}` in the body resolves from it at load time, and an optional `--- router ---` section carries the character's *social instincts* (jump-in criteria + few-shot Chat:/Answer: examples) which feed the router prompt, NOT Claude. No section → `DEFAULT_INSTINCTS` in router.py. A character is voice (body) + taste (router section); keep them consistent when editing either. Write `{name}` in persona bodies, never a literal name. The rendered prompt must stay byte-stable between swaps — no per-request substitutions, or prompt caching breaks (prefix match). The owner `!persona <name>` command hot-swaps at runtime via `Brain.set_system_prompt()` and **must clear channel history** (old assistant turns carry the previous character's voice and cause style bleed); swaps don't persist — `.env`'s `PERSONA` is the boot default. Caching only engages past Opus 4.8's 4096-token minimum; the starter persona is ~1K tokens, so caching is currently inactive by design.
- **The brain is provider-pluggable** (`bot/brain.py`): two engines behind one duck-typed interface (`label`/`set_system_prompt`/`respond`/`close`; `Brain` is the union alias). `AnthropicBrain` (default: `claude-opus-4-8`, `thinking={"type": "adaptive"}`; Opus 4.8 rejects `temperature`/`top_p` — personality variance is prompt-driven) and `OpenAIChatBrain`, one aiohttp client for every OpenAI-compatible `/chat/completions` endpoint (`openai`/`grok`/`gemini` presets in `_PRESETS`, `ollama` reuses `OLLAMA_URL`+`ROUTER_MODEL`, `custom` takes `BRAIN_BASE_URL`). Selection: `BRAIN_PROVIDER`/`BRAIN_MODEL` in `.env`, `--brain provider[:model]` per run, `!model` at runtime (swap does NOT clear history — same character, comparable providers; `main.build_brain()` deliberately withholds `.env`'s `BRAIN_MODEL`/`BRAIN_BASE_URL` from swaps to *other* providers). Misconfiguration raises ValueError at construction (fail-fast, fix-it message); runtime API failures return in-character fallback lines, never raise. Both engines share the fallback strings — same failure voice regardless of provider. The 400-retry swapping `max_tokens`→`max_completion_tokens` handles OpenAI reasoning models; keep it. `MAX_RESPONSE_TOKENS` (4096) is shared between thinking and reply text on every provider; don't shrink it to "match" short replies. Router/extractor stay on Ollama regardless of brain choice.
- **Two-tier gating**: hard triggers (`is_hard_trigger`: mention/DM/reply/name substring) always reach the brain and never touch the router. The router (`bot/router.py`, Ollama at `OLLAMA_URL` with `ROUTER_MODEL`) only governs *uninvited* participation and **fails closed** — unreachable Ollama, timeout, or unparseable output all mean IGNORE, degrading to Phase 1 behavior without breaking the bot. Its verdict format is a single line (`RESPOND` / `IGNORE` / `REACT <emoji>`) parsed leniently by `parse_decision`; thinking models (qwen3, deepseek-r1) break this format, so keep `ROUTER_MODEL` a plain chat model. The name-substring trigger is a known false-positive source; `RESPOND_TO_NAME` disables it.
- **Safety wraps every brain call**: `safety.check()` before, `record_response()` after — all responses flow through `respond_to()`. Unprompted (router-initiated) responses additionally pass `check_unprompted()` (per-channel cooldown, `UNPROMPTED_COOLDOWN_SECONDS`). `safety.asleep` is the kill switch (owner-only `!sleep`/`!wake`); reactions honor it too. Never add a response path that bypasses this.
- **Long-term memory is a two-model loop**: after each reply, `_remember()` (background task, never blocks the reply path) has the local Ollama model extract durable user facts from the transcript; `FactStore` (SQLite, `data/memory.db`; creates the folder itself) dedups exact matches and caps facts per user. On the way in, `_facts_block()` renders facts for users present in the channel; `AnthropicBrain._build_system()` appends them as a **second, uncached system block after the persona's cache_control breakpoint** — facts change per request, so they must never go inside the cached persona block (`OpenAIChatBrain` appends them at the END of its single system message for the same reason — those providers cache prefixes automatically). Extractor output names are resolved to user IDs via `ChannelHistory.participants()` (which is why `record()` carries `author_id`); unknown names are dropped, everything fails closed. Facts survive persona swaps by design (they're the bot's memory of people, not the character's).
- **Voice mirrors text** (`bot/voice.py`): text replies are canonical; speech is a best-effort echo into a joined VC (`!join`/`!leave`). Utterances queue per guild (never call `vc.play` outside the VoiceBox worker — it raises if already playing). `speechify()` strips code blocks/URLs/emoji/markdown before synthesis. TTS/playback failures log and fall back to silence — never let voice errors break the reply path. Requires ffmpeg on PATH, else voice self-disables at startup. **Engines are pluggable**: `voice:` frontmatter selects via `make_engine(VoiceSpec)` — a plain name is `EdgeEngine` (+`voice_rate`/`voice_pitch`, `_norm()` tolerates missing signs), `chatterbox` is local GPU cloning (`voice_ref` = audio to clone; lazy model load, `asyncio.Lock` + `to_thread` — heavy imports stay inside `_generate` so the bot runs without torch installed), `gptsovits` is an HTTP client for a user-run api_v2 server (`voice_ref`+`voice_ref_text`, `voice_url`) and exposes `healthcheck()` — `main.warn_if_voice_backend_down()` surfaces a down server in logs at startup (`setup_hook`) and in-channel after `!persona` swaps; engines without a `healthcheck` attr are assumed always-available. Engines declare their output `suffix`; relative `voice_ref` paths resolve against repo root in `main.voice_spec()`. New engine = new class with `suffix` + `synthesize()` + a `make_engine` branch.
- **Config**: everything flows through `bot/config.py`, which loads `.env` at repo root. `.env` holds real secrets (gitignored); `.env.example` is the committed template — real values must never be placed there.

## Doc conventions (established with the user)

- **docs/NOTES.md** — the user is learning: when explaining a new LLM/API/Discord concept, also append a section there, written for re-reading with worked numbers.
- **docs/SETUP.md** — any new user-facing error and its fix gets a row in the troubleshooting table.
- **docs/ARCHITECTURE.md** — decisions go in the decision log with rationale; don't re-litigate logged decisions.
- **docs/ROADMAP.md** — deferred work with resume-cold context; remove items when they land.
