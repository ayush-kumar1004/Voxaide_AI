"""Loopback tests for the real WebSocket and retrieval, with fixture speech and responses."""
import json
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
from app.providers import gemini_http, transcription
from app.services.company_service import company_service


@pytest.mark.parametrize(("language", "spoken", "expected"), [
    ("en", "What is the X1 warranty?", "6 months"),
    ("hi", "X1 की वारंटी क्या है?", "छह महीने"),
    ("hi-IN", "X1 की warranty kitne months है?", "6 months"),
])
def test_streamed_voice_and_retrieval(monkeypatch, language, spoken, expected):
    cid = company_service.create_company(name="Voice lab", owner_user_id="voice-owner").id
    kb = chat.agent_orchestrator.knowledge_svc
    kb.ingest_document(cid, "x1.txt", b"X1 warranty is 6 months. " + "X1 की वारंटी छह महीने है।".encode())
    kb.ingest_document(cid, "x10.txt", b"X10 warranty is 18 months.")
    monkeypatch.setenv("GEMINI_API_KEY", "fixture")
    monkeypatch.setattr(transcription, "invoke", Mock(return_value={"candidates": [{
        "finishReason": "STOP", "content": {"parts": [
            {"text": json.dumps({"transcript": spoken, "language": language})},
        ]},
    }]}))
    monkeypatch.setattr(chat.agent_orchestrator.llm, "generate", Mock(side_effect=RuntimeError()))
    speech = Mock(return_value="/static/audio/fixture.mp3")
    monkeypatch.setattr(chat.audio_service, "synthesize_speech_url", speech)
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
            socket.send(json.dumps({"token": "fixture:voice-owner", "rate": 16000}))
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
            assert json.loads(socket.receive(timeout=5))["type"] == "audio"
            assert speech.call_args.kwargs["lang_code"] == language.split("-")[0]
            assert speech.call_args.kwargs["interactive_voice"] is True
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


def test_interactive_voice_uses_browser_when_server_speech_stalls(monkeypatch):
    import edge_tts
    import gtts

    async def unavailable(*args):
        raise TimeoutError

    secondary = Mock()
    monkeypatch.setattr(edge_tts.Communicate, "save", unavailable)
    monkeypatch.setattr(gtts, "gTTS", secondary)
    assert chat.audio_service.synthesize_speech_url("Hello", interactive_voice=True) is None
    secondary.assert_not_called()


def test_empty_workspace_does_not_embed_question(monkeypatch, tmp_path):
    from app.providers.chroma_vector_store import ChromaVectorStore

    store = ChromaVectorStore(persist_directory=str(tmp_path / "voice-chroma"))
    store.add_documents("other_workspace", [{"id": "other-chunk", "text": "Private pricing."}])
    embed = Mock(side_effect=AssertionError("An empty workspace must not use Gemini for retrieval"))
    monkeypatch.setattr(store.embedding_provider, "embed_text", embed)
    assert store.similarity_search("empty_workspace", "What is the price?") == []
    embed.assert_not_called()
