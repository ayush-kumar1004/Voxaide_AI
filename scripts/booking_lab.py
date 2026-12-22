"""Synthetic appointments only. Local Docker socket, no TCP or cloud connections."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import time
from zoneinfo import ZoneInfo

from backend import local_engine, output, docker

IMAGE = "postgres@sha256:b05ed042e6779f57c6a9b67eb475035c254a7ac8b6dfb1280491aa5bd83da3b8"
NAME = "voxaide-booking-lab"
LABEL = "voxaide.synthetic=bookings-v1"
DATA = "/var/lib/postgresql/data"
ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs/aws"
BACKUPS = ROOT / ".local/booking-backups"
TIMES = ("start_time", "end_time", "created_at", "updated_at")


def sql(name, query, *, capture_errors=False):
    result = docker("exec", "-i", "-u", "postgres", name, "psql", "-XAtq",
                    "-v", "ON_ERROR_STOP=1", "-d", "bookings", input=query.encode(),
                    stderr=subprocess.PIPE if capture_errors else None,
                    stdout=subprocess.PIPE)
    return result.stdout.decode().strip()


def start(name, temporary=False):
    storage = ["--tmpfs", DATA + ":size=256m"] if temporary else [
        "--mount", f"type=volume,src={NAME},dst={DATA}"]
    docker("run", "-d", "--pull=never", "--network=none", "--label", LABEL,
           "--name", name, *storage, "-e", "POSTGRES_DB=bookings", IMAGE,
           "bash", "-ec", 'export POSTGRES_PASSWORD=$(cat /proc/sys/kernel/random/uuid); '
           'exec docker-entrypoint.sh postgres -c listen_addresses=',
           stdout=subprocess.DEVNULL)


def wait(name):
    for _ in range(60):
        # The entrypoint uses a temporary server before exec-ing postgres as PID 1.
        if subprocess.run(["docker", "exec", name, "sh", "-c",
                           'test "$(cat /proc/1/comm)" = postgres && pg_isready -U postgres -d bookings'],
                          stdout=subprocess.DEVNULL).returncode == 0:
            return
        time.sleep(1)
    raise RuntimeError("PostgreSQL startup timed out")


def up():
    if NAME in output("ps", "-a", "--format", "{{.Names}}").splitlines():
        if NAME not in output("ps", "-a", "--filter", "label=" + LABEL,
                              "--format", "{{.Names}}").splitlines():
            raise RuntimeError("Unrelated container")
        if output("inspect", "--format", "{{.State.Running}}", NAME) != "true":
            docker("start", NAME)
    else:
        if NAME not in output("volume", "ls", "-q").splitlines():
            docker("volume", "create", "--label", LABEL, NAME)
        if NAME not in output("volume", "ls", "--filter", "label=" + LABEL, "-q").splitlines():
            raise RuntimeError("Unrelated volume")
        start(NAME)
    wait(NAME)
    if sql(NAME, "SHOW listen_addresses;"):
        raise RuntimeError("Expected socket-only database")
    if not sql(NAME, "SELECT to_regclass('booking.appointments');"):
        sql(NAME, "BEGIN; CREATE ROLE booking_app NOLOGIN;\n" +
            (DOC / "booking-lab.sql").read_text() + "\nCOMMIT;")
    print("Local PostgreSQL", sql(NAME, "SHOW server_version;"))


def normalize(path, row):
    if path != f"companies/{row['company_id']}/appointments/{row['id']}" or path.count("/") != 3:
        raise ValueError("Document identity mismatch")
    ZoneInfo(row["timezone"])
    row = row.copy()
    for key in TIMES:
        raw = row[key]
        instant = datetime.fromisoformat(raw)
        if instant.tzinfo is None or re.search(r"[.,]\d{7}", raw):
            raise ValueError("Ambiguous or over-precise timestamp")
        row[key] = instant.astimezone(timezone.utc).isoformat()
    return row


def fixtures():
    for company in ("a", "b"):
        for i, status in enumerate(("scheduled", "cancelled", "completed", "no_show"), 1):
            yield normalize(f"companies/{company}/appointments/{i}", dict(
                id=str(i), company_id=company, customer_name="Fixture Ω", customer_phone="000",
                customer_email=None, notes=None, service="Demo", status=status,
                timezone="Asia/Kolkata", start_time=f"2027-03-0{i}T10:00:00+05:30",
                end_time=f"2027-03-0{i}T11:00:00+05:30",
                created_at="2026-12-01T00:00:00+00:00", updated_at="2026-12-02T00:00:00+00:00"))


def migrate(rows):
    payload = base64.b64encode(json.dumps(rows).encode()).decode()
    sql(NAME, f"""
    BEGIN;
    CREATE TEMP TABLE batch ON COMMIT DROP AS
      SELECT * FROM jsonb_populate_recordset(NULL::booking.appointments,
        convert_from(decode('{payload}','base64'),'UTF8')::jsonb);
    INSERT INTO booking.appointments SELECT * FROM batch ON CONFLICT (company_id,id) DO NOTHING;
    DO $$ BEGIN
      IF EXISTS (SELECT * FROM batch EXCEPT SELECT * FROM booking.appointments)
      THEN RAISE EXCEPTION 'Conflicting duplicate'; END IF;
    END $$;
    COMMIT;
    """, capture_errors=True)


def collision_test(target):
    # Run only on a throwaway restored copy, after parity verification.
    def book(i):
        try:
            sql(target, f"""
                BEGIN;
                SET LOCAL ROLE booking_app;
                SET LOCAL voxaide.company_id = 'a';
                INSERT INTO booking.appointments
                SELECT company_id, 'race-{i}', customer_name, customer_phone, customer_email,
                       service, start_time + interval '7 days', end_time + interval '7 days',
                       timezone, status, notes, created_at, updated_at
                FROM booking.appointments WHERE id='1';
                SELECT pg_sleep(0.5);
                COMMIT;
            """, capture_errors=True)
            return 1
        except subprocess.CalledProcessError as error:
            if b"exclusion constraint" not in error.stderr:
                raise
            return 0

    with ThreadPoolExecutor(max_workers=2) as pool:
        winners = sum(pool.map(book, (1, 2)))
    if winners != 1 or sql(target, "SELECT count(*) FROM booking.appointments WHERE id LIKE 'race-%';") != "1":
        raise RuntimeError("Double booking")
    print("PASS one winner for two competing bookings")


def verify(name):
    actual = json.loads(sql(name, """SET TIME ZONE 'UTC';
      SELECT json_agg(a ORDER BY company_id,id) FROM booking.appointments a;"""))
    if actual != list(fixtures()):
        raise RuntimeError("Full appointment comparison failed")
    sql(name, (DOC / "booking-checks.sql").read_text())
    print("PASS 8 appointments, tenant rules, conflicts, adjacent slots and cancellation", name)


def restore(file, checksum):
    data = file.read_bytes()
    if not secrets.compare_digest(hashlib.sha256(data).hexdigest(), checksum):
        raise ValueError("Backup checksum mismatch")
    target = NAME + "-" + secrets.token_hex(6)
    before = time.monotonic()
    start(target, temporary=True)
    try:
        wait(target)
        sql(target, "CREATE ROLE booking_app NOLOGIN;")
        docker("exec", "-i", "-u", "postgres", target, "pg_restore", "--exit-on-error",
               "--single-transaction", "-d", "bookings", input=data)
        verify(target)
        print(f"PASS isolated recovery in {time.monotonic()-before:.1f}s")
        collision_test(target)
    finally:
        docker("rm", "-f", target, stdout=subprocess.DEVNULL)


def backup():
    verify(NAME)
    BACKUPS.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=BACKUPS) as folder:
        stage = Path(folder) / "verified"
        stage.mkdir()
        file = stage / "bookings.dump"
        with file.open("xb") as stream:
            docker("exec", "-u", "postgres", NAME, "pg_dump", "-Fc", "bookings", stdout=stream)
        checksum = hashlib.sha256(file.read_bytes()).hexdigest()
        restore(file, checksum)
        file.with_suffix(".sha256").write_text(checksum + "\n")
        dest = BACKUPS / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + secrets.token_hex(4))
        stage.rename(dest)
        print("Verified backup", dest.name, checksum)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["up", "rehearse", "backup", "restore", "scheduled"])
    parser.add_argument("--snapshot")
    args = parser.parse_args()
    local_engine()
    if args.action == "restore":
        if not re.fullmatch(r"\d{8}T\d{6}Z-[a-f0-9]{8}", args.snapshot or ""):
            parser.error("Supply --snapshot with the verified directory name")
        file = BACKUPS / args.snapshot / "bookings.dump"
        restore(file, file.with_suffix(".sha256").read_text().strip())
        return
    if args.action == "scheduled" and NAME not in output("ps", "--format", "{{.Names}}").splitlines():
        raise SystemExit("Lab offline, no backup taken")
    up()
    if args.action == "up":
        return
    if args.action == "rehearse":
        rows = list(fixtures())
        migrate(rows)
        migrate(rows)
        try:
            migrate([dict(rows[0], notes="changed")])
        except subprocess.CalledProcessError as error:
            if b"Conflicting duplicate" not in error.stderr:
                raise
            print("PASS conflicting duplicate rejected")
        else:
            raise RuntimeError("Conflicting duplicate accepted")
    backup()


if __name__ == "__main__":
    main()
