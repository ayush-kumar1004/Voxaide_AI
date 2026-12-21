from app.core.database import get_firestore_client
from firebase_admin import firestore
import re
import json
from google.api_core.exceptions import AlreadyExists
from twilio.rest import Client
from twilio.base.exceptions import TwilioException
from app.services.actions import decide
from app.services.conversation_service import conversation_service
import os
from functools import wraps
from flask import g
from twilio.request_validator import RequestValidator
from flask import Blueprint, request, Response, jsonify
from app.core.security import require_auth, require_company_access
from app.services.telephony_service import telephony_service
from app.services.agent_orchestrator import agent_orchestrator, AgentRequest
from app.core.logging import logger

telephony_bp = Blueprint("telephony_routes", __name__)

# ==============================================================================
# TWILIO WEBHOOKS (VOICE TRANSPORT ADAPTER)
# ==============================================================================

def signed_callback(view):
    @wraps(view)
    def checked():
        secret = os.getenv("TWILIO_AUTH_TOKEN")
        origin = os.getenv("TWILIO_PUBLIC_URL", "").rstrip("/")
        if not secret or not origin.startswith("https://"):
            return jsonify(error="Telephony unavailable"), 503
        url = origin + request.path
        if request.query_string:
            url += "?" + request.query_string.decode("ascii")
        signature = request.headers.get("X-Twilio-Signature", "")
        if not signature or not RequestValidator(secret).validate(url, request.form, signature):
            return jsonify(error="Invalid callback"), 403
        account = os.getenv("TWILIO_ACCOUNT_SID")
        if account and request.values.get("AccountSid") != account:
            return jsonify(error="Invalid account"), 403
        if not re.fullmatch("CA[a-zA-Z0-9]{1,64}", request.values.get("CallSid", "")):
            return jsonify(error="Invalid call identifier"), 400
        g.telephony_origin = origin
        return view()
    return checked


@telephony_bp.route("/api/telephony/voice/inbound", methods=["POST", "GET"])
@signed_callback
def handle_inbound_call():
    """
    Twilio Inbound Voice Webhook.
    Resolves tenant by called number, logs call initiation, and returns TwiML greeting.
    """
    to_number = request.values.get("To", "")
    from_number = request.values.get("From", "")
    call_sid = request.values.get("CallSid", "")

    outbound = request.values.get("Direction") == "outbound-api"
    company_id = telephony_service.get_company_for_phone_number(from_number if outbound else to_number)
    if not company_id or not call_sid:
        return jsonify(error="Unknown call or number"), 404

    # Record call start
    telephony_service.record_call_start(
        call_sid=call_sid,
        company_id=company_id,
        from_number=from_number,
        to_number=to_number,
        direction="outbound" if outbound else "inbound"
    )

    logger.info("Inbound telephony call received", call_sid=call_sid, company_id=company_id)

    host_url = g.telephony_origin
    stream_mode = request.args.get("stream", "false").lower() in ("true", "1")
    twiml_xml = telephony_service.generate_twiml_greeting(
        company_id=company_id,
        host_url=host_url,
        stream_mode=stream_mode
    )
    return Response(twiml_xml, mimetype="text/xml")

@telephony_bp.route("/api/telephony/voice/gather", methods=["POST", "GET"])
@signed_callback
def handle_voice_gather():
    """
    Processes caller speech input through the central AgentOrchestrator,
    executes business tools / RAG, and responds with TwiML speech audio.
    """
    call_sid = request.values.get("CallSid", "")
    from_number = request.values.get("From", "")
    speech_result = request.values.get("SpeechResult", "").strip()
    call = telephony_service.call(call_sid)
    if (not call or call["status"] != "in-progress" or request.args.get("company_id") != call["company_id"]
            or call["from_number"] != from_number or call["to_number"] != request.values.get("To")):
        return jsonify(error="Unknown call or number"), 404
    company_id = call["company_id"]
    if request.args.get("decision"):
        result = phone_decision(call, request.args["decision"], request.values.get("Digits"))
        xml = telephony_service.generate_twiml_turn(result, company_id, g.telephony_origin)
        return Response(xml, mimetype="text/xml")

    if not speech_result:
        # No speech recognized
        host_url = g.telephony_origin
        xml = telephony_service.generate_twiml_turn(
            reply_text="I didn't quite catch that. Could you please repeat your question?",
            company_id=company_id,
            host_url=host_url
        )
        return Response(xml, mimetype="text/xml")

    agent_res = phone_turn(call, speech_result)

    should_hangup = False
    lower_res = agent_res.text.lower()
    if any(phrase in lower_res for phrase in ["goodbye", "have a great day", "bye for now"]):
        should_hangup = True

    host_url = g.telephony_origin
    twiml_xml = telephony_service.generate_twiml_turn(
        reply_text=agent_res.text,
        company_id=company_id,
        host_url=host_url,
        should_hangup=should_hangup, action_id=agent_res.metadata.get("action_id")
    )
    return Response(twiml_xml, mimetype="text/xml")

@telephony_bp.route("/api/telephony/voice/status", methods=["POST", "GET"])
@signed_callback
def handle_call_status():
    """Twilio status callback logging call duration and completion."""
    call_sid = request.values.get("CallSid", "")
    try:
        duration = max(0, int(request.values.get("CallDuration", 0)))
    except ValueError:
        return jsonify(error="Invalid duration"), 400
    status = request.values.get("CallStatus", "completed")

    if status not in ("completed", "failed", "busy", "no-answer", "canceled"):
        return jsonify(status="ignored")
    if not telephony_service.call(call_sid):
        return jsonify(error="Unknown call"), 404
    telephony_service.record_call_end(call_sid=call_sid, duration_seconds=duration, status=status)
    logger.info("Call status recorded", call_sid=call_sid, duration=duration, status=status)
    return jsonify({"status": "logged"}), 200

# ==============================================================================
# COMPANY TELEPHONY MANAGEMENT ENDPOINTS
# ==============================================================================

@telephony_bp.route("/api/companies/<company_id>/phone-numbers", methods=["GET"])
@require_auth
@require_company_access("company_id")
def list_company_phone_numbers(company_id: str):
    """Lists virtual phone numbers assigned to this company."""
    numbers = telephony_service.list_phone_numbers(company_id)
    destinations = outbound_destinations(company_id) if g.user["admin"] and g.company_role in ("owner", "admin") else []
    return jsonify(phone_numbers=numbers, count=len(numbers), outbound_destinations=destinations)

@telephony_bp.route("/api/companies/<company_id>/phone-numbers", methods=["POST"])
@require_auth
@require_company_access("company_id")
def register_company_phone_number(company_id: str):
    """Assigns a virtual phone number to the company."""
    data = request.get_json(silent=True) or {}
    phone_number = data.get("phone_number")
    label = data.get("label", "Support Line")

    if not phone_number:
        return jsonify({"error": "phone_number is required."}), 400

    if not g.user.get("admin"):
        return jsonify(error="Only an administrator can assign verified numbers"), 403

    try:
        number = re.sub(r"[ -]", "", phone_number)
        if not re.fullmatch(r"\+[1-9]\d{6,14}", number):
            return jsonify(error="Use E.164 format"), 400
        numbers = twilio_client().incoming_phone_numbers.list(phone_number=number, limit=1)
        if not numbers or not numbers[0].capabilities.get("voice"):
            return jsonify(error="Number not verified for voice on this account"), 403
        record = telephony_service.register_phone_number(company_id, number, label)
    except AlreadyExists:
        return jsonify(error="Number already assigned"), 409
    except (TwilioException, ValueError):
        return jsonify(error="Cannot verify Twilio number"), 503
    return jsonify({
        "message": f"Phone number {phone_number} successfully connected to company.",
        "phone_number": record
    }), 201

@telephony_bp.route("/api/companies/<company_id>/call-logs", methods=["GET"])
@require_auth
@require_company_access("company_id")
def list_company_call_logs(company_id: str):
    """Lists call logs for this company."""
    calls = telephony_service.list_call_logs(company_id)
    return jsonify({"call_logs": calls, "count": len(calls)}), 200

@telephony_bp.route("/api/companies/<company_id>/telephony/simulate-call", methods=["POST"])
@require_auth
@require_company_access("company_id")
def simulate_company_call(company_id: str):
    """
    Endpoint for dashboard live phone call simulator.
    """
    data = request.get_json() or {}
    message = data.get("message", "").strip()
    caller_phone = data.get("caller_phone", "+1 (555) 019-2834")
    call_sid = data.get("call_sid")

    if not message:
        return jsonify({"success": False, "error": "message is required."}), 400

    base_url = request.host_url.rstrip("/")
    if request.headers.get("X-Forwarded-Proto") == "https" or "onrender.com" in request.host:
        base_url = base_url.replace("http://", "https://")

    result = telephony_service.simulate_phone_call(
        company_id=company_id,
        caller_phone=caller_phone,
        user_message=message,
        call_sid=call_sid,
        base_url=base_url
    )

    return jsonify({
        "success": True,
        **result
    }), 200

def phone_turn(call, speech):
    sid = call["call_sid"]
    caller = call["to_number"] if call["direction"] == "outbound" else call["from_number"]
    response = agent_orchestrator.process(AgentRequest(
        company_id=call["company_id"], message=speech, conversation_id="call_" + sid,
        channel="phone", metadata={"caller_phone": caller, "call_sid": sid,
                                   "verified_call": bool(re.fullmatch(r"\+[1-9]\d{6,14}", caller))}
    ))
    telephony_service.record_call_turn(sid, speech, response.text)
    return response


def phone_decision(call, action_id, digit):
    sid = call["call_sid"]
    thread = conversation_service.get_or_create_conversation(
        call["company_id"], "call_" + sid, channel="phone")
    try:
        result = decide(conversation_service, agent_orchestrator.tools, thread, action_id, digit == "1")
    except ValueError:
        result = "That request has expired or was already handled. Please check your booking."
    telephony_service.record_call_turn(sid, "Confirm" if digit == "1" else "Decline", result)
    return result


def twilio_client():
    sid, token = os.getenv("TWILIO_ACCOUNT_SID"), os.getenv("TWILIO_AUTH_TOKEN")
    if not sid or not token:
        raise ValueError("Twilio not configured")
    return Client(sid, token)


def outbound_destinations(company_id):
    try:
        targets = json.loads(os.getenv("TWILIO_OUTBOUND_ALLOWLIST") or "{}").get(company_id, [])
    except (ValueError, AttributeError):
        return []
    if not isinstance(targets, list):
        return []
    return [n for n in targets if isinstance(n, str) and re.fullmatch(r"\+[1-9]\d{6,14}", n)]


@telephony_bp.post("/api/companies/<company_id>/telephony/outbound")
@require_auth
@require_company_access()
def outbound(company_id):
    if not g.user["admin"] or g.company_role not in ("owner", "admin"):
        return jsonify(error="Administrator required"), 403
    data = request.get_json()
    origin = os.getenv("TWILIO_PUBLIC_URL", "").rstrip("/")
    src, dst = data.get("from"), data.get("to")
    permitted = outbound_destinations(company_id)
    if (not origin.startswith("https://") or data.get("confirmed") is not True
            or not isinstance(permitted, list) or not isinstance(dst, str)
            or not re.fullmatch(r"\+[1-9]\d{6,14}", dst) or dst not in permitted
            or not isinstance(src, str) or telephony_service.get_company_for_phone_number(src) != company_id):
        return jsonify(error="Call not authorized"), 403
    key = data.get("request_id")
    if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key):
        return jsonify(error="Valid request ID required"), 400
    db = get_firestore_client()
    if db is None:
        return jsonify(error="Call tracking unavailable"), 503
    ref = db.collection("companies").document(company_id).collection("outbound_requests").document(key)
    try:
        ref.create({"user_id": g.user["uid"], "created_at": firestore.SERVER_TIMESTAMP})
    except AlreadyExists:
        return jsonify(error="Already submitted. Check call history before retrying."), 409
    try:
        call = twilio_client().calls.create(
            from_=src, to=dst, url=origin + "/api/telephony/voice/inbound",
            status_callback=origin + "/api/telephony/voice/status",
            status_callback_event=["completed"], time_limit=900)
    except (TwilioException, ValueError):
        return jsonify(error="Call could not be started"), 503
    ref.update({"call_sid": call.sid})
    telephony_service.record_call_start(call.sid, company_id, src, dst, "outbound")
    return jsonify(call_sid=call.sid), 201
