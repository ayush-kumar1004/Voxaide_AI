"""Deployment checks that never return credentials or customer data."""
import json
import os
import re
import time
from pathlib import Path
from threading import Lock


def frontend_origins():
    env = os.getenv("APP_ENV", "development")
    if os.getenv("DEPLOYMENT_STAGE") == "staging":
        project = os.getenv("STAGING_PROJECT_ID", "")
        if (env != "production" or project == "voxaide"
                or not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", project)
                or os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
                or json.loads(os.getenv("GOOGLE_APPLICATION_CREDENTIALS_JSON") or "{}").get("project_id") != project
                or os.getenv("FRONTEND_ORIGINS") != f"https://{project}.web.app"
                or os.getenv("RAZORPAY_KEY_ID", "").startswith("rzp_live_")):
            raise RuntimeError("Staging requires matching isolated Firebase settings and sandbox payments")
    if env in ("development", "testing"):
        return "*"
    if env != "production" or any(os.getenv(k) for k in (
            "FIRESTORE_EMULATOR_HOST", "FIREBASE_AUTH_EMULATOR_HOST")):
        raise RuntimeError("Invalid deployment environment")
    required = ["GEMINI_API_KEY", "CHROMA_DIRECTORY", "FRONTEND_ORIGINS"]
    if not os.getenv("GOOGLE_APPLICATION_CREDENTIALS"):
        required.append("GOOGLE_APPLICATION_CREDENTIALS_JSON")
    for name in required:
        if not os.getenv(name, "").strip():
            raise RuntimeError(f"Missing {name}")
    secrets = ["AUDIO_LINK_SECRET"]
    if os.getenv("PUBLIC_WIDGET_COMPANIES"):
        secrets.append("WIDGET_SESSION_SECRET")
    for name in secrets:
        if len(os.getenv(name, "").strip()) < 32:
            raise RuntimeError(f"Set an independent random {name} of at least 32 characters")
    if not Path(os.environ["CHROMA_DIRECTORY"]).is_absolute():
        raise RuntimeError("Use an absolute persistent CHROMA_DIRECTORY")
    origins = [s.strip() for s in os.environ["FRONTEND_ORIGINS"].split(",")]
    if os.getenv("DEPLOYMENT_STAGE") == "staging" and project == "voxaide-staging-4d82":
        origins.append("https://voxaide.co.in")
    if not all(re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[0-9]+)?", s) for s in origins):
        raise RuntimeError("Use comma-separated HTTPS origins without paths")
    return [re.compile("^" + re.escape(origin) + "$") for origin in origins]


_lock = Lock()
_expires = 0
_healthy = False


def ready(db):
    global _expires, _healthy
    if db is None or not os.getenv("GEMINI_API_KEY"):
        return False
    with _lock:
        if time.monotonic() >= _expires:
            try:
                db.collection("health").document("readiness").get(
                    field_paths=["ready"], retry=None, timeout=3)
                _healthy = True
            except Exception:
                _healthy = False
            _expires = time.monotonic() + (30 if _healthy else 5)
        return _healthy
