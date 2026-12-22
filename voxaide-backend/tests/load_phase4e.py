"""Explicit local-only mixed workload. Run with --calendar-lab and -s."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import io
import math
from threading import Thread
from time import perf_counter
import wave

import pytest
import requests
from werkzeug.serving import make_server

from app import app
from app.api import chat
from app.providers.base import LLMResponse
from app.services.company_service import company_service
from app.services.appointment_service import appointment_service


@pytest.mark.parametrize("workers", [8, 16])
def test_mixed_load(calendar_lab, monkeypatch, workers):
    if not calendar_lab:
        pytest.fail("Run with --calendar-lab")
    assert appointment_service.calendar.ready()
    question = "What is the return window for Orbit headphones?"
    monkeypatch.setattr(chat, "transcribe", lambda raw: (question, "en"))

    def answer(**kwargs):
        context = kwargs["system_instruction"]
        matches = [days for days in (21, 37) if f"{days} days" in context]
        return LLMResponse(content=str(matches))

    monkeypatch.setattr(chat.agent_orchestrator.llm, "generate", answer)
    user = f"load{workers}"
    tenants = []
    for days in (21, 37):
        cid = company_service.create_company(name=f"Shop {days}", owner_user_id=user).id
        company_service.add_member(cid, user + "b")
        chat.agent_orchestrator.knowledge_svc.ingest_document(
            company_id=cid, filename=f"policy{days}.txt",
            content_bytes=f"Orbit headphones can be returned within {days} days with a receipt.".encode())
        tenants.append(cid)
    wav = io.BytesIO()
    with wave.open(wav, "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", "NONE"))
        audio.writeframes(bytes(3200))
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def work(i):
        cid, days = tenants[i % 2], (21, 37)[i % 2]
        root = f"http://127.0.0.1:{server.server_port}/api"
        url = f"{root}/agent/companies/{cid}/agent/chat"
        timings = {}
        with requests.Session() as client:
            client.trust_env = False
            client.headers["Authorization"] = "Bearer fixture:" + user + ("b" if i % 4 >= 2 else "")

            def post(kind, path, expected, **kwargs):
                start = perf_counter()
                res = client.post(path, timeout=30, allow_redirects=False, **kwargs)
                timings[kind] = (perf_counter() - start) * 1000
                assert res.status_code == expected, (kind, res.status_code)
                assert res.headers["X-Request-ID"]
                return res.json()

            text = post("text", url, 200, json={"message": question})
            voice = post("voice", url, 200, data={"conversation_id": text["conversation_id"]},
                         files={"audio": ("test.wav", wav.getvalue(), "audio/wav")})
            assert voice["conversation_id"] == text["conversation_id"] and voice["audio_url"]
            for reply in (text, voice):
                assert reply["sources"][0]["document_name"] == f"policy{days}.txt"
                assert reply["response"] == str([days]), reply["response"]
            booking = post("booking", f"{root}/companies/{cid}/appointments", 201, json={
                "customer_name": "Demo", "customer_phone": "+15550123456",
                "date": (date(2099, 1, 5) + timedelta(weeks=i // 2)).isoformat(), "time": "10:00"})
            assert booking["appointment"]["company_id"] == cid
        return timings, text["conversation_id"]

    try:
        before = perf_counter()
        sessions = workers * 3
        with ThreadPoolExecutor(workers) as pool:
            results = list(pool.map(work, range(sessions)))
        elapsed = perf_counter() - before
        assert len({thread_id for _, thread_id in results}) == sessions
        assert all(len(appointment_service.list_appointments(cid)) == sessions // 2 for cid in tenants)
        print(f"LOAD {sessions*3} requests, {workers} clients, {elapsed:.2f}s, {sessions*3/elapsed:.2f} requests/s")
        for kind in ("text", "voice", "booking"):
            samples = sorted(row[kind] for row, _ in results)
            print(f"LOAD {kind} p50={samples[len(samples)//2-1]:.1f} p95={samples[math.ceil(.95*len(samples))-1]:.1f} ms")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
