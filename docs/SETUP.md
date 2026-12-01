# Setup Guide — aiDiscorder

Complete walkthrough from zero to a live bot. Once finished you should be able
to @mention her in your test server and get a reply.

---

## Part 1 — Create the Discord application

1. Go to the **[Discord Developer Portal](https://discord.com/developers/applications)**
   and log in with your normal Discord account.
2. Click **New Application** (top-right), give it a name (e.g. `Byte`), accept
   the ToS, click **Create**.
   - The *application* name is what shows in the "APPS" list; the bot's display
     name in servers can be changed later on the Bot tab.

## Part 2 — Bot tab: token + intents (both live here)

In your application's page, click **Bot** in the left sidebar.

### Get the token

3. Near the top, under the bot's username, find the **Token** section and
   click **Reset Token** (Discord never displays an existing token — resetting
   is the only way to see it).
   - Confirm the reset; enter your 2FA code if prompted.
   - **Copy the token immediately** — it is shown exactly once. If you lose
     it, just Reset Token again (the old one stops working).
   - Treat it like a password. Anyone with it *is* your bot. It only ever goes
     in `.env`, which is gitignored.

### Enable the Message Content intent

4. Scroll down the **same Bot page** to **Privileged Gateway Intents**. There
   are three toggles:
   - Presence Intent — leave off
   - Server Members Intent — leave off
   - **Message Content Intent — turn ON** ← required, or she can't read chat
5. Click **Save Changes** in the green bar that pops up at the bottom.
   - No approval needed while the bot is in fewer than 100 servers.

### Recommended: make her private

6. First, remove the default install link (Discord requires this before an app
   can be private): left sidebar → **Installation** tab → **Install Link** →
   set the dropdown to **None** → **Save Changes**.
   - Skipping this causes: *"Private application cannot have a default
     authorization link."*
   - This only removes Discord's default discovery link — the manual invite
     URL you build in Part 3 still works.
7. Back on the **Bot** page, turn the **Public Bot** toggle **OFF** so only
   you can invite her. Save Changes again.

## Part 3 — Invite her to your test server

8. Left sidebar → **OAuth2**, scroll to the **OAuth2 URL Generator**.
9. Under **Scopes**, check **`bot`**. A **Bot Permissions** grid appears below.
10. Check these permissions:
    - **View Channels**
    - **Send Messages**
    - **Read Message History**
11. Copy the **Generated URL** at the bottom of the page, open it in your
    browser, pick your test server from the dropdown, and **Authorize**.
    - You need *Manage Server* permission on that server. A private server you
      created just for testing is strongly recommended for Phase 1–2.
    - She'll appear in the member list as offline — that's expected until the
      bot process runs.

## Part 4 — Get your Discord user ID (for owner commands)

12. In the Discord app: **User Settings (gear icon) → Advanced → Developer
    Mode → ON**.
13. Right-click your own name anywhere (member list, a message) →
    **Copy User ID**. That number is your `OWNER_ID` — it gates the
    `!sleep` / `!wake` / `!status` commands.

## Part 5 — Get an Anthropic API key

14. Go to **[platform.claude.com](https://platform.claude.com)**, sign in /
    create an account, and add billing if you haven't.
15. **API Keys → Create Key**, name it (e.g. `aidiscorder`), copy the
    `sk-ant-...` value — also shown only once.

## Part 6 — Configure the project

16. In `f:\Code\aiDiscorder`, copy `.env.example` to `.env`:

    ```powershell
    Copy-Item .env.example .env
    ```

17. Open `.env` and fill in the three values:

    ```
    DISCORD_TOKEN=<token from step 3>
    ANTHROPIC_API_KEY=<key from step 15>
    OWNER_ID=<number from step 13>
    ```

## Part 7 — Install and run

Run these commands from the root of the checkout. If `.venv` already exists, skip the first command.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e .
```

Start her:

```powershell
.venv\Scripts\python -m bot.main
```

You should see a log line like:

```
INFO aidiscorder: Logged in as Byte#1234 (id=...) in 1 guild(s)
```

She's now online in the member list.

## Part 8 — First contact

In your test server, try each trigger:

| Trigger | Example |
|---|---|
| @mention | `@Byte hello` |
| Name in message | `byte what's up` |
| Reply | reply to one of her messages |
| DM | open a DM with her and say anything |

And the owner commands (from your `OWNER_ID` account): `!status`, `!sleep`,
`!wake`, `!persona` (list/switch characters).

Stop the bot with `Ctrl+C` in the terminal.

---

## Part 9 — Phase 2: the router (Ollama)

The router is a small **local** model that decides when she jumps into open
conversations uninvited. It's free per-message and runs on your machine.
Without it, the bot still works — she just only responds when triggered.

18. Install [Ollama](https://ollama.com/download) if you haven't (Windows
    installer; it runs as a background service).
19. Make sure a small chat model is pulled — check with `ollama list`.
    The default is `qwen2.5:latest`; a lighter/faster option:

    ```powershell
    ollama pull qwen2.5:3b
    ```

    Then set `ROUTER_MODEL=qwen2.5:3b` in `.env`. Avoid "thinking" models
    (qwen3, deepseek-r1) — their reasoning output breaks the router's
    one-line verdict format and everything gets ignored.
20. Restart the bot. Startup logs show
    `router enabled: qwen2.5:latest via http://localhost:11434`.
21. Test: chat in a channel *without* mentioning her — ask an open question
    like "what's the best pizza topping honestly". She should jump in (or
    react). She'll do this at most once per minute per channel.

For her emoji reactions to work, she needs the **Add Reactions** permission —
most servers grant it via the default @everyone role, so it usually just
works. To disable uninvited participation entirely: `ROUTER_ENABLED=false`.

## Part 10 — Phase 4: voice

She can join a voice channel and read her replies aloud. Prerequisites:

22. **FFmpeg on PATH** — check with `ffmpeg -version`. If missing:
    `winget install Gyan.FFmpeg`, then reopen the terminal.
23. **Python packages** (already installed if Claude set this up):

    ```powershell
    .venv\Scripts\python -m pip install "discord.py[voice]" edge-tts
    ```

    The `[voice]` extra pulls in **PyNaCl** (voice packet encryption) and
    **davey** (Discord's DAVE end-to-end encryption protocol) — both required
    to connect, and both mentioned in startup warnings when missing.

24. **Permissions**: she needs **Connect** and **Speak** in the voice
    channel. Most servers grant these via @everyone; if `!join` fails with a
    permissions error, grant them to her role (Server Settings → Roles).
25. Usage: join a voice channel yourself, then type `!join`. She hops in and
    speaks every reply she makes in that server (text stays too — speech is
    a mirror). `!leave` when done. She leaves automatically on shutdown.

Each persona picks its own voice via frontmatter — `voice:` (edge-tts voice
name), plus optional `voice_rate:` ("+10%" faster / "-10%" slower) and
`voice_pitch:` ("+20Hz" higher / "-20Hz" lower). Edit, then `!persona <name>`
to hot-reload. Preview all available voices with:
`.venv\Scripts\edge-tts --list-voices`.

### Custom voice engines (optional)

Personas can also use two local custom-voice engines instead of the edge
catalog. **Clone only voices you have rights to** — your own, a consenting
person's, or a performance you created.

**Chatterbox — local cloning, pip-installable:**

```yaml
voice: chatterbox
voice_ref: voices/mychar.wav   # 10–20s clean sample to clone; omit for its default voice
```

Install (the CUDA torch build matters for RTX 50-series):

```powershell
.venv\Scripts\python -m pip install chatterbox-tts
.venv\Scripts\python -m pip install --upgrade torch torchaudio --index-url https://download.pytorch.org/whl/cu128
```

First use loads the model onto the GPU (~30s); after that ~1–3s per line.

**GPT-SoVITS — local cloning, separate app (runs as its own server):**

Installed on this machine at `F:\Code\GPT-SoVITS` (official Windows package
`GPT-SoVITS-v2pro-20250604` from
[lj1995/GPT-SoVITS-windows-package](https://huggingface.co/lj1995/GPT-SoVITS-windows-package)).
Two local modifications were needed for the RTX 5090: its bundled runtime's
torch was upgraded to `2.7.1+cu128` (the shipped torch 2.0 crashed the server
mid-inference on Blackwell GPUs), and the launcher sets
`TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1` for its own bundled model files. To
reproduce on a fresh install:

```powershell
<package>\runtime\python.exe -m pip install torch==2.7.1 torchaudio==2.7.1 --index-url https://download.pytorch.org/whl/cu128
```

1. Start the server (leave the window open; Ctrl+C stops it):

   ```powershell
   .\tools\start-sovits.ps1
   ```

2. Point a persona at it:

   ```yaml
   voice: gptsovits
   voice_ref: voices/mychar.wav          # 3–10 SECOND clean sample (strict!)
   voice_ref_text: exact transcript of what is said in the clip
   voice_url: http://127.0.0.1:9880      # optional; this is the default
   ```

   Unlike Chatterbox, the reference is **required**, must be 3–10s, and needs
   its exact transcript (`voice_ref_text`).

Reference recording tips: quiet room, one speaker, no music, natural pace.
If the engine errors or its server is down, she falls back to silence in the
VC — text replies always still work.

## Part 11 — Switching the brain provider (optional)

By default her replies come from the Claude API. The brain is pluggable —
every alternative speaks the same OpenAI-compatible HTTP format, so switching
is just config:

| `BRAIN_PROVIDER` | Needs in `.env` | Default model | Get a key at |
|---|---|---|---|
| `anthropic` (default) | `ANTHROPIC_API_KEY` | `claude-opus-4-8` | [platform.claude.com](https://platform.claude.com) |
| `openai` | `OPENAI_API_KEY` | `gpt-5-mini` | [platform.openai.com](https://platform.openai.com) |
| `grok` | `XAI_API_KEY` | `grok-4` | [console.x.ai](https://console.x.ai) |
| `gemini` | `GEMINI_API_KEY` | `gemini-2.5-flash` | [aistudio.google.com](https://aistudio.google.com) |
| `ollama` | nothing — free, local | your `ROUTER_MODEL` | n/a (reuses `OLLAMA_URL`) |
| `custom` | `BRAIN_BASE_URL` + `BRAIN_MODEL` (+ `BRAIN_API_KEY` if the server wants one) | — | n/a (LM Studio, vLLM, any OpenAI-compatible server) |

`BRAIN_MODEL` overrides the default model for any provider (providers rename
models over time — if the default 404s, their error message names the fix).

Three ways to switch, one per layer:

```powershell
# durable: .env
BRAIN_PROVIDER=ollama

# one run: CLI flag
.venv\Scripts\python -m bot.main --brain openai:gpt-5-mini

# live, mid-conversation (owner only): great for A/B-ing providers
!model grok
!model ollama qwen2.5:latest
!model anthropic          # back to default
```

`!model` alone shows the active brain; `!status` includes it too. Notes:
runtime swaps don't persist (a restart boots `.env`'s `BRAIN_PROVIDER`), the
persona/history/memory/voice all stay put across a swap, and the router +
memory extractor **always** run on Ollama regardless of brain choice — this
setting only changes who writes her replies.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| "Private application cannot have a default authorization link" | You toggled Public Bot off before removing the default install link. Installation tab → Install Link → **None** → Save, then retry the Public Bot toggle. |
| `DISCORD_TOKEN missing` on startup | `.env` doesn't exist or the var is empty. Copy `.env.example` → `.env` and fill it in. |
| `Enable the 'Message Content Intent'...` error | Step 4–5 skipped. Bot tab → Privileged Gateway Intents → Message Content Intent ON → Save Changes → restart the bot. |
| `discord.errors.LoginFailure: Improper token` | Token is wrong, has stray whitespace, or was reset since you copied it. Reset Token again and re-paste. |
| Bot is online but never replies | 1) Check she has View Channels + Send Messages in that specific channel (channel-level permission overrides can block her). 2) Check you're actually triggering her (mention/name/reply/DM). 3) Check the terminal — a `suppressed response` log line means a cooldown or the kill switch (`!wake`). |
| DMs fail: Clyde says "Your message could not be delivered" | Discord authorizes bot DMs through your shared server's privacy setting. Right-click the server icon → **Privacy Settings** → enable **Direct Messages** ("Allow direct messages from server members"), then retry. Also check User Settings → Privacy & Safety if it persists. This is a Discord-side block — the bot process never sees the message. |
| Replies with "ow. something in my head just broke" | Brain API error — check the terminal log line above it. `401` = bad/missing API key for the active provider; `404` with a model name = that provider renamed its models, set `BRAIN_MODEL` to a current one; `400` = report it, likely a code issue. |
| Replies with "brain's overheating" | The brain provider rate-limited us — she recovers on her own; it's the in-character fallback. |
| Replies with "can't reach my brain right now" | The brain endpoint is unreachable. `BRAIN_PROVIDER=ollama`/`custom`: the local server isn't running (or `BRAIN_BASE_URL` is wrong — it needs the `/v1` suffix for most local servers). Cloud providers: check your internet. |
| `brain config: BRAIN_PROVIDER=... needs ..._API_KEY in .env` at startup (or "can't switch:" from `!model`) | The chosen provider's key is missing — add the env var it names to `.env` (see the Part 11 table) and restart. |
| Log says `router unreachable ... degrading to mention-only gating` | Ollama isn't running or the model isn't pulled. `ollama list` to check, `ollama pull qwen2.5:latest` to fix. The bot keeps working on triggers meanwhile. |
| She never jumps in uninvited | 1) Check the router log line at startup. 2) She's deliberately picky (max one jump-in per channel per minute, and IGNORE is her default when unsure). 3) Thinking models (qwen3, deepseek-r1) as `ROUTER_MODEL` parse as IGNORE — use qwen2.5. |
| She doesn't remember things about people | Memory needs Ollama (same model as the router) and only learns from exchanges she participated in. Check the terminal for `remembered about ...` lines, and `!facts @user` to audit what's stored. Trivia/moods are deliberately not stored — only durable personal facts. |
| `!join` says voice is disabled | ffmpeg isn't on PATH (`ffmpeg -version` to check; `winget install Gyan.FFmpeg`, reopen terminal) or `VOICE_ENABLED=false`. Startup logs say which. |
| `couldn't join: PyNaCl/davey library needed` | Voice connection deps missing: `.venv\Scripts\python -m pip install "discord.py[voice]"`, then restart the bot. Startup warnings name whichever is missing. |
| She joins the VC but is silent | 1) Check she has the **Speak** permission in that channel. 2) edge-tts needs internet — check the terminal for `tts playback failed`. 3) If using chatterbox, the FIRST line after startup or a `!persona` swap takes ~10–30s (model load). 4) If using gptsovits, the bot warns at startup and after `!persona` swaps when the server is down — check for that message. 5) Her text replies still work either way — speech is a mirror, failures fall back to silence. |
| Chatterbox floods the console with warnings | Normal: the `HF_TOKEN` notice is anonymous-download nagging (model is cached locally), and the `FutureWarning`s are Chatterbox using older torch APIs that still work fine. `ffmpeg ... return code of 0` at the end means the audio played successfully. |
| `gptsovits returned 400: ...` in the log | The server rejected the request — the logged detail says why. Common causes: reference clip outside the strict 3–10s window, or a wrong `voice_ref` path. (Punctuation-only replies used to trigger this too; they're now filtered before reaching any engine.) |
| She responds to the word "byte" in normal conversation | Expected in Phase 1 (name trigger). Set `RESPOND_TO_NAME=false` in `.env`, or wait for the Phase 2 router which replaces this heuristic. |

## Security notes

- **Never commit `.env`** — it's in `.gitignore`; keep it that way.
- If either token/key ever leaks (pasted in chat, committed, screenshotted):
  Discord → Bot tab → Reset Token; Anthropic → delete the key in the console
  and create a new one.
- Keep **Public Bot** off until you actually want other people inviting her.
