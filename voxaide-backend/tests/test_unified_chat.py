import io
import wave
from unittest.mock import Mock

import pytest

from app import app
from app.api import chat
from app.providers import transcription
from app.providers.base import LLMResponse
from app.services.company_service import company_service
from app.services.conversation_service import conversation_service


def recording(silent=False):
    data = io.BytesIO()
    with wave.open(data, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "NONE"))
        wav.writeframes(bytes(3200) if silent else b"\x80\x01\x80\xfe" * 800)
    data.seek(0)
    return data, "recording.wav", "audio/wav"


def identity(uid):
    return {"Authorization": "Bearer fixture:" + uid}


@pytest.fixture
def workspace(monkeypatch):
    client = app.test_client()
    owner = identity("chat_owner")
    cid = company_service.create_company(name="Riverside", owner_user_id="chat_owner").id
    base = "/api/agent/companies/" + cid
    upload = client.post("/api/companies/" + cid + "/knowledge/upload", headers=owner,
                         data={"file": (io.BytesIO(b"Orbit headphones can be returned within 21 days with a receipt."), "policy.txt")})
    assert upload.status_code == 201
    other = company_service.create_company(name="Another", owner_user_id="chat_owner").id
    chat.agent_orchestrator.knowledge_svc.ingest_document(
        company_id=other, filename="private.txt", content_bytes=b"Orbit headphones must be returned within 3 days.")
    monkeypatch.setattr(chat, "transcribe", lambda raw: ("What about its return window?", "en"))
    return client, owner, cid, base, other


def test_custom_agent_profile_and_test_turn_are_workspace_scoped(workspace, monkeypatch):
    client, headers, cid, base, other = workspace
    agent = company_service.create_agent(cid, agent_name="Riverside Concierge", greeting="Welcome to Riverside.")
    foreign = company_service.create_agent(other, agent_name="Private concierge")
    profile = client.get(base + "/profile", headers=headers, query_string={"agent_id": agent.agent_id})
    assert profile.json["agent_name"] == "Riverside Concierge"
    assert profile.json["greeting"] == "Welcome to Riverside."
    model = Mock(return_value=LLMResponse(content="Welcome."))
    monkeypatch.setattr(chat.agent_orchestrator.llm, "generate", model)
    turn = client.post(base + "/agent/chat", headers=headers, json={"agent_id": agent.agent_id, "message": "Hello"})
    assert turn.status_code == 200
    assert "Riverside Concierge" in model.call_args.kwargs["system_instruction"]
    assert client.get(base + "/profile", headers=headers, query_string={"agent_id": foreign.agent_id}).status_code == 404
    blocked = client.post(base + "/agent/chat", headers=headers, json={"agent_id": foreign.agent_id, "message": "Hello"})
    assert blocked.status_code == 400
    model.assert_called_once()


@pytest.mark.parametrize("voice_first", [False, True])
def test_mixed_turns_with_real_ingestion_and_retrieval(workspace, monkeypatch, voice_first):
    client, headers, cid, base, other = workspace
    endpoint = base + "/agent/chat"
    model = Mock(return_value=LLMResponse(content="The policy allows 21 days."))
    monkeypatch.setattr(chat.agent_orchestrator.llm, "generate", model)
    search = Mock(wraps=chat.agent_orchestrator.knowledge_svc.search)
    monkeypatch.setattr(chat.agent_orchestrator.knowledge_svc, "search", search)
    questions = ["What is the Orbit headphones policy?", "What about its return window?"]
    thread = None
    for i, voice in enumerate([voice_first, not voice_first]):
        data = {"conversation_id": thread} if thread else {}
        if voice:
            monkeypatch.setattr(chat, "transcribe", lambda raw: (questions[i], "en"))
            res = client.post(endpoint, headers=headers, data=dict(data, audio=recording()))
        else:
            res = client.post(endpoint, headers=headers, json=dict(data, message=questions[i]))
        assert res.status_code == 200, res.data
        assert res.json["channel"] == ("web_voice" if voice else "web_text")
        assert res.json["user_message"] == questions[i]
        assert res.json["sources"][0]["document_name"] == "policy.txt"
        assert res.json["conversation_id"] == (thread or res.json["conversation_id"])
        thread = res.json["conversation_id"]
        context = model.call_args.kwargs
        assert "21 days" in context["system_instruction"]
        assert "3 days" not in context["system_instruction"]
        assert context["prompt"] == questions[i]
        assert "Orbit headphones" in search.call_args.kwargs["query"]
        assert search.call_args.kwargs["company_id"] == cid
        assert [m["content"] for m in context["history"]] == (
            [questions[0], "The policy allows 21 days."] if i else [])
    url = base + "/conversations/" + thread
    history = client.get(url, headers=headers).json["messages"]
    assert [m["role"] for m in history] == ["user", "assistant"] * 2
    assert history[0]["channel"] != history[2]["channel"]
    assert history[-1]["sources"][0]["document_name"] == "policy.txt"
    summary = conversation_service.list_conversations(cid)[0]
    assert summary["message_count"] == 4 and summary["channel"] == "mixed"
    assert client.delete(url, headers=headers).status_code == 200
    assert client.get(url, headers=headers).status_code == 404
    assert client.post(endpoint, headers=headers, json={"message":"resume", "conversation_id":thread}).status_code == 404
    fresh = client.post(endpoint, headers=headers, json={"message":"New topic"})
    assert fresh.json["conversation_id"] != thread
    assert model.call_args.kwargs["history"] == []


def test_user_and_company_boundaries(workspace, monkeypatch):
    client, headers, cid, base, other = workspace
    company_service.add_member(cid, "coworker")
    first = client.post(base + "/agent/chat", headers=headers, json={"message":"Orbit headphones"})
    thread = first.json["conversation_id"]
    transcribe = Mock()
    monkeypatch.setattr(chat, "transcribe", transcribe)
    for url, account in [(base, identity("coworker")), (base.replace(cid, other), headers)]:
        path = url + "/conversations/" + thread
        assert client.get(path, headers=account).status_code == 404
        assert client.delete(path, headers=account).status_code == 404
        assert client.post(url + "/agent/chat", headers=account,
                           data={"audio": recording(), "conversation_id":thread}).status_code == 404
    assert client.post("/talk", headers=identity("outsider"),
                       data={"company_id":cid, "audio":recording()}).status_code == 403
    transcribe.assert_not_called()


def test_transcription_and_audio_failure(workspace, monkeypatch):
    client, headers, cid, base, _ = workspace
    monkeypatch.setattr(chat, "transcribe", transcription.transcribe)
    endpoint = base + "/agent/chat"
    bad = client.post(endpoint, headers=headers, data={"audio":(io.BytesIO(b"invalid"), "a.wav")})
    assert bad.status_code in (415, 422)
    assert client.post(endpoint, headers=headers, data={"audio":recording()}).status_code == 503
    assert conversation_service.list_conversations(cid) == []
    monkeypatch.setenv("GEMINI_API_KEY", "fixture")
    response_json = '{"transcript":"Orbit headphones", "language":"en"}'
    monkeypatch.setattr(transcription, "invoke", Mock(return_value={
        "candidates": [{"finishReason": "STOP", "content": {"parts": [
            {"text": response_json}]}}]}))
    monkeypatch.setattr(chat.audio_service, "synthesize_speech_url", Mock(side_effect=RuntimeError()))
    res = client.post("/talk", headers=headers, data={"company_id":cid, "audio":recording()})
    assert res.status_code == 200
    assert res.json["audio_url"] is None and res.json["user_message"] == "Orbit headphones"
    assert res.json["response"] == "Test response"
    assert res.json["sources"][0]["document_name"] == "policy.txt"
    assert client.post("/reset", headers=headers, json={
        "company_id":cid, "conversation_id":res.json["conversation_id"]}).status_code == 200


def test_dashboard_and_voice_share_extractive_fallback(workspace, monkeypatch):
    client, headers, cid, base, _ = workspace
    monkeypatch.setattr(chat.agent_orchestrator.llm, "generate", Mock(side_effect=RuntimeError()))
    first = client.post("/api/companies/" + cid + "/agent/chat", headers=headers,
                        json={"message":"Orbit headphones"})
    second = client.post(base + "/agent/chat", headers=headers,
                         data={"conversation_id":first.json["conversation_id"], "audio":recording()})
    for res in (first, second):
        assert "21 days" in res.json["response"]
        assert "3 days" not in res.json["response"]
        assert res.json["conversation_id"] == first.json["conversation_id"]


def test_irrelevant_document_not_quoted_when_model_offline(workspace, monkeypatch):
    client, headers, _, base, _ = workspace
    monkeypatch.setattr(chat.agent_orchestrator.llm, "generate", Mock(side_effect=RuntimeError()))
    result = client.post(base + "/agent/chat", headers=headers, json={"message": "Do you sell bicycles?"})
    assert result.status_code == 200
    assert result.json["should_escalate"] and not result.json["sources"]
    assert "21 days" not in result.json["response"]


def test_silent_recording_preserves_thread(workspace, monkeypatch):
    client, headers, _, base, _ = workspace
    endpoint = base + "/agent/chat"
    first = client.post(endpoint, headers=headers, json={"message": "Orbit headphones"})
    thread = first.json["conversation_id"]
    monkeypatch.setattr(chat, "transcribe", transcription.transcribe)
    monkeypatch.setenv("GEMINI_API_KEY", "fixture")
    response_json = '{"transcript":""}'
    monkeypatch.setattr(transcription, "invoke", Mock(return_value={
        "candidates": [{"finishReason": "STOP", "content": {"parts": [
            {"text": response_json}]}}]}))
    result = client.post(endpoint, headers=headers, data={"audio":recording(silent=True), "conversation_id":thread})
    transcription.invoke.assert_not_called()
    assert result.status_code == 422
    assert len(client.get(base + "/conversations/" + thread, headers=headers).json["messages"]) == 2


def test_retrieval_outage_does_not_trigger_actions(workspace, monkeypatch):
    client, headers, cid, base, _ = workspace
    model = Mock()
    monkeypatch.setattr(chat.agent_orchestrator.knowledge_svc, "search", Mock(side_effect=TimeoutError()))
    monkeypatch.setattr(chat.agent_orchestrator.llm, "generate", model)
    response = client.post(base + "/agent/chat", headers=headers, json={"message": "Book an appointment"})
    assert "try again" in response.json["response"]
    assert not response.json["action_id"] and not response.json["sources"]
    model.assert_not_called()
