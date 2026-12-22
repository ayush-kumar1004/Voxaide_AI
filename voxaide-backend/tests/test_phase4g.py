"""Synthetic storefront tests with no live provider requests."""
import io
import json
import wave

import pytest

from app.core.relevance import score
from app.providers import transcription
from app.services.agent_orchestrator import agent_orchestrator
from app.services.appointment_service import appointment_service as calendar
from app.services.company_service import company_service


def test_hinglish_voice(monkeypatch):
    wav = io.BytesIO()
    with wave.open(wav, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "NONE"))
        stream.writeframes(b"\x80\x01\x80\xfe" * 800)
    spoken = "X-1 की booking 4 PM पर नहीं करनी है"
    def response(*args):
        data = json.dumps(dict(transcript=spoken, language="HI-IN"))
        return {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": data}]}}]}
    monkeypatch.setenv("GEMINI_API_KEY", "fixture")
    monkeypatch.setattr(transcription, "invoke", response)
    assert transcription.transcribe(wav.getvalue()) == (spoken, "hi")
    with pytest.raises(ValueError):
        transcription.transcribe(wav.getvalue()[:-2])


def test_model_specific_knowledge():
    cid = company_service.create_company(name="Orbit", owner_user_id="orbit-owner").id
    kb = agent_orchestrator.knowledge_svc
    for name, text in [("X10", "Orbit X10 warranty is 18 months."),
                       ("X1", "Orbit X-1 warranty is 6 months. X1 की वारंटी छह महीने है।")]:
        kb.ingest_document(company_id=cid, filename=name+".txt", content_bytes=text.encode())
    for q in ("Orbit X1 warranty", "X-1 की वारंटी क्या है?"):
        hits = kb.search(company_id=cid, query=q)
        assert [r["document_name"] for r in hits] == ["X1.txt"]
        snippet = agent_orchestrator._extract_relevant_snippet(q, hits)
        assert "18 months" not in snippet and ("6 months" in snippet or "छह" in snippet)
    assert not kb.search(company_id=cid, query="Orbit X2 warranty")
    assert score("AC", "Contact the factory") == 0
    assert score("वारंटी", "वारंटी छह महीने है") == 1


@pytest.mark.parametrize("day,clock,zone", [
    ("03/04/2099", "10 AM", "Asia/Kolkata"),
    ("2099-01-05", "13 AM", "Asia/Kolkata"),
    ("2099-01-05", "0 PM", "Asia/Kolkata"),
    ("2027-03-14", "2:30 AM", "America/New_York"),
    ("2027-11-07", "1:30 AM", "America/New_York"),
])
def test_unsafe_booking_time(day, clock, zone):
    with pytest.raises(ValueError):
        calendar.parse_datetime(day, clock, zone)


def test_clinic_visit():
    cid = company_service.create_company(name="Agra Dental", owner_user_id="clinic",
        timezone="Asia/Kolkata", business_hours={"monday_friday":"09:00 - 18:00",
        "saturday":"Closed", "sunday":"Closed"}).id

    def visit(time):
        return calendar.book_appointment(cid, "Test Patient", "+15550123456", "2099-01-05",
                                         time, duration_minutes=30, service="Dental exam")

    first = visit("12 PM")
    assert "T12:00:00+05:30" in first.start_time
    second = visit("12:30 PM")
    with pytest.raises(ValueError):
        calendar.reschedule_appointment(cid, first.id, "2099-01-05", "12:30 PM")
    assert calendar.get_appointment(cid, first.id) == first
    calendar.cancel_appointment(cid, second.id)
    moved = calendar.reschedule_appointment(cid, first.id, "2099-01-05", "12:30 PM")
    assert moved.start_time == second.start_time
    with pytest.raises(ValueError):
        visit("5:45 PM")
    assert visit("5:30 PM").end_time.endswith("18:00:00+05:30")


def test_stale_dashboard_cancellation():
    from app import app
    cid = company_service.create_company(name="Agra Clinic", owner_user_id="reception").id
    first = calendar.book_appointment(cid, "Demo", "+15550123456", "2099-01-05", "10 AM")
    new = calendar.reschedule_appointment(cid, first.id, "2099-01-05", "11 AM")
    url = f"/api/companies/{cid}/appointments/{first.id}/cancel"
    client = app.test_client()
    headers = {"Authorization": "Bearer fixture:reception"}
    result = client.post(url, headers=headers, json={"expected_version": first.updated_at})
    assert result.status_code == 400 and "changed" in result.json["error"]
    assert calendar.get_appointment(cid, first.id) == new
    result = client.post(url, headers=headers, json={"expected_version": new.updated_at})
    assert result.status_code == 200 and result.json["appointment"]["status"] == "cancelled"
