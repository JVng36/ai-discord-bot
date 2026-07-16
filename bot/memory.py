"""Short-term memory: a rolling window of recent messages per channel.

Phase 3 adds long-term user facts (SQLite) alongside this.
"""

from collections import defaultdict, deque
from dataclasses import dataclass


@dataclass
class ChatMessage:
    author: str
    content: str
    is_bot: bool
    author_id: int = 0  # Discord user ID; 0 for the bot itself


class ChannelHistory:
    def __init__(self, maxlen: int):
        self._channels: dict[int, deque[ChatMessage]] = defaultdict(
            lambda: deque(maxlen=maxlen)
        )

    def clear(self) -> None:
        """Forget everything (used on persona switch to prevent style bleed)."""
        self._channels.clear()

    def record(
        self,
        channel_id: int,
        author: str,
        content: str,
        *,
        is_bot: bool,
        author_id: int = 0,
    ) -> None:
        if content.strip():
            self._channels[channel_id].append(
                ChatMessage(author, content, is_bot, author_id)
            )

    def participants(self, channel_id: int) -> dict[str, tuple[int, str]]:
        """Recent human speakers: lowercased name -> (user_id, display name).

        Used to resolve extractor output (names) back to Discord user IDs;
        unknown names fail closed upstream.
        """
        out: dict[str, tuple[int, str]] = {}
        for m in self._channels[channel_id]:
            if not m.is_bot and m.author_id:
                out[m.author.lower()] = (m.author_id, m.author)
        return out

    def transcript(self, channel_id: int, limit: int | None = None) -> str:
        """Plain-text chat log for the router ('Author: text', newest last)."""
        msgs = list(self._channels[channel_id])
        if limit is not None:
            msgs = msgs[-limit:]
        return "\n".join(f"{m.author}: {m.content}" for m in msgs)

    def to_api_messages(self, channel_id: int) -> list[dict]:
        """Render history as Messages API turns.

        Non-bot messages become "Author: text" user turns so the model knows
        who said what; the bot's own messages become assistant turns.
        Consecutive same-role turns are fine — the API merges them.
        """
        messages: list[dict] = []
        for msg in self._channels[channel_id]:
            if msg.is_bot:
                messages.append({"role": "assistant", "content": msg.content})
            else:
                messages.append({"role": "user", "content": f"{msg.author}: {msg.content}"})
        # The API requires the first turn to be a user turn.
        while messages and messages[0]["role"] == "assistant":
            messages.pop(0)
        return messages
