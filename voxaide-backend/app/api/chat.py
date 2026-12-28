"""All authenticated browser chat transports enter the orchestrator here."""
import re
from contextlib import nullcontext

from flask import g, jsonify, request

from app.providers.gemini_http import deadline_after
from app.providers.transcription import SpeechUnavailable, transcribe
from app.services.actions import decide
from app.services.agent_orchestrator import AgentRequest, agent_orchestrator
from app.services.audio_service import audio_service
from app.services.conversation_service import conversation_service
from app.services.company_service import company_service
from app.core.monitoring import limited


class InvalidTurn(ValueError):
    pass


def selected_chat_agent(company_id, agent_id):
    if agent_id is not None and (not isinstance(agent_id, str)
                                 or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", agent_id)):
        raise InvalidTurn("Invalid agent")
    agent = company_service.get_agent(company_id, agent_id=agent_id)
    if agent_id is not None and (agent.agent_id != agent_id or agent.status != "active"):
        raise InvalidTurn("This agent is unavailable. Choose another agent from your dashboard.")
    return agent


def owned_thread(company_id, thread_id):
    if not isinstance(thread_id, str) or not re.fullmatch(r"conv_[a-f0-9]{10,32}", thread_id):
        return None
    thread = conversation_service.get_conversation(company_id, thread_id)
    if (thread and thread.user_id == g.user["uid"] and thread.status == "active"
            and thread.channel in ("web_text", "web_voice")):
        return thread
    return None


def read_thread(company_id, thread_id):
    thread = owned_thread(company_id, thread_id)
    if not thread:
        return jsonify(error="Conversation unavailable"), 404
    messages = conversation_service.get_recent_messages(thread_id, company_id, limit=100)
    return jsonify(action_id=(thread.pending or {}).get("id"), messages=[{
        "id": m["id"], "role": m["role"], "content": m["content"], "timestamp": m["timestamp"],
        "channel": m.get("metadata", {}).get("channel", "web_text"),
        "sources": m.get("metadata", {}).get("sources", []),
    } for m in messages if m["role"] in ("user", "assistant")])


def close_thread(company_id, thread_id):
    thread = owned_thread(company_id, thread_id)
    if not thread:
        return jsonify(error="Conversation unavailable"), 404
    conversation_service.close(thread)
    return jsonify(success=True)


def chat_turn(company_id):
    blocked = limited("chat", 60)
    if blocked:
        return blocked
    voice = request.mimetype == "multipart/form-data"
    data = request.form if voice else request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Expected a JSON message or audio recording"), 400
    thread_id = data.get("conversation_id")
    if thread_id is not None and not owned_thread(company_id, thread_id):
        return jsonify(error="Conversation unavailable"), 404

    if "decision" in data:
        thread = owned_thread(company_id, thread_id)
        if not thread or data["decision"] not in ("confirm", "decline"):
            return jsonify(error="Invalid decision"), 400
        try:
            reply = decide(conversation_service, agent_orchestrator.tools, thread, data.get("action_id"),
                           data["decision"] == "confirm")
        except ValueError as exc:
            return jsonify(error=str(exc)), 409
        return jsonify(response=reply, conversation_id=thread.id, user_message=data["decision"],
                       sources=[], tool_calls=[], action_id=None)
    language = "en"
    agent_id = data.get("agent_id")
    if agent_id is not None:
        try:
            selected_chat_agent(company_id, agent_id)
        except InvalidTurn as exc:
            return jsonify(error=str(exc)), 400
    if voice:
        recording = request.files.get("audio")
        if not recording or recording.mimetype not in ("audio/wav", "audio/x-wav", "audio/wave"):
            return jsonify(error="Send a mono WAV recording"), 415
        try:
            message, language = transcribe(recording.read())
        except ValueError as exc:
            return jsonify(error=str(exc)), 422
        except SpeechUnavailable:
            return jsonify(error="Transcription unavailable. Please type your question."), 503
    else:
        message = data.get("message")
    try:
        result = answer_turn(company_id, message, language, voice, thread_id, agent_id)
    except InvalidTurn as exc:
        return jsonify(error=str(exc)), 400
    if voice or data.get("synthesize_audio") is True:
        result["audio_url"] = reply_audio(company_id, result["response"], language, agent_id,
                                          interactive_voice=voice)
    return jsonify(result)


def answer_turn(company_id, message, language, voice, thread_id, agent_id, *, voice_fact=None, voice_chunks=()):
    if not isinstance(message, str) or not 1 <= len(message.strip()) <= 4000:
        raise InvalidTurn("Send a message of 1–4000 characters")
    if agent_id is not None and not isinstance(agent_id, str):
        raise InvalidTurn("Invalid agent")
    channel = "web_voice" if voice else "web_text"
    # Retrieval, generation and any model retry share the same voice budget.
    with deadline_after(8) if voice else nullcontext():
        turn = AgentRequest(
            company_id=company_id, user_id=g.user["uid"], role=g.company_role, message=message.strip(),
            agent_id=agent_id, conversation_id=thread_id, channel=channel,
            metadata={"channel": channel, "language": language},
        )
        response = (agent_orchestrator.process(turn, voice_fact=voice_fact, voice_chunks=voice_chunks)
                    if voice_fact or voice_chunks else agent_orchestrator.process(turn))

    g.reply_voice_model = response.metadata.get("voice_model")
    g.reply_direct_quote = response.metadata.get("direct_quote", False)
    g.reply_spoken_text = response.metadata.get("spoken_text")

    return dict(response=response.text, action_id=response.metadata.get("action_id"), user_message=message.strip(), channel=channel,
                   conversation_id=response.conversation_id, audio_url=None,
                   sources=response.sources, tool_calls=response.tool_calls,
                   should_escalate=response.should_escalate, latency_ms=response.latency_ms)


def reply_audio(company_id, text, language, agent_id=None, *, interactive_voice=False, progressive=False):
    base = request.host_url.rstrip("/")
    if request.headers.get("X-Forwarded-Proto") == "https" or "onrender.com" in request.host:
        base = base.replace("http://", "https://")
    try:
        voice_model = g.get("reply_voice_model")
        if voice_model is None:
            voice_model = company_service.get_agent(company_id, agent_id=agent_id).voice_model
        if progressive:
            spoken = g.get("reply_spoken_text")
            if spoken or g.get("reply_direct_quote"):
                text = spoken or text
                cached = audio_service.cached_reply_audio(company_id, text, base, language, voice_model)
                if cached:
                    return cached
            return audio_service.queue_playback(text, base_url=base, lang_code=language, voice_model=voice_model)
        return audio_service.synthesize_speech_url(
            text=text, base_url=base, lang_code=language, voice_model=voice_model,
            interactive_voice=interactive_voice,
        )
    except Exception:
        return None
