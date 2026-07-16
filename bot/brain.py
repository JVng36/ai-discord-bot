"""The brain: persona + channel history -> one Claude response."""

import logging

import anthropic
from anthropic import AsyncAnthropic

log = logging.getLogger(__name__)


class Brain:
    def __init__(self, persona: str, model: str, max_tokens: int):
        self._client = AsyncAnthropic()
        self._model = model
        self._max_tokens = max_tokens
        self.set_system_prompt(persona)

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
                model=self._model,
                max_tokens=self._max_tokens,
                system=self._build_system(facts),
                thinking={"type": "adaptive"},
                messages=api_messages,
            )
        except anthropic.RateLimitError:
            log.warning("Claude API rate limited")
            return "brain's overheating, gimme a minute"
        except anthropic.APIStatusError as e:
            log.error("Claude API error %s: %s", e.status_code, e.message)
            return "ow. something in my head just broke. try again?"
        except anthropic.APIConnectionError:
            log.error("could not reach the Claude API")
            return "can't reach my brain right now, hold on"

        if response.stop_reason == "refusal":
            return "yeah, no. not touching that one"

        text = "".join(b.text for b in response.content if b.type == "text").strip()
        return text or "..."
