import asyncio
import secrets
from itsdangerous import BadData, URLSafeTimedSerializer
import os
import uuid
import time
import re
from contextlib import suppress
from pathlib import Path
from threading import BoundedSemaphore, Lock, Thread
import requests
from typing import Optional
from app.core.logging import logger

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DEFAULT_STATIC_AUDIO_DIR = os.path.join(BASE_DIR, "static", "audio")

_links = URLSafeTimedSerializer(os.getenv("AUDIO_LINK_SECRET") or secrets.token_urlsafe(32),
                                salt="audio-playback")


def playback_url(base_url, filename):
    return f"{base_url.rstrip('/')}/static/audio/{filename}?token={_links.dumps(filename)}"


def valid_playback(filename, token):
    try:
        return _links.loads(token, max_age=900) == filename
    except BadData:
        return False


def edge_voice_for(voice_model, lang_code):
    selected = voice_model or os.environ.get("EDGE_TTS_VOICE", "en-US-JennyNeural")
    if len(selected) < 30 and "Neural" in selected:
        return selected
    if lang_code.startswith("hi"):
        return "hi-IN-SwaraNeural"
    if lang_code.startswith("in"):
        return "en-IN-NeerjaNeural"
    return "en-US-JennyNeural"


class AudioService:
    """
    Unified Audio & Speech synthesis service.
    Decoupled from specific TTS vendors (ElevenLabs, gTTS, etc.).
    """

    def __init__(self, static_audio_dir: Optional[str] = None):
        self.static_audio_dir = static_audio_dir or DEFAULT_STATIC_AUDIO_DIR
        os.makedirs(self.static_audio_dir, exist_ok=True)
        self._playback_lock = Lock()
        self._pending_playback = {}
        self._stream_slots = BoundedSemaphore(3)
        self._warm_slots = BoundedSemaphore(2)
        self._prepared_replies = {}

    def warm_reply_audio(self, company_id, quote, lang_code, voice_model):
        """Prepare a short trusted reply while the caller is speaking."""
        voice = edge_voice_for(voice_model, lang_code)
        key = (company_id, quote, voice)
        with self._playback_lock:
            now = time.monotonic()
            self._prepared_replies = {k: v for k, v in self._prepared_replies.items() if v[0] > now}
            if key in self._prepared_replies or len(self._prepared_replies) >= 96 or not self._warm_slots.acquire(False):
                return
            filename = f"speech_{uuid.uuid4().hex}.mp3"
            self._prepared_replies[key] = (now + 900, filename)
            self._pending_playback[filename] = (now + 90, quote, voice)

        def prepare():
            try:
                self.purge_expired()
                for _ in self.stream_playback(filename, warming=True):
                    pass
            except RuntimeError:
                pass  # stream_playback has already logged the failure
            finally:
                with self._playback_lock:
                    if not (Path(self.static_audio_dir) / filename).is_file():
                        self._prepared_replies.pop(key, None)
                self._warm_slots.release()

        try:
            Thread(target=prepare, daemon=True).start()
        except RuntimeError:
            with self._playback_lock:
                self._prepared_replies.pop(key, None)
                self._pending_playback.pop(filename, None)
            self._warm_slots.release()

    def cached_reply_audio(self, company_id, quote, base_url, lang_code, voice_model):
        key = (company_id, quote, edge_voice_for(voice_model, lang_code))
        with self._playback_lock:
            item = self._prepared_replies.get(key)
        if item and item[0] > time.monotonic() and (Path(self.static_audio_dir) / item[1]).is_file():
            return playback_url(base_url, item[1])
        return None

    def queue_playback(self, text, *, base_url, lang_code, voice_model):
        if not text.strip() or len(text) > 8000:
            return None
        now = time.monotonic()
        filename = f"speech_{uuid.uuid4().hex}.mp3"
        voice = edge_voice_for(voice_model, lang_code)
        with self._playback_lock:
            self._pending_playback = {
                name: item for name, item in self._pending_playback.items() if item[0] > now
            }
            if len(self._pending_playback) >= 128:
                return None
            self._pending_playback[filename] = (now + 90, text, voice)
        self.purge_expired()
        return playback_url(base_url, filename)

    def playback_pending(self, filename):
        with self._playback_lock:
            item = self._pending_playback.get(filename)
            return item is not None and item[0] > time.monotonic()

    def stream_playback(self, filename, *, warming=False):
        """Yield audio as the provider produces it and cache complete files for replay."""
        if not warming and not self._stream_slots.acquire(blocking=False):
            return
        started = time.monotonic()
        loop = None
        provider = None
        temporary = None
        sent_audio = False
        try:
            with self._playback_lock:
                pending = self._pending_playback.pop(filename, None)
            if not pending or pending[0] < started:
                return

            import edge_tts

            _, text, voice = pending
            provider = edge_tts.Communicate(text, voice, connect_timeout=3, receive_timeout=5).stream()
            loop = asyncio.new_event_loop()
            target = Path(self.static_audio_dir) / filename
            temporary = target.with_suffix(".part")
            with temporary.open("wb") as output:
                while True:
                    limit = (12 if sent_audio else 5) - (time.monotonic() - started)
                    if limit <= 0:
                        raise TimeoutError
                    try:
                        event = loop.run_until_complete(asyncio.wait_for(anext(provider), timeout=limit))
                    except StopAsyncIteration:
                        break
                    if event["type"] != "audio" or not event["data"]:
                        continue
                    output.write(event["data"])
                    if not sent_audio:
                        logger.info("Voice audio stream started", duration_ms=round((time.monotonic() - started) * 1000),
                                    warming=warming)
                        sent_audio = True
                    yield event["data"]
            if sent_audio:
                os.replace(temporary, target)
        except Exception as exc:
            logger.warning("Voice audio stream interrupted", failure=type(exc).__name__, started_audio=sent_audio)
            if sent_audio:
                raise RuntimeError("Voice audio stream interrupted") from None
        finally:
            if loop is not None:
                try:
                    with suppress(Exception):
                        loop.run_until_complete(provider.aclose())
                finally:
                    loop.close()
            if temporary is not None:
                with suppress(OSError):
                    temporary.unlink(missing_ok=True)
            if not warming:
                self._stream_slots.release()

    def purge_expired(self):
        """Only prune Voxaide playback files older than their signed link and grace period."""
        cutoff = time.time() - 1800
        for entry in Path(self.static_audio_dir).glob("speech_*"):
            if not re.fullmatch(r"speech_[0-9a-f]{32}\.(mp3|part)", entry.name):
                continue
            try:
                if not entry.is_symlink() and entry.is_file() and entry.stat().st_mtime < cutoff:
                    entry.unlink()
            except OSError:
                logger.warning("Expired playback file could not be removed")

    def synthesize_to_file(
        self,
        text: str,
        lang_code: str = "en",
        filename: Optional[str] = None,
        voice_model: Optional[str] = None,
        provider: Optional[str] = None,
        elevenlabs_api_key: Optional[str] = None,
        elevenlabs_voice_id: Optional[str] = None,
        *,
        interactive_voice: bool = False,
    ) -> Optional[str]:
        """
        Synthesizes text into an MP3 file using ElevenLabs (voice cloning) or Edge-TTS (zero-cost).
        """
        if not text or not text.strip():
            return None

        self.purge_expired()
        clean_filename = filename or f"speech_{uuid.uuid4().hex}.mp3"
        filepath = os.path.join(self.static_audio_dir, clean_filename)

        # 1. ElevenLabs Voice Cloning (if provider is elevenlabs, or custom keys passed, or env set)
        is_elevenlabs_requested = (provider == "elevenlabs") or bool(elevenlabs_voice_id)
        elevenlabs_key = elevenlabs_api_key or os.environ.get("ELEVENLABS_API_KEY")
        target_voice_id = elevenlabs_voice_id or (voice_model if is_elevenlabs_requested else None) or os.environ.get("ELEVENLABS_VOICE_ID")

        if is_elevenlabs_requested and elevenlabs_key and target_voice_id:
            try:
                url = f"https://api.elevenlabs.io/v1/text-to-speech/{target_voice_id}"
                headers = {
                    "xi-api-key": elevenlabs_key,
                    "Content-Type": "application/json",
                    "accept": "audio/mpeg"
                }
                payload = {
                    "text": text,
                    "model_id": "eleven_multilingual_v2",
                    "voice_settings": {"stability": 0.5, "similarity_boost": 0.75}
                }
                response = requests.post(url, json=payload, headers=headers, timeout=12)
                if response.status_code == 200:
                    with open(filepath, "wb") as f:
                        f.write(response.content)
                    return filepath
                else:
                    logger.warning("ElevenLabs API returned non-200", status_code=response.status_code, body=response.text[:200])
            except Exception as e:
                logger.warning("ElevenLabs synthesis failed, trying Edge-TTS fallback", error=str(e))

        # 2. High-quality zero-cost Microsoft Edge Neural TTS
        try:
            import edge_tts
            edge_voice = edge_voice_for(voice_model, lang_code)

            async def run_edge_tts():
                communicate = edge_tts.Communicate(text, edge_voice)
                await asyncio.wait_for(communicate.save(filepath), timeout=5 if interactive_voice else 15)

            asyncio.run(run_edge_tts())
            if os.path.exists(filepath) and os.path.getsize(filepath) > 0:
                return filepath
        except Exception as edge_err:
            logger.warning("Edge-TTS synthesis unavailable", failure=type(edge_err).__name__)

        if interactive_voice:
            return None

        # 3. Secondary fallback to gTTS
        try:
            from gtts import gTTS
            tts = gTTS(text=text, lang=lang_code, timeout=10)
            tts.save(filepath)
            return filepath
        except Exception as e:
            logger.warning("gTTS synthesis unavailable or failed", error=str(e))

        return None

    def synthesize_speech_url(
        self,
        text: str,
        base_url: str = "",
        lang_code: str = "en",
        voice_model: Optional[str] = None,
        provider: Optional[str] = None,
        elevenlabs_api_key: Optional[str] = None,
        elevenlabs_voice_id: Optional[str] = None,
        *,
        interactive_voice: bool = False,
    ) -> Optional[str]:
        """Synthesizes speech and returns a public URL for TwiML or web audio playback."""
        filepath = self.synthesize_to_file(
            text=text,
            lang_code=lang_code,
            voice_model=voice_model,
            provider=provider,
            elevenlabs_api_key=elevenlabs_api_key,
            elevenlabs_voice_id=elevenlabs_voice_id,
            interactive_voice=interactive_voice,
        )
        if not filepath:
            return None

        filename = os.path.basename(filepath)
        clean_base = base_url.rstrip("/") if base_url else ""
        return playback_url(clean_base, filename)

    def generate_preview(
        self,
        text: str,
        voice_model: str,
        provider: str = "edge-tts",
        elevenlabs_api_key: Optional[str] = None,
        base_url: str = ""
    ) -> Optional[str]:
        """Generates a short voice preview sample URL."""
        preview_sample = text or f"Hello! I am speaking with the {voice_model} voice model on VoxAide."
        return self.synthesize_speech_url(
            text=preview_sample,
            base_url=base_url,
            voice_model=voice_model,
            provider=provider,
            elevenlabs_api_key=elevenlabs_api_key,
            elevenlabs_voice_id=voice_model if provider == "elevenlabs" else None
        )

# Global audio service
audio_service = AudioService()
