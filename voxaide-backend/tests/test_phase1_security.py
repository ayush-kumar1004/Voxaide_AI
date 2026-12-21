import pytest

from app import app, create_app
from app.core.database import get_firestore_client
from app.services.company_service import company_service
from app.services.conversation_service import ConversationService


@pytest.fixture
def client():
    return app.test_client()


OWNER = {"Authorization": "Bearer fixture:user_demo_company"}


@pytest.mark.parametrize("path", [
    "/api/companies/demo_company",
    "/api/companies/demo_company/connectors/postgres",
    "/api/agent/companies/demo_company/agents",
    "/api/billing/companies/demo_company/quota",
    "/api/companies/demo_company/appointments",
    "/api/companies/demo_company/knowledge/documents",
    "/api/companies/demo_company/call-logs",
])
def test_identity_and_membership_required(client, path):
    forged = {"Authorization": "Bearer dev_token_demo_company", "X-Test-User-Id": "user_demo_company"}
    assert client.get(path, headers=forged).status_code == 401
    assert client.get(path, headers={"X-Test-User-Id": "user_demo_company"}).status_code == 401
    forged["Authorization"] = "Bearer fixture:outsider"
    assert client.get(path, headers=forged).status_code == 403
    assert client.get(path, headers=OWNER).status_code == 200


def test_testing_ignores_credentials(monkeypatch):
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS_JSON", "invalid")
    monkeypatch.setattr("app.core.database._firestore_client", object())
    assert get_firestore_client() is None
    assert create_app().testing


def test_no_implicit_membership(client):
    assert company_service.get_company("unknown") is None
    assert not company_service.verify_user_access("user_unknown", "unknown")
    assert client.post("/talk").status_code == 401
    assert client.post("/api/companies/workspace").status_code == 401
    assert client.post("/api/companies/demo_company/phone-numbers",
                       headers=OWNER, json={"phone_number": "+15550101"}).status_code == 403


def test_unauthorized_provider_events(client, twilio_post, monkeypatch):
    path = "/api/telephony/voice/inbound?company_id=demo_company"
    with monkeypatch.context() as missing:
        missing.delenv("TWILIO_AUTH_TOKEN")
        assert client.post(path).status_code == 503
    assert twilio_post(client, path, {"To": "+19999990123", "CallSid": "CAfixture"}).status_code == 404
    assert client.post(path).status_code == 403
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", "test")
    assert client.post("/api/billing/webhook/razorpay", json={},
                       headers={"X-Razorpay-Signature": "invalid"}).status_code == 403


def test_widget_session_is_scoped(client, monkeypatch):
    base = "/api/agent/public/demo_company/chat"
    assert client.post(base, json={"message": "Hi"}).status_code == 404
    monkeypatch.setenv("PUBLIC_WIDGET_COMPANIES", "demo_company,other")
    monkeypatch.setenv("WIDGET_SESSION_SECRET", "test")
    result = client.post(base, json={"message": "Hi"}).json
    assert set(result) == {"response", "session"}
    payload = {"message": "More", "session": result["session"]}
    assert client.post(base, json=payload).status_code == 200
    assert client.post("/api/agent/public/other/chat", json=payload).status_code == 401


def test_external_conversation_id_cannot_replace_history():
    service = ConversationService()
    first = service.get_or_create_conversation("first")
    other = service.get_or_create_conversation("second", first.id)
    assert other.id != first.id
    assert service.get_conversation("first", first.id) == first


def test_viewer_cannot_manage_company(client, monkeypatch):
    monkeypatch.setattr(company_service, "membership", lambda *_: {"role": "viewer"})
    assert client.post("/api/companies/demo_company/knowledge/upload", headers=OWNER).status_code == 403
    assert client.get("/api/companies/demo_company/connectors/postgres", headers=OWNER).status_code == 403


def test_audio_requires_signed_link(client):
    from app.services.audio_service import audio_service
    url = audio_service.synthesize_speech_url("hello")
    assert client.get(url).status_code == 200
    assert client.get(url.split("?")[0]).status_code == 403
    assert client.get(url.replace("speech_", "changed_")).status_code == 403
