"""Fact extraction: after the bot engages, a small local model (via Ollama)
reads the recent transcript and pulls out durable facts about users.

Same philosophy as the router: free local judgment in front of paid cloud
generation, and fail closed — any error or unparseable output means
"nothing worth remembering."
"""

import asyncio
import logging

import aiohttp

log = logging.getLogger(__name__)

SYSTEM_TEMPLATE = """\
You extract long-term memory from Discord chat transcripts. Find durable,
personal facts about the human users — things a friend would still remember
weeks from now.

Worth remembering: hobbies, jobs, pets, life events, strong preferences,
skills, ongoing projects, running jokes.
NOT worth remembering: passing moods, logistics, small talk, one-off
questions, or anything about {name} (the AI in the chat).

Output one fact per line, using the exact username from the transcript:
Name: the fact, phrased briefly in third person

If nothing qualifies, output exactly: NONE

Examples:

Chat:
Jay: ugh work was brutal today, being a nurse during flu season is no joke
{name}: hydrate and go to bed jay
Output:
Jay: works as a nurse

Chat:
Sarah: what time is the raid tonight
Max: 8pm i think
Output:
NONE

Chat:
Max: just got back from my first bjj class, arms are DEAD
Jay: lmaooo
Max: also my cat knocked my monitor off the desk while i was gone
Output:
Max: started learning brazilian jiu-jitsu
Max: has a cat"""

MAX_FACTS_PER_PASS = 3
MAX_FACT_LENGTH = 200


def parse_extraction(raw: str) -> list[tuple[str, str]]:
    """Lenient parse of 'Name: fact' lines; anything unclear is dropped."""
    results: list[tuple[str, str]] = []
    for line in raw.strip().splitlines():
        line = line.strip().lstrip("-•* ").strip()
        if not line or line.upper() == "NONE" or line.lower().startswith("output"):
            continue
        name, colon, fact = line.partition(":")
        name, fact = name.strip(), fact.strip()
        if not colon or not name or not fact:
            continue
        if len(name) > 50 or len(fact) > MAX_FACT_LENGTH:
            continue
        results.append((name, fact))
        if len(results) >= MAX_FACTS_PER_PASS:
            break
    return results


class Extractor:
    def __init__(
        self,
        base_url: str,
        model: str,
        timeout_seconds: float,
        persona_name: str,
    ):
        self._chat_url = base_url.rstrip("/") + "/api/chat"
        self._model = model
        self._timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        self._session: aiohttp.ClientSession | None = None
        self._warned_unreachable = False
        self.set_persona_name(persona_name)

    def set_persona_name(self, name: str) -> None:
        self._system = SYSTEM_TEMPLATE.replace("{name}", name)

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None

    async def extract(self, transcript: str) -> list[tuple[str, str]]:
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=self._timeout)
        payload = {
            "model": self._model,
            "stream": False,
            "messages": [
                {"role": "system", "content": self._system},
                {"role": "user", "content": f"Chat:\n{transcript}\nOutput:"},
            ],
            "options": {"temperature": 0, "num_predict": 150},
        }
        try:
            async with self._session.post(self._chat_url, json=payload) as resp:
                resp.raise_for_status()
                data = await resp.json()
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            if not self._warned_unreachable:
                log.warning("extractor unreachable (%s) — no facts will be learned", e)
                self._warned_unreachable = True
            return []
        self._warned_unreachable = False
        raw = (data.get("message") or {}).get("content", "")
        return parse_extraction(raw)
