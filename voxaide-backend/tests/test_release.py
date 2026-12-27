from unittest.mock import Mock
import pytest
from app import app, create_app
from app.core import release
from app.providers.gemini_provider import GeminiProvider

provider_generate = GeminiProvider.generate


def test_readiness(monkeypatch):
    assert app.test_client().get("/ready").status_code == 503
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setattr(release, "_expires", 0)
    db = Mock()
    get = db.collection.return_value.document.return_value.get
    assert release.ready(db) and release.ready(db)
    get.assert_called_once_with(field_paths=["ready"], retry=None, timeout=3)
    monkeypatch.setattr(release, "_expires", 0)
    get.side_effect = TimeoutError()
    assert not release.ready(db)


def test_readiness_opens_local_index_before_serving(monkeypatch):
    from app.services.knowledge_service import knowledge_service

    monkeypatch.setattr("app.ready", lambda db: True)
    open_index = Mock(side_effect=[RuntimeError("index unavailable"), None])
    monkeypatch.setattr(knowledge_service.vector_store, "open_index", open_index)
    client = app.test_client()
    assert client.get("/ready").status_code == 503
    assert client.get("/ready").status_code == 200
    assert open_index.call_count == 2


def test_origin_policy(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("FIRESTORE_EMULATOR_HOST", raising=False)
    with pytest.raises(RuntimeError):
        release.frontend_origins()
    for key, value in dict(CHROMA_DIRECTORY=str(tmp_path), GEMINI_API_KEY="example",
                           FRONTEND_ORIGINS="https://app.example.com",
                           GOOGLE_APPLICATION_CREDENTIALS_JSON="{}", AUDIO_LINK_SECRET="a"*32).items():
        monkeypatch.setenv(key, value)
    client = create_app().test_client()
    for origin in ("https://app.example.com.evil", "https://appXexample.com", "null"):
        assert "Access-Control-Allow-Origin" not in client.get("/health", headers={"Origin": origin}).headers
    origin = "https://app.example.com"
    assert client.get("/health", headers={"Origin": origin}).headers["Access-Control-Allow-Origin"] == origin
    assert client.options("/api/agent/public/demo/chat", headers={"Origin": "https://widget.example"}).headers["Access-Control-Allow-Origin"] == "*"
    monkeypatch.setenv("FIRESTORE_EMULATOR_HOST", "localhost:1234")
    with pytest.raises(RuntimeError):
        release.frontend_origins()


def test_contact_invalid():
    for payload in ([], {"email": []}, {"email": "a@b", "message": "a"*5001, "fullName": "A"}):
        response = app.test_client().post("/api/contact", json=payload)
        assert response.status_code == 400
        assert response.headers["Cache-Control"] == "no-store"


def test_audio_retention(tmp_path):
    import os
    from app.services.audio_service import AudioService
    old = tmp_path / ("speech_" + "a"*32 + ".mp3")
    current = tmp_path / ("speech_" + "b"*32 + ".mp3")
    unrelated = tmp_path / "speech_user.mp3"
    for file in (old, current, unrelated):
        file.touch()
        if file != current:
            os.utime(file, (1, 1))
    AudioService(str(tmp_path)).purge_expired()
    assert not old.exists() and current.exists() and unrelated.exists()


def test_embedding_failure_never_writes_mock_vectors(monkeypatch):
    from app.providers.embedding_provider import GeminiEmbeddingProvider
    from app.providers.gemini_http import ProviderError
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(ProviderError):
        GeminiEmbeddingProvider().embed_documents(["synthetic"])


def test_incomplete_action_is_never_executed():
    from app.providers.gemini_http import ProviderError, output_parts
    with pytest.raises(ProviderError):
        output_parts({"candidates": [{"finishReason": "MAX_TOKENS"}]})


def test_staging_boundary(monkeypatch, tmp_path):
    for name in ("GOOGLE_APPLICATION_CREDENTIALS", "FIRESTORE_EMULATOR_HOST", "FIREBASE_AUTH_EMULATOR_HOST"):
        monkeypatch.delenv(name, raising=False)
    for key, value in dict(DEPLOYMENT_STAGE="staging", APP_ENV="production", STAGING_PROJECT_ID="vox-staging",
                           GOOGLE_APPLICATION_CREDENTIALS_JSON='{"project_id":"vox-staging"}',
                           FRONTEND_ORIGINS="https://vox-staging.web.app", GEMINI_API_KEY="fixture",
                           AUDIO_LINK_SECRET="a"*32, CHROMA_DIRECTORY=str(tmp_path)).items():
        monkeypatch.setenv(key, value)
    assert release.frontend_origins()
    for key, value in dict(STAGING_PROJECT_ID="voxaide", APP_ENV="development",
                           FRONTEND_ORIGINS="https://voxaide.web.app", RAZORPAY_KEY_ID="rzp_live_example",
                           GOOGLE_APPLICATION_CREDENTIALS_JSON='{"project_id":"voxaide"}').items():
        with monkeypatch.context() as patch:
            patch.setenv(key, value)
            with pytest.raises(RuntimeError):
                release.frontend_origins()


def test_staging_model_and_fallback(monkeypatch):
    from app.providers import gemini_provider as provider
    response = {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "OK"}]}}]}
    calls = Mock(side_effect=[provider.ProviderError(404), response])
    monkeypatch.setattr(provider, "invoke", calls)
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.1-flash-lite")
    assert provider.GeminiProvider().model_name == "gemini-3.1-flash-lite"
    result = provider_generate(provider.GeminiProvider("old-model"), "test")
    assert result.content == "OK" and calls.call_args.args[1] == "gemini-3.1-flash-lite"


def test_custom_domain_cors(monkeypatch, tmp_path):
    for key in ("GOOGLE_APPLICATION_CREDENTIALS", "FIRESTORE_EMULATOR_HOST", "FIREBASE_AUTH_EMULATOR_HOST"):
        monkeypatch.delenv(key, raising=False)
    for key, value in dict(DEPLOYMENT_STAGE="staging", APP_ENV="production", STAGING_PROJECT_ID="voxaide-staging-4d82",
                           GOOGLE_APPLICATION_CREDENTIALS_JSON='{"project_id":"voxaide-staging-4d82"}',
                           FRONTEND_ORIGINS="https://voxaide-staging-4d82.web.app", GEMINI_API_KEY="fixture",
                           AUDIO_LINK_SECRET="a"*32, CHROMA_DIRECTORY=str(tmp_path)).items():
        monkeypatch.setenv(key, value)
    client = create_app().test_client()
    for origin in ("https://voxaide.co.in", "https://voxaide-staging-4d82.web.app"):
        assert client.get("/health", headers={"Origin": origin}).headers["Access-Control-Allow-Origin"] == origin
    for origin in ("http://voxaide.co.in", "https://voxaide.co.in.example.org", "https://boxaid.co.in"):
        assert "Access-Control-Allow-Origin" not in client.get("/health", headers={"Origin": origin}).headers
