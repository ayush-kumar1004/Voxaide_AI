"""Frozen-calendar migration rehearsal for demo Firestore and local PostgreSQL only."""
from datetime import datetime
import hashlib
import json
import re
from zoneinfo import ZoneInfo

from google.cloud import firestore
from psycopg2.extras import RealDictCursor

from app.services.booking_postgres import Appointment, FIELDS, INSERT, decode


def fingerprint(rows):
    return hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def checked(cid, aid, data):
    if (set(data) != set(FIELDS) or data["company_id"] != cid or data["id"] != aid
            or not re.fullmatch(r"apt_[a-zA-Z0-9_-]+", aid)):
        raise ValueError("Appointment schema or path mismatch")
    Appointment(**data)
    ZoneInfo(data["timezone"])
    for field in ("start_time", "end_time", "created_at", "updated_at"):
        value = data[field]
        if datetime.fromisoformat(value).tzinfo is None or re.search(r"[.,]\d{7}", value):
            raise ValueError("Timestamp requires offset and microsecond precision or less")
    return data


def migrate(client, conn, cid, reverse=False):
    if (client.project != "demo-voxaide" or not (client._emulator_host or "").startswith("127.0.0.1:")
            or conn.info.host != "127.0.0.1" or conn.info.dbname != "bookings"):
        raise RuntimeError("Local migration lab only")
    company = client.collection("companies").document(cid)
    guard = company.collection("calendar_state").document("revision")
    docs = company.collection("appointments")

    @firestore.transactional
    def snapshot(tx, replacement=None, checkpoint=None):
        state = guard.get(transaction=tx)
        revision = state.get("revision") if state.exists else 0
        old = {d.id: checked(cid, d.id, d.to_dict()) for d in docs.stream(transaction=tx)}
        if replacement is None or replacement == old:
            return revision, old
        if (revision, fingerprint(old)) != checkpoint:
            raise ValueError("Firestore calendar diverged")
        if len(set(old) | set(replacement)) > 400:
            raise ValueError("Calendar exceeds single-transaction lab limit")
        for aid in old.keys() - replacement.keys():
            tx.delete(docs.document(aid))
        for aid, row in replacement.items():
            if old.get(aid) != row:
                tx.set(docs.document(aid), row)
        tx.set(guard, {"revision": revision + 1}, merge=True)

    with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("LOCK TABLE booking.appointments IN SHARE ROW EXCLUSIVE MODE")
        cur.execute("SELECT revision, fingerprint FROM booking.checkpoints WHERE company_id=%s", (cid,))
        checkpoint = cur.fetchone()
        cur.execute("SELECT * FROM booking.appointments WHERE company_id=%s", (cid,))
        target = {r["id"]: decode(r).model_dump(mode="json") for r in cur}
        if reverse:
            if not checkpoint:
                raise ValueError("Missing checkpoint")
            cur.execute("""SELECT DISTINCT ON (id) id,payload FROM booking.changes
                           WHERE company_id=%s ORDER BY id,seq DESC""", (cid,))
            journal = {r["id"]: decode(r["payload"]).model_dump(mode="json")
                       for r in cur if r["payload"] is not None}
            if journal != target:
                raise ValueError("Incomplete change journal")
            snapshot(client.transaction(), journal, (checkpoint["revision"], checkpoint["fingerprint"]))
            if snapshot(client.transaction())[1] != target:
                raise RuntimeError("Reverse comparison failed")
            return
        revision, rows = snapshot(client.transaction())
        if checkpoint:
            if checkpoint["revision"] != revision or checkpoint["fingerprint"] != fingerprint(rows) or target != rows:
                raise ValueError("Migration already advanced")
            return
        if target:
            raise ValueError("Target must be empty")
        cur.executemany(INSERT, list(rows.values()))
        cur.execute("SELECT * FROM booking.appointments WHERE company_id=%s", (cid,))
        if {r["id"]: decode(r).model_dump(mode="json") for r in cur} != rows:
            raise ValueError("Import would change appointment data")
        cur.execute("INSERT INTO booking.checkpoints VALUES (%s,%s,%s)", (cid, revision, fingerprint(rows)))
