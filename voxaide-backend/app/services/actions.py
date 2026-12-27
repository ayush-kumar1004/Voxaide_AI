"""Server-side policy for model-requested operations and explicit decisions."""
import time
import uuid
from app.models.conversation import Message
from app.services.appointment_service import appointment_service as calendar
from app.services.db_connector_service import postgres_service

MUTATIONS = {"book_appointment", "cancel_appointment", "reschedule_appointment"}


def allowed_tools(registry, request, *, only=None):
    if request.channel == "web_widget":
        return []
    schemas = registry.get_schemas()
    if only:
        schemas = [schema for schema in schemas if schema["name"] == only]
    if request.channel == "phone":
        allowed = {"check_availability", "escalate_to_human"}
        if request.metadata.get("verified_call"):
            allowed.add("book_appointment")
        return [s for s in schemas if s["name"] in allowed]
    if request.role not in ("owner", "admin"):
        return [s for s in schemas if s["name"] != "query_company_database"]
    if not any(schema["name"] == "query_company_database" for schema in schemas):
        return schemas
    try:
        config = postgres_service.load(request.company_id)
    except Exception:
        config = None
    if not config or not config["schemas"]:
        return [s for s in schemas if s["name"] != "query_company_database"]
    for schema in schemas:
        if schema["name"] == "query_company_database":
            schema["description"] += " Approved views and columns: " + str(config["schemas"])
    return schemas


def propose(request, name, args):
    cid = request.company_id
    args = dict(args)
    args.pop("company_id", None)
    approved = {
        "book_appointment": {"customer_name", "customer_phone", "date", "time", "service", "customer_email", "notes"},
        "reschedule_appointment": {"appointment_id", "new_date", "new_time"},
        "cancel_appointment": {"appointment_id", "reason"},
    }
    if not args.keys() <= approved[name] or not all(
            isinstance(value, str) and value.isprintable() and len(value) <= 300 for value in args.values()):
        raise ValueError("Provide the booking details as text.")
    if name == "book_appointment":
        if request.channel == "phone":
            args["customer_phone"] = request.metadata.get("caller_phone") or ""
        if not args.get("customer_name", "").strip() or not args.get("customer_phone", "").strip():
            raise ValueError("Please provide a name and callback number.")
        available = calendar.check_availability(cid, args["date"], args["time"])
        if not available["available"]:
            raise ValueError("I could not book your appointment. " + available["reason"])
        args["date"], args["time"] = available["start_time"][:10], available["start_time"][11:16]
        summary = (f"Book {args.get('service', 'General Consultation')} for {args['customer_name']} "
                   f"on {args['date']} at {args['time']} ({available['timezone']}) "
                   f"using {args['customer_phone']}?")
    else:
        if request.channel == "phone":
            raise ValueError("Sign in to manage an existing appointment.")
        appt = calendar.get_appointment(cid, args["appointment_id"])
        if not appt or appt.status != "scheduled":
            raise ValueError("No active appointment found.")
        summary = f"Cancel {appt.id} for {appt.customer_name} at {appt.start_time}?"
        if name == "reschedule_appointment":
            dt = calendar.parse_datetime(args["new_date"], args["new_time"], appt.timezone)
            args["new_date"], args["new_time"] = dt.date().isoformat(), dt.strftime("%H:%M")
            summary = f"Move {appt.id} for {appt.customer_name} from {appt.start_time} to {dt.isoformat()}?"
    if request.channel == "phone":
        args.pop("notes", None)
        args.pop("customer_email", None)
    for key in ("customer_email", "notes", "reason"):
        if args.get(key):
            summary += " " + key.replace("_", " ").capitalize() + " " + args[key]
    return {"id": uuid.uuid4().hex, "name": name, "args": args, "summary": summary,
            "expires": time.time() + 300,
            "version": None if name == "book_appointment" else appt.updated_at}


def decide(store, registry, thread, action_id, accept):
    action = store.claim(thread, action_id)
    text = "No changes made."
    if accept:
        if action["version"]:
            action["args"]["expected_version"] = action["version"]
        result = registry.execute(action["name"], thread.company_id, action["args"])
        if result["success"]:
            record = result["result"]
            text = record["message"]
            if action["name"] == "book_appointment":
                text += " Reference " + record["appointment_id"] + "."
        else:
            text = "Could not complete the action. " + result["error"]
    common = dict(company_id=thread.company_id, conversation_id=thread.id)
    store.append(thread, [
        Message(**common, role="user", content="Confirm" if accept else "Decline"),
        Message(**common, role="assistant", content=text),
    ])
    return text
