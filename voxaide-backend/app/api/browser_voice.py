"""Authenticated, bounded microphone upload and progressive voice responses."""
import io
import json
import re
import wave
from itertools import islice
from threading import BoundedSemaphore
from time import monotonic

from firebase_admin import auth
from flask import g, request
from flask_sock import Sock
from simple_websocket import ConnectionClosed

from app.api import chat
from app.core.monitoring import limited
from app.core.logging import logger
from app.providers.gemini_http import ProviderError
from app.providers.live_transcription import open_live_transcription
from app.providers.transcription import SpeechUnavailable, transcribe_with_facts
from app.services.company_service import company_service
from app.services.knowledge_service import knowledge_service
from app.services.voice_booking import parse_booking_slot, spoken_booking_review
from app.services.voice_facts import exclusion_facts, price_facts, match_price_fact


def install_browser_voice(app, origins):
    # Leave capacity for REST requests in the current eight-thread deployment.
    slots = BoundedSemaphore(3)
    app.config["SOCK_SERVER_OPTIONS"] = {"max_message_size": 65536, "ping_interval": 25}
    sock = Sock(app)

    def workspace_chunks(company_id, *, recover=False):
        try:
            if recover:
                return knowledge_service.compact_voice_evidence(company_id)
            return knowledge_service.vector_store.small_workspace_chunks(company_id) or ()
        except Exception as error:
            logger.warning("Could not prepare voice price facts", failure=type(error).__name__)
            return ()

    @sock.route("/api/agent/companies/<company_id>/voice/stream")
    def voice(socket, company_id):
        def send(kind, **data):
            socket.send(json.dumps({"type": kind, **data}))

        origin = request.headers.get("Origin", "")
        allowed = (bool(re.fullmatch(r"http://(?:127\.0\.0\.1|localhost)(?::\d+)?", origin))
                   if origins == "*" else any(rule.fullmatch(origin) for rule in origins))
        if not allowed or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", company_id):
            return
        if not slots.acquire(blocking=False):
            send("error", error="Voice is busy. Please try again shortly.")
            return
        live = None
        try:
            raw = socket.receive(timeout=5)
            try:
                hello = json.loads(raw) if isinstance(raw, str) else None
                if not isinstance(hello, dict) or not isinstance(hello.get("token"), str):
                    raise ValueError
                user = auth.verify_id_token(hello["token"], check_revoked=True)
                if not isinstance(user.get("uid"), str) or not user["uid"]:
                    raise ValueError
            except Exception:
                send("error", error="Sign in to use voice.")
                return
            membership = company_service.membership(user["uid"], company_id)
            if not membership or membership.get("role") not in ("owner", "admin", "agent"):
                send("error", error="Voice is unavailable for this workspace.")
                return
            g.user = {"uid": user["uid"]}
            g.company_role = membership["role"]
            if limited("chat", 60):
                send("error", error="Too many requests. Try again shortly.")
                return
            thread_id = hello.get("conversation_id")
            if thread_id is not None and not chat.owned_thread(company_id, thread_id):
                send("error", error="Conversation unavailable.")
                return
            rate = hello.get("rate")
            if type(rate) is not int or not 8000 <= rate <= 48000:
                send("error", error="Unsupported microphone sample rate.")
                return
            agent_id = hello.get("agent_id")
            selected = None
            if agent_id is not None:
                try:
                    selected = chat.selected_chat_agent(company_id, agent_id)
                except chat.InvalidTurn as error:
                    send("error", error=str(error))
                    return
            send("ready")
            live = open_live_transcription(rate)
            voice_model = None
            if not app.config["TESTING"]:
                try:
                    voice_model = (selected or company_service.get_agent(company_id)).voice_model
                    chunks = workspace_chunks(company_id)
                    candidates = price_facts(chunks) if thread_id is None else exclusion_facts(chunks)
                    for item in islice(candidates, 2):
                        quote = item["quote"]
                        language = "hi" if re.search(r"[\u0900-\u097f]", quote) else "en"
                        chat.audio_service.warm_reply_audio(company_id, quote, language, voice_model)
                except Exception as error:
                    logger.warning("Could not prepare reply audio", failure=type(error).__name__)
            pcm = bytearray()
            last_preview = ""
            warmed_booking = False
            deadline = monotonic() + 92
            while monotonic() < deadline:
                frame = socket.receive(timeout=min(8, max(0, deadline - monotonic())))
                if frame == "end":
                    break
                if (not isinstance(frame, bytes) or not frame or len(frame) % 2
                        or len(pcm) + len(frame) > rate * 2 * 90):
                    send("error", error="Recording interrupted or too long.")
                    return
                pcm.extend(frame)
                if live:
                    live.offer(frame)
                    if live.preview and live.preview != last_preview:
                        last_preview = live.preview
                        send("partial_transcript", text=last_preview)
                        if voice_model and not warmed_booking and (slot := parse_booking_slot(last_preview)):
                            warmed_booking = True
                            chat.audio_service.warm_reply_audio(
                                company_id, spoken_booking_review(slot[0]), "en", voice_model,
                            )
            else:
                send("error", error="Recording timed out.")
                return
            data = io.BytesIO()
            with wave.open(data, "wb") as wav:
                wav.setparams((1, 2, rate, 0, "NONE", "NONE"))
                wav.writeframes(pcm)
            stopped = monotonic()
            try:
                chunks = workspace_chunks(company_id, recover=True)
                facts = price_facts(chunks) if thread_id is None else ()
                final = live.finish() if live else None
                if live:
                    live.close()
                if final:
                    message, language = final
                    fact = match_price_fact(message, facts)
                elif facts:
                    message, language, fact = transcribe_with_facts(data.getvalue(), facts)
                else:
                    message, language = chat.transcribe(data.getvalue())
                    fact = None
            except ValueError as error:
                send("error", error=str(error))
                return
            except SpeechUnavailable as error:
                cause = error.__cause__
                logger.warning("Voice transcription unavailable", duration_ms=round((monotonic() - stopped) * 1000),
                               provider_status=cause.status if isinstance(cause, ProviderError) else None)
                send("error", error="Transcription unavailable. Please type your question.")
                return
            transcribed = monotonic()
            send("transcript", text=message)
            try:
                result = chat.answer_turn(company_id, message, language, True, thread_id, agent_id,
                                          voice_fact=fact, voice_chunks=chunks)
            except chat.InvalidTurn as error:
                send("error", error=str(error))
                return
            answered = monotonic()
            send("reply", **result)
            url = chat.reply_audio(company_id, result["response"], language, progressive=True)
            logger.info("Voice turn stages",
                        recognition_ms=round((transcribed - stopped) * 1000),
                        answer_ms=round((answered - transcribed) * 1000),
                        live_recognition=bool(final),
                        audio_queue_ms=round((monotonic() - answered) * 1000),
                        server_audio=bool(url))
            send("audio", url=url)
        except ConnectionClosed:
            return
        finally:
            if live:
                live.close()
            slots.release()
