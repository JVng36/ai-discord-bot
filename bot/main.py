"""aiDiscorder: an AI VTuber that lives in Discord.

Run from the project root:  python -m bot.main [--debug] [--persona NAME]
Per-run flags beat shell env vars, which beat .env, which beat built-in
defaults. Use .env for durable settings, flags for one-off sessions.
"""

import argparse
import asyncio
import logging
import os
import re
import shutil
import sys
from pathlib import Path

import discord

from bot import config
from bot.brain import Brain, make_brain
from bot.extractor import Extractor
from bot.facts import FactStore
from bot.memory import ChannelHistory
from bot.persona import Persona, load_persona
from bot.router import Router
from bot.safety import Safety
from bot.voice import VoiceBox, VoiceSpec

log = logging.getLogger("aidiscorder")

MAX_DISCORD_MESSAGE = 2000


def voice_spec(persona: Persona) -> VoiceSpec:
    """A persona's voice config with defaults and ref paths resolved."""
    ref = persona.voice_ref
    if ref and not Path(ref).is_absolute():
        ref = str(config.ROOT / ref)
    return VoiceSpec(
        voice=persona.voice or config.DEFAULT_VOICE,
        rate=persona.voice_rate,
        pitch=persona.voice_pitch,
        ref=ref,
        ref_text=persona.voice_ref_text,
        url=persona.voice_url,
    )


def build_brain(provider: str, model: str = "") -> Brain:
    """Construct a brain, wiring config defaults for the chosen provider.

    BRAIN_MODEL/BRAIN_BASE_URL/BRAIN_API_KEY from .env belong to the
    CONFIGURED provider (plus "custom", which always needs them) — a runtime
    !model swap to a different preset must not inherit them, or a model name
    from one provider gets sent to another.
    """
    overrides = provider in (config.BRAIN_PROVIDER, "custom")
    return make_brain(
        provider,
        model or (config.BRAIN_MODEL if overrides else ""),
        config.MAX_RESPONSE_TOKENS,
        ollama_url=config.OLLAMA_URL,
        ollama_model=config.ROUTER_MODEL,
        base_url=config.BRAIN_BASE_URL if overrides else "",
        api_key=config.BRAIN_API_KEY if overrides else "",
        timeout_seconds=config.BRAIN_TIMEOUT_SECONDS,
    )


def chunk_text(text: str, limit: int = MAX_DISCORD_MESSAGE) -> list[str]:
    """Split text into Discord-sized chunks, preferring newline/space breaks."""
    chunks = []
    while len(text) > limit:
        split = text.rfind("\n", 0, limit)
        if split < limit // 2:
            split = text.rfind(" ", 0, limit)
        if split < limit // 2:
            split = limit
        chunks.append(text[:split])
        text = text[split:].lstrip()
    if text:
        chunks.append(text)
    return chunks


class VtuberClient(discord.Client):
    def __init__(
        self,
        persona: Persona,
        brain: Brain,
        history: ChannelHistory,
        safety: Safety,
        router: Router | None,
        facts: FactStore | None,
        extractor: Extractor | None,
        voicebox: VoiceBox | None,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.persona = persona
        self.persona_path = config.PERSONA_PATH  # tracks runtime !persona swaps
        self.brain = brain
        self.history = history
        self.safety = safety
        self.router = router
        self.facts = facts
        self.extractor = extractor
        self.voicebox = voicebox
        self._bg_tasks: set[asyncio.Task] = set()

    async def setup_hook(self):
        await self.warn_if_voice_backend_down()

    async def warn_if_voice_backend_down(self, channel=None) -> None:
        """If the active voice engine has a server dependency, verify it and
        surface a warning (log always; Discord channel when given)."""
        if self.voicebox is None:
            return
        check = getattr(self.voicebox.engine, "healthcheck", None)
        if check is None:
            return  # engine has no external dependency
        if await check():
            log.info("voice backend reachable (%s)", self.voicebox.spec.voice)
            return
        warning = (
            f"voice backend for '{self.voicebox.spec.voice}' is not responding "
            "— she'll be silent in voice channels until it's up. "
            "Start it with tools\\start-sovits.ps1 (text replies unaffected)."
        )
        log.warning(warning)
        if channel is not None:
            await channel.send(f"heads up: {warning}")

    async def close(self):
        if self.router is not None:
            await self.router.close()
        if self.extractor is not None:
            await self.extractor.close()
        if self.facts is not None:
            self.facts.close()
        if self.voicebox is not None:
            await self.voicebox.close()
        await self.brain.close()
        await super().close()

    async def on_ready(self):
        log.info(
            "Logged in as %s (id=%s) in %d guild(s)",
            self.user, self.user.id, len(self.guilds),
        )

    def is_hard_trigger(self, message: discord.Message) -> bool:
        if isinstance(message.channel, discord.DMChannel):
            return True
        if self.user in message.mentions:
            return True
        ref = message.reference.resolved if message.reference else None
        if isinstance(ref, discord.Message) and ref.author == self.user:
            return True
        if config.RESPOND_TO_NAME and self.persona.name.lower() in message.content.lower():
            return True
        return False

    async def handle_owner_command(self, message: discord.Message) -> bool:
        parts = message.content.strip().split()
        cmd = parts[0].lower()
        if cmd == "!sleep":
            self.safety.asleep = True
            await message.channel.send("going quiet. (!wake to bring me back)")
        elif cmd == "!wake":
            self.safety.asleep = False
            await message.channel.send("i'm back")
        elif cmd == "!status":
            state = "asleep" if self.safety.asleep else "awake"
            memory = ""
            if self.facts is not None:
                total, people = self.facts.stats()
                memory = f", memory: {total} facts on {people} people"
            await message.channel.send(
                f"{self.persona.name} ({self.persona_path.name}): {state}, "
                f"brain={self.brain.label}{memory}"
            )
        elif cmd == "!persona":
            await self.switch_persona(message, parts[1:])
        elif cmd == "!model":
            await self.switch_model(message, parts[1:])
        elif cmd == "!facts":
            await self.show_facts(message)
        elif cmd == "!forget":
            await self.forget(message, parts[1:])
        elif cmd == "!join":
            await self.join_voice(message)
        elif cmd == "!leave":
            await self.leave_voice(message)
        else:
            return False
        return True

    async def join_voice(self, message: discord.Message) -> None:
        if self.voicebox is None:
            await message.channel.send(
                "voice is disabled (need ffmpeg on PATH and VOICE_ENABLED=true)"
            )
            return
        if message.guild is None:
            await message.channel.send("voice only works in a server")
            return
        state = message.author.voice
        if state is None or state.channel is None:
            await message.channel.send("join a voice channel first, then !join")
            return
        try:
            if message.guild.voice_client is not None:
                await message.guild.voice_client.move_to(state.channel)
            else:
                await state.channel.connect()
        except (discord.ClientException, RuntimeError) as e:
            await message.channel.send(f"couldn't join: {e}")
            return
        await message.channel.send(
            f"in {state.channel.name} — i'll read my replies out loud. !leave to kick me out"
        )

    async def leave_voice(self, message: discord.Message) -> None:
        vc = message.guild.voice_client if message.guild else None
        if vc is None:
            await message.channel.send("not in a voice channel")
            return
        await vc.disconnect(force=False)
        await message.channel.send("left the voice channel")

    async def show_facts(self, message: discord.Message) -> None:
        if self.facts is None:
            await message.channel.send("memory is disabled")
            return
        if message.mentions:
            target = message.mentions[0]
            rows = self.facts.list_for(target.id)
            if not rows:
                await message.channel.send(f"nothing on {target.display_name}")
                return
            lines = "\n".join(f"`{fid}` {fact}  ({ts})" for fid, fact, ts in rows)
            for chunk in chunk_text(
                f"what i know about {target.display_name}:\n{lines}"
            ):
                await message.channel.send(chunk)
        else:
            total, people = self.facts.stats()
            await message.channel.send(
                f"remembering {total} things about {people} people "
                f"(!facts @user to inspect, !forget to delete)"
            )

    async def forget(self, message: discord.Message, args: list[str]) -> None:
        if self.facts is None:
            await message.channel.send("memory is disabled")
        elif message.mentions:
            target = message.mentions[0]
            n = self.facts.forget_user(target.id)
            await message.channel.send(
                f"forgot {n} thing(s) about {target.display_name}"
            )
        elif args and args[0].isdigit():
            ok = self.facts.forget_fact(int(args[0]))
            await message.channel.send(
                "forgotten" if ok else "no fact with that id"
            )
        else:
            await message.channel.send("usage: !forget @user, or !forget <fact id>")

    async def switch_persona(self, message: discord.Message, args: list[str]) -> None:
        if not args:
            available = ", ".join(
                sorted(p.stem for p in config.PERSONA_DIR.glob("*.md"))
            )
            await message.channel.send(
                f"active: {self.persona.name} ({self.persona_path.stem}). "
                f"available: {available}. switch with !persona <name>"
            )
            return

        stem = args[0].lower()
        if not re.fullmatch(r"[\w-]+", stem):
            await message.channel.send(
                "persona names are letters/digits/underscore/hyphen only"
            )
            return
        target = config.PERSONA_DIR / f"{stem}.md"
        if not target.exists():
            await message.channel.send(
                f"no {target.name} in persona/ — !persona lists what's available"
            )
            return
        try:
            persona = load_persona(target)
        except ValueError as e:
            await message.channel.send(f"can't load {target.name}: {e}")
            return

        self.persona = persona
        self.persona_path = target
        self.brain.set_system_prompt(persona.system_prompt)
        if self.router is not None:
            self.router.set_persona(persona.name, persona.router_instincts)
        if self.extractor is not None:
            self.extractor.set_persona_name(persona.name)
        if self.voicebox is not None:
            await self.voicebox.set_voice(voice_spec(persona))
        # Old assistant turns carry the previous character's voice; the model
        # imitates its own prior turns, so a clean slate prevents style bleed.
        self.history.clear()
        log.info("switched persona to %r (%s)", persona.name, target.name)
        await message.channel.send(
            f"{persona.name} online. (chat memory cleared; a restart boots "
            f"PERSONA={config.PERSONA} from .env)"
        )
        await self.warn_if_voice_backend_down(message.channel)

    async def switch_model(self, message: discord.Message, args: list[str]) -> None:
        """!model [provider [model]] — inspect or hot-swap the brain.

        Unlike !persona, history is NOT cleared: same character, and keeping
        the conversation makes providers directly comparable mid-chat.
        """
        if not args:
            await message.channel.send(
                f"brain: {self.brain.label}. providers: anthropic, openai, "
                f"grok, gemini, ollama, custom — swap with !model <provider> [model]"
            )
            return
        try:
            brain = build_brain(args[0].lower(), args[1] if len(args) > 1 else "")
        except ValueError as e:
            await message.channel.send(f"can't switch: {e}")
            return
        brain.set_system_prompt(self.persona.system_prompt)
        old, self.brain = self.brain, brain
        await old.close()
        log.info("brain swapped to %s", brain.label)
        await message.channel.send(
            f"brain swapped to {brain.label} (a restart reverts to "
            f"BRAIN_PROVIDER={config.BRAIN_PROVIDER} from .env)"
        )

    async def on_message(self, message: discord.Message):
        if message.author == self.user:
            # Record our own messages (fires for every message we send).
            self.history.record(
                message.channel.id, self.persona.name, message.content, is_bot=True
            )
            return
        if message.author.bot:
            return  # never talk to other bots (loop protection)

        if message.author.id == config.OWNER_ID and message.content.startswith("!"):
            if await self.handle_owner_command(message):
                return

        self.history.record(
            message.channel.id,
            message.author.display_name,
            message.clean_content,
            is_bot=False,
            author_id=message.author.id,
        )

        if self.is_hard_trigger(message):
            await self.respond_to(message)
            return

        # Unprompted path: the local router decides whether to jump in.
        if self.router is None:
            return
        decision = await self.router.decide(
            self.history.transcript(
                message.channel.id, limit=config.ROUTER_CONTEXT_MESSAGES
            )
        )
        if decision.action == "respond":
            await self.respond_to(message, unprompted=True)
        elif decision.action == "react" and decision.emoji and not self.safety.asleep:
            # Models sometimes emit multi-emoji runs ("🌌✨"); Discord accepts
            # one — retry with the first codepoint before giving up silently.
            for emoji in (decision.emoji, decision.emoji[0]):
                try:
                    await message.add_reaction(emoji)
                    break
                except discord.HTTPException:
                    continue  # bad emoji or missing Add Reactions permission

    async def respond_to(self, message: discord.Message, *, unprompted: bool = False) -> None:
        reason = self.safety.check(message.author.id)
        if reason is None and unprompted:
            reason = self.safety.check_unprompted(message.channel.id)
        if reason:
            log.info("suppressed response to %s: %s", message.author, reason)
            return

        async with message.channel.typing():
            reply = await self.brain.respond(
                self.history.to_api_messages(message.channel.id),
                self._facts_block(message.channel.id),
            )

        self.safety.record_response(message.author.id)
        if unprompted:
            self.safety.record_unprompted(message.channel.id)
        for i, chunk in enumerate(chunk_text(reply)):
            if i == 0 and not isinstance(message.channel, discord.DMChannel):
                await message.reply(chunk, mention_author=False)
            else:
                await message.channel.send(chunk)

        # If she's sitting in this guild's voice channel, speak the reply too
        # (say() just enqueues — playback happens in a per-guild worker).
        if (
            self.voicebox is not None
            and message.guild is not None
            and message.guild.voice_client is not None
            and message.guild.voice_client.is_connected()
        ):
            await self.voicebox.say(message.guild.voice_client, reply)

        # Learn in the background — never blocks or breaks the reply path.
        if self.extractor is not None and self.facts is not None:
            task = asyncio.create_task(self._remember(message.channel.id))
            self._bg_tasks.add(task)
            task.add_done_callback(self._bg_tasks.discard)

    def _facts_block(self, channel_id: int) -> str | None:
        """Render stored facts about the people currently in this channel."""
        if self.facts is None:
            return None
        participants = self.history.participants(channel_id)
        if not participants:
            return None
        rows = self.facts.facts_for([uid for uid, _ in participants.values()])
        if not rows:
            return None
        lines = "\n".join(f"- {name}: {fact}" for name, fact in rows)
        return (
            "Long-term memory — things you remember about people in this "
            f"conversation from past interactions:\n{lines}\n"
            "Weave these in naturally when relevant; never recite the list."
        )

    async def _remember(self, channel_id: int) -> None:
        """Background fact extraction after an exchange (fail-closed)."""
        try:
            extracted = await self.extractor.extract(
                self.history.transcript(
                    channel_id, limit=config.EXTRACT_CONTEXT_MESSAGES
                )
            )
            if not extracted:
                return
            participants = self.history.participants(channel_id)
            for name, fact in extracted:
                match = participants.get(name.lower())
                if match is None:
                    continue  # extractor invented or mangled a name — drop it
                user_id, display = match
                if self.facts.add(user_id, display, fact):
                    log.info("remembered about %s: %s", display, fact)
        except Exception:
            log.exception("fact extraction failed")


def run():
    parser = argparse.ArgumentParser(
        prog="python -m bot.main", description="aiDiscorder Discord bot"
    )
    parser.add_argument(
        "--debug", action="store_true",
        help="verbose logging for this run, incl. router IGNORE verdicts "
             "(overrides LOG_LEVEL)",
    )
    parser.add_argument(
        "--persona", metavar="NAME",
        help="boot persona/<NAME>.md for this run (overrides PERSONA in .env)",
    )
    parser.add_argument(
        "--brain", metavar="PROVIDER[:MODEL]",
        help="brain for this run, e.g. --brain ollama or --brain openai:gpt-5-mini "
             "(overrides BRAIN_PROVIDER/BRAIN_MODEL in .env)",
    )
    args = parser.parse_args()

    if args.persona:
        config.PERSONA = args.persona
        config.PERSONA_PATH = config.PERSONA_DIR / f"{args.persona}.md"
    if args.brain:
        provider, _, model = args.brain.partition(":")
        if model:
            config.BRAIN_MODEL = model
        elif provider.lower() != config.BRAIN_PROVIDER.lower():
            config.BRAIN_MODEL = ""  # a leftover BRAIN_MODEL names the .env provider's model
        config.BRAIN_PROVIDER = provider.lower()

    level = "DEBUG" if args.debug else config.LOG_LEVEL
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    if not config.DISCORD_TOKEN:
        log.error("DISCORD_TOKEN missing — copy .env.example to .env and fill it in.")
        sys.exit(1)
    if not config.PERSONA_PATH.exists():
        log.error(
            "persona file missing: %s (PERSONA=%s in .env selects "
            "persona/<PERSONA>.md)", config.PERSONA_PATH, config.PERSONA,
        )
        sys.exit(1)
    if config.BRAIN_PROVIDER == "anthropic" and not os.environ.get("ANTHROPIC_API_KEY"):
        log.warning(
            "ANTHROPIC_API_KEY not set — the brain will fail unless another "
            "Anthropic credential source is configured."
        )
    # (Other providers fail fast below: make_brain raises if their key is missing.)

    intents = discord.Intents.default()
    intents.message_content = True

    try:
        persona = load_persona(config.PERSONA_PATH)
    except ValueError as e:
        log.error("invalid persona: %s", e)
        sys.exit(1)
    log.info("loaded persona %r from %s", persona.name, config.PERSONA_PATH.name)

    router = None
    if config.ROUTER_ENABLED:
        router = Router(
            config.OLLAMA_URL,
            config.ROUTER_MODEL,
            config.ROUTER_TIMEOUT_SECONDS,
            persona.name,
            persona.router_instincts,
        )
        log.info("router enabled: %s via %s", config.ROUTER_MODEL, config.OLLAMA_URL)
    else:
        log.info("router disabled — mention-only gating (Phase 1 behavior)")

    facts = extractor = None
    if config.MEMORY_ENABLED:
        facts = FactStore(config.FACTS_DB_PATH, config.MAX_FACTS_PER_USER)
        extractor = Extractor(
            config.OLLAMA_URL,
            config.ROUTER_MODEL,
            config.EXTRACT_TIMEOUT_SECONDS,
            persona.name,
        )
        total, people = facts.stats()
        log.info(
            "memory enabled: %s (%d facts on %d people)",
            config.FACTS_DB_PATH.name, total, people,
        )
    else:
        log.info("memory disabled — no long-term facts")

    voicebox = None
    if config.VOICE_ENABLED:
        if shutil.which("ffmpeg") is None:
            log.warning("voice disabled — ffmpeg not found on PATH")
        else:
            voicebox = VoiceBox(voice_spec(persona))
            log.info(
                "voice enabled: %s (!join in a server to use)", voicebox.spec.voice
            )
    else:
        log.info("voice disabled via VOICE_ENABLED")

    try:
        brain = build_brain(config.BRAIN_PROVIDER)
    except ValueError as e:
        log.error("brain config: %s", e)
        sys.exit(1)
    brain.set_system_prompt(persona.system_prompt)
    log.info("brain: %s", brain.label)

    client = VtuberClient(
        persona=persona,
        brain=brain,
        history=ChannelHistory(config.HISTORY_LENGTH),
        safety=Safety(
            config.USER_COOLDOWN_SECONDS,
            config.GLOBAL_RESPONSES_PER_MINUTE,
            config.UNPROMPTED_COOLDOWN_SECONDS,
        ),
        router=router,
        facts=facts,
        extractor=extractor,
        voicebox=voicebox,
        intents=intents,
    )

    try:
        client.run(config.DISCORD_TOKEN, log_handler=None)
    except discord.PrivilegedIntentsRequired:
        log.error(
            "Enable the 'Message Content Intent' for this bot in the Discord "
            "Developer Portal (Bot tab), then rerun."
        )
        sys.exit(1)


if __name__ == "__main__":
    run()
