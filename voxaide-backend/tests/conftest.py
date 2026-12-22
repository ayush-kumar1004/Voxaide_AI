"""Install isolation before test collection imports the Flask application."""
import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["APP_ENV"] = "testing"
for key in ("BOOKING_STORAGE", "BOOKING_PG_DSN", "FIRESTORE_EMULATOR_HOST", "METRICS_TOKEN"):
    os.environ.pop(key, None)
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


def pytest_addoption(parser):
    parser.addoption("--pg-bin", help="Use a disposable native cluster instead of Docker for --calendar-lab")
    parser.addoption("--calendar-lab", action="store_true", help="Start disposable local PostgreSQL and Firestore emulator")


@pytest.fixture(scope="session", autouse=True)
def calendar_lab(request):
    if not request.config.getoption("--calendar-lab"):
        yield None
        return
    import secrets
    import socket
    import subprocess
    import time
    from contextlib import closing
    import psycopg2
    from google.cloud.firestore import Client
    from google.auth.credentials import AnonymousCredentials
    from app.services.appointment_service import appointment_service
    from app.services.booking_postgres import configured_calendar

    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "scripts"))
    from booking_lab import IMAGE, docker, local_engine, output
    binary = request.config.getoption("--pg-bin")
    if not binary:
        local_engine()
    jar = Path.home() / ".cache/firebase/emulators/cloud-firestore-emulator-v1.19.8.jar"
    if not jar.is_file():
        pytest.fail("Install cached Firestore emulator v1.19.8")
    name = "voxaide-4d-" + secrets.token_hex(6)
    password = secrets.token_hex(24)
    runtime = secrets.token_hex(24)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    host = f"127.0.0.1:{port}"
    # Windows javapath can launch a child JVM which survives termination of the shim.
    settings = subprocess.check_output(["java", "-XshowSettings:properties", "-version"],
                                        stderr=subprocess.STDOUT, text=True)
    home = next(line.split(" = ", 1)[1] for line in settings.splitlines() if "java.home = " in line)
    executable = Path(home) / "bin" / ("java.exe" if os.name == "nt" else "java")
    java = subprocess.Popen([str(executable), "-Xmx256m", "-jar", str(jar), "--host", "127.0.0.1",
                             "--port", str(port), "--project_id", "demo-voxaide"],
                            stdout=subprocess.DEVNULL, cwd=_scratch.name)
    old = appointment_service.calendar
    started = False
    try:
        if binary:
            base = Path(_scratch.name)
            data = base / "pgdata"
            def run(tool, *args):
                exe = Path(binary) / (tool + (".exe" if os.name == "nt" else ""))
                subprocess.run([exe, "-D", data, *args], check=True, cwd=base,
                               env={k:v for k,v in os.environ.items() if not k.upper().startswith("PG")})
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                pgport = probe.getsockname()[1]
            pw = base / "init-password"
            pw.write_text(password + "\n")
            run("initdb", "-U", "postgres", "--auth=scram-sha-256", "--pwfile=" + str(pw),
                "-E", "UTF8", "--locale=C")
            pw.unlink()
            with (data / "postgresql.conf").open("a") as config:
                config.write(f"\nlisten_addresses='127.0.0.1'\nport={pgport}\nunix_socket_directories=''\n")
            run("pg_ctl", "-l", base / "pg.log", "-w", "start")
            started = True
            with closing(psycopg2.connect(host="127.0.0.1", port=pgport, user="postgres",
                                          password=password, dbname="postgres")) as setup:
                setup.autocommit = True
                with setup.cursor() as cur:
                    cur.execute("CREATE DATABASE bookings")
        else:
            docker("run", "--pull=never", "-d", "--name", name, "-p", "127.0.0.1::5432",
                   "--tmpfs", "/var/lib/postgresql/data:size=256m", "-e", "POSTGRES_DB=bookings",
                   "-e", "POSTGRES_PASSWORD", IMAGE, env=dict(os.environ, POSTGRES_PASSWORD=password))
            started = True
            pgport = output("port", name, "5432/tcp").split(":")[-1]
        params = dict(host="127.0.0.1", port=pgport, dbname="bookings", sslmode="disable", connect_timeout=2)
        for _ in range(60):
            if java.poll() is not None:
                pytest.fail("Emulator stopped")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    pass
                admin = psycopg2.connect(**params, user="postgres", password=password)
                break
            except (OSError, psycopg2.OperationalError):
                time.sleep(1)
        else:
            pytest.fail("Local services timed out")
        with closing(admin), pytest.MonkeyPatch.context() as mp:
            with admin, admin.cursor() as cur:
                cur.execute("CREATE ROLE booking_app NOLOGIN; CREATE ROLE api LOGIN PASSWORD %s IN ROLE booking_app", (runtime,))
                for file in ("booking-lab.sql", "booking-journal.sql"):
                    cur.execute((root / "docs/aws" / file).read_text())
            mp.setenv("BOOKING_STORAGE", "postgres")
            mp.setenv("BOOKING_PG_DSN", psycopg2.extensions.make_dsn(**params, user="api", password=runtime))
            appointment_service.calendar = configured_calendar()
            assert appointment_service.calendar.ready()
            mp.setenv("FIRESTORE_EMULATOR_HOST", host)
            client = Client(project="demo-voxaide", credentials=AnonymousCredentials())
            try:
                yield client, admin
            finally:
                client.close()
    finally:
        appointment_service.calendar = old
        java.terminate()
        java.wait(timeout=10)
        if started and binary:
            run("pg_ctl", "-m", "fast", "-w", "stop")
        elif started:
            docker("rm", "-f", name)
