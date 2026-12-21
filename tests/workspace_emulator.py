"""Run only via the local Firestore emulator. No application credentials required."""
import hmac
import io
import os
import re
import sys
import tempfile
import uuid
from pathlib import Path
from unittest.mock import patch

if not re.fullmatch(r"127\.0\.0\.1:\d+", os.getenv("FIRESTORE_EMULATOR_HOST", "")):
    raise RuntimeError("Local Firestore emulator required")

os.environ["APP_ENV"] = "testing"
os.environ["GEMINI_API_KEY"] = ""
os.environ["RAZORPAY_KEY_SECRET"] = "fixture"
os.environ["RAZORPAY_KEY_ID"] = "fixture"
scratch = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ["CHROMA_DIRECTORY"] = scratch.name
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "voxaide-backend"))

from google.auth.credentials import AnonymousCredentials
from google.cloud.firestore import Client
from app import app
from app.api import billing_routes, chat
from app.services.knowledge_service import knowledge_service
from app.services.conversation_service import ConversationService
from app.models.conversation import Message

db = Client(project="demo-voxaide", credentials=AnonymousCredentials())
client = app.test_client()
suffix = uuid.uuid4().hex
alice = {"Authorization": "Bearer alice" + suffix}
bob = {"Authorization": "Bearer bob" + suffix}


def workspace(headers):
    res = client.post("/api/companies/workspace", headers=headers)
    assert res.status_code == 200, res.data
    return res.json["company_id"]


def exercise_calendar(cid, other):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from app.services.appointment_service import AppointmentService

    barrier = Barrier(2)
    def compete(time):
        service = AppointmentService()
        barrier.wait(timeout=10)
        try:
            return service.book_appointment(
                company_id=cid, date_str="2099-01-05", time_str=time, duration_minutes=45,
                customer_name="Fixture", customer_phone="+15550001111")
        except ValueError as exc:
            assert "booked" in str(exc) or "available" in str(exc), exc
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        winners = [a for a in pool.map(compete, ["10:00", "10:15"]) if a]
    assert len(winners) == 1, winners
    aid = winners[0].id
    assert len(AppointmentService().list_appointments(cid)) == 1
    assert AppointmentService().get_appointment(other, aid) is None
    AppointmentService().reschedule_appointment(cid, aid, "2099-01-05", "12:00")
    assert not AppointmentService().check_availability(cid, "2099-01-05", "12:10")["available"]
    assert AppointmentService().check_availability(cid, "2099-01-05", "10:15")["available"]
    AppointmentService().cancel_appointment(cid, aid)
    assert AppointmentService().get_appointment(cid, aid).status == "cancelled"
    assert AppointmentService().check_availability(cid, "2099-01-05", "12:00")["available"]
    print("Calendar concurrency, restart, reschedule and cancellation passed")


def exercise():
    cid = workspace(alice)
    other = workspace(bob)
    assert cid != other and workspace(alice) == cid
    exercise_calendar(cid, other)
    from app.services.telephony_service import TelephonyService
    from app.providers.base import ToolCallRequest, LLMResponse
    from twilio.request_validator import RequestValidator
    number = "+1555" + str(int(suffix[:6], 16)).zfill(8)
    TelephonyService().register_phone_number(cid, number)
    assert TelephonyService().get_company_for_phone_number(number) == cid
    origin = "https://voice.example.com"
    def callback(path, body):
        with patch.dict(os.environ, TWILIO_AUTH_TOKEN="fixture", TWILIO_PUBLIC_URL=origin, TWILIO_ACCOUNT_SID=""):
            path = "/api/telephony/voice/" + path
            signature = RequestValidator("fixture").compute_signature(origin + path, body)
            res = client.post(path, data=body, headers={"X-Twilio-Signature":signature})
            assert res.status_code == 200, res.data
            return res
    data = dict(CallSid="CA"+suffix, From="+15551230000", To=number)
    callback("inbound", data)
    booking = LLMResponse(content="", tool_calls=[ToolCallRequest(
        name="book_appointment", arguments=dict(customer_name="Guest", date="2099-01-05", time="15:30")
    )])
    with patch.object(chat.agent_orchestrator.llm, "generate", return_value=booking):
        response = callback("gather?company_id=" + cid, dict(data, SpeechResult="Book a visit"))
    from xml.etree import ElementTree as ET
    from urllib.parse import urlsplit
    action = urlsplit(ET.fromstring(response.data).find("Gather").get("action"))
    for _ in range(2):
        callback("gather?" + action.query, dict(data, Digits="1"))
    callback("status", dict(data, CallStatus="completed", CallDuration="48"))
    from app.services.appointment_service import AppointmentService
    assert len(AppointmentService().list_appointments(cid, status="scheduled")) == 1
    log, = TelephonyService().list_call_logs(cid)
    assert log["duration_seconds"] == 48 and log["status"] == "completed"
    assert len(log["turns"]) == 6
    assert not TelephonyService().list_call_logs(other)
    print("Persistent phone routing, DTMF confirmation, replay protection and call logs passed")
    path = "/api/companies/" + cid
    assert client.get(path, headers=alice).status_code == 200
    assert client.get(path, headers=bob).status_code == 403
    oid, pid = "order_" + suffix, "pay_" + suffix
    payload = {"company_id": cid, "plan_id": "growth", "amount": 1, "currency": "INR"}
    base = "/api/billing/razorpay/"
    with patch.object(billing_routes, "provider", return_value={"id": oid}) as provider:
        order = client.post(base + "create-order", headers=alice, json=payload)
        assert order.json["amount"] == 799900
        assert provider.call_args.kwargs["json"]["amount"] == 799900
    receipt = {"company_id": cid, "razorpay_order_id": oid, "razorpay_payment_id": pid,
               "razorpay_signature": hmac.digest(b"fixture", f"{oid}|{pid}".encode(), "sha256").hex()}
    payment = {"id": pid, "order_id": oid, "amount": 1, "currency": "INR", "status": "captured"}
    verify = base + "verify-payment"
    with patch.object(billing_routes, "provider", return_value=payment):
        assert client.post(verify, headers=alice, json=receipt).status_code == 409
        payment["amount"] = 799900
        assert client.post(verify, headers=bob, json=dict(receipt, company_id=other)).status_code == 409
        assert client.post(verify, headers=alice, json=receipt).status_code == 200
        doc = db.collection("companies").document(cid)
        sub = doc.get().to_dict()["subscription"]
        assert sub["plan_id"] == "growth"
        assert client.post(verify, headers=alice, json=receipt).status_code == 200
        assert doc.get().to_dict()["subscription"] == sub
    # Clear just this synthetic tenant's local vectors and answer from Firestore.
    upload = client.post(path + "/knowledge/upload", headers=alice, data={
        "file": (io.BytesIO(b"Orbit headphones have a thirty day return window."), "returns.txt")})
    assert upload.status_code == 201, upload.data
    document = upload.json["document"]["id"]
    knowledge_service.vector_store.delete_company_namespace(cid)
    endpoint = "/api/agent/companies/" + cid + "/agent/chat"
    with patch.object(chat.agent_orchestrator.llm, "generate", side_effect=RuntimeError()), \
         patch.object(chat, "transcribe", return_value=("How long is it?", "en")), \
         patch.object(chat.audio_service, "synthesize_speech_url", return_value=None):
        typed = client.post(endpoint, headers=alice, json={"message": "Orbit headphones return window"})
        assert "thirty day" in typed.json["response"], typed.data
        spoken = client.post(endpoint, headers=alice, data={
            "audio": (io.BytesIO(b"fixture"), "audio.wav", "audio/wav"),
            "conversation_id": typed.json["conversation_id"]})
        assert "thirty day" in spoken.json["response"], spoken.data
        assert spoken.json["sources"][0]["document_id"] == document
    assert knowledge_service.delete_document(cid, document)
    assert not knowledge_service.search(cid, "Orbit headphones")

    # Read the mixed thread through a second service with no local state.
    store = ConversationService()
    thread = store.get_or_create_conversation(cid, user_id="alice" + suffix)
    for mode in ("web_text", "web_voice"):
        common = dict(company_id=cid, conversation_id=thread.id, metadata={"channel": mode})
        store.append(thread, [Message(**common, role="user", content=mode),
                              Message(**common, role="assistant", content="reply")])
        store = ConversationService()
        thread = store.get_conversation(cid, thread.id)
    messages = store.get_recent_messages(thread.id, cid)
    assert [m["content"] for m in messages] == ["web_text", "reply", "web_voice", "reply"]
    assert not store.get_recent_messages(thread.id, other)
    assert store.list_conversations(cid)[0]["channel"] == "mixed"
    url = "/api/agent/companies/" + cid + "/conversations/" + thread.id
    assert len(client.get(url, headers=alice).json["messages"]) == 4
    assert client.delete(url, headers=alice).status_code == 200
    assert ConversationService().get_conversation(cid, thread.id).status == "completed"
    assert client.get(url, headers=alice).status_code == 404
    db.collection("company_members").document(cid + "_alice" + suffix).delete()
    assert client.get(path, headers=alice).status_code == 403
    assert client.post("/api/companies/workspace", headers=alice).status_code == 403


with patch("app.core.database.get_firestore_client", return_value=db), \
     patch("app.services.company_service.get_firestore_client", return_value=db), \
     patch("app.services.appointment_service.get_firestore_client", return_value=db), \
     patch("app.services.telephony_service.get_firestore_client", return_value=db), \
     patch("app.services.knowledge_service.get_firestore_client", return_value=db), \
     patch("app.services.conversation_service.get_firestore_client", return_value=db), \
     patch.object(billing_routes, "get_firestore_client", return_value=db), \
     patch("firebase_admin.auth.verify_id_token", side_effect=lambda token, **kw: {"uid": token}):
    exercise()
print("Workspace isolation, mixed conversation persistence, revocation and payment transaction checks passed")
