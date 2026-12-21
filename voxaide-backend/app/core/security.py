import re
from functools import wraps
from flask import request, jsonify, g
from firebase_admin import auth as firebase_auth
from app.core.logging import logger

def require_auth(f):
    """Accept only a verified Firebase ID token. Tests stub the SDK instead."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if request.method == "OPTIONS":
            return "", 204
        scheme, _, token = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            return jsonify({"error": "Sign in required"}), 401
        try:
            decoded_token = firebase_auth.verify_id_token(token.strip(), check_revoked=True)
            g.user = {
                "uid": decoded_token["uid"],
                "admin": decoded_token.get("admin") is True,
                "email": decoded_token.get("email"),
                "name": decoded_token.get("name", "")
            }
        except Exception:
            logger.error("Token verification failed", path=request.path)
            return jsonify({"error": "Unauthorized. Invalid or expired token."}), 401

        return f(*args, **kwargs)
    return decorated_function

def require_company_access(company_id_param_name: str = "company_id"):
    """
    Decorator that verifies the authenticated user has active membership in the target company.
    Requires @require_auth to have run first.
    """
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if request.method == "OPTIONS":
                return jsonify({"status": "ok"}), 200

            from app.services.company_service import company_service

            user = getattr(g, "user", None)
            if not user or not user.get("uid"):
                return jsonify({"error": "Unauthorized. User identity not established."}), 401

            # Extract company_id from kwargs, request.json, or request.args
            company_id = kwargs.get(company_id_param_name)
            if not company_id and request.is_json and isinstance(request.json, dict):
                company_id = request.json.get(company_id_param_name)
            if not company_id:
                company_id = request.form.get(company_id_param_name) or request.args.get(company_id_param_name)

            if not isinstance(company_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", company_id):
                return jsonify({"error": f"Missing required parameter '{company_id_param_name}'."}), 400

            # Verify membership
            member = company_service.membership(user["uid"], company_id)
            role = member.get("role") if member else None
            if role not in ("owner", "admin", "agent", "viewer") or (
                role == "viewer" and request.method not in ("GET", "HEAD")
            ) or (request.blueprint == "connector_bp" and role not in ("owner", "admin")):
                logger.warning(
                    "Tenant isolation breach prevented: user lacks membership in requested company",
                    user_id=user["uid"],
                    target_company_id=company_id
                )
                return jsonify({
                    "error": "Forbidden. You do not have access to this company namespace.",
                    "code": "TENANT_ACCESS_DENIED"
                }), 403

            g.company_role = role
            g.company_id = company_id
            return f(*args, **kwargs)
        return decorated_function
    return decorator
