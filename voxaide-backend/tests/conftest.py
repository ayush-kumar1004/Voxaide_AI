"""Install isolation before test collection imports the Flask application."""
import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["APP_ENV"] = "testing"
for key in list(os.environ):
    if key.startswith(("GOOGLE_", "GEMINI_", "FIREBASE_", "RAZORPAY_", "TWILIO_", "ELEVENLABS_", "PUBLIC_WIDGET_", "WIDGET_", "AUDIO_LINK_", "POSTGRES_")):
        del os.environ[key]

# Chroma may hold files open until process exit on Windows.
_scratch = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ["CHROMA_DIRECTORY"] = _scratch.name


@pytest.fixture(autouse=True)
def isolate_providers(monkeypatch, tmp_path):
    import socket
    import edge_tts
    import firebase_admin
    from firebase_admin import auth, firestore
    from app.services.audio_service import audio_service

    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected network or Firebase access in unit test")

    def verify(token, *, check_revoked):
        assert check_revoked
        if not token.startswith("fixture:"):
            raise ValueError("Invalid fixture token")
        return {"uid": token.split(":", 1)[1]}

    async def save(self, path):
        Path(path).write_bytes(b"ID3-test")

    monkeypatch.setattr(firebase_admin, "initialize_app", forbidden)
    monkeypatch.setattr(firestore, "client", forbidden)
    from app.providers.gemini_provider import GeminiProvider, LLMResponse
    monkeypatch.setattr(GeminiProvider, "generate", lambda *a, **kw: LLMResponse(content="Test response"))
    original = socket.socket.connect

    def offline(sock, address):
        # Windows asyncio uses loopback for its internal socket pair.
        if isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1"):
            return original(sock, address)
        forbidden()

    monkeypatch.setattr(socket.socket, "connect", offline)
    monkeypatch.setattr(auth, "verify_id_token", verify)
    monkeypatch.setattr(edge_tts.Communicate, "save", save)
    monkeypatch.setattr(audio_service, "static_audio_dir", str(tmp_path))


@pytest.fixture
def twilio_post(monkeypatch):
    from twilio.request_validator import RequestValidator
    origin = "https://voice.example.com"
    monkeypatch.setenv("TWILIO_PUBLIC_URL", origin)
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "fixture-secret")

    def post(client, path, data):
        signature = RequestValidator("fixture-secret").compute_signature(origin + path, data)
        return client.post(path, data=data, headers={"X-Twilio-Signature": signature})

    return post
