"""Run with a disposable local PostgreSQL cluster and the Firestore demo emulator."""
import os
import json
import shutil
import socket
import subprocess
import tempfile
import secrets
import sys
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
from google.auth.credentials import AnonymousCredentials
from google.cloud.firestore import Client
import psycopg2

if os.getenv("FIRESTORE_EMULATOR_HOST") != "127.0.0.1:18086":
    raise RuntimeError("Start the local demo Firestore emulator first")
os.environ["APP_ENV"] = "testing"
os.environ["GEMINI_API_KEY"] = ""
os.environ["POSTGRES_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "voxaide-backend"))
db = Client(project="demo-voxaide", credentials=AnonymousCredentials())
pgbin = Path(os.getenv("PG_BIN", Path(shutil.which("pg_ctl") or "/usr/bin/pg_ctl").parent))


def run_test(root, port, password):
    os.environ["CHROMA_DIRECTORY"] = str(root / "vectors")
    os.environ["POSTGRES_SSLROOTCERT"] = str(root / "cluster/server.crt")
    from app import app
    from app.tools.database_tools import QueryCompanyDatabaseTool
    from app.services.db_connector_service import postgres_service
    role_password = secrets.token_hex(24)
    endpoint = dict(host="127.0.0.1", port=port, dbname="postgres", user="support_reader")
    os.environ["POSTGRES_ACCESS_JSON"] = json.dumps({
        "demo_company": dict(endpoint, views={"order_status": ["reference", "status"]})})
    admin = psycopg2.connect(**dict(endpoint, user="fixture_admin", password=password),
                             sslmode="verify-full", sslrootcert=os.environ["POSTGRES_SSLROOTCERT"])
    with admin, admin.cursor() as cursor:
        cursor.execute("CREATE ROLE support_reader LOGIN PASSWORD %s", (role_password,))
        cursor.execute("""CREATE VIEW public.order_status AS
            SELECT 'REF123'::text AS reference, 'shipped'::text AS status, 'secret'::text AS private_note""")
        cursor.execute("GRANT SELECT ON public.order_status TO support_reader")
    admin.close()
    client = app.test_client()
    headers = {"Authorization": "Bearer fixture"}
    url = "/api/companies/demo_company/connectors/postgres"
    params = dict(endpoint, password=role_password, allowed_tables=["order_status"])
    with patch("firebase_admin.auth.verify_id_token", return_value={"uid":"user_demo_company"}), \
         patch("app.services.db_connector_service.get_firestore_client", return_value=db), \
         patch("app.api.connector_routes.get_firestore_client", return_value=db):
        result = client.post(url + "/test", headers=headers, json=params)
        assert result.status_code == 200 and result.json["tables"] == ["order_status"], result.data
        result = client.post(url, headers=headers, json=params)
        assert result.status_code == 200 and role_password not in result.text, result.data
        raw = db.document("companies/demo_company/connectors/postgres").get().to_dict()
        assert set(raw) == {"sealed"} and role_password not in str(raw)
        assert role_password not in client.get(url, headers=headers).text
        lookup = dict(view="order_status", column="reference", value="REF123")
        expected = [{"reference":"REF123", "status":"shipped"}]
        assert client.post(url+"/query", headers=headers, json=lookup).json["data"] == expected
        assert QueryCompanyDatabaseTool().execute("demo_company", **lookup)["data"] == expected
        assert client.post(url+"/query", headers=headers, json=dict(lookup, column="private_note")).status_code == 400
        assert client.post(url+"/query", headers=headers, json=dict(lookup, view="other")).status_code == 400
        assert client.post(url+"/query", headers=headers, json={"sql":"SELECT 1"}).status_code == 400
        from app.api.chat import agent_orchestrator
        from app.providers.base import LLMResponse, ToolCallRequest
        call = ToolCallRequest(name="query_company_database", arguments=lookup)
        with patch.object(agent_orchestrator.llm, "generate", return_value=LLMResponse(content="", tool_calls=[call])) as model:
            reply = client.post("/api/agent/companies/demo_company/agent/chat",
                                headers=headers, json={"message": "Where is REF123?"})
            assert "shipped" in reply.json["response"] and "secret" not in reply.text, reply.data
            assert "order_status" in str(model.call_args.kwargs["tools"])
        assert client.delete(url, headers=headers).status_code == 200
        assert postgres_service.load("demo_company") is None
    print("PostgreSQL TLS, scoped lookup, credential storage and disconnect passed")


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
    root = Path(folder)
    data = root / "cluster"
    password = secrets.token_hex(24)
    (root / "pw").write_text(password)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    def run(*args):
        subprocess.run(args, check=True, cwd=root, stdout=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=60)
    run(pgbin / "initdb", "-D", data, "-U", "fixture_admin", "-A", "scram-sha-256",
        "--pwfile", root / "pw", "--encoding=UTF8", "--locale=C")
    import ipaddress
    from datetime import datetime, timedelta, timezone
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().issuer_name(name).subject_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=2)).not_valid_after(now + timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
            .sign(key, hashes.SHA256()))
    (data / "server.crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (data / "server.key").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))
    (data / "server.key").chmod(0o600)
    # Debian packages default to a system socket directory owned by postgres.
    options = f"-h 127.0.0.1 -p {port} -c ssl=on"
    if os.name != "nt":
        options += f" -k '{root}'"
    run(pgbin / "pg_ctl", "-D", data, "-l", root / "pg.log", "-o", options, "-w", "start")
    try:
        run_test(root, port, password)
    finally:
        run(pgbin / "pg_ctl", "-D", data, "-m", "fast", "-w", "stop")
