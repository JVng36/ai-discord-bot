"""The router: a small local model (via Ollama) deciding when to jump in.

Hard triggers (mentions, DMs, replies, name) bypass this entirely — the
router only governs unprompted participation in open channels. It fails
closed: if Ollama is unreachable, times out, or its output is unparseable,
the verdict is IGNORE and the bot degrades to Phase 1 (mention-only)
behavior. Use a non-thinking chat model; reasoning models (<think> blocks)
break the one-line output format and everything parses as IGNORE.
"""

import asyncio
import logging
from dataclasses import dataclass

import aiohttp

log = logging.getLogger(__name__)

SYSTEM_TEMPLATE = """\
You are the social-awareness filter for {name}, an AI character who hangs out
in a Discord server like a regular member. Given the recent chat, decide
whether {name} should jump in RIGHT NOW, uninvited, in response to the newest
message (the last line).

Verdicts:
- RESPOND — a full reply from {name} is warranted.
- REACT <emoji> — a full reply is too much, but one emoji reaction fits.
- IGNORE — {name} stays out of it.

Always IGNORE regardless of character: two people handling their own
business, logistics, technical help between users, arguments, spam.

{name}'s social instincts — when this particular character jumps in:

{instincts}

Answer with exactly one line: RESPOND, IGNORE, or REACT <emoji>."""

# Used when a persona file has no `--- router ---` section.
DEFAULT_INSTINCTS = """\
Chatty and playful. {name} jumps on open questions thrown to the room, topics
begging for a hot take, joke setups worth paying off, and anyone talking
about her, bots, or AI. Reacts to wins, fails, and anything genuinely funny
or sad.

Examples:

Chat:
Max: anyone got movie recs for tonight
Answer: RESPOND

Chat:
Sarah: max did you push the fix
Max: doing it now, 5 min
Answer: IGNORE

Chat:
Jay: FINALLY beat the boss after 43 tries
Answer: REACT 🎉

Chat:
Max: ngl the server bot is my favorite member here
Answer: RESPOND

Chat:
Sarah: my flight got delayed 6 hours kill me
Answer: REACT 😭

Chat:
Jay: can someone review my PR when you get a sec
Answer: IGNORE"""


@dataclass
class Decision:
    action: str  # "respond" | "ignore" | "react"
    emoji: str | None = None


IGNORE = Decision("ignore")


def parse_decision(raw: str) -> Decision:
    """Lenient parse of the model's one-line verdict; anything unclear is IGNORE."""
    stripped = raw.strip()
    if not stripped:
        return IGNORE
    line = stripped.splitlines()[0].strip()
    upper = line.upper()
    if upper.startswith("RESPOND"):
        return Decision("respond")
    if upper.startswith("REACT"):
        rest = line[len("REACT"):].strip().lstrip(":").strip()
        emoji = rest.split()[0] if rest else ""
        # Unicode emoji only. ASCII here means the model produced a
        # :shortcode: or noise, and a bad reaction is worse than none.
        if emoji and not emoji.isascii():
            return Decision("react", emoji)
        return IGNORE
    return IGNORE


class Router:
    def __init__(
        self,
        base_url: str,
        model: str,
        timeout_seconds: float,
        persona_name: str,
        instincts: str | None = None,
    ):
        self._chat_url = base_url.rstrip("/") + "/api/chat"
        self._model = model
        self._timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        self._session: aiohttp.ClientSession | None = None
        self._warned_unreachable = False
        self.set_persona(persona_name, instincts)

    def set_persona(self, name: str, instincts: str | None = None) -> None:
        block = instincts or DEFAULT_INSTINCTS
        self._system = (
            SYSTEM_TEMPLATE
            .replace("{instincts}", block)
            .replace("{name}", name)
        )

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None

    async def decide(self, transcript: str) -> Decision:
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=self._timeout)
        payload = {
            "model": self._model,
            "stream": False,
            "messages": [
                {"role": "system", "content": self._system},
                {
                    "role": "user",
                    "content": f"Chat:\n{transcript}\nAnswer:",
                },
            ],
            "options": {"temperature": 0, "num_predict": 16},
        }
        try:
            async with self._session.post(self._chat_url, json=payload) as resp:
                resp.raise_for_status()
                data = await resp.json()
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            if not self._warned_unreachable:
                log.warning(
                    "router unreachable (%s) — degrading to mention-only gating. "
                    "Is Ollama running with %r pulled?", e, self._model,
                )
                self._warned_unreachable = True
            return IGNORE
        if self._warned_unreachable:
            log.info("router back online")
            self._warned_unreachable = False

        raw = (data.get("message") or {}).get("content", "")
        decision = parse_decision(raw)
        newest = transcript.rsplit("\n", 1)[-1][:80]
        if decision.action == "ignore":
            # DEBUG so INFO terminals stay quiet on the common case; set
            # LOG_LEVEL=DEBUG in .env to see these while tuning.
            log.debug("router: ignore <- %r (raw=%r)", newest, raw)
        else:
            emoji = f" {decision.emoji}" if decision.emoji else ""
            log.info("router: %s%s <- %r", decision.action, emoji, newest)
        return decision
