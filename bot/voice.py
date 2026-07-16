"""Voice: text-to-speech played into Discord voice channels.

Pluggable engines, chosen per persona by the `voice:` frontmatter value:

  voice: en-US-AnaNeural   -> EdgeEngine (default; any edge-tts voice name,
                              tunable with voice_rate / voice_pitch)
  voice: chatterbox        -> ChatterboxEngine (local cloning on the GPU;
                              voice_ref = reference audio to clone, optional)
  voice: gptsovits         -> GptSovitsEngine (HTTP to a locally running
                              GPT-SoVITS api_v2 server; voice_ref +
                              voice_ref_text required, voice_url optional)

Text stays the canonical output — speech is a mirror of what she typed.
Utterances queue per guild so overlapping replies never fight over the
voice client. Fail-open to silence: TTS or playback errors are logged and
the text reply stands on its own.
"""

import asyncio
import logging
import os
import re
import tempfile
from dataclasses import dataclass

import aiohttp
import discord
import edge_tts

log = logging.getLogger(__name__)

_CODE_BLOCK = re.compile(r"```.*?```", re.DOTALL)
_URL = re.compile(r"https?://\S+")
_CUSTOM_EMOJI = re.compile(r"<a?:(\w+):\d+>")
_UNICODE_EMOJI = re.compile("[\U0001f000-\U0001fbff☀-➿️]")
_MARKDOWN = re.compile(r"[*_~`#|>]+")

MAX_SPEECH_CHARS = 500


def speechify(text: str) -> str:
    """Turn a chat message into something that sounds sane read aloud."""
    text = _CODE_BLOCK.sub(" code block ", text)
    text = _URL.sub("link", text)
    text = _CUSTOM_EMOJI.sub(r"\1", text)
    text = _UNICODE_EMOJI.sub("", text)
    text = _MARKDOWN.sub("", text)
    text = " ".join(text.split())
    if len(text) > MAX_SPEECH_CHARS:
        text = text[:MAX_SPEECH_CHARS].rsplit(" ", 1)[0] + "..."
    return text.strip()


def has_speech(text: str) -> bool:
    """TTS chokes on punctuation-only input ('...', '—', stripped-emoji husks)."""
    return any(c.isalnum() for c in text)


def _norm(value: str | None, default: str) -> str:
    """edge-tts requires signed values ('+10%', '-20Hz'); tolerate '10%'."""
    if not value:
        return default
    value = value.strip()
    if value[0] not in "+-":
        value = "+" + value
    return value


@dataclass
class VoiceSpec:
    """A persona's complete voice configuration (see module docstring)."""

    voice: str
    rate: str | None = None      # edge only
    pitch: str | None = None     # edge only
    ref: str | None = None       # reference audio (chatterbox, gptsovits)
    ref_text: str | None = None  # transcript of the reference (gptsovits)
    url: str | None = None       # gptsovits server URL


class EdgeEngine:
    suffix = ".mp3"

    def __init__(self, voice: str, rate: str | None, pitch: str | None):
        self.voice = voice
        self.rate = _norm(rate, "+0%")
        self.pitch = _norm(pitch, "+0Hz")

    async def synthesize(self, text: str, path: str) -> None:
        await edge_tts.Communicate(
            text, voice=self.voice, rate=self.rate, pitch=self.pitch
        ).save(path)


class ChatterboxEngine:
    """Local voice cloning (chatterbox-tts). Lazy-loads the model onto the
    GPU on first use (~30s); no ref audio means its built-in default voice."""

    suffix = ".wav"

    def __init__(self, ref: str | None):
        self._ref = ref
        self._model = None
        self._lock = asyncio.Lock()  # one GPU synthesis at a time

    async def synthesize(self, text: str, path: str) -> None:
        async with self._lock:
            await asyncio.to_thread(self._generate, text, path)

    def _generate(self, text: str, path: str) -> None:
        if self._model is None:
            import torch
            from chatterbox.tts import ChatterboxTTS

            device = "cuda" if torch.cuda.is_available() else "cpu"
            log.info("loading chatterbox model on %s (first use, ~30s)...", device)
            self._model = ChatterboxTTS.from_pretrained(device=device)
            log.info("chatterbox ready")
        # soundfile, not torchaudio.save — the latter needs torchcodec on
        # torch >= 2.9, and soundfile ships with chatterbox anyway.
        import soundfile as sf

        kwargs = {"audio_prompt_path": self._ref} if self._ref else {}
        wav = self._model.generate(text, **kwargs)
        sf.write(path, wav.squeeze(0).cpu().numpy(), self._model.sr)

    async def close(self) -> None:
        self._model = None  # release; GPU memory frees on gc


class GptSovitsEngine:
    """Client for a locally running GPT-SoVITS api_v2 server (user-installed
    separately; see SETUP.md). voice_ref is a path the SERVER can read."""

    suffix = ".wav"

    def __init__(self, url: str | None, ref: str | None, ref_text: str | None):
        self._url = (url or "http://127.0.0.1:9880").rstrip("/")
        self._ref = ref
        self._ref_text = ref_text
        self._session: aiohttp.ClientSession | None = None

    async def healthcheck(self) -> bool:
        """Is the api_v2 server answering? (Engines without this method are
        assumed always-available.)"""
        if self._session is None:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=60)
            )
        try:
            async with self._session.get(
                self._url + "/docs", timeout=aiohttp.ClientTimeout(total=3)
            ) as resp:
                return resp.status == 200
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return False

    async def synthesize(self, text: str, path: str) -> None:
        if self._session is None:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=60)
            )
        payload = {
            "text": text,
            "text_lang": "en",
            "ref_audio_path": self._ref or "",
            "prompt_text": self._ref_text or "",
            "prompt_lang": "en",
            "media_type": "wav",
        }
        async with self._session.post(self._url + "/tts", json=payload) as resp:
            if resp.status != 200:
                # Surface the server's explanation, not just the status code
                detail = (await resp.text())[:300]
                raise RuntimeError(f"gptsovits returned {resp.status}: {detail}")
            data = await resp.read()
        with open(path, "wb") as f:
            f.write(data)

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None


def make_engine(spec: VoiceSpec):
    selector = spec.voice.strip().lower()
    if selector == "chatterbox":
        return ChatterboxEngine(spec.ref)
    if selector == "gptsovits":
        return GptSovitsEngine(spec.url, spec.ref, spec.ref_text)
    return EdgeEngine(spec.voice, spec.rate, spec.pitch)


class VoiceBox:
    def __init__(self, spec: VoiceSpec):
        self.spec = spec
        self.engine = make_engine(spec)
        self._queues: dict[int, asyncio.Queue[str]] = {}
        self._workers: dict[int, asyncio.Task] = {}

    async def set_voice(self, spec: VoiceSpec) -> None:
        old = self.engine
        self.spec = spec
        self.engine = make_engine(spec)
        close = getattr(old, "close", None)
        if close is not None:
            await close()

    async def say(self, voice_client: discord.VoiceClient, text: str) -> None:
        """Queue an utterance for the guild's voice channel (non-blocking)."""
        text = speechify(text)
        if not has_speech(text):
            return  # nothing speakable survived cleanup — skip silently
        gid = voice_client.guild.id
        if gid not in self._queues:
            self._queues[gid] = asyncio.Queue()
        self._queues[gid].put_nowait(text)
        worker = self._workers.get(gid)
        if worker is None or worker.done():
            self._workers[gid] = asyncio.create_task(
                self._speak_loop(voice_client, gid)
            )

    async def _speak_loop(self, vc: discord.VoiceClient, gid: int) -> None:
        queue = self._queues[gid]
        while not queue.empty():
            text = queue.get_nowait()
            if not vc.is_connected():
                break  # she left the channel; drop the rest
            try:
                await self._play_one(vc, text)
            except Exception:
                log.exception("tts playback failed (text reply already sent)")

    async def _play_one(self, vc: discord.VoiceClient, text: str) -> None:
        fd, path = tempfile.mkstemp(suffix=self.engine.suffix)
        os.close(fd)
        try:
            await self.engine.synthesize(text, path)
            done = asyncio.Event()
            loop = asyncio.get_running_loop()

            def _after(err: Exception | None) -> None:
                # runs in discord.py's audio thread — hop back to the loop
                if err:
                    log.error("voice playback error: %s", err)
                loop.call_soon_threadsafe(done.set)

            vc.play(discord.FFmpegPCMAudio(path), after=_after)
            await done.wait()
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    async def close(self) -> None:
        for task in self._workers.values():
            task.cancel()
        close = getattr(self.engine, "close", None)
        if close is not None:
            await close()
