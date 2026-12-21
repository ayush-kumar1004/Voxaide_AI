from flask import Blueprint, jsonify, request
from psycopg2 import Error as PostgresError

from app.core.security import require_auth, require_company_access
from app.core.database import get_firestore_client
from app.services.db_connector_service import postgres_service, _document

connector_bp = Blueprint("connector_bp", __name__, url_prefix="/api/companies/<company_id>/connectors")


@connector_bp.errorhandler(ValueError)
def invalid_configuration(error):
    return jsonify(success=False, error=str(error)), 400


@connector_bp.errorhandler(PostgresError)
def database_error(error):
    return jsonify(success=False, error="PostgreSQL unavailable. Check permissions and TLS."), 503


@connector_bp.post("/postgres/test")
@require_auth
@require_company_access()
def test_postgres(company_id):
    views = postgres_service.inspect(company_id, request.get_json())
    return jsonify(success=True, tables=list(views), schemas=views)


@connector_bp.route("/postgres", methods=["GET", "POST", "DELETE"])
@require_auth
@require_company_access()
def connector(company_id):
    if request.method == "DELETE":
        _document(company_id).delete()
        return jsonify(success=True)
    if request.method == "POST":
        data = postgres_service.save(company_id, request.get_json())
    else:
        data = postgres_service.load(company_id) if get_firestore_client() else None
    return jsonify(success=True, connected=bool(data), connector=data)


@connector_bp.post("/postgres/query")
@require_auth
@require_company_access()
def lookup(company_id):
    data = request.get_json()
    if not isinstance(data, dict) or set(data) != {"view", "column", "value"}:
        return jsonify(error="Specify view, column and value."), 400
    rows = postgres_service.lookup(company_id, **data)
    return jsonify(success=True, data=rows, row_count=len(rows))
