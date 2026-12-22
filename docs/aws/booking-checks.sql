BEGIN;
SET LOCAL ROLE booking_app;
DO $$
DECLARE r booking.appointments%ROWTYPE;
BEGIN
  IF EXISTS (SELECT FROM booking.appointments) THEN RAISE EXCEPTION 'scope missing'; END IF;
  PERFORM set_config('voxaide.company_id','a',true);
  IF EXISTS (SELECT FROM booking.appointments WHERE company_id <> 'a')
    THEN RAISE EXCEPTION 'tenant leak'; END IF;
  SELECT * INTO STRICT r FROM booking.appointments WHERE id='1';
  IF r.company_id <> 'a' THEN RAISE EXCEPTION 'wrong tenant'; END IF;
  r.id := 'test-adjacent';
  r.company_id := 'c';
  BEGIN
    INSERT INTO booking.appointments SELECT r.*;
    RAISE EXCEPTION 'cross-tenant write allowed';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
  r.company_id := 'a';
  BEGIN
    INSERT INTO booking.appointments SELECT r.*;
    RAISE EXCEPTION 'overlap allowed';
  EXCEPTION WHEN exclusion_violation THEN NULL;
  END;
  r.start_time := r.end_time;
  r.end_time := r.end_time + interval '1 hour';
  INSERT INTO booking.appointments SELECT r.*;
  UPDATE booking.appointments SET status='cancelled' WHERE id='test-adjacent';
  r.id := 'test-replacement';
  INSERT INTO booking.appointments SELECT r.*;
  PERFORM set_config('voxaide.company_id','b',true);
  SELECT * INTO STRICT r FROM booking.appointments WHERE id='1';
  IF r.company_id <> 'b' OR EXISTS (SELECT FROM booking.appointments WHERE company_id <> 'b')
    THEN RAISE EXCEPTION 'tenant switch failed'; END IF;
END $$;
ROLLBACK;
