from app.tools.base import AgentTool, tool_registry
from app.services.db_connector_service import postgres_service


class QueryCompanyDatabaseTool(AgentTool):
    name = "query_company_database"
    description = "Look up a supplied exact identifier in an approved company view. Never submit SQL."
    parameters_schema = {
        "type": "object",
        "properties": {k: {"type": "string"} for k in ("view", "column", "value")},
        "required": ["view", "column", "value"]
    }

    def execute(self, company_id, view, column, value):
        rows = postgres_service.lookup(company_id, view, column, value)
        message = "\n".join(", ".join(f"{key}: {val}" for key, val in row.items()) for row in rows)
        return {"data": rows, "message": message or "No matching record was found."}


tool_registry.register(QueryCompanyDatabaseTool())
