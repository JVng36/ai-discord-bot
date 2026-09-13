# aiDiscorder

An AI Discord bot for group chats and DMs, with configurable personas, long-term
memory, voice replies, and pluggable AI providers. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full
plan, [docs/SETUP.md](docs/SETUP.md) for installation,
[docs/NOTES.md](docs/NOTES.md) for learning notes on the concepts used
(tokens, prompt caching, etc.), and [docs/ROADMAP.md](docs/ROADMAP.md) for
deferred/future work.

**Current state: Phase 4+** — responds to @mentions, DMs, replies, and its
name; jumps into open conversations uninvited via a local router (Ollama) or
drops emoji reactions; **remembers people long-term** (durable facts in
`memory.db`, woven into replies when those people are around); and **speaks**
— `!join` a voice channel and it reads its replies aloud through pluggable
TTS engines: the free edge-tts catalog, **Chatterbox** (local voice cloning
from a ~15s sample, runs on your GPU), or **GPT-SoVITS** (local cloning
server). Each persona picks its own voice/engine in its frontmatter. The
**brain is pluggable too**: Claude by default, or any OpenAI-compatible
provider — OpenAI, Grok, Gemini, a local Ollama model, or your own server
(LM Studio, vLLM) — via `BRAIN_PROVIDER` in `.env` or `!model` live (see
[docs/SETUP.md](docs/SETUP.md) Part 11). Requires [Ollama](https://ollama.com)
(router + memory) and ffmpeg on PATH (voice); Chatterbox additionally needs
`chatterbox-tts` + CUDA torch (see [docs/SETUP.md](docs/SETUP.md) Part 10).
It degrades gracefully without any of them.

## Setup

Full step-by-step walkthrough (Discord app creation, token, intents, invite,
API key, troubleshooting): **[docs/SETUP.md](docs/SETUP.md)**.

Short version:

1. **Discord bot** — [Discord Developer Portal](https://discord.com/developers/applications)
   → New Application → **Bot tab**:
   - **Reset Token** to reveal and copy the token
   - Enable **Message Content Intent** (Privileged Gateway Intents section,
     same page) and Save Changes
   - Invite it to your test server: OAuth2 → URL Generator → scope `bot` →
     permissions: *View Channels, Send Messages, Read Message History*
2. **Credentials** — copy `.env.example` to `.env`, fill in `DISCORD_TOKEN`,
   `ANTHROPIC_API_KEY`, and your `OWNER_ID`.
3. **Install** (venv already created if Claude scaffolded this for you):

   ```powershell
   python -m venv .venv
   .venv\Scripts\python -m pip install discord.py anthropic python-dotenv
   ```

## Run

```powershell
.venv\Scripts\python -m bot.main                        # normal
.venv\Scripts\python -m bot.main --debug                # + router IGNORE verdicts
.venv\Scripts\python -m bot.main --persona wren         # boot a different character
.venv\Scripts\python -m bot.main --brain ollama         # different brain (free, local)
```

Settings layering: defaults in [bot/config.py](bot/config.py) (the constants
file — edit tunables there) → `.env` (secrets + per-machine overrides) →
shell env vars → CLI flags (one-off runs).

## Owner commands (from the `OWNER_ID` account)

| Command | Effect |
|---|---|
| `!sleep` | Kill switch — it stops responding |
| `!wake`  | Resume responding |
| `!status`| Report active persona, state, and model |
| `!persona` | Show active persona and list available ones |
| `!persona <name>` | Hot-swap to `persona/<name>.md` — clears chat memory (prevents voice bleed between characters); a restart reverts to `.env`'s `PERSONA` |
| `!model` | Show the active brain and available providers |
| `!model <provider> [model]` | Hot-swap the brain (e.g. `!model grok`, `!model ollama qwen2.5:latest`) — persona/history/memory stay put; a restart reverts to `.env`'s `BRAIN_PROVIDER` |
| `!facts` | Memory summary (how much it knows) |
| `!facts @user` | Audit everything it remembers about someone, with fact IDs |
| `!forget <id>` / `!forget @user` | Delete one fact / everything about a user |
| `!join` | It joins your current voice channel and speaks its replies |
| `!leave` | It leaves the voice channel |

## Customizing the character

Characters live in [persona/](persona/) — one self-contained `.md` file each:
the character's name in its frontmatter, the personality in the body, and
(optionally) its **social instincts** after a `--- router ---` line — when
*this* character jumps into conversations uninvited, with few-shot example
verdicts. Voice and taste travel together. Two characters ship as
references: [byte.md](persona/byte.md) (chatty gremlin) and
[wren.md](persona/wren.md) (shy lurker — try `!persona wren` and watch what
it engages with change, not just how it talks). Pick who boots via
`PERSONA=<file>` in `.env`; to create a character, copy one and rewrite. Growing a persona past ~4,000
tokens activates prompt caching, cutting per-message cost roughly 10× on the
cached portion.

## Development

Offline smoke tests — no Discord, Claude, or Ollama needed (a dead-port
warning from the router test is expected):

```powershell
.venv\Scripts\python tests\smoke_test.py
```

## Project layout

```
bot/
├── main.py      # discord.py client, gating, owner commands
├── brain.py     # the reply engine — Claude native, or any OpenAI-compatible provider
├── router.py    # Ollama gate: RESPOND / IGNORE / REACT for uninvited jump-ins
├── extractor.py # Ollama fact extraction after it engages (background)
├── facts.py     # SQLite long-term memory (memory.db)
├── memory.py    # rolling per-channel history
├── persona.py   # persona loader (frontmatter name/voice + body + instincts)
├── voice.py     # pluggable TTS engines (edge-tts / Chatterbox / GPT-SoVITS)
├── safety.py    # cooldowns, global rate cap, kill switch
└── config.py    # the constants file (env + tunables)
persona/
├── byte.md      # chatty character (PERSONA in .env picks who boots) — Chatterbox voice
├── wren.md      # shy character — edge-tts voice, lurker instincts
└── echo.md      # theatrical mimic — GPT-SoVITS cloned voice (needs its server)
voices/          # reference clips for voice cloning (see its README)
data/            # runtime state — memory.db lives here (gitignored)
```
