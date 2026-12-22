"""Dedicated calendar database. Never use the read-only customer connector."""
import os
from contextlib import contextmanager, closing
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import psycopg2
from psycopg2.extensions import parse_dsn
from psycopg2.extras import RealDictCursor

from app.models.appointment import Appointment

FIELDS = tuple(Appointment.model_fields)
COLUMNS = ", ".join(FIELDS)
INSERT = f"INSERT INTO booking.appointments ({COLUMNS}) VALUES (" + ", ".join(
    f"%({key})s" for key in FIELDS) + ")"
UPDATE = "UPDATE booking.appointments SET " + ", ".join(
    f"{key}=%({key})s" for key in FIELDS if key not in ("company_id", "id", "created_at")
) + " WHERE company_id=%(company_id)s AND id=%(id)s AND updated_at=%(previous)s"


def decode(row):
    for field in ("start_time", "end_time", "created_at", "updated_at"):
        zone = ZoneInfo(row["timezone"]) if field in ("start_time", "end_time") else timezone.utc
        if isinstance(row[field], str):
            row[field] = datetime.fromisoformat(row[field])
        row[field] = row[field].astimezone(zone).isoformat()
    return Appointment(**row)


class Calendar:
    def __init__(self, dsn):
        config = parse_dsn(dsn)
        if not all(config.get(k) for k in ("host", "user", "dbname")):
            raise ValueError("Incomplete booking database settings")
        local = (os.getenv("APP_ENV") == "testing" and config["host"] == "127.0.0.1"
                 and "hostaddr" not in config and "service" not in config)
        if os.getenv("APP_ENV") == "testing" and not local:
            raise ValueError("Tests require loopback")
        if not local and config.get("sslmode") != "verify-full":
            raise ValueError("Booking database requires verified TLS")
        self.config = dict(config, connect_timeout=5, options="-c statement_timeout=5000 -c lock_timeout=3000")

    @contextmanager
    def transaction(self, cid):
        if not cid or "/" in cid:
            raise ValueError("Invalid company")
        try:
            with closing(psycopg2.connect(**self.config)) as conn:
                with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
                    cur.execute("SET LOCAL ROLE booking_app")
                    cur.execute("SET LOCAL row_security = on")
                    cur.execute("SELECT set_config('voxaide.company_id', %s, true)", (cid,))
                    yield cur
        except psycopg2.errors.ExclusionViolation:
            raise ValueError("The requested time is already booked.") from None
        except psycopg2.Error:
            raise RuntimeError("Calendar storage unavailable") from None

    def records(self, cid, scheduled=False, aid=None):
        query = f"SELECT {COLUMNS} FROM booking.appointments WHERE company_id=%s"
        params = [cid]
        if scheduled:
            query += " AND status='scheduled'"
        if aid is not None:
            query += " AND id=%s"
            params.append(aid)
        with self.transaction(cid) as cur:
            cur.execute(query, params)
            return [decode(row) for row in cur]

    def save(self, appointment, previous):
        with self.transaction(appointment.company_id) as cur:
            # Serialize each calendar before touching the GiST exclusion index.
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                        (appointment.company_id,))
            cur.execute(INSERT if previous is None else UPDATE,
                        dict(appointment.model_dump(mode="json"), previous=previous))
            if cur.rowcount != 1:
                raise ValueError("The appointment changed. Refresh before trying again.")

    def ready(self):
        try:
            with self.transaction("readiness") as cur:
                cur.execute(f"SELECT {COLUMNS} FROM booking.appointments LIMIT 0")
                cur.execute("""SELECT row_security_active('booking.appointments')
                    AND has_table_privilege('booking.appointments','INSERT')
                    AND has_table_privilege('booking.appointments','UPDATE') AS ok""")
                return cur.fetchone()["ok"]
        except RuntimeError:
            return False


def configured_calendar():
    mode = os.getenv("BOOKING_STORAGE", "firestore")
    if mode == "firestore":
        return None
    if mode != "postgres" or not os.getenv("BOOKING_PG_DSN"):
        raise RuntimeError("Invalid booking storage configuration")
    return Calendar(os.environ["BOOKING_PG_DSN"])
