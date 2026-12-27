"""Parse fully specified booking requests without guessing missing details."""
import re
from calendar import month_name
from datetime import date


_MONTHS = {month.lower(): i for i, month in enumerate(month_name) if month}
_MONTH_PATTERN = "|".join(_MONTHS)
_REQUEST = re.compile(r"^\s*(?:please\s+)?(?:book|schedule)\b", re.I)
_SLOT_PREFIX = (
    rf"^\s*(?:please\s+)?(?:book|schedule)\s+(?P<service>[\w -]{{3,65}}?)\s+(?:on|for)\s+"
    rf"(?P<date>\d{{4}}-\d{{2}}-\d{{2}}|(?:{_MONTH_PATTERN})\s+\d{{1,2}}(?:st|nd|rd|th)?[,]?\s+\d{{4}})"
    r"\s+at\s+(?P<hour>\d{1,2})"
)
_SLOT = re.compile(
    _SLOT_PREFIX + r"(?::(?P<minute>\d{2}))?\s*(?P<period>[ap]\s*\.?\s*m\.?)(?=\W|$)", re.I,
)
_MM24_SLOT = re.compile(_SLOT_PREFIX + r":(?P<minute>\d{2})(?=[.,;](?!\d)|$)", re.I)
_CONTACT = re.compile(
    r"^[\s.,;]*(?:my name is|the name is|name:)\s+(?P<name>[^.,;\n?]{2,70})"
    r"[.,;]\s*(?:my phone number is|phone number is|phone:)\s*"
    r"(?P<phone>\+?[\d ()-]{7,25})[.!]?\s*$", re.I,
)
_AMBIGUOUS = re.compile(r"\b(?:and|or|cancel|reschedule|instead|maybe|unless|ignore|urgent|emergency)\b", re.I)


def is_explicit_booking_request(text):
    return bool(_REQUEST.match(text))


def parse_booking_slot(text):
    match = _SLOT.match(text) or _MM24_SLOT.match(text)
    if not match or _AMBIGUOUS.search(match["service"]):
        return None
    try:
        spoken_date = match["date"]
        if spoken_date[0].isdigit():
            day = date.fromisoformat(spoken_date)
        else:
            month, ordinal, year = spoken_date.lower().replace(",", "").split()
            day = date(int(year), _MONTHS[month], int(re.sub(r"\D", "", ordinal)))
        minute, hour = int(match["minute"] or 0), int(match["hour"])
        period = match.groupdict().get("period")
        if period:
            if not 1 <= hour <= 12:
                return None
            hour = hour % 12 + (12 if period.lower().startswith("p") else 0)
        if hour > 23 or minute > 59:
            return None
    except (ValueError, KeyError):
        return None
    return {"service": match["service"].strip(), "date": day.isoformat(), "time": f"{hour:02d}:{minute:02d}"}, match.end()


def parse_booking_request(text):
    slot = parse_booking_slot(text)
    if not slot:
        return None
    args, end = slot
    contact = _CONTACT.fullmatch(text[end:])
    if not contact:
        return None
    name = contact["name"].strip()
    phone = re.sub(r"[ ()-]", "", contact["phone"])
    if (not all(ch.isalpha() or ch in " '-" for ch in name)
            or not re.fullmatch(r"\+?[0-9]{7,15}", phone)):
        return None
    return {**args, "customer_name": name, "customer_phone": phone}


def spoken_booking_review(args):
    day = date.fromisoformat(args["date"])
    hour, minute = map(int, args["time"].split(":"))
    clock = f"{hour % 12 or 12}" + (f":{minute:02d}" if minute else "") + (" A M" if hour < 12 else " P M")
    return (f"Please confirm {args['service']} for {month_name[day.month]} {day.day}, "
            f"{day.year}, at {clock}, clinic time.")
