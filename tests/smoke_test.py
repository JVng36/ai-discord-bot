"""Offline smoke tests for aiDiscorder — no Discord/Claude/Ollama needed.

Run from anywhere:  .venv\\Scripts\\python tests\\smoke_test.py
(The router fail-closed test intentionally hits a dead port and logs a
warning — that's the test passing, not a problem.)
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# 1. All modules import cleanly (validates syntax + dependency wiring)
import bot.main  # noqa: F401  (importing main pulls in config/brain/memory/safety)
from bot import config
from bot.main import chunk_text
from bot.memory import ChannelHistory
from bot.safety import Safety

# 2. Persona loader: frontmatter name + {name} substitution + error paths
import tempfile
from pathlib import Path

from bot.persona import load_persona

p = load_persona(config.PERSONA_PATH)
assert p.name == "Byte", f"unexpected default persona name: {p.name}"
assert "{name}" not in p.system_prompt, "unresolved placeholder"
assert "You are Byte" in p.system_prompt
assert len(p.system_prompt) > 500, "persona suspiciously short"
# Router section: extracted for the router, stripped from the Claude prompt
assert p.router_instincts and "Answer: RESPOND" in p.router_instincts
assert "{name}" not in p.router_instincts
# (byte.md's header note mentions "--- router ---" in backticks, so check for
# actual leaked content, not the delimiter string itself)
assert "Answer: RESPOND" not in p.system_prompt, "instincts leaked into Claude prompt"

wren = load_persona(config.PERSONA_DIR / "wren.md")
assert wren.name == "Wren"
assert wren.router_instincts and "IGNORE" in wren.router_instincts
assert "You are Wren" in wren.system_prompt

with tempfile.TemporaryDirectory() as td:
    bad1 = Path(td) / "noheader.md"
    bad1.write_text("just a body, no frontmatter", encoding="utf-8")
    try:
        load_persona(bad1)
        raise AssertionError("missing frontmatter should raise")
    except ValueError:
        pass

    bad2 = Path(td) / "noname.md"
    bad2.write_text("---\ndescription: nameless\n---\nbody", encoding="utf-8")
    try:
        load_persona(bad2)
        raise AssertionError("missing name key should raise")
    except ValueError:
        pass

    ok = Path(td) / "luna.md"
    ok.write_text("---\nname: Luna\n---\nYou are {name}, a moon gremlin.", encoding="utf-8")
    luna = load_persona(ok)
    assert luna.name == "Luna"
    assert luna.system_prompt == "You are Luna, a moon gremlin."
    assert luna.router_instincts is None, "no router section -> None (default instincts)"

    withrouter = Path(td) / "r.md"
    withrouter.write_text(
        "---\nname: Rex\n---\nYou are {name}.\n\n--- router ---\n\n{name} only likes rocks.",
        encoding="utf-8",
    )
    rex = load_persona(withrouter)
    assert rex.system_prompt == "You are Rex."
    assert rex.router_instincts == "Rex only likes rocks."

# 3. ChannelHistory renders valid Messages API turns
h = ChannelHistory(maxlen=5)
h.record(1, "Byte", "hi i was here first", is_bot=True)   # leading assistant -> trimmed
h.record(1, "Jay", "hey byte", is_bot=False)
h.record(1, "Byte", "yo jay", is_bot=True)
h.record(1, "Sarah", "what's up", is_bot=False)
msgs = h.to_api_messages(1)
assert msgs[0]["role"] == "user", "first turn must be user"
assert msgs[0]["content"] == "Jay: hey byte"
assert msgs[1] == {"role": "assistant", "content": "yo jay"}
assert msgs[-1]["content"] == "Sarah: what's up"
h.record(2, "", "   ", is_bot=False)
assert h.to_api_messages(2) == [], "blank messages must not be recorded"
# maxlen rolls off oldest
for i in range(10):
    h.record(3, "Jay", f"msg {i}", is_bot=False)
assert len(h.to_api_messages(3)) == 5

# 4. Safety: cooldown, global cap, kill switch
s = Safety(user_cooldown=15, global_per_minute=3)
assert s.check(111) is None
s.record_response(111)
assert s.check(111) == "user cooldown"
assert s.check(222) is None, "cooldown is per-user"
s.record_response(222)
s.record_response(333)
assert s.check(444) == "global rate limit"
s.asleep = True
assert s.check(555) == "asleep"

# 4b. Persona swap plumbing: set_system_prompt + ChannelHistory.clear
from bot.brain import AnthropicBrain

b = AnthropicBrain.__new__(AnthropicBrain)  # skip __init__ (avoids constructing the API client)
b.set_system_prompt("You are Test.")
assert b._system[0]["text"] == "You are Test."
assert b._system[0]["cache_control"] == {"type": "ephemeral"}
b.set_system_prompt("You are Two.")
assert b._system[0]["text"] == "You are Two.", "swap must replace, not append"
assert len(b._system) == 1

h.record(9, "Jay", "hello", is_bot=False)
assert h.to_api_messages(9), "precondition: history non-empty"
h.clear()
assert h.to_api_messages(9) == [], "clear() must wipe all channels"

# 5. chunk_text respects Discord's 2000-char limit
long_text = ("word " * 1000).strip()  # ~5000 chars
chunks = chunk_text(long_text)
assert all(len(c) <= 2000 for c in chunks)
assert "".join(c + " " for c in chunks).strip().replace("  ", " ") .startswith("word word")
assert chunk_text("short") == ["short"]
assert chunk_text("x" * 4500) == ["x" * 2000, "x" * 2000, "x" * 500]

# 5b. FactStore: dedup, cap, forget, stats (in-memory SQLite)
from bot.facts import FactStore

# FactStore creates its parent folder (data/ on a fresh clone)
with tempfile.TemporaryDirectory() as td_db:
    nested = Path(td_db) / "data" / "x.db"
    FactStore(nested).close()
    assert nested.exists(), "FactStore must create missing parent dirs"

fs = FactStore(":memory:", max_per_user=3)
assert fs.add(1, "Jay", "works as a nurse") is True
assert fs.add(1, "Jay", "works as a nurse") is False, "exact duplicate rejected"
assert fs.add(1, "Jay", "   ") is False, "blank rejected"
assert fs.add(2, "Sarah", "has a cat named miso") is True
assert fs.facts_for([1, 2]) == [("Jay", "works as a nurse"), ("Sarah", "has a cat named miso")]
assert fs.facts_for([]) == []
# cap: 4th fact for Jay evicts the oldest
fs.add(1, "Jay", "fact two")
fs.add(1, "Jay", "fact three")
fs.add(1, "Jay", "fact four")
jay_facts = [f for _, f in fs.facts_for([1])]
assert len(jay_facts) == 3 and "works as a nurse" not in jay_facts, "oldest evicted at cap"
assert fs.stats() == (4, 2)
rows = fs.list_for(2)
assert len(rows) == 1 and rows[0][1] == "has a cat named miso"
assert fs.forget_fact(rows[0][0]) is True
assert fs.forget_fact(99999) is False
assert fs.forget_user(1) == 3
assert fs.stats() == (0, 0)
fs.close()

# 5c. Extractor parsing: lenient, capped, fails closed
from bot.extractor import parse_extraction

assert parse_extraction("Jay: works as a nurse") == [("Jay", "works as a nurse")]
assert parse_extraction("NONE") == []
assert parse_extraction("none") == []
assert parse_extraction("") == []
assert parse_extraction("Output:\n- Jay: has a dog\n* Sarah: paints minis") == [
    ("Jay", "has a dog"), ("Sarah", "paints minis")]
assert parse_extraction("no colon in this line") == []
assert parse_extraction("Jay: " + "x" * 300) == [], "overlong fact dropped"
four = "A: 1\nB: 2\nC: 3\nD: 4"
assert len(parse_extraction(four)) == 3, "capped at 3 per pass"

# 5d. participants() maps names -> (id, display) for humans only
hp = ChannelHistory(maxlen=10)
hp.record(7, "Jay", "hi", is_bot=False, author_id=111)
hp.record(7, "Byte", "yo", is_bot=True)
hp.record(7, "Sarah", "hey", is_bot=False, author_id=222)
assert hp.participants(7) == {"jay": (111, "Jay"), "sarah": (222, "Sarah")}

# 5e. Anthropic facts injection: second system block, cached persona untouched
b2 = AnthropicBrain.__new__(AnthropicBrain)
b2.set_system_prompt("PERSONA")
assert b2._build_system(None) is b2._system, "no facts -> untouched system"
sys2 = b2._build_system("FACTS")
assert len(sys2) == 2 and sys2[1] == {"type": "text", "text": "FACTS"}
assert "cache_control" in sys2[0] and "cache_control" not in sys2[1]

# 5f. Voice: speechify cleans chat text for TTS; personas carry voices
import asyncio

from bot.voice import (
    ChatterboxEngine,
    EdgeEngine,
    GptSovitsEngine,
    VoiceBox,
    VoiceSpec,
    make_engine,
    speechify,
)

assert speechify("hello **world**") == "hello world"
assert speechify("check https://example.com/x?y=1 out") == "check link out"
assert speechify("lol <:kekw:12345> nice") == "lol kekw nice"
assert speechify("so 😂😂 funny ✨") == "so funny"
assert speechify("```python\nprint('hi')\n```done") == "code block done"
long_speech = speechify("word " * 300)
assert len(long_speech) <= 504 and long_speech.endswith("...")
assert speechify("😂") == "", "emoji-only becomes empty (nothing to say)"

from bot.voice import has_speech

assert not has_speech(""), "empty is unspeakable"
assert not has_speech("..."), "punctuation-only is unspeakable"
assert not has_speech("— !?"), "symbol husk is unspeakable"
assert has_speech("hi."), "words are speakable"
assert has_speech("i was BORN from a nine second audio file")

# Engine factory: voice string selects the engine
e = make_engine(VoiceSpec("en-US-JennyNeural", rate="10%", pitch="-20Hz"))
assert isinstance(e, EdgeEngine) and e.suffix == ".mp3"
assert e.rate == "+10%", "missing sign gets normalized"
assert e.pitch == "-20Hz", "explicit sign preserved"
e2 = make_engine(VoiceSpec("en-US-JennyNeural"))
assert (e2.rate, e2.pitch) == ("+0%", "+0Hz"), "neutral defaults"

cb = make_engine(VoiceSpec("Chatterbox", ref="x.wav"))  # case-insensitive
assert isinstance(cb, ChatterboxEngine) and cb.suffix == ".wav"

gs = make_engine(VoiceSpec("gptsovits", ref="r.wav", ref_text="hello"))
assert isinstance(gs, GptSovitsEngine) and gs.suffix == ".wav"
assert gs._url == "http://127.0.0.1:9880", "default server URL"

vb = VoiceBox(VoiceSpec("en-US-JennyNeural"))
assert isinstance(vb.engine, EdgeEngine)
asyncio.run(vb.set_voice(VoiceSpec("chatterbox")))
assert isinstance(vb.engine, ChatterboxEngine), "hot-swap engine"

# healthcheck: only gptsovits has a server dependency; dead port -> False
assert not hasattr(e2, "healthcheck"), "edge assumed always-available"
assert not hasattr(cb, "healthcheck"), "chatterbox assumed always-available"

async def _hc():
    dead = GptSovitsEngine("http://127.0.0.1:9", None, None)
    try:
        return await dead.healthcheck()
    finally:
        await dead.close()

assert asyncio.run(_hc()) is False, "dead server -> healthcheck False"

# main.voice_spec resolves relative refs against repo root
from bot.main import voice_spec
from bot.persona import Persona as _P

vs = voice_spec(_P(name="X", system_prompt="s", voice="chatterbox", voice_ref="voices/x.wav"))
assert vs.ref is not None and Path(vs.ref) == config.ROOT / "voices" / "x.wav", \
    "relative refs resolve against repo root"
vs2 = voice_spec(_P(name="X", system_prompt="s"))
assert vs2.voice == config.DEFAULT_VOICE, "no voice -> DEFAULT_VOICE fallback"

# Persona voice declarations are user-editable — assert structure, not values
assert p.voice, "byte declares a voice"
assert wren.voice, "wren declares a voice"
assert luna.voice is None, "no voice key -> None (DEFAULT_VOICE fallback)"

# Echo is the SoVITS persona by design — its engine binding IS the contract
echo = load_persona(config.PERSONA_DIR / "echo.md")
assert echo.name == "Echo"
assert echo.voice == "gptsovits"
assert echo.voice_ref and echo.voice_ref_text, "sovits requires ref + transcript"
assert echo.router_instincts and "RESPOND" in echo.router_instincts

with tempfile.TemporaryDirectory() as td2:
    tuned = Path(td2) / "tuned.md"
    tuned.write_text(
        "---\nname: Tuned\nvoice: en-US-AriaNeural\nvoice_rate: +15%\n"
        "voice_pitch: -10Hz\n---\nYou are {name}.",
        encoding="utf-8",
    )
    tp = load_persona(tuned)
    assert (tp.voice, tp.voice_rate, tp.voice_pitch) == (
        "en-US-AriaNeural", "+15%", "-10Hz")

    cloned = Path(td2) / "cloned.md"
    cloned.write_text(
        "---\nname: Cloned\nvoice: gptsovits\nvoice_ref: C:/refs/me.wav\n"
        "voice_ref_text: hello there, this is my reference clip\n"
        "voice_url: http://127.0.0.1:9880\n---\nYou are {name}.",
        encoding="utf-8",
    )
    cp = load_persona(cloned)
    assert cp.voice == "gptsovits"
    assert cp.voice_ref == "C:/refs/me.wav"
    assert cp.voice_ref_text == "hello there, this is my reference clip"
    assert cp.voice_url == "http://127.0.0.1:9880"

# 5g. Brain factory: one engine per provider family, fail-fast on bad config
import os

from bot.brain import OpenAIChatBrain, make_brain

_added_key = "ANTHROPIC_API_KEY" not in os.environ
if _added_key:
    os.environ["ANTHROPIC_API_KEY"] = "smoke-placeholder"  # SDK wants one to construct
ab = make_brain("anthropic", "", 4096)
assert isinstance(ab, AnthropicBrain)
assert ab.label == "anthropic:claude-opus-4-8", "empty model -> provider default"
asyncio.run(ab.close())
if _added_key:
    del os.environ["ANTHROPIC_API_KEY"]

ob = make_brain("openai", "", 4096, api_key="k")
assert isinstance(ob, OpenAIChatBrain)
assert ob._base_url == "https://api.openai.com/v1"
assert ob.model, "preset must supply a default model"
assert ob.label == f"openai:{ob.model}"

gk = make_brain("grok", "grok-4", 4096, api_key="k")
assert gk._base_url == "https://api.x.ai/v1" and gk.model == "grok-4"

gm = make_brain("gemini", "", 4096, api_key="k")
assert "generativelanguage.googleapis.com" in gm._base_url

ol = make_brain(
    "ollama", "", 4096, ollama_url="http://box:11434/", ollama_model="qwen2.5:latest"
)
assert ol._base_url == "http://box:11434/v1", "brain reuses the Ollama server, /v1 dialect"
assert ol.model == "qwen2.5:latest" and ol._api_key == "", "local: router model, no key"

cu = make_brain("custom", "mymodel", 4096, base_url="http://127.0.0.1:1234/v1/")
assert cu.provider == "custom" and cu._base_url == "http://127.0.0.1:1234/v1"

# fail-fast: every misconfiguration raises a fix-it ValueError
_saved = {k: os.environ.pop(k, None) for k in ("OPENAI_API_KEY", "XAI_API_KEY", "GEMINI_API_KEY")}
try:
    for provider in ("openai", "grok", "gemini"):
        try:
            make_brain(provider, "", 4096)
            raise AssertionError(f"{provider} without key must raise")
        except ValueError as e:
            assert "_API_KEY" in str(e), f"error must name the env var: {e}"
finally:
    for k, v in _saved.items():
        if v is not None:
            os.environ[k] = v
for bad_call in (
    lambda: make_brain("custom", "m", 4096),                      # no base_url
    lambda: make_brain("custom", "", 4096, base_url="http://x"),  # no model
    lambda: make_brain("ollama", "", 4096),                       # no model anywhere
    lambda: make_brain("banana", "", 4096),                       # unknown provider
):
    try:
        bad_call()
        raise AssertionError("misconfiguration must raise ValueError")
    except ValueError:
        pass

# OpenAI-compat message shape: single system message, facts ride at its end
mb = OpenAIChatBrain("openai", "https://api.openai.com/v1", "k", "m", 4096)
mb.set_system_prompt("PERSONA")
msgs = mb._build_messages([{"role": "user", "content": "Jay: hi"}], None)
assert msgs[0] == {"role": "system", "content": "PERSONA"}
assert msgs[1] == {"role": "user", "content": "Jay: hi"}
assert mb._build_messages([], "FACTS")[0]["content"] == "PERSONA\n\nFACTS"

# respond() never raises — a dead server maps to the in-character fallback
async def _dead_brain():
    b3 = make_brain(
        "custom", "m", 64, base_url="http://127.0.0.1:9/v1", timeout_seconds=2
    )
    b3.set_system_prompt("P")
    try:
        return await b3.respond([{"role": "user", "content": "Jay: hi"}])
    finally:
        await b3.close()

assert asyncio.run(_dead_brain()) == "can't reach my brain right now, hold on"

# main.build_brain wires config: the ollama brain follows OLLAMA_URL + ROUTER_MODEL
from bot.main import build_brain

bb = build_brain("ollama")
assert bb._base_url == config.OLLAMA_URL.rstrip("/") + "/v1"
assert bb.model == config.ROUTER_MODEL

# 6. Router: verdict parsing is lenient and fails closed
from bot.router import Decision, Router, parse_decision

assert parse_decision("RESPOND") == Decision("respond")
assert parse_decision("respond.") == Decision("respond")
assert parse_decision("RESPOND because it's funny") == Decision("respond")
assert parse_decision("IGNORE") == Decision("ignore")
assert parse_decision("ignore") == Decision("ignore")
assert parse_decision("REACT 😂") == Decision("react", "😂")
assert parse_decision("react: 🔥 extra words") == Decision("react", "🔥")
assert parse_decision("REACT :joy:") == Decision("ignore"), "shortcodes rejected"
assert parse_decision("REACT") == Decision("ignore"), "no emoji -> ignore"
assert parse_decision("") == Decision("ignore")
assert parse_decision("<think>\nhmm\n</think>\nRESPOND") == Decision("ignore"), \
    "thinking-model output fails closed"
assert parse_decision("banana") == Decision("ignore")

# 7. Router fails closed when Ollama is unreachable (dead port)
import asyncio

async def _dead_port_check():
    r = Router("http://127.0.0.1:9", "any-model", timeout_seconds=2, persona_name="Byte")
    try:
        return await r.decide("Jay: hello")
    finally:
        await r.close()

assert asyncio.run(_dead_port_check()) == Decision("ignore")

# 8. Transcript rendering for the router
h2 = ChannelHistory(maxlen=10)
h2.record(5, "Jay", "anyone here", is_bot=False)
h2.record(5, "Byte", "always", is_bot=True)
h2.record(5, "Sarah", "lol", is_bot=False)
assert h2.transcript(5) == "Jay: anyone here\nByte: always\nSarah: lol"
assert h2.transcript(5, limit=2) == "Byte: always\nSarah: lol"

# 9. Unprompted per-channel cooldown
s2 = Safety(user_cooldown=0, global_per_minute=100, unprompted_cooldown=60)
assert s2.check_unprompted(42) is None
s2.record_unprompted(42)
assert s2.check_unprompted(42) == "unprompted cooldown"
assert s2.check_unprompted(43) is None, "cooldown is per-channel"

print("ALL SMOKE TESTS PASSED")
sys.exit(0)
