import os
import re

from flask import Blueprint, request, jsonify, g
from google.api_core.exceptions import GoogleAPICallError
from pydantic import ValidationError
from app.core.security import require_auth, require_company_access
from app.services.agent_orchestrator import agent_orchestrator, AgentRequest
from app.services.audio_service import audio_service
from app.core.logging import logger
from app.core.monitoring import limited
from app.models.company import AgentConfig

agent_bp = Blueprint("agent_routes", __name__, url_prefix="/api/agent")


def agent_settings_payload():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object")
    if {"agent_id", "company_id", "created_at", "updated_at"} & data.keys():
        raise ValueError("Agent identity and timestamps cannot be changed")
    if data.keys() - AgentConfig.model_fields.keys():
        raise ValueError("Unknown agent setting")
    for field, limit in (("agent_name", 120), ("role", 120), ("greeting", 500),
                         ("personality", 120), ("language", 80), ("system_instructions", 3000)):
        if field in data:
            value = data[field]
            if not isinstance(value, str) or len(value.strip()) > limit or (field == "agent_name" and not value.strip()):
                raise ValueError(f"Invalid {field}. Use at most {limit} characters.")
            data[field] = value.strip()
    return data


def public_agent_profile(agent):
    return {"greeting": agent.greeting, "speech_rate": agent.speech_rate}


@agent_bp.get("/companies/<company_id>/profile")
@require_auth
@require_company_access()
def chat_profile(company_id):
    from app.api.chat import InvalidTurn, selected_chat_agent
    try:
        agent = selected_chat_agent(company_id, request.args.get("agent_id"))
    except InvalidTurn as exc:
        return jsonify(error=str(exc)), 404
    return jsonify(agent_name=agent.agent_name, **public_agent_profile(agent))


@agent_bp.get("/public/<company_id>/profile")
def widget_profile(company_id):
    from app.services.company_service import company_service
    if not os.getenv("WIDGET_SESSION_SECRET") or company_id not in os.getenv("PUBLIC_WIDGET_COMPANIES", "").split(","):
        return jsonify(error="Widget not enabled"), 404
    blocked = limited("widget", 30)
    if blocked:
        return blocked
    return jsonify(public_agent_profile(company_service.get_agent(company_id, request.args.get("agent_id"))))

@agent_bp.route("/test", methods=["POST"])
@require_auth
@require_company_access("company_id")
def test_agent():
    from app.api.chat import chat_turn
    return chat_turn(g.company_id)


@agent_bp.route("/companies/<company_id>/agent/chat", methods=["POST"])
@require_auth
@require_company_access("company_id")
def company_chat(company_id: str):
    from app.api.chat import chat_turn
    return chat_turn(company_id)


@agent_bp.route("/companies/<company_id>/conversations/<thread_id>", methods=["GET", "DELETE"])
@require_auth
@require_company_access()
def conversation(company_id, thread_id):
    from app.api.chat import close_thread, read_thread
    if request.method == "DELETE":
        return close_thread(company_id, thread_id)
    return read_thread(company_id, thread_id)


# ----------------- MULTI-AGENT STUDIO ROUTES -----------------
@agent_bp.route("/companies/<company_id>/agents", methods=["GET"])
@require_auth
@require_company_access("company_id")
def list_company_agents(company_id: str):
    from app.services.company_service import company_service
    agents = company_service.list_agents(company_id)
    return jsonify({
        "success": True,
        "agents": [a.model_dump() for a in agents]
    }), 200

@agent_bp.route("/companies/<company_id>/agents", methods=["POST"])
@require_auth
@require_company_access("company_id")
def create_company_agent(company_id: str):
    from app.services.company_service import company_service
    from app.api.billing_routes import subscription

    if g.company_role not in ("owner", "admin"):
        return jsonify(error="Only workspace owners and admins can manage agents"), 403
    try:
        data = agent_settings_payload()
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    name = data.get("agent_name")
    if not name:
        return jsonify({"success": False, "error": "Agent name is required."}), 400

    # Quota check
    existing_agents = company_service.list_agents(company_id)
    _, _, quota = subscription(company_id)

    if len(existing_agents) >= quota["max_agents"]:
        return jsonify({
            "success": False,
            "error": f"Agent limit reached for your {quota['plan_name']} plan ({quota['max_agents']} max). Please upgrade to deploy more agents."
        }), 403

    try:
        agent = company_service.create_agent(company_id, **data)
    except ValidationError:
        return jsonify(error="Invalid agent settings"), 400
    except GoogleAPICallError:
        return jsonify(error="Agent storage unavailable"), 503
    return jsonify({
        "success": True,
        "agent": agent.model_dump(),
        "message": f"Agent '{agent.agent_name}' created successfully."
    }), 201

@agent_bp.route("/companies/<company_id>/agents/<agent_id>", methods=["GET"])
@require_auth
@require_company_access("company_id")
def get_company_agent(company_id: str, agent_id: str):
    from app.services.company_service import company_service
    agent = company_service.get_agent(company_id, agent_id=agent_id)
    return jsonify({"success": True, "agent": agent.model_dump()}), 200

@agent_bp.route("/companies/<company_id>/agents/<agent_id>", methods=["PUT"])
@require_auth
@require_company_access("company_id")
def update_company_agent(company_id: str, agent_id: str):
    from app.services.company_service import company_service
    if g.company_role not in ("owner", "admin"):
        return jsonify(error="Only workspace owners and admins can manage agents"), 403
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", agent_id):
        return jsonify(error="Invalid agent ID"), 400
    try:
        updated = company_service.update_agent(company_id, agent_id, **agent_settings_payload())
    except ValidationError:
        return jsonify(error="Invalid agent settings"), 400
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except GoogleAPICallError:
        return jsonify(error="Agent storage unavailable"), 503
    if not updated:
        return jsonify({"success": False, "error": "Agent not found."}), 404
    return jsonify({"success": True, "agent": updated.model_dump(), "message": "Agent updated."}), 200

@agent_bp.route("/companies/<company_id>/agents/<agent_id>", methods=["DELETE"])
@require_auth
@require_company_access("company_id")
def delete_company_agent(company_id: str, agent_id: str):
    from app.services.company_service import company_service
    if g.company_role not in ("owner", "admin"):
        return jsonify(error="Only workspace owners and admins can manage agents"), 403
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", agent_id):
        return jsonify(error="Invalid agent ID"), 400
    success = company_service.delete_agent(company_id, agent_id)
    if not success:
        return jsonify({"success": False, "error": "Cannot delete agent or agent not found."}), 400
    return jsonify({"success": True, "message": "Agent deleted successfully."}), 200

@agent_bp.route("/companies/<company_id>/voice/preview", methods=["POST"])
@require_auth
@require_company_access("company_id")
def preview_voice(company_id: str):
    """
    Synthesizes a short voice preview sample for Edge-TTS or ElevenLabs.
    """
    from app.services.audio_service import audio_service
    blocked = limited("preview", 15)
    if blocked:
        return blocked
    data = request.get_json() or {}
    if not isinstance(data, dict):
        return jsonify(error="Expected a JSON object"), 400
    text = data.get("text", "Hello! This is a preview of your AI customer support voice on VoxAide.")
    if not isinstance(text, str) or not text.strip() or len(text) > 500:
        return jsonify(error="Preview requires 1–500 characters"), 400
    voice_model = data.get("voice_model", "en-US-JennyNeural")
    provider = data.get("provider", "edge-tts")
    elevenlabs_api_key = data.get("elevenlabs_api_key")

    base_url = request.host_url.rstrip("/")
    if request.headers.get("X-Forwarded-Proto") == "https" or "onrender.com" in request.host:
        base_url = base_url.replace("http://", "https://")

    preview_url = audio_service.generate_preview(
        text=text,
        voice_model=voice_model,
        provider=provider,
        elevenlabs_api_key=elevenlabs_api_key,
        base_url=base_url
    )

    if not preview_url:
        return jsonify({"success": False, "error": "Could not synthesize audio preview."}), 500

    return jsonify({
        "success": True,
        "preview_url": preview_url,
        "voice_model": voice_model,
        "provider": provider
    }), 200


@agent_bp.post("/public/<company_id>/chat")
def widget_chat(company_id):
    """Public chat is opt-in. No member credentials, tool execution or raw sources."""
    import os
    from itsdangerous import BadData, URLSafeTimedSerializer

    secret = os.getenv("WIDGET_SESSION_SECRET")
    if not secret or company_id not in os.getenv("PUBLIC_WIDGET_COMPANIES", "").split(","):
        return jsonify(error="Widget not enabled"), 404
    blocked = limited("widget", 30)
    if blocked:
        return blocked
    data = request.get_json()
    if not isinstance(data, dict):
        return jsonify(error="Invalid message"), 400
    message = data.get("message")
    if not isinstance(message, str) or not 1 <= len(message.strip()) <= 2000:
        return jsonify(error="Invalid message"), 400
    signer = URLSafeTimedSerializer(secret, salt="widget:" + company_id)
    try:
        conversation = signer.loads(data["session"], max_age=1800) if data.get("session") else None
    except BadData:
        return jsonify(error="Session expired"), 401
    response = agent_orchestrator.process(AgentRequest(
        company_id=company_id, message=message, conversation_id=conversation,
        channel="web_widget", agent_id=data.get("agent_id")
    ))
    return jsonify(response=response.text, session=signer.dumps(response.conversation_id))
