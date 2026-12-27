"""Read historical usage for existing billing records."""
from app.core.database import get_firestore_client


class TelephonyService:
    def list_call_logs(self, company_id):
        db = get_firestore_client()
        if db is None:
            return []
        calls = db.collection("companies").document(company_id).collection("call_logs").stream()
        return sorted((doc.to_dict() for doc in calls), key=lambda record: record.get("created_at", ""), reverse=True)


telephony_service = TelephonyService()
