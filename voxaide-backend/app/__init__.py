import os
import json
from datetime import datetime
from pathlib import Path
from threading import Lock, Thread
from flask import Flask, Response, g, request, jsonify, send_from_directory
from flask_cors import CORS
from app.core.release import frontend_origins, ready
import firebase_admin
from firebase_admin import credentials
from dotenv import load_dotenv

from app.core.security import require_auth
from app.core.monitoring import install, limited
from app.core.logging import logger

TESTING = os.environ.get("APP_ENV") == "testing"
if not TESTING and os.getenv("DEPLOYMENT_STAGE") != "staging":
    load_dotenv()

def create_app():
    app = Flask(__name__, static_folder=None)
    app.config.update(TESTING=TESTING, MAX_CONTENT_LENGTH=12 * 1024 * 1024)
    install(app)

    origins = frontend_origins()
    CORS(app, origins=origins, always_send=False)

    @app.after_request
    def response_policy(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.path.startswith(("/api/", "/talk", "/reset", "/ready")):
            response.headers["Cache-Control"] = "no-store"
        if request.path.startswith("/api/agent/public/") or request.path == "/widget.js":
            response.headers["Access-Control-Allow-Origin"] = "*"
            if request.method == "OPTIONS":
                response.headers["Access-Control-Allow-Headers"] = "Content-Type"
                response.headers["Access-Control-Allow-Methods"] = "POST, GET, OPTIONS"
        return response

    index_warm_lock = Lock()
    index_warming_started = False

    def warm_knowledge_index():
        from app.services.knowledge_service import knowledge_service
        try:
            knowledge_service.vector_store.open_index()
        except Exception as exc:
            logger.warning("Knowledge index warmup failed", failure=type(exc).__name__)

    @app.get("/ready")
    def readiness():
        nonlocal index_warming_started
        from app.services.appointment_service import appointment_service
        # Start opening the index after the worker forks, alongside core readiness.
        # Knowledge requests can still open it on demand via the index lock.
        if not app.config["TESTING"]:
            with index_warm_lock:
                if not index_warming_started:
                    index_warming_started = True
                    Thread(target=warm_knowledge_index, daemon=True).start()
        calendar = appointment_service.calendar
        if not ready(db) or (calendar is not None and not calendar.ready()):
            return jsonify(status="unavailable"), 503
        return jsonify(status="ready")

    @app.route('/health', methods=['GET'])
    def health():
        status = {"status": "healthy", "version": os.getenv("RENDER_GIT_COMMIT", "local")[:12]}
        if os.getenv("DEPLOYMENT_STAGE") == "staging":
            status["staging_project"] = os.environ["STAGING_PROJECT_ID"]
        return jsonify(status), 200

    @app.route('/static/audio/<path:filename>', methods=['GET'])
    def serve_static_audio(filename):
        from app.services.audio_service import audio_service, valid_playback
        if not valid_playback(filename, request.args.get("token", "")):
            return jsonify(error="Invalid or expired audio link"), 403
        if not (Path(audio_service.static_audio_dir) / filename).is_file():
            if request.method == "HEAD":
                return Response(status=200 if audio_service.playback_pending(filename) else 404,
                                mimetype="audio/mpeg", headers={"Cache-Control": "private, no-store"})
            stream = audio_service.stream_playback(filename)
            first = next(stream, None)
            if first is None:
                return jsonify(error="Audio unavailable"), 404

            def audio_chunks():
                yield first
                yield from stream

            response = Response(audio_chunks(), mimetype="audio/mpeg",
                                headers={"Cache-Control": "private, no-store"})
            response.call_on_close(stream.close)
            return response
        try:
            response = send_from_directory(audio_service.static_audio_dir, filename)
            response.headers["Cache-Control"] = "private, no-store"
            return response
        except Exception as e:
            return jsonify({"error": "Audio file not found"}), 404

    @app.route('/widget.js', methods=['GET'])
    def serve_widget_script():
        static_dir = os.path.join(os.path.dirname(__file__), "static")
        response = send_from_directory(static_dir, "widget.js", mimetype="application/javascript")
        response.headers["Cache-Control"] = "public, max-age=3600"
        return response

    # Firebase Admin SDK Initialization
    db = None
    if not TESTING:
        from app.core.database import get_firestore_client
        if not firebase_admin._apps:
            raw = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS_JSON")
            if raw:
                key = json.loads(raw)
                key["private_key"] = key["private_key"].replace("\\n", "\n")
                firebase_admin.initialize_app(credentials.Certificate(key))
            elif os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"):
                firebase_admin.initialize_app()
        db = get_firestore_client()

    # Register Multi-Tenant Core Blueprints
    from app.api.company_routes import company_bp
    from app.api.agent_routes import agent_bp
    from app.api.knowledge_routes import knowledge_bp
    from app.api.appointment_routes import appointment_bp
    from app.api.billing_routes import billing_bp
    from app.api.connector_routes import connector_bp
    app.register_blueprint(company_bp)
    app.register_blueprint(agent_bp)
    app.register_blueprint(knowledge_bp)
    app.register_blueprint(appointment_bp)
    app.register_blueprint(billing_bp)
    app.register_blueprint(connector_bp)
    from app.api.browser_voice import install_browser_voice
    install_browser_voice(app, origins)


    @app.route('/api/contact', methods=['POST'])
    def contact():
        blocked = limited("contact", 10)
        if blocked:
            return blocked
        data = request.get_json()
        limits = {"fullName": 150, "email": 254, "company": 200, "inquiryType": 80, "message": 5000}
        if (not isinstance(data, dict)
                or any(not isinstance(data.get(k, ""), str) or len(data.get(k, "")) > n
                       for k, n in limits.items())
                or any(not data.get(k, "").strip() for k in ("fullName", "email", "message"))
                or "@" not in data["email"]):
            return jsonify(error="Invalid contact details"), 400
        contact_data = {
            'fullName': data.get('fullName'),
            'email': data.get('email'),
            'company': data.get('company'),
            'inquiryType': data.get('inquiryType'),
            'message': data.get('message'),
            'createdAt': datetime.utcnow()
        }
        if not db:
            return jsonify({"error": "Contact service unavailable"}), 503
        db.collection('contacts').add(contact_data)
        return jsonify({'success': True, 'message': 'Message received. We’ll get back to you soon.'})

    # Compatibility endpoints. New clients use company-scoped URLs.
    from app.api.chat import chat_turn, close_thread
    from app.core.security import require_company_access

    @app.post("/talk")
    @require_auth
    @require_company_access()
    def talk():
        return chat_turn(g.company_id)

    @app.post("/reset")
    @require_auth
    @require_company_access()
    def reset_session():
        return close_thread(g.company_id, request.get_json().get("conversation_id"))

    return app

app = create_app()
