"""Loopback tests for the real WebSocket and retrieval, with fixture speech and responses."""
import json
import io
import wave
import asyncio
from types import SimpleNamespace
from contextlib import suppress
from threading import Thread
from time import perf_counter
from unittest.mock import Mock

import pytest
import requests
from simple_websocket import Client, ConnectionClosed
from werkzeug.serving import make_server

from app import app
from app.api import chat
from app.providers import gemini_http, live_transcription, transcription
from app.services.company_service import company_service
from app.services import audio_service as audio_module
from app.services.voice_booking import parse_booking_request, parse_booking_slot
from app.services.voice_facts import match_price_fact, match_price_followup, price_facts
from app.services.agent_orchestrator import AgentOrchestrator, AgentRequest
from app.providers.base import LLMResponse


@pytest.mark.parametrize(("language", "spoken", "expected"), [
    ("en", "What is the X1 warranty?", "6 months"),
    ("hi", "X1 की वारंटी क्या है?", "छह महीने"),
    ("hi-IN", "X1 की warranty kitne months है?", "6 months"),
])
def test_streamed_voice_and_retrieval(monkeypatch, language, spoken, expected):
    cid = company_service.create_company(name="Voice lab", owner_user_id="voice-owner").id
    agent = company_service.create_agent(cid, agent_name="Warranty desk")
    kb = chat.agent_orchestrator.knowledge_svc
    kb.ingest_document(cid, "x1.txt", b"X1 warranty is 6 months. " + "X1 की वारंटी छह महीने है।".encode())
    kb.ingest_document(cid, "x10.txt", b"X10 warranty is 18 months.")
    monkeypatch.setenv("GEMINI_API_KEY", "fixture")
    monkeypatch.setattr(transcription, "invoke", Mock(return_value={"candidates": [{
        "finishReason": "STOP", "content": {"parts": [
            {"text": json.dumps({"transcript": spoken, "language": language})},
        ]},
    }]}))
    generate = Mock(side_effect=RuntimeError())
    monkeypatch.setattr(chat.agent_orchestrator.llm, "generate", generate)
    speech = Mock(return_value="/static/audio/fixture.mp3")
    monkeypatch.setattr(chat.audio_service, "queue_playback", speech)
    server = make_server("127.0.0.1", 0, app, threaded=True)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    headers = {"Origin": "http://127.0.0.1:15173"}
    url = f"ws://127.0.0.1:{server.server_port}/api/agent/companies/{cid}/voice/stream"
    try:
        foreign = Client.connect(url, headers=headers)
        try:
            foreign.send(json.dumps({"token": "fixture:another-user", "rate": 16000}))
            assert "workspace" in json.loads(foreign.receive(timeout=5))["error"]
        finally:
            with suppress(ConnectionClosed):
                foreign.close()
        socket = Client.connect(url, headers=headers)
        try:
            socket.send(json.dumps({"token": "fixture:voice-owner", "rate": 16000, "agent_id": agent.agent_id}))
            assert json.loads(socket.receive(timeout=5))["type"] == "ready"
            for _ in range(4):
                socket.send(b"\x80\x01\x80\xfe" * 200)
            start = perf_counter()
            socket.send("end")
            assert json.loads(socket.receive(timeout=5)) == {"type":"transcript", "text":spoken}
            transcribed = perf_counter()
            reply = json.loads(socket.receive(timeout=10))
            answered = perf_counter()
            assert reply["type"] == "reply" and reply["channel"] == "web_voice"
            assert reply["sources"][0]["document_name"] == "x1.txt"
            assert expected in reply["response"] and "18 months" not in reply["response"]
            assert "Warranty desk" in generate.call_args.kwargs["system_instruction"]
            assert json.loads(socket.receive(timeout=5))["type"] == "audio"
            assert speech.call_args.kwargs["lang_code"] == language.split("-")[0]
            print(f"VOICE {language}: transcript {(transcribed-start)*1000:.1f} ms, reply {(answered-start)*1000:.1f} ms")
        finally:
            with suppress(ConnectionClosed):
                socket.close()
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)


def test_voice_provider_budget_is_shared_and_expires(monkeypatch):
    clock = Mock(side_effect=[100, 102, 108])
    monkeypatch.setattr(gemini_http, "monotonic", clock)
    provider = Mock(side_effect=requests.ReadTimeout())
    monkeypatch.setattr(gemini_http.requests, "post", provider)

    with gemini_http.deadline_after(8):
        with pytest.raises(gemini_http.ProviderError, match="timeout"):
            gemini_http.invoke("fixture", "gemini", "generateContent", {})
        assert provider.call_args.kwargs["timeout"].total == 6
        with pytest.raises(gemini_http.ProviderError, match="timeout"):
            gemini_http.invoke("fixture", "gemini", "generateContent", {})
        provider.assert_called_once()

    with pytest.raises(gemini_http.ProviderError, match="timeout"):
        gemini_http.invoke("fixture", "gemini", "generateContent", {})
    assert provider.call_args.kwargs["timeout"] == (5, 30)


def test_no_server_audio_allows_browser_speech_fallback(monkeypatch):
    import edge_tts

    async def unavailable(*args):
        yield {"type": "SentenceBoundary"}

    monkeypatch.setattr(edge_tts.Communicate, "stream", unavailable)
    audio_url = chat.audio_service.queue_playback("Hello", base_url="", lang_code="en", voice_model=None)
    assert app.test_client().get(audio_url).status_code == 404


def test_live_audio_reaches_player_before_synthesis_finishes(monkeypatch):
    import edge_tts
    chunks = []

    async def synthesizer(self):
        yield {"type": "audio", "data": b"first"}
        chunks.append("continued")
        yield {"type": "audio", "data": b"second"}

    monkeypatch.setattr(edge_tts.Communicate, "stream", synthesizer)
    audio_url = chat.audio_service.queue_playback("Hello", base_url="", lang_code="en", voice_model=None)
    client = app.test_client()
    assert client.get(audio_url.split("?")[0]).status_code == 403
    with client.get(audio_url, buffered=False) as response:
        assert response.status_code == 200
        audio = iter(response.response)
        assert next(audio) == b"first"
        assert chunks == []
        assert list(audio) == [b"second"]
    with client.get(audio_url) as replay:
        assert replay.data == b"firstsecond"


def test_recognition_retries_one_provider_timeout_with_remaining_budget(monkeypatch):
    clock = Mock(side_effect=[100, 100, 100, 104])
    monkeypatch.setattr(gemini_http, "monotonic", clock)
    success = Mock(status_code=200)
    success.json.return_value = {"candidates": []}
    request = Mock(side_effect=[requests.ReadTimeout(), success])
    monkeypatch.setattr(gemini_http.requests, "post", request)
    assert transcription.recognize("fixture", "gemini", {}) == {"candidates": []}
    assert [call.kwargs["timeout"].total for call in request.call_args_list] == [4, 6]


def test_recognition_does_not_retry_quota_errors(monkeypatch):
    invoke = Mock(side_effect=gemini_http.ProviderError(429))
    monkeypatch.setattr(transcription, "invoke", invoke)
    with pytest.raises(gemini_http.ProviderError):
        transcription.recognize("fixture", "gemini", {})
    invoke.assert_called_once()


def test_stalled_live_transcript_hands_off_to_batch_without_using_preview(monkeypatch):
    monkeypatch.setattr(live_transcription, "Thread", Mock())
    recognition = live_transcription.LiveTranscription("fixture", 16000)
    recognition.preview = "Appointment on Tuesday"
    wait = Mock(return_value=False)
    monkeypatch.setattr(recognition.finished, "wait", wait)

    assert recognition.finish() is None
    assert recognition.cancelled.is_set()
    assert recognition.frames.get_nowait() is None
    assert wait.call_args.kwargs["timeout"] < 0.6


def test_empty_workspace_does_not_embed_question(monkeypatch, tmp_path):
    from app.providers.chroma_vector_store import ChromaVectorStore

    store = ChromaVectorStore(persist_directory=str(tmp_path / "voice-chroma"))
    store.add_documents("other_workspace", [{"id": "other-chunk", "text": "Private pricing."}])
    embed = Mock(side_effect=AssertionError("An empty workspace must not use Gemini for retrieval"))
    monkeypatch.setattr(store.embedding_provider, "embed_text", embed)
    assert store.similarity_search("empty_workspace", "What is the price?") == []
    embed.assert_not_called()


def test_cold_compact_evidence_uses_only_the_authorized_tenant(monkeypatch):
    from app.services import knowledge_service as knowledge

    vector_store = Mock()
    vector_store.small_workspace_chunks.return_value = []
    db = Mock()
    collection = db.collection.return_value
    query = collection.where.return_value.limit.return_value
    fixture = {"company_id": "voice-lab", "filename": "policy.txt", "status": "indexed",
               "chunk_count": 1, "chunks_payload": [{"id": "part", "text": "Saturday hours are 10 to 4."}]}
    query.get.return_value = [
        SimpleNamespace(id="foreign", to_dict=lambda: {**fixture, "company_id": "other"}),
        SimpleNamespace(id="allowed", to_dict=lambda: fixture),
    ]
    monkeypatch.setattr(knowledge, "get_firestore_client", lambda: db)
    service = knowledge.KnowledgeService(vector_store=vector_store)
    assert service.compact_voice_evidence("voice-lab") == [{
        "content": "Saturday hours are 10 to 4.", "document_name": "policy.txt",
        "document_id": "allowed", "chunk_id": "part",
    }]
    collection.where.assert_called_once_with("company_id", "==", "voice-lab")
    vector_store.add_documents.assert_not_called()
    query.get.return_value *= 3
    assert service.compact_voice_evidence("voice-lab") == ()


def test_recognition_trims_padding_and_keeps_speech():
    original = io.BytesIO()
    signal = b"\x00\x04" * 16000
    with wave.open(original, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "NONE"))
        wav.writeframes(b"\0" * 64000 + signal + b"\0" * 64000)
    with wave.open(io.BytesIO(transcription.prepare_audio(original.getvalue())), "rb") as wav:
        assert wav.getnframes() == 24000
        assert wav.readframes(24000) == b"\0" * 8000 + signal + b"\0" * 8000


def test_malformed_price_recognition_falls_back_without_reusing_fact(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fixture")
    monkeypatch.setattr(transcription, "prepare_audio", lambda audio: audio)
    def answer(text):
        return {"candidates": [{"finishReason":"STOP", "content":{"parts":[{"text":text}]}}]}
    invoke = Mock(side_effect=[answer('{"language":"en","fact":1}'),
                               answer('{"transcript":"What is the price?","language":"en","fact":1}')])
    monkeypatch.setattr(transcription, "invoke", invoke)
    assert transcription.transcribe_with_facts(b"fixture", [{"quote":"Cleaning costs ₹1,500."}]) == (
        "What is the price?", "en", None,
    )
    assert "responseSchema" in invoke.call_args_list[0].args[3]["generationConfig"]
    assert "responseSchema" not in invoke.call_args_list[1].args[3]["generationConfig"]


def test_warmed_price_audio_is_scoped_to_workspace_text_and_voice(monkeypatch, tmp_path):
    import edge_tts

    async def synthesizer(self):
        yield {"type": "audio", "data": b"price audio"}

    monkeypatch.setattr(edge_tts.Communicate, "stream", synthesizer)
    worker = Mock()
    monkeypatch.setattr(audio_module, "Thread", worker)
    audio = audio_module.AudioService(str(tmp_path))
    quote = "Cleaning costs ₹1,500."
    voice = "en-US-JennyNeural"
    audio.warm_reply_audio("tenant", quote, "en", voice)
    assert audio.cached_reply_audio("tenant", quote, "", "en", voice) is None
    worker.call_args.kwargs["target"]()
    url = audio.cached_reply_audio("tenant", quote, "", "en", voice)
    assert url and "/static/audio/" in url
    assert audio.cached_reply_audio("other", quote, "", "en", voice) is None
    assert audio.cached_reply_audio("tenant", "Cleaning costs ₹2,000.", "", "en", voice) is None
    assert audio.cached_reply_audio("tenant", quote, "", "en", "en-US-GuyNeural") is None


def test_workspace_price_facts_require_one_unambiguous_amount():
    facts = price_facts([{"content": "Cleaning costs ₹1,500. Whitening costs ₹4,000."}])
    assert facts == ()
    facts = price_facts([{"content": "Routine cleaning costs ₹1,500. सफाई की कीमत ₹1,500 है।"}])
    assert [fact["quote"] for fact in facts] == [
        "Routine cleaning costs ₹1,500.", "सफाई की कीमत ₹1,500 है।",
    ]


def test_voice_followup_uses_current_cited_price_only():
    source = {"document_id":"d1", "chunk_id":"p1", "content":
              "Routine teeth cleaning costs ₹1,500 per visit. "
              "The routine cleaning price does not include whitening or deep cleaning. "
              "Dental exams do not include X-rays."}
    (price,) = price_facts([source])
    context = {key:price[key] for key in ("document_id","chunk_id","quote")}
    history = {"role":"assistant", "metadata":{"voice_price_context":context}}
    followup, saved = match_price_followup("Does that price include teeth whitening?", history, [source])
    assert followup["quote"] == "The routine cleaning price does not include whitening or deep cleaning."
    assert saved == context
    assert match_price_followup("Is that price for each visit?", history, [source])[0]["quote"] == price["quote"]
    assert match_price_followup("Does that price include X-rays?", history, [source]) is None
    assert match_price_followup("Is that price for each visit?", history, []) is None
    assert match_price_followup("Is that price for each visit?", history, [
        {**source, "content":"Routine teeth cleaning costs ₹1,800 per visit."}]) is None


def test_explicit_booking_uses_the_confirmation_policy_without_the_model():
    from app.services.appointment_service import appointment_service

    company = company_service.create_company(name="Booking test", owner_user_id="price-owner")
    model = Mock()
    agent = AgentOrchestrator(llm_provider=model)
    words = ("Please book routine teeth cleaning for January 5th, 2099 at 11:00 a.m. "
             "My name is Jordan Test. My phone number is +1-202-555-0123.")
    assert parse_booking_slot(words)[0] == {"service":"routine teeth cleaning","date":"2099-01-05","time":"11:00"}
    assert parse_booking_request(words)["customer_phone"] == "+12025550123"
    assert parse_booking_request(words.replace("2099", "")) is None
    assert parse_booking_request(words + " Or make it 12.") is None
    result = agent.process(AgentRequest(company_id=company.id, message=words, user_id="price-owner",
                                        channel="web_voice", role="owner"))
    assert result.metadata["action_id"]
    assert result.metadata["spoken_text"] == "Please confirm routine teeth cleaning for January 5, 2099, at 11 A M, clinic time."
    assert "Jordan Test" in result.text
    assert not appointment_service.list_appointments(company.id)
    model.generate.assert_not_called()


@pytest.mark.parametrize(("question", "prefix"), [
    ("What is the price to clean my teeth?", "Routine"),
    ("अपने दांत साफ करवाने की प्राइस क्या है?", "दांतों"),
    ("Aapke clinic pe daant ki safai kitne mein hoti hai?", "Daant"),
    ("How much does whitening cost?", None),
    ("Can I book a teeth cleaning and how much does it cost?", None),
])
def test_live_quote_requires_matching_service_and_prefers_writing_style(question, prefix):
    facts = price_facts([{"content": (
        "Routine teeth cleaning costs ₹1,500 per visit. "
        "दांतों की सफाई की कीमत ₹1,500 है। "
        "Daant ki safai (teeth cleaning) costs ₹1,500 per visit."
    )}])
    fact = match_price_fact(question, facts)
    assert (fact["quote"].split()[0] if fact else None) == prefix


def test_live_transcript_uses_final_provider_text_only():
    async def scenario():
        session = live_transcription.LiveTranscription.__new__(live_transcription.LiveTranscription)
        from threading import Event
        session.finished = Event()
        session.result = None
        ended = asyncio.Event()

        def frame(content):
            return SimpleNamespace(type=live_transcription.aiohttp.WSMsgType.TEXT,
                                   data=json.dumps({"serverContent": content}))

        async def provider():
            yield frame({"interimInputTranscription": {"text": "What is the cost?"}})
            assert session.preview == "What is the cost?"
            assert session.result is None
            ended.set()
            yield frame({"inputTranscription": {"text": "What is the price?", "languageCode": "en-IN"}})

        await session.read_transcript(provider(), ended)
        assert session.result == ("What is the price?", "en")
        assert session.finished.is_set()

    asyncio.run(scenario())


@pytest.mark.parametrize(("message", "customize", "fast"), [
    ("How much does cleaning cost?", False, True),
    ("दांत साफ करवाने की प्राइस क्या है?", False, True),
    ("Price and can you book an appointment?", False, False),
    ("Does the price include a discount?", False, False),
    ("How much does cleaning cost?", True, False),
])
def test_only_simple_price_queries_use_recognized_fact(message, customize, fast):
    company = company_service.create_company(name="Voice price lab", owner_user_id="price-owner")
    if customize:
        company_service.update_agent_config(company.id, personality="playful")
    knowledge = Mock()
    knowledge.search.return_value = []
    model = Mock()
    model.generate.return_value = LLMResponse(content="Standard answer.")
    agent = AgentOrchestrator(llm_provider=model, knowledge_svc=knowledge)
    fact = {"quote":"Routine cleaning costs ₹1,500.", "document_name":"pricing.txt", "document_id":"d1"}
    result = agent.process(AgentRequest(company_id=company.id, message=message,
                         user_id="price-owner", channel="web_voice"), voice_fact=fact)
    assert result.text == (fact["quote"] if fast else "Standard answer.")
    assert model.generate.call_count == knowledge.search.call_count == (0 if fast else 1)
    if fast:
        assert result.sources[0]["document_name"] == "pricing.txt"
        assert "₹1,500" in agent.conversation_svc.get_recent_messages(result.conversation_id, company.id)[-1]["content"]
