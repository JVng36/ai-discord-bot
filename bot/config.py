"""The project's constants/settings file — edit values here directly.

Layering, lowest to highest precedence:
  1. Defaults in this file        (committed; edit freely — plain constants
                                   like HISTORY_LENGTH live ONLY here)
  2. .env                         (gitignored; secrets + per-machine overrides)
  3. Shell env vars               (one-off:  $env:LOG_LEVEL="DEBUG"; python -m bot.main)
  4. CLI flags                    (one-off:  python -m bot.main --debug --persona wren)

Rule of thumb: change a value for good -> here or .env; change it for one
run -> flag or shell var.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

# Required
DISCORD_TOKEN = os.environ.get("DISCORD_TOKEN", "")
# ANTHROPIC_API_KEY is read from the environment by the Anthropic SDK directly.

# Optional
OWNER_ID = int(os.environ.get("OWNER_ID", "0") or "0")
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")  # DEBUG shows router IGNOREs too

# The brain: which AI writes her replies. anthropic (default) | openai |
# grok | gemini | ollama (local, reuses OLLAMA_URL) | custom (any OpenAI-
# compatible server via BRAIN_BASE_URL). Keys live in .env: ANTHROPIC_API_KEY,
# OPENAI_API_KEY, XAI_API_KEY, GEMINI_API_KEY. (!model hot-swaps at runtime;
# this sets the boot default. Router/extractor stay on Ollama regardless.)
BRAIN_PROVIDER = os.environ.get("BRAIN_PROVIDER", "anthropic")
# Empty = the provider's default model. (MODEL is this setting's pre-multi-
# provider name; still honored for old .env files.)
BRAIN_MODEL = os.environ.get("BRAIN_MODEL", os.environ.get("MODEL", ""))
BRAIN_BASE_URL = os.environ.get("BRAIN_BASE_URL", "")  # custom server, or preset endpoint override
BRAIN_API_KEY = os.environ.get("BRAIN_API_KEY", "")    # key for BRAIN_BASE_URL servers that want one
BRAIN_TIMEOUT_SECONDS = 120    # generous — local models can be slow to answer

# Which character to boot: persona/<PERSONA>.md. The character's name lives
# in that file's frontmatter, not here — personas are self-contained.
# (!persona <name> hot-swaps at runtime; this only sets the boot default.)
PERSONA = os.environ.get("PERSONA", "byte")
PERSONA_DIR = ROOT / "persona"
PERSONA_PATH = PERSONA_DIR / f"{PERSONA}.md"

# Behavior
RESPOND_TO_NAME = os.environ.get("RESPOND_TO_NAME", "true").lower() == "true"
HISTORY_LENGTH = 30          # rolling context messages per channel
MAX_RESPONSE_TOKENS = 4096   # budget shared by adaptive thinking + reply text

# Router (Phase 2): local Ollama model that gates unprompted participation.
# Hard triggers (mention/DM/reply/name) never touch it. Fails closed to
# mention-only behavior when Ollama is down.
ROUTER_ENABLED = os.environ.get("ROUTER_ENABLED", "true").lower() == "true"
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
ROUTER_MODEL = os.environ.get("ROUTER_MODEL", "qwen2.5:latest")
ROUTER_TIMEOUT_SECONDS = 8
ROUTER_CONTEXT_MESSAGES = 12   # transcript lines shown to the router

# Long-term memory (Phase 3): after she engages, the local model extracts
# durable facts about users into SQLite; facts are injected whenever those
# users are present. Uses OLLAMA_URL + ROUTER_MODEL for extraction.
MEMORY_ENABLED = os.environ.get("MEMORY_ENABLED", "true").lower() == "true"
FACTS_DB_PATH = ROOT / "data" / "memory.db"
MAX_FACTS_PER_USER = 15
EXTRACT_CONTEXT_MESSAGES = 8      # transcript lines shown to the extractor
EXTRACT_TIMEOUT_SECONDS = 20      # background task; can afford patience

# Voice (Phase 4): !join a voice channel and she speaks her replies there.
# TTS via edge-tts (free, online); playback needs ffmpeg on PATH. Personas
# pick their own voice via `voice:` frontmatter; this is the fallback.
VOICE_ENABLED = os.environ.get("VOICE_ENABLED", "true").lower() == "true"
DEFAULT_VOICE = os.environ.get("DEFAULT_VOICE", "en-US-JennyNeural")

# Safety
USER_COOLDOWN_SECONDS = 15
GLOBAL_RESPONSES_PER_MINUTE = 20
UNPROMPTED_COOLDOWN_SECONDS = 60   # min gap between uninvited jump-ins per channel
