-- Draft only. Run in the disposable rehearsal cluster, never in a customer database.
CREATE EXTENSION btree_gist;
CREATE SCHEMA booking;
CREATE TABLE booking.appointments (
    company_id text NOT NULL CHECK (company_id <> ''),
    id text NOT NULL CHECK (id <> ''),
    customer_name text NOT NULL,
    customer_phone text NOT NULL,
    customer_email text,
    service text NOT NULL,
    start_time timestamptz NOT NULL,
    end_time timestamptz NOT NULL,
    timezone text NOT NULL,
    status text NOT NULL CHECK (status IN ('scheduled','cancelled','completed','no_show')),
    notes text,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    PRIMARY KEY (company_id,id),
    CHECK (end_time > start_time),
    EXCLUDE USING gist (
        company_id WITH =, tstzrange(start_time,end_time,'[)') WITH &&
    ) WHERE (status = 'scheduled')
);
ALTER TABLE booking.appointments ENABLE ROW LEVEL SECURITY;
ALTER TABLE booking.appointments FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_scope ON booking.appointments
    USING (company_id = current_setting('voxaide.company_id',true))
    WITH CHECK (company_id = current_setting('voxaide.company_id',true));
GRANT USAGE ON SCHEMA booking TO booking_app;
GRANT SELECT, INSERT, UPDATE ON booking.appointments TO booking_app;
