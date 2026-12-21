"""Structured lookups against explicitly approved, tenant-specific PostgreSQL views."""
import json
import os
import re

import psycopg2
from psycopg2 import sql
from cryptography.fernet import Fernet, InvalidToken

from app.core.database import get_firestore_client


def _policy(cid):
    try:
        spec = json.loads(os.getenv("POSTGRES_ACCESS_JSON") or "{}")[cid]
        if not isinstance(spec["views"], dict) or not spec["views"]:
            raise ValueError()
        return spec
    except (KeyError, ValueError, TypeError):
        raise ValueError("No PostgreSQL access policy configured for this company.") from None


def _vault():
    try:
        return Fernet(os.environ["POSTGRES_ENCRYPTION_KEY"].encode())
    except (KeyError, ValueError):
        raise ValueError("Connector encryption is not configured.") from None


def _document(cid):
    db = get_firestore_client()
    if not db:
        raise ValueError("Connector storage unavailable.")
    return db.collection("companies").document(cid).collection("connectors").document("postgres")


def _identifier(value):
    return isinstance(value, str) and re.fullmatch("[a-zA-Z_][a-zA-Z0-9_]{0,62}", value)


class PostgresConnectorService:
    def _connect(self, cid, params):
        policy = _policy(cid)
        if (not isinstance(params, dict) or params.get("connection_string")
                or not all(str(params.get(k, "")) == str(policy.get(k)) for k in ("host", "port", "dbname", "user"))
                or not isinstance(params.get("password"), str) or not params["password"]):
            raise ValueError("Use the approved company endpoint and database role.")
        options = dict(host=policy["host"], port=int(policy["port"]), dbname=policy["dbname"],
                       user=policy["user"], password=params["password"], sslmode="verify-full",
                       connect_timeout=5, options="-c default_transaction_read_only=on -c statement_timeout=3000 -c search_path=pg_catalog")
        if os.getenv("POSTGRES_SSLROOTCERT"):
            options["sslrootcert"] = os.environ["POSTGRES_SSLROOTCERT"]
        return psycopg2.connect(**options)

    def inspect(self, cid, params):
        policy = _policy(cid)
        conn = self._connect(cid, params)
        try:
            with conn.cursor() as cur:
                cur.execute("""SELECT rolsuper OR rolcreaterole OR rolcreatedb OR rolbypassrls OR rolreplication
                               FROM pg_roles WHERE rolname = current_user""")
                if cur.fetchone()[0]:
                    raise ValueError("Use a dedicated restricted PostgreSQL role.")
                cur.execute("""SELECT table_name, column_name FROM information_schema.columns
                               WHERE table_schema = 'public' AND table_name IN
                               (SELECT table_name FROM information_schema.views WHERE table_schema = 'public')""")
                visible = set(cur.fetchall())
                return {name: fields for name, fields in policy["views"].items()
                        if _identifier(name) and isinstance(fields, list) and fields and
                        all(_identifier(col) and (name, col) in visible for col in fields)}
        finally:
            conn.close()

    def save(self, cid, params):
        selected = params.get("allowed_tables")
        if not isinstance(selected, list) or not selected or not all(_identifier(n) for n in selected):
            raise ValueError("Select at least one approved view.")
        vault = _vault()
        available = self.inspect(cid, params)
        if not set(selected) <= available.keys():
            raise ValueError("Selected views are not approved or visible.")
        data = {k: params[k] for k in ("host", "port", "dbname", "user")}
        data.update(company_id=cid, allowed_tables=sorted(set(selected)), sslmode="verify-full",
                    schemas={k: available[k] for k in selected})
        # Bind credentials to the company and endpoint inside the encrypted payload.
        sealed = vault.encrypt(json.dumps(dict(data, password=params["password"])).encode()).decode()
        _document(cid).set({"sealed": sealed})
        return data

    def load(self, cid, *, credentials=False):
        doc = _document(cid).get().to_dict()
        if not doc:
            return None
        try:
            data = json.loads(_vault().decrypt(doc["sealed"].encode()))
        except (InvalidToken, KeyError, AttributeError):
            raise ValueError("Reconfigure this connector with the current encryption key.") from None
        if data["company_id"] != cid:
            raise ValueError("Invalid connector.")
        policy = _policy(cid)
        data["schemas"] = {k: v for k, v in data["schemas"].items() if policy["views"].get(k) == v}
        data["allowed_tables"] = list(data["schemas"])
        if not credentials:
            del data["password"]
        return data

    def lookup(self, cid, view, column, value):
        data = self.load(cid, credentials=True)
        if (not data or not _identifier(view) or not _identifier(column)
                or column not in data["schemas"].get(view, [])
                or not isinstance(value, str) or not 1 <= len(value) <= 128):
            raise ValueError("Only configured view and column lookups are available.")
        fields = data["schemas"][view]
        query = sql.SQL("SELECT {} FROM {} WHERE {} = %s LIMIT 6").format(
            sql.SQL(", ").join(map(sql.Identifier, fields)), sql.Identifier("public", view),
            sql.Identifier(column))
        conn = self._connect(cid, data)
        try:
            with conn.cursor() as cur:
                cur.execute(query, (value,))
                rows = cur.fetchall()
                if len(rows) > 5:
                    raise ValueError("Use a more specific identifier.")
                return [{k: str(v)[:250] if v is not None else None for k, v in zip(fields, row)}
                        for row in rows]
        finally:
            conn.close()

    def execute_safe_query(self, *args, **kwargs):
        return {"success": False, "error": "Security violation: raw SQL is disabled."}


postgres_service = PostgresConnectorService()
