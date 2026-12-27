import json
import pytest
from app import create_app
from app.services.company_service import company_service

@pytest.fixture
def app():
    app = create_app()
    app.config["TESTING"] = True
    return app

@pytest.fixture
def client(app):
    return app.test_client()

@pytest.fixture
def auth_headers():
    return {
        "Authorization": "Bearer fixture:user_demo_company",
        "X-Company-ID": "demo_company",
        "Content-Type": "application/json"
    }

def test_voice_preview(client, auth_headers):
    """Verifies speech preview synthesis."""
    payload = {
        "text": "Testing voice preview",
        "voice_model": "en-US-JennyNeural",
        "provider": "edge-tts"
    }
    res = client.post(
        "/api/agent/companies/demo_company/voice/preview",
        headers=auth_headers,
        data=json.dumps(payload)
    )
    assert res.status_code == 200
    data = res.get_json()
    assert data["success"] is True
    assert "preview_url" in data

def test_company_quota(client, auth_headers):
    """Verifies company quota returns plan parameters."""
    res = client.get("/api/billing/companies/demo_company/quota", headers=auth_headers)
    assert res.status_code == 200
    data = res.get_json()
    assert data["success"] is True
    assert "quotas" in data
    assert "max_agents" in data["quotas"]
    assert "max_call_minutes" in data["quotas"]
