from concurrent.futures import ThreadPoolExecutor

from flask import Flask
import pytest
from app.core import monitoring
from app.core.logging import logger


def test_private_metrics(monkeypatch):
    token = "fixture-only-" * 4
    monkeypatch.setenv("METRICS_TOKEN", token)
    app = Flask(__name__)
    monitoring.install(app)
    client = app.test_client()
    assert client.get("/metrics").status_code == 404
    assert client.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 404
    r = client.get("/private-user-123?key=private-value", headers={"X-Request-ID": "untrusted"})
    assert len(r.headers["X-Request-ID"]) == 32
    res = client.get("/metrics", headers={"Authorization": "Bearer " + token})
    assert res.status_code == 200 and res.headers["Cache-Control"] == "no-store"
    assert b'endpoint="unmatched",status="404"} 1' in res.data
    assert b"private" not in res.data and token.encode() not in res.data
    monkeypatch.setenv("METRICS_TOKEN", "short")
    with pytest.raises(RuntimeError):
        monitoring.install(Flask(__name__))


def test_limits(monkeypatch):
    clock = [1]
    monkeypatch.setattr(monitoring, "monotonic", lambda: clock[0])
    limits = monitoring.Limits(capacity=2)
    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(lambda _: limits.allow("alice", 12), range(60))) == 12
    assert limits.allow("bob", 1)
    assert not limits.allow("third", 1)
    clock[0] += 60
    assert limits.allow("third", 1)
    assert limits.allow("alice", 12)


def test_contact_throttled(monkeypatch):
    from app import app
    monkeypatch.setitem(app.extensions, "limits", monitoring.Limits())
    client = app.test_client()
    for i in range(10):
        assert client.post("/api/contact", json={}, headers={"X-Forwarded-For": str(i)}).status_code == 400
    res = client.post("/api/contact", json={})
    assert res.status_code == 429 and res.headers["Retry-After"] == "60"
    assert client.get("/health").status_code == 200
    assert client.get("/metrics").status_code == 404


def test_sensitive_log_fields():
    data = logger._sanitize({"nested": [{"customer_phone": "private", "apiKey": "private"}],
                             "error": "private", "company_id": "private", "request_id": "ok"})
    assert "private" not in str(data) and data["request_id"] == "ok"


def test_malformed_booking_and_preview():
    from app import app
    from app.services.company_service import company_service
    cid = company_service.create_company(name="Limits", owner_user_id="limituser").id
    headers = {"Authorization": "Bearer fixture:limituser"}
    client = app.test_client()
    for body in (["bad"], {"customer_name": {"unexpected": 1}}):
        response = client.post(f"/api/companies/{cid}/appointments", json=body, headers=headers)
        assert response.status_code == 400
    for body in (["bad"], {"text": "x" * 501}):
        response = client.post(f"/api/agent/companies/{cid}/voice/preview", json=body, headers=headers)
        assert response.status_code == 400


def test_alert_correlation(monkeypatch):
    from unittest.mock import Mock
    app = Flask(__name__)
    monitoring.install(app)
    warn = Mock()
    monkeypatch.setattr(logger, "warning", warn)

    @app.get("/failure/<tenant>")
    def failure(tenant):
        return "", 503

    res = app.test_client().get("/failure/private-company?phone=private-phone")
    warn.assert_called_once()
    assert warn.call_args.kwargs["request_id"] == res.headers["X-Request-ID"]
    assert warn.call_args.kwargs["endpoint"] == "failure"
    assert "private" not in str(warn.call_args)
