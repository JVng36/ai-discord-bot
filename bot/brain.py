"""The brain: persona + channel history -> one in-character reply.

Pluggable, like the voice engines. Two engine families cover every provider:

- AnthropicBrain  — native Claude SDK path. Keeps the Anthropic-only features:
  a cache_control breakpoint on the persona block and adaptive thinking.
- OpenAIChatBrain — one HTTP client for ANY server speaking the de-facto
  standard OpenAI chat-completions format: OpenAI itself, Grok (xAI), Gemini
  (its OpenAI-compatible endpoint), a local Ollama, LM Studio, vLLM, ...
  Same request shape everywhere; only base URL + key + model name differ.

make_brain() picks the engine from a provider name (presets carry each
provider's endpoint, key env var, and default model). Misconfiguration
raises ValueError with a fix-it message at construction time; once built,
respond() never raises — every runtime failure maps to a short in-character
fallback line so the reply path stays alive.
"""

import asyncio
import json
import logging
import os

import aiohttp
import anthropic
from anthropic import AsyncAnthropic

log = logging.getLogger(__name__)

DEFAULT_ANTHROPIC_MODEL = "claude-opus-4-8"

# provider -> (base URL, key env var, default model). Default models are a
# sensible chat pick per provider as of mid-2026 — override with BRAIN_MODEL
# if a provider renames theirs (their error message will say so).
_PRESETS = {
    "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY", "gpt-5-mini"),
    "grok": ("https://api.x.ai/v1", "XAI_API_KEY", "grok-4"),
    "gemini": (
        "https://generativelanguage.googleapis.com/v1beta/openai",
        "GEMINI_API_KEY",
        "gemini-2.5-flash",
    ),
}

# In-character fallbacks, shared by both engines (identical failure voice
# regardless of which provider is behind her).
_FALLBACK_RATELIMIT = "brain's overheating, gimme a minute"
_FALLBACK_ERROR = "ow. something in my head just broke. try again?"
_FALLBACK_UNREACHABLE = "can't reach my brain right now, hold on"


class AnthropicBrain:
    provider = "anthropic"

    def __init__(self, model: str, max_tokens: int):
        self._client = AsyncAnthropic()
        self.model = model
        self._max_tokens = max_tokens
        self._system: list[dict] = []

    @property
    def label(self) -> str:
        return f"{self.provider}:{self.model}"

    def set_system_prompt(self, persona: str) -> None:
        """Swap the character. The next request pays a one-time cache re-write."""
        self._system = [
            {
                "type": "text",
                "text": persona,
                # Caching only engages once the persona exceeds Opus 4.8's
                # 4096-token minimum cacheable prefix; below that it's a no-op.
                "cache_control": {"type": "ephemeral"},
            }
        ]

    def _build_system(self, facts: str | None) -> list[dict]:
        """The cached persona block, plus an optional uncached facts block.

        Facts go AFTER the cache_control breakpoint, so they can change per
        request without invalidating the cached persona prefix.
        """
        if not facts:
            return self._system
        return [*self._system, {"type": "text", "text": facts}]

    async def respond(self, api_messages: list[dict], facts: str | None = None) -> str:
        try:
            response = await self._client.messages.create(
                model=self.model,
                max_tokens=self._max_tokens,
                system=self._build_system(facts),
                thinking={"type": "adaptive"},
                messages=api_messages,
            )
        except anthropic.RateLimitError:
            log.warning("Claude API rate limited")
            return _FALLBACK_RATELIMIT
        except anthropic.APIStatusError as e:
            log.error("Claude API error %s: %s", e.status_code, e.message)
            return _FALLBACK_ERROR
        except anthropic.APIConnectionError:
            log.error("could not reach the Claude API")
            return _FALLBACK_UNREACHABLE

        if response.stop_reason == "refusal":
            return "yeah, no. not touching that one"

        text = "".join(b.text for b in response.content if b.type == "text").strip()
        return text or "..."

    async def close(self) -> None:
        await self._client.close()


class OpenAIChatBrain:
    """Any OpenAI-compatible /chat/completions endpoint, cloud or local.

    No cache_control here — OpenAI/Grok/Gemini cache long prompt prefixes
    automatically, so the persona-first message order is all they need.
    Facts ride at the END of the single system message for the same reason.
    """

    def __init__(
        self,
        provider: str,
        base_url: str,
        api_key: str,
        model: str,
        max_tokens: int,
        timeout_seconds: float = 120,
    ):
        self.provider = provider
        self.model = model
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._max_tokens = max_tokens
        self._timeout = timeout_seconds
        self._persona = ""
        self._session: aiohttp.ClientSession | None = None

    @property
    def label(self) -> str:
        return f"{self.provider}:{self.model}"

    def set_system_prompt(self, persona: str) -> None:
        self._persona = persona

    def _build_messages(self, api_messages: list[dict], facts: str | None) -> list[dict]:
        system = self._persona if not facts else f"{self._persona}\n\n{facts}"
        return [{"role": "system", "content": system}, *api_messages]

    async def _post(self, payload: dict) -> tuple[int, str]:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self._timeout)
            )
        headers = {}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        async with self._session.post(
            f"{self._base_url}/chat/completions", json=payload, headers=headers
        ) as resp:
            return resp.status, await resp.text()

    async def respond(self, api_messages: list[dict], facts: str | None = None) -> str:
        payload = {
            "model": self.model,
            "max_tokens": self._max_tokens,
            "messages": self._build_messages(api_messages, facts),
        }
        try:
            status, body = await self._post(payload)
            if status == 400 and "max_completion_tokens" in body:
                # OpenAI's reasoning models renamed the cap; retry once.
                payload["max_completion_tokens"] = payload.pop("max_tokens")
                status, body = await self._post(payload)
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
            log.error("could not reach %s at %s", self.provider, self._base_url)
            return _FALLBACK_UNREACHABLE

        if status == 429:
            log.warning("%s rate limited", self.provider)
            return _FALLBACK_RATELIMIT
        if status != 200:
            log.error("%s API error %s: %s", self.provider, status, body[:300])
            return _FALLBACK_ERROR

        try:
            data = json.loads(body)
            text = (data["choices"][0]["message"]["content"] or "").strip()
        except (KeyError, IndexError, TypeError, ValueError):
            log.error("unparseable %s reply: %s", self.provider, body[:300])
            return _FALLBACK_ERROR
        return text or "..."

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()


# Either engine, same duck-typed interface: label / set_system_prompt /
# respond / close. Use this for type hints.
Brain = AnthropicBrain | OpenAIChatBrain


def make_brain(
    provider: str,
    model: str,
    max_tokens: int,
    *,
    ollama_url: str = "http://localhost:11434",
    ollama_model: str = "",
    base_url: str = "",
    api_key: str = "",
    timeout_seconds: float = 120,
) -> Brain:
    """Build a brain from a provider name. Empty model = provider default.

    base_url/api_key override a preset's endpoint/key and are required for
    provider "custom" (any OpenAI-compatible server). Raises ValueError with
    a fix-it message on missing keys/URLs or an unknown provider.
    """
    provider = (provider or "anthropic").strip().lower()

    if provider == "anthropic":
        return AnthropicBrain(model or DEFAULT_ANTHROPIC_MODEL, max_tokens)

    if provider == "ollama":
        url = base_url or ollama_url.rstrip("/") + "/v1"
        resolved = model or ollama_model
        if not resolved:
            raise ValueError(
                "BRAIN_PROVIDER=ollama needs a model — set BRAIN_MODEL "
                "(e.g. qwen2.5:latest, something you've pulled)"
            )
        return OpenAIChatBrain(provider, url, api_key, resolved, max_tokens, timeout_seconds)

    if provider == "custom":
        if not base_url:
            raise ValueError(
                "BRAIN_PROVIDER=custom needs BRAIN_BASE_URL — the OpenAI-"
                "compatible endpoint of your server (e.g. http://127.0.0.1:1234/v1)"
            )
        if not model:
            raise ValueError(
                "BRAIN_PROVIDER=custom needs BRAIN_MODEL — your server decides "
                "which model names it accepts"
            )
        return OpenAIChatBrain(provider, base_url, api_key, model, max_tokens, timeout_seconds)

    if provider in _PRESETS:
        preset_url, key_env, default_model = _PRESETS[provider]
        key = api_key or os.environ.get(key_env, "")
        if not key:
            raise ValueError(f"BRAIN_PROVIDER={provider} needs {key_env} in .env")
        return OpenAIChatBrain(
            provider, base_url or preset_url, key, model or default_model,
            max_tokens, timeout_seconds,
        )

    known = ", ".join(["anthropic", *_PRESETS, "ollama", "custom"])
    raise ValueError(f"unknown brain provider {provider!r} — pick one of: {known}")
