import base64
import io
import json
import wave
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

import pytest
from twilio.request_validator import RequestValidator

from app import app
from app.api import media_stream, telephony_routes, chat
from app.providers.base import LLMResponse, ToolCallRequest
from app.providers.gemini_provider import GeminiProvider
from app.services.appointment_service import appointment_service
from app.services.company_service import company_service
from app.services.conversation_service import conversation_service
from app.services.telephony_service import telephony_service
from app.tools.base import tool_registry


provider_generate = GeminiProvider.generate


@pytest.fixture
def tenant():
    cid = company_service.create_company(name="Calendar", owner_user_id="alice").id
    company_service.add_member(cid, "bob")
    return cid, app.test_client(), {"Authorization": "Bearer fixture:alice"}


def model_requests(monkeypatch, name="book_appointment", **args):
    if name == "book_appointment":
        args.update(customer_name="Example", customer_phone="+15550123456",
                    date="2099-01-05", time="11:00")
    llm = Mock(return_value=LLMResponse(content="I have booked your appointment.",
                                       tool_calls=[ToolCallRequest(name=name, arguments=args)]))
    monkeypatch.setattr(chat.agent_orchestrator.llm, "generate", llm)
    return llm


def test_gemini_declares_tools_and_parses_function_only_response(monkeypatch):
    seen = {}
    def invoke(key, model, operation, payload):
        seen.update(payload)
        part = {"functionCall": {"name": "check_availability",
                                 "args": {"date": "tomorrow", "time": "10:00"}}}
        return {"candidates": [{"finishReason": "STOP", "content": {"parts": [part]}}]}
    monkeypatch.setattr("app.providers.gemini_provider.invoke", invoke)
    response = provider_generate(GeminiProvider(), "Is tomorrow free?", tools=tool_registry.get_schemas())
    assert "book_appointment" in str(seen["tools"])
    assert response.tool_calls[0].arguments["date"] == "tomorrow"


def test_decision_is_bound_to_thread_and_single_use(tenant, monkeypatch):
    cid, client, headers = tenant
    endpoint = f"/api/agent/companies/{cid}/agent/chat"
    model_requests(monkeypatch, company_id="other")
    proposed = client.post(endpoint, headers=headers, json={"message":"Please book."}).json
    assert "confirm" in proposed["response"] and not appointment_service.list_appointments(cid)
    body = dict(conversation_id=proposed["conversation_id"], action_id=proposed["action_id"],
                decision="confirm", time="14:00")
    assert client.post(endpoint, headers={"Authorization":"Bearer fixture:bob"}, json=body).status_code == 404
    assert client.post(endpoint, headers=headers, json=dict(body, action_id="wrong")).status_code == 409
    confirmed = client.post(endpoint, headers=headers, json=body)
    assert "apt_" in confirmed.json["response"]
    assert client.post(endpoint, headers=headers, json=body).status_code == 409
    appt, = appointment_service.list_appointments(cid)
    assert "11:00" in appt.start_time

    for tool, args in [("reschedule_appointment", dict(new_date="2099-01-05", new_time="14:00")),
                       ("cancel_appointment", {})]:
        model_requests(monkeypatch, tool, appointment_id=appt.id, **args)
        req = dict(conversation_id=body["conversation_id"], message="change")
        proposal = client.post(endpoint, headers=headers, json=req).json
        result = client.post(endpoint, headers=headers, json=dict(body, action_id=proposal["action_id"]))
        assert result.status_code == 200 and appt.id in result.json["response"]
    final = appointment_service.get_appointment(cid, appt.id)
    assert final.status == "cancelled" and "14:00" in final.start_time


def test_decline_and_expiry(tenant, monkeypatch):
    cid, client, headers = tenant
    model_requests(monkeypatch)
    endpoint = f"/api/agent/companies/{cid}/agent/chat"
    for decision in ["decline", "confirm"]:
        proposed = client.post(endpoint, headers=headers, json={"message":"Book"}).json
        thread = proposed["conversation_id"]
        if decision == "confirm":
            conversation_service._conversations_mem[thread]["pending"]["expires"] = 0
        res = client.post(endpoint, headers=headers, json=dict(
            conversation_id=thread, action_id=proposed["action_id"], decision=decision))
        assert res.status_code == (200 if decision == "decline" else 409)
        assert not appointment_service.list_appointments(cid)


def test_unauthorized_database_tool_and_widget(tenant, monkeypatch):
    cid, client, _ = tenant
    model = model_requests(monkeypatch, "query_company_database", view="orders", column="id", value="123")
    res = client.post(f"/api/agent/companies/{cid}/agent/chat",
                      headers={"Authorization":"Bearer fixture:bob"}, json={"message":"Check 123"})
    assert "cannot perform" in res.json["response"]
    assert "query_company_database" not in str(model.call_args.kwargs["tools"])
    monkeypatch.setenv("WIDGET_SESSION_SECRET", "test")
    monkeypatch.setenv("PUBLIC_WIDGET_COMPANIES", cid)
    model_requests(monkeypatch)
    res = client.post(f"/api/agent/public/{cid}/chat", json={"message":"book"})
    assert "cannot perform" in res.json["response"]
    assert not appointment_service.list_appointments(cid)


def test_signed_voice_booking(tenant, monkeypatch, twilio_post):
    cid, client, _ = tenant
    telephony_service.register_phone_number(cid, "+15557000000")
    base = "/api/telephony/voice/"
    data = {"To":"+15557000000", "From":"+15559999999", "CallSid":"CAvoicefixture"}
    assert twilio_post(client, base+"inbound", data).status_code == 200
    model = model_requests(monkeypatch)
    url = base + "gather?company_id=" + cid
    assert twilio_post(client, url, dict(data, From="+15551111111")).status_code == 404
    res = twilio_post(client, url, dict(data, SpeechResult="Book a consultation"))
    gather = ET.fromstring(res.data).find("Gather")
    assert gather.get("input") == "dtmf"
    assert not appointment_service.list_appointments(cid)
    assert "cancel_appointment" not in str(model.call_args.kwargs["tools"])
    location = urlsplit(gather.get("action"))
    for _ in range(2):
        assert twilio_post(client, location.path+"?"+location.query, dict(data, Digits="1")).status_code == 200
    booked, = appointment_service.list_appointments(cid)
    assert booked.customer_phone == data["From"]
    assert twilio_post(client, base+"status", dict(data, CallStatus="completed", CallDuration="42")).status_code == 200
    assert twilio_post(client, url, dict(data, SpeechResult="again")).status_code == 404


def test_outbound_requires_permission_allowlist_and_confirmation(tenant, monkeypatch):
    cid, client, headers = tenant
    telephony_service.register_phone_number(cid, "+15550000001")
    endpoint = f"/api/companies/{cid}/telephony/outbound"
    body = {"from":"+15550000001", "to":"+15550000002", "confirmed":True, "request_id":"e"*32}
    from google.api_core.exceptions import AlreadyExists
    db = Mock()
    request_doc = db.collection().document().collection().document()
    request_doc.create.side_effect = [None, AlreadyExists("duplicate")]
    monkeypatch.setattr(telephony_routes, "get_firestore_client", lambda: db)
    provider = Mock()
    provider.calls.create.return_value.sid = "CAoutboundtest"
    monkeypatch.setattr(telephony_routes, "twilio_client", lambda: provider)
    monkeypatch.setenv("TWILIO_PUBLIC_URL", "https://example.com")
    assert client.post(endpoint, headers=headers, json=body).status_code == 403
    monkeypatch.setattr("firebase_admin.auth.verify_id_token", lambda *a, **kw: {"uid":"alice","admin":True})
    assert client.post(endpoint, headers=headers, json=body).status_code == 403
    monkeypatch.setenv("TWILIO_OUTBOUND_ALLOWLIST", json.dumps({cid:[body["to"]]}))
    assert client.post(endpoint, headers=headers, json=dict(body, confirmed=False)).status_code == 403
    assert client.post(endpoint, headers=headers, json=body).status_code == 201
    assert client.post(endpoint, headers=headers, json=body).status_code == 409
    provider.calls.create.assert_called_once()


def test_signed_media_stream_and_audio(tenant, monkeypatch):
    cid, _, _ = tenant
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "fixture")
    monkeypatch.setenv("TWILIO_PUBLIC_URL", "https://voice.example.com")
    signed = RequestValidator("fixture").compute_signature("https://voice.example.com" + media_stream.PATH, {})
    assert media_stream.valid_handshake(signed) and not media_stream.valid_handshake("bad")
    sid = "CAmedia"
    telephony_service.record_call_start(sid, cid, "+15550000001", "+15550000002")
    sent = []
    def frames():
        yield {"event":"start", "start":{"callSid":sid, "streamSid":"MZtest"}}
        yield sent[-1]
        for audio in [bytes([32])*1600, bytes([255])*5600]:
            yield {"event":"media","streamSid":"MZtest","media":{"payload":base64.b64encode(audio).decode()}}
        yield {"event":"stop","streamSid":"MZtest"}
    def transcribe(raw):
        with wave.open(io.BytesIO(raw)) as wav:
            assert wav.getframerate() == 8000 and wav.getnframes() == 7200
        return "Hello", "en"
    messages = frames()
    monkeypatch.setattr(media_stream, "transcribe", transcribe)
    monkeypatch.setattr(media_stream, "playback", lambda text: bytes([255])*100)
    media_stream.bridge(SimpleNamespace(receive=lambda timeout:json.dumps(next(messages)),
                                        send=lambda frame:sent.append(json.loads(frame))))
    assert [s["event"] for s in sent] == ["media","mark","media","mark"]
    assert telephony_service.call(sid)["turns"][0]["text"] == "Hello"


def test_changed_appointment_requires_new_approval(tenant, monkeypatch):
    cid, client, headers = tenant
    appt = appointment_service.book_appointment(cid, "Example", "+15551234567", "2099-01-05", "10:00")
    endpoint = f"/api/agent/companies/{cid}/agent/chat"
    model_requests(monkeypatch, "cancel_appointment", appointment_id=appt.id)
    proposal = client.post(endpoint, headers=headers, json={"message":"cancel appointment"}).json
    appointment_service.reschedule_appointment(cid, appt.id, "2099-01-05", "14:00")
    result = client.post(endpoint, headers=headers, json={
        "conversation_id":proposal["conversation_id"], "action_id":proposal["action_id"], "decision":"confirm"})
    assert "changed" in result.json["response"]
    assert appointment_service.get_appointment(cid, appt.id).status == "scheduled"


def test_stream_encodes_raw_mulaw(monkeypatch):
    def sample(service, text):
        from pathlib import Path
        file = Path(service.static_audio_dir) / "sample.wav"
        file.write_bytes(media_stream.wav_bytes(bytes(16000)))
        return str(file)
    monkeypatch.setattr(media_stream.AudioService, "synthesize_to_file", sample)
    assert media_stream.playback("test") == bytes([255]) * 8000


def test_storage_unavailable_never_confirms(tenant, monkeypatch):
    cid, _, _ = tenant
    if appointment_service.calendar:
        import psycopg2
        monkeypatch.setattr(psycopg2, "connect", Mock(side_effect=psycopg2.OperationalError()))
        assert not appointment_service.calendar.ready()
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setattr("app.services.appointment_service.get_firestore_client", lambda: None)
    monkeypatch.setattr("app.services.company_service.get_firestore_client", lambda: None)
    with pytest.raises(RuntimeError, match="unavailable"):
        appointment_service.book_appointment(cid, "Example", "+15551234567", "2099-01-05", "10:00")
