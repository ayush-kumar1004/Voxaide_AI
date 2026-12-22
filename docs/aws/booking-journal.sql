-- Run as schema owner in a fresh migration lab, never as booking_app.
CREATE TABLE booking.checkpoints (
    company_id text PRIMARY KEY,
    revision bigint NOT NULL,
    fingerprint text NOT NULL
);
CREATE TABLE booking.changes (
    seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    company_id text NOT NULL,
    id text NOT NULL,
    payload jsonb
);
CREATE FUNCTION booking.record_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        INSERT INTO booking.changes(company_id,id,payload) VALUES (OLD.company_id, OLD.id, NULL);
    ELSE
        IF TG_OP = 'UPDATE' AND (OLD.company_id, OLD.id) <> (NEW.company_id, NEW.id)
            THEN RAISE EXCEPTION 'Appointment identity is immutable'; END IF;
        INSERT INTO booking.changes(company_id,id,payload) VALUES (NEW.company_id, NEW.id, to_jsonb(NEW));
    END IF;
    RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION booking.record_change() FROM PUBLIC;
CREATE TRIGGER change_log AFTER INSERT OR UPDATE OR DELETE ON booking.appointments
FOR EACH ROW EXECUTE FUNCTION booking.record_change();
