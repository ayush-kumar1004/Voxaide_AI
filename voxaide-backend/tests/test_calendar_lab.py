import pytest
from app.services.appointment_service import appointment_service as service
from app.services.company_service import company_service


def test_reversible_calendar(calendar_lab, monkeypatch):
    if not calendar_lab:
        pytest.skip("requires --calendar-lab")
    from ops.calendar_migration import migrate
    client, admin = calendar_lab
    cid = company_service.create_company(name="Calendar lab", owner_user_id="demo").id
    company = client.collection("companies").document(cid)
    docs = company.collection("appointments")
    pg = service.calendar
    with monkeypatch.context() as mp:
        mp.setattr(service, "calendar", None)
        mp.setattr("app.services.appointment_service.get_firestore_client", lambda: client)
        first = service.book_appointment(cid, "Example", "+15550123456", "2099-01-05", "11:00")
        removed = service.book_appointment(cid, "Demo", "+15550123456", "2099-01-05", "12:00")
    migrate(client, admin, cid)
    migrate(client, admin, cid)
    assert service.get_appointment(cid, first.id) == first
    assert not service.get_appointment("another", first.id)
    with pg.transaction("another") as cur:
        cur.execute("SELECT id FROM booking.appointments")
        assert not cur.fetchall()
    moved = service.reschedule_appointment(cid, first.id, "2099-01-05", "14:00")
    with pytest.raises(ValueError, match="changed"):
        pg.save(first, first.updated_at)
    cancelled = service.cancel_appointment(cid, moved.id)
    second = service.book_appointment(cid, "Example", "+15550123456", "2099-01-05", "14:00")
    with admin, admin.cursor() as cur:
        cur.execute("DELETE FROM booking.appointments WHERE company_id=%s AND id=%s",
                    (cid, removed.id))
    with pytest.raises(ValueError, match="advanced"):
        migrate(client, admin, cid)
    docs.document(first.id).update({"notes": "changed"})
    with pytest.raises(ValueError, match="diverged"):
        migrate(client, admin, cid, reverse=True)
    assert not docs.document(second.id).get().exists
    docs.document(first.id).update({"notes": first.notes})
    migrate(client, admin, cid, reverse=True)
    migrate(client, admin, cid, reverse=True)
    assert company.collection("calendar_state").document("revision").get().get("revision") == 3
    assert not docs.document(removed.id).get().exists
    with monkeypatch.context() as mp:
        mp.setattr(service, "calendar", None)
        mp.setattr("app.services.appointment_service.get_firestore_client", lambda: client)
        assert service.get_appointment(cid, first.id) == cancelled
        assert service.get_appointment(cid, second.id) == second


def test_competing_writers(calendar_lab, monkeypatch):
    if not calendar_lab:
        pytest.skip("requires --calendar-lab")
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    cid = company_service.create_company(name="Conflict lab", owner_user_id="demo").id
    gate = Barrier(2)
    save = service.calendar.save

    def synchronized(*args):
        gate.wait(timeout=10)
        return save(*args)

    monkeypatch.setattr(service.calendar, "save", synchronized)

    def book(i):
        try:
            return service.book_appointment(cid, f"Demo {i}", "+15550123456", "2099-01-05", "11:00")
        except ValueError as error:
            assert "already booked" in str(error)
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        winners = [a for a in pool.map(book, (1, 2)) if a]
    assert len(winners) == 1
    assert service.list_appointments(cid) == winners


def test_config_guards(monkeypatch):
    from app.services.booking_postgres import configured_calendar
    monkeypatch.setenv("BOOKING_STORAGE", "postgres")
    monkeypatch.delenv("BOOKING_PG_DSN", raising=False)
    with pytest.raises(RuntimeError):
        configured_calendar()
    monkeypatch.setenv("BOOKING_PG_DSN", "host=example.invalid user=api dbname=bookings sslmode=disable")
    with pytest.raises(ValueError, match="loopback"):
        configured_calendar()
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(ValueError, match="verified TLS"):
        configured_calendar()
