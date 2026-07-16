"""Persona loading: each persona/<name>.md is a self-contained character.

A persona file declares its identity in frontmatter, its personality in the
body, and (optionally) its social instincts for the router after a
`--- router ---` line. `{name}` anywhere resolves to the frontmatter name.

    ---
    name: Byte
    ---
    # persona body (becomes the Claude system prompt) ...

    --- router ---
    # when this character jumps into conversations (becomes part of the
    # router prompt; omit the section to use the router's generic default)
"""

import re
from dataclasses import dataclass
from pathlib import Path

_ROUTER_DELIMITER = re.compile(r"^--- router ---\s*$", flags=re.MULTILINE)


@dataclass
class Persona:
    name: str
    system_prompt: str
    router_instincts: str | None = None
    voice: str | None = None        # edge voice name, "chatterbox", or "gptsovits"
    voice_rate: str | None = None   # edge: "+10%" (faster) / "-10%" (slower)
    voice_pitch: str | None = None  # edge: "+20Hz" (higher) / "-20Hz" (lower)
    voice_ref: str | None = None    # chatterbox/gptsovits: reference audio path
    voice_ref_text: str | None = None  # gptsovits: transcript of the reference
    voice_url: str | None = None    # gptsovits: server URL (default localhost:9880)


def load_persona(path: Path) -> Persona:
    raw = path.read_text(encoding="utf-8")
    if not raw.startswith("---"):
        raise ValueError(
            f"{path.name} is missing frontmatter — it must start with:\n"
            "---\nname: <CharacterName>\n---"
        )
    header, sep, body = raw[3:].partition("---")
    if not sep:
        raise ValueError(f"{path.name} frontmatter is not closed with '---'")

    meta: dict[str, str] = {}
    for line in header.strip().splitlines():
        key, colon, value = line.partition(":")
        if colon:
            meta[key.strip()] = value.strip()

    name = meta.get("name")
    if not name:
        raise ValueError(f"{path.name} frontmatter has no 'name:' key")

    instincts: str | None = None
    match = _ROUTER_DELIMITER.search(body)
    if match:
        instincts = body[match.end():].replace("{name}", name).strip() or None
        body = body[: match.start()]

    return Persona(
        name=name,
        system_prompt=body.replace("{name}", name).strip(),
        router_instincts=instincts,
        voice=meta.get("voice"),
        voice_rate=meta.get("voice_rate"),
        voice_pitch=meta.get("voice_pitch"),
        voice_ref=meta.get("voice_ref"),
        voice_ref_text=meta.get("voice_ref_text"),
        voice_url=meta.get("voice_url"),
    )
