# Learning Notes

Concepts picked up while building this project — written to be re-readable
later, not just in the moment. New topics get appended as they come up.

---

## Tokens (the unit everything is measured in)

- LLMs don't read words or characters — they read **tokens**, chunks of text
  roughly ¾ of an English word on average. "pineapple on pizza" ≈ 5 tokens.
- Everything is priced and limited in tokens: input (what you send), output
  (what the model writes), context window (how much fits at once).
- Sizing intuition: 1,000 tokens ≈ 750 words ≈ 1.5 pages. 4,096 tokens ≈
  3,000 words ≈ 6–7 pages.
- Opus 4.8 pricing: **$5 per million input tokens, $25 per million output
  tokens**. Output is 5× pricier — chatty bots pay more for long replies than
  long prompts.

## The API is stateless

- Claude has no memory between requests. Every message Byte answers, the bot
  re-sends **everything**: the full persona + recent channel history
  ([bot/brain.py](../bot/brain.py) assembles this).
- "She remembered what I said" = we literally re-sent what you said in the
  history window. Her memory is exactly as long as [bot/memory.py](../bot/memory.py)'s
  30-message deque — Phase 3 (SQLite user facts) exists to fake long-term
  memory on top of a stateless API.
- Boundaries of that short-term memory:
  - **Per-channel** — each channel (and each DM) is its own 30-message window;
    nothing crosses between them.
  - **Includes bystander messages** — messages she didn't respond to still
    enter the window, which is how she follows conversations she wasn't in.
  - **Rolling** — message 31 evicts message 1; "how long she remembers"
    depends on how fast the channel moves, not on time.
  - **RAM-only** — a restart (or persona swap) is total amnesia; nothing is
    written to disk until Phase 3.
- Consequence: without caching, the persona gets re-processed and re-billed
  on every single message.

## Prompt caching

**What it is.** The `"cache_control": {"type": "ephemeral"}` marker
([bot/brain.py:16-23](../bot/brain.py#L16-L23)) tells Anthropic's servers:
*after processing everything up to this point, save the result.* The next
request that starts with the exact same bytes skips re-processing that prefix
and loads the saved state instead.

**It's a strict prefix match.** One changed byte anywhere in the persona
invalidates the cache. This is why the persona must never contain anything
dynamic (timestamps, counters). Prompt order is persona → history, so the
history can change freely every message without touching the cached part.

**The economics:**

| Operation | Cost vs. normal input | When |
|---|---|---|
| Cache write | 1.25× | First message, or after the cache expires |
| Cache read | **~0.1×** | Every message while the cache is warm |

The 0.1× read rate is the "~10× cheaper" claim — it applies to the cached
portion only (the persona), not history or output.

Worked example at a 5,000-token persona:
- Uncached: 5,000 × $5/1M = **$0.025/message** just to re-read the character sheet
- Cached: **~$0.0025/message**
- At 200 messages/day: ~$5/day vs ~$0.50/day for the persona portion

**The 4,096-token minimum (Opus 4.8).** Prefixes below the model's floor are
a **silent no-op** — no error, just `cache_read_input_tokens: 0` forever. The
floor exists because storing/matching tiny prefixes costs the infrastructure
more than it saves. Our starter persona is ~1,000 tokens, so **caching is
currently inactive**. The fun consequence: growing the persona 4× more
detailed simultaneously makes her ~10× cheaper per message.

**TTL: 5 minutes, refreshed on each use.** An active server keeps her warm
indefinitely; after a quiet spell the next message pays the 1.25× write once.

**How to verify it's working:** the API response's `usage` object reports
`cache_creation_input_tokens` (written this request) and
`cache_read_input_tokens` (served from cache). Nonzero reads = it's working.

## Adaptive thinking

- `thinking={"type": "adaptive"}` in brain.py lets Claude decide per-message
  whether to reason before answering — a little thinking on hard questions,
  none on banter.
- Thinking tokens are billed as output and **count against `max_tokens`** —
  which is why `MAX_RESPONSE_TOKENS` is 4096 even though her replies are
  short: the budget is shared between thinking and the visible reply.
- Opus 4.8 doesn't accept a `temperature` parameter. Personality variance
  comes from the prompt — which is better for a consistent character anyway.

## The router: a tiny local model as a gatekeeper

- **The problem**: letting her respond in open channels means *every* message
  needs a decision. Sending every message to Claude for that decision would
  cost API money on 100% of traffic just to say "ignore" 90% of the time.
- **The pattern**: use a small free local model (Ollama) as a *classifier* in
  front of the big paid model. The gate question ("should she jump in?") is
  vastly easier than the generation task, so a 7B model is plenty. This
  cheap-model-gates-expensive-model pattern shows up everywhere in production
  LLM systems.
- **Classification settings**: `temperature: 0` (we want the same verdict for
  the same input, not creativity) and a tiny `num_predict` (the answer is one
  word — don't let it ramble).
- **Output format**: one word (`RESPOND` / `IGNORE` / `REACT <emoji>`) instead
  of JSON — small models produce malformed JSON often enough that lenient
  one-word parsing is more reliable. Anything unparseable counts as IGNORE.
- **Fail closed**: if Ollama is down, the router returns IGNORE rather than
  crashing or letting everything through — the bot degrades to mention-only
  behavior. When a component's failure mode is "be quieter," failures are
  invisible to users instead of embarrassing.
- **Thinking models break it**: qwen3/deepseek-r1 emit `<think>` reasoning
  before answering, which fails the one-line parse → everything IGNOREd. The
  router needs a plain chat model (qwen2.5).
- **Few-shot examples beat rules for small models** (watched this live):
  with abstract criteria + "when unsure, IGNORE", qwen2.5-7B at temp 0
  collapsed to IGNORE on everything — the cautious instruction dominated.
  Replacing rule-tweaks with six Chat→Answer example pairs took the test
  scenarios from 3/5 to 5/5. Small models imitate demonstrations far more
  reliably than they apply criteria. (Same self-conditioning mechanism as
  persona example exchanges.)
- **Hard triggers bypass the router entirely** — a mention/DM/reply is already
  a human decision that she should respond; no model needed.
- **Social instincts are per-persona**: what a character *chooses to engage
  with* is half the personality (Byte pounces on food debates; Wren only
  surfaces for books and space). Each persona's `--- router ---` section
  supplies its own jump-in criteria + few-shot examples to the router; the
  persona body supplies the voice to Claude. Two models, two halves of one
  character.

## Long-term memory: how an amnesiac API "remembers" people

- Two layers now: the rolling 30-message window (short-term, RAM) and
  `memory.db` (long-term, SQLite on disk). The long-term layer is just rows
  of text: user_id + "works as a nurse".
- **Writing**: after she engages, a background pass hands the recent
  transcript to the local Ollama model: "extract durable facts a friend
  would remember weeks later." Same cheap-judgment pattern as the router —
  taking notes is free; only speaking costs API money. Fails closed: no
  Ollama, weird output, unknown username → nothing stored.
- **Reading**: when she responds, facts about the people present get
  appended as a SECOND system block — placed *after* the persona's
  cache_control breakpoint, so the cached persona prefix stays intact even
  though facts change per request. (Placement inside the persona would break
  caching on every new fact.)
- The illusion: "she remembered from last week" = a SQLite row was selected
  and pasted into the prompt. Same statelessness as ever, better plumbing.
- **Guardrails**: exact-duplicate rejection, max 15 facts per user (oldest
  evicted), extractor capped at 3 facts per pass, names that don't match a
  recent speaker are dropped (small models occasionally invent people).
- **Auditability matters** when a bot keeps files on real people: `!facts
  @user` shows everything (with IDs), `!forget` deletes, and memory.db opens
  in any SQLite viewer.
- Facts deliberately survive persona swaps: they're the *bot's* memory of
  its people, not the character's. Byte learns it; Wren knows it too.

## Voice: how text becomes sound in a Discord call

- Pipeline: her reply text → `speechify()` (strip URLs/emoji/markdown — things
  that sound terrible read aloud) → **edge-tts** (free Microsoft neural
  voices, generates an mp3) → **ffmpeg** (decodes mp3 to raw PCM audio) →
  discord.py encodes to Opus and streams it into the voice channel (that's
  what PyNaCl is for — encrypting the voice packets).
- Speech *mirrors* text — the typed reply is always canonical and always
  sent; voice failing just means silence, never a lost message. Same
  fail-quiet philosophy as the router.
- Utterances **queue per server**: if she replies twice quickly, the second
  waits for the first to finish instead of fighting over the audio channel.
- The voice is part of the persona (frontmatter `voice:`), like her router
  instincts — Byte is chirpy (`en-US-AnaNeural`), Wren is soft British
  (`en-GB-MaisieNeural`). Swap persona, swap voice.
- Neuro-sama parallel: her slightly-robotic TTS is part of the bit — you
  don't need expensive TTS (ElevenLabs) for the character to work, but the
  engine is one function if we ever want to swap it.

## TTS landscape: other engines and making your own voice

- **Engines**: edge-tts (current: free, catalog + rate/pitch) · ElevenLabs
  (paid, best character voices, cloning + text-prompt Voice Design) · OpenAI
  TTS (cheap, preset voices) · Azure (edge-tts's paid sibling) · local/free:
  Kokoro (tiny + good, voice blending), Piper (fast, trainable), GPT-SoVITS /
  Fish Speech / Chatterbox (cloning on own GPU), RVC (voice *conversion* —
  layered on any TTS to transform its output; classic VTuber trick).
- **Making a voice**, three tiers: (1) tweak catalog voices (rate/pitch —
  have it), (2) clone from ~10s–1min of audio (ElevenLabs easiest; SoVITS/
  Chatterbox free on GPU), (3) train/fine-tune on 10+ min of data.
- **Ethics of cloning**: only voices you have rights to — your own, a
  consenting person's, or a performance you created. For original AI
  characters, text-prompt voice *design* sidesteps the issue entirely.
- **Integration cost is low by design** — and now proven: `voice.py` has a
  pluggable engine layer. `voice:` frontmatter selects the engine: a plain
  name = edge-tts; `chatterbox` = local GPU cloning (`voice_ref:` audio to
  clone); `gptsovits` = HTTP client to a separately-installed local server.
  Each engine is one class: a `suffix` and a `synthesize(text, path)`.
- **Why local ML models load lazily**: Chatterbox's model (~GBs of GPU
  memory) only loads on first synthesis, and its imports live inside the
  function — so the bot starts fast and runs fine on machines without torch
  installed. Pay for what you use.

## Chatterbox: what it is and how the integration works

- Open-source TTS by Resemble AI (2025, MIT). Its trick is **zero-shot voice
  cloning**: a few seconds of reference audio conditions the voice — no
  training run. No reference = built-in default voice.
- **Modern TTS is an LLM over audio tokens.** The `Sampling ... EOS token
  detected` log lines are literal autoregressive generation, like Claude
  writing text — but the tokens are slivers of sound. Components seen in the
  logs: `t3` (text → speech tokens), `ve` (reference clip → "voiceprint"
  embedding — the whole cloning mechanism), `conds.pt` (pre-baked default
  voiceprint), `s3gen` (tokens → waveform), PerthNet (inaudible watermark
  marking output as synthetic — you can't hear it, detectors can).
- Cloning captures *delivery*, not just timbre — an expressive reference clip
  makes an expressive character; a flat one makes a flat one.
- **Integration** (`ChatterboxEngine` in bot/voice.py): lazy model load on
  first line (~13s on the 5090; imports live inside the function so the bot
  runs without torch); synthesis is blocking GPU work, so it runs in a side
  thread (`asyncio.to_thread`) to keep Discord heartbeats alive, serialized
  by a lock; ~1.4s/line warm, ~5s when cloning. Weights (~2GB) download from
  Hugging Face once into the local cache.
- Torch saga worth remembering: RTX 5090 (Blackwell) needs CUDA 12.8+ torch
  builds; Chatterbox pins torch 2.6 which can't run there — we overlay
  torch 2.11+cu128 and it works fine. And `torchaudio.save` on new torch
  requires an extra package, so we write wavs with `soundfile` instead.
- The same pattern hit GPT-SoVITS even harder: its package bundles torch
  2.0/cu118, which on the 5090 JIT-compiled kernels for a minute, ran a few
  steps, then **crashed the whole server with a silent native CUDA fault**.
  General rule: any app pinning a torch that predates your GPU's
  architecture will grind (PTX JIT) at best or die mid-kernel at worst —
  the fix is always the same: install a cu128+ build into ITS runtime.
  After the upgrade: 4.1s cold / 1.2s warm per line.

## Three ways to consume an AI model (this project uses all of them)

| | **Cloud API** | **Local server** | **In-process library** |
|---|---|---|---|
| Here | edge-tts, **Claude itself** | Ollama, GPT-SoVITS (when installed) | Chatterbox |
| Model runs | Provider's datacenter | Separate app on your machine | Inside the bot's own process |
| Your compute | None | Your GPU | Your GPU |
| Setup | None | Install + keep server running | `pip install` |
| Internet | Required | No (`127.0.0.1` only) | No (after model download) |
| Who sees the data | The provider | Nobody | Nobody |
| Startup | Instant | Server keeps models warm across bot restarts | Loads on first use; reloads per bot restart / persona swap |
| Risks | Rate limits, pricing, service changes/shutdown | You manage its lifecycle; down server = fail-soft | Its crashes are your crashes; version conflicts (the torch saga) |

- The bot's split maps to this cleanly: **brain = cloud** (Claude — quality
  worth paying for), **judgment = local server** (Ollama: router + memory
  extraction, free at high volume), **cloned voice = in-process**
  (Chatterbox). edge-tts is cloud TTS: free and instant, but the spoken text
  goes to Microsoft and the service could change under us.
- From VoiceBox's view all three are identical — `synthesize(text, path)` is
  an HTTPS POST, a localhost POST, or a function call. Abstractions are what
  make the choice swappable per persona.
- Process inventory when the bot runs: the bot process (Chatterbox in VRAM
  once she's spoken), the Ollama service, short-lived ffmpeg subprocesses
  per utterance — plus outbound calls to Anthropic (and Microsoft, for
  edge-voiced personas).

## One wire format, many brains: the OpenAI-compatible API

- **The accident that became a standard.** OpenAI shipped its
  `/v1/chat/completions` HTTP endpoint first, everyone wrote code against it,
  so every later player just spoke the same dialect: Grok serves it at
  `api.x.ai/v1`, Gemini at `generativelanguage.googleapis.com/v1beta/openai`,
  Ollama at `localhost:11434/v1`, and desktop tools like LM Studio and vLLM
  too. It's a de-facto standard nobody governs — like QWERTY.
- **Consequence: a "provider" is just three strings.** Base URL + API key +
  model name. The request body is identical everywhere:

  ```json
  POST {base_url}/chat/completions        (Authorization: Bearer {key})
  {"model": "...", "max_tokens": 4096,
   "messages": [{"role": "system", "content": "<persona + facts>"},
                {"role": "user", "content": "Jay: hey"}]}
  ```

  That's why `bot/brain.py` needs only ONE `OpenAIChatBrain` class to cover
  OpenAI, Grok, Gemini, Ollama, and any custom server — `make_brain()` just
  fills in the three strings from a preset table. Adding a future provider
  that speaks the dialect = one line in `_PRESETS`.
- **Why Anthropic keeps its own native engine**: the compat dialect is a
  lowest common denominator. Anthropic-specific features have no place to go
  in it — the `cache_control` breakpoint (manual prompt caching) and
  `thinking={"type": "adaptive"}` don't exist there. Roles differ subtly
  too: Anthropic takes `system` as a separate parameter (a list of blocks —
  that's where the facts block rides); OpenAI-style takes it as the first
  message in the list. So: native SDK where the features matter, one generic
  client for everyone else.
- **Caching without cache_control**: OpenAI/Grok/Gemini cache long prompt
  prefixes *automatically* (typically 1024+ tokens) — no marker, no code.
  Same rule applies as ours though: the cacheable part must come first and
  stay byte-stable, which is why facts are appended at the END of the system
  message.
- **Dialect drift exists at the edges.** Example met in this code: OpenAI's
  reasoning models rejected `max_tokens` and demand `max_completion_tokens`
  (same meaning, new name); other providers still want the old name. The
  engine sends the old name and retries once with the new one if the error
  mentions it — the cost of a standard nobody governs.
- **Same message, different brains**: because history (`to_api_messages`) and
  persona are provider-neutral strings, `!model grok` mid-conversation keeps
  the same character, memory, and context — only the writer changes. That
  also makes live A/B tests trivial (ask a question, `!model`, ask again).
- This slots into the "three ways to consume a model" table: `openai`/
  `grok`/`gemini` are cloud APIs (their datacenter, your key), `ollama`/
  `custom` are local servers (your GPU, free, private) — all through the
  same wire format, so the bot can't tell the difference.

## Why switching personas clears chat history

- The model treats its own prior assistant turns in the history as examples
  of how it talks — few-shot **self-conditioning**. It imitates them, often
  more strongly than it follows the system prompt.
- So if Luna boots while Byte's old lines are still in the assistant turns,
  Luna blends Byte's voice into hers ("style bleed"). Clearing history on
  swap gives the new character a clean slate.
- Same mechanism, useful flip side: a persona's **example exchanges** work
  because of self-conditioning — the model imitates the example replies as if
  they were its own past turns.
- A persona swap also changes the system prompt bytes → new cache prefix →
  the next message pays the one-time 1.25× cache write. Pennies.

## Config layering (where settings live)

Four layers, lowest to highest precedence — later beats earlier:

1. **`bot/config.py`** — the constants file, committed. Pure tunables
   (history length, cooldowns, timeouts) live ONLY here; edit directly.
2. **`.env`** — gitignored. Secrets (tokens/keys) always; plus per-machine
   defaults like `PERSONA` or `ROUTER_MODEL`.
3. **Shell env vars** — one-off overrides without editing any file:
   `$env:LOG_LEVEL="DEBUG"; python -m bot.main`. Works because dotenv never
   overwrites variables that already exist in the environment.
4. **CLI flags** — the friendliest one-off layer: `--debug`, `--persona wren`.

Rule of thumb: *how permanent is the change?* Forever → config.py or .env.
This session only → flag or shell var. The failure mode the layers prevent:
editing a file for a temporary experiment and forgetting to change it back.

## .env conventions

- Lines starting with `#` are ignored — the commented entries (`# PERSONA=byte`,
  `# BRAIN_PROVIDER=anthropic`) are *documentation of available overrides and
  their defaults*, not dead config.
- Every optional setting has a fallback in `bot/config.py`
  (`os.environ.get("PERSONA", "byte")`), so commented-out and
  uncommented-with-the-default-value behave identically.
- Uncomment only to *deviate* from a default (e.g. `PERSONA=luna` once
  `persona/luna.md` exists). A typo'd persona name fails loudly at startup
  instead of silently loading the wrong character.
- Required values (`DISCORD_TOKEN`) have no fallback by design — the bot
  refuses to start without them.

## Discord delivery quirks (learned the hard way)

- **Message Content intent** is a privileged toggle in the dev portal; without
  it the bot connects fine but can't read guild messages.
- **DMs to a bot are authorized through your shared server's privacy
  setting** ("Allow direct messages from server members"). If it's off, Clyde
  blocks delivery before the bot process ever sees the message — nothing to
  debug in the code.
- A bot going private requires removing its default install link first
  (Installation tab → Install Link → None).
