from threading import RLock
from firebase_admin import firestore
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional, List, Dict, Any
from app.models.conversation import Conversation, Message
from app.core.database import get_firestore_client

class ConversationService:
    """Manages multi-tenant conversation state, turn history, and messages."""

    def __init__(self):
        # Memory storage fallback for fast unit tests and decoupled execution
        self._lock = RLock()
        self._conversations_mem: Dict[str, Dict[str, Any]] = {}
        self._messages_mem: Dict[str, List[Dict[str, Any]]] = {}

    def get_or_create_conversation(
        self,
        company_id: str,
        conversation_id: Optional[str] = None,
        user_id: Optional[str] = None,
        channel: str = "web_text"
    ) -> Conversation:
        if conversation_id:
            conv = self.get_conversation(company_id, conversation_id)
            if conv and conv.user_id == user_id and conv.status == "active":
                return conv

        # Never let a supplied ID overwrite an existing conversation in a different tenant.
        if channel == "phone" and conversation_id:
            new_id = "phone_" + uuid.uuid5(uuid.NAMESPACE_URL, company_id + ":" + conversation_id).hex
            current = self.get_conversation(company_id, new_id)
            if current:
                return current
        else:
            new_id = f"conv_{uuid.uuid4().hex}"
        conv = Conversation(
            id=new_id,
            company_id=company_id,
            user_id=user_id,
            channel=channel
        )

        db = get_firestore_client()
        if db:
            db.collection("conversations").document(new_id).create(conv.model_dump())
            return conv

        self._conversations_mem[new_id] = conv.model_dump()
        self._messages_mem[new_id] = []
        return conv

    def get_conversation(self, company_id: str, conversation_id: str) -> Optional[Conversation]:
        """Fetches conversation ensuring strict company_id isolation."""
        db = get_firestore_client()
        if db:
            data = db.collection("conversations").document(conversation_id).get().to_dict()
            if data and data.get("company_id") == company_id and data.get("id") == conversation_id:
                return Conversation(**data)
            return None

        if conversation_id in self._conversations_mem:
            data = self._conversations_mem[conversation_id]
            if data.get("company_id") != company_id:
                return None
            return Conversation(**data)

        return None

    def close(self, thread: Conversation):
        db = get_firestore_client()
        if db:
            db.collection("conversations").document(thread.id).update({"status": "completed"})
        else:
            self._conversations_mem[thread.id]["status"] = "completed"

    def claim(self, thread, action_id):
        """Claim the server-generated proposal at most once, including simultaneous retries."""
        def check(data):
            action = data.get("pending") or {}
            if (data.get("status") != "active" or data.get("company_id") != thread.company_id
                    or data.get("user_id") != thread.user_id or not action_id or action.get("id") != action_id
                    or action.get("expires", 0) < datetime.now(timezone.utc).timestamp()):
                raise ValueError("Action expired or already handled. Please request it again.")
            return action

        db = get_firestore_client()
        if db:
            ref = db.collection("conversations").document(thread.id)
            @firestore.transactional
            def consume(tx):
                action = check(ref.get(transaction=tx).to_dict() or {})
                tx.update(ref, {"pending": None})
                return action
            return consume(db.transaction())
        with self._lock:
            data = self._conversations_mem[thread.id]
            action = check(data)
            data["pending"] = None
            return action

    def append(self, thread: Conversation, messages: List[Message], pending=None):
        """Commit each complete question/answer pair and its dashboard summary together."""
        if any(m.conversation_id != thread.id or m.company_id != thread.company_id for m in messages):
            raise ValueError("Conversation mismatch")
        # Some Windows clocks return the same timestamp for both messages.
        # Firestore otherwise breaks a tie by random document ID.
        for previous, current in zip(messages, messages[1:]):
            if current.timestamp <= previous.timestamp:
                current.timestamp = (datetime.fromisoformat(previous.timestamp)
                                     + timedelta(microseconds=1)).isoformat()
        summary = dict(thread.metadata)
        summary.setdefault("first_query", messages[0].content[:500])
        private = any(t.get("name") == "query_company_database"
                      for t in messages[-1].metadata.get("tool_calls", []))
        summary["last_message"] = "Database lookup" if private else messages[-1].content[:500]
        if private and not summary.get("message_count"):
            summary["first_query"] = "Database lookup"
        summary["message_count"] = summary.get("message_count", 0) + len(messages)
        summary["channels"] = sorted(set(summary.get("channels", [thread.channel])) |
                                     {m.metadata.get("channel", thread.channel) for m in messages})
        updates = {"pending": pending, "metadata": summary, "updated_at": datetime.now(timezone.utc).isoformat()}
        db = get_firestore_client()
        if db:
            ref = db.collection("conversations").document(thread.id)
            batch = db.batch()
            for msg in messages:
                batch.create(ref.collection("messages").document(msg.id), msg.model_dump())
            batch.update(ref, updates)
            batch.commit()
        else:
            self._messages_mem[thread.id].extend(m.model_dump() for m in messages)
            self._conversations_mem[thread.id].update(updates)

    def add_message(self, conversation_id, company_id, role, content, metadata=None):
        thread = self.get_conversation(company_id, conversation_id)
        if not thread or thread.status != "active":
            raise ValueError("Conversation unavailable")
        msg = Message(conversation_id=conversation_id, company_id=company_id,
                      role=role, content=content, metadata=metadata or {})
        self.append(thread, [msg])
        return msg

    def get_recent_messages(
        self,
        conversation_id: str,
        company_id: str,
        limit: int = 10
    ) -> List[Dict[str, Any]]:
        """Retrieves recent turns formatted for prompt context with tenant validation."""
        # Verify conversation belongs to company
        conv = self.get_conversation(company_id, conversation_id)
        if not conv:
            return []

        db = get_firestore_client()
        if db:
            docs = (db.collection("conversations").document(conversation_id)
                    .collection("messages").order_by("timestamp").limit_to_last(limit).get())
            return [m for doc in docs if (m := doc.to_dict()).get("company_id") == company_id
                    and m.get("conversation_id") == conversation_id]

        msgs = self._messages_mem.get(conversation_id, [])
        return msgs[-limit:]

    def list_conversations(self, company_id: str) -> List[Dict[str, Any]]:
        """Lists conversations belonging to a specific company tenant."""
        db = get_firestore_client()
        rows = (doc.to_dict() for doc in db.collection("conversations").where(
            "company_id", "==", company_id).stream()) if db else self._conversations_mem.values()
        results = []
        for data in sorted((r for r in rows if r.get("company_id") == company_id),
                           key=lambda r: r.get("updated_at", ""), reverse=True):
            summary = data.get("metadata", {})
            count = summary.get("message_count", 0)
            results.append({
                "id": data["id"], "company_id": company_id,
                "customer": data.get("user_id") or f"Guest-{data['id'][-4:]}",
                "channel": "mixed" if len(summary.get("channels", [])) > 1 else data["channel"],
                "status": "Resolved" if data.get("status") == "completed" else "Active",
                "query": summary.get("first_query", "General inquiry"),
                "last_message": summary.get("last_message", "No messages"),
                "message_count": count, "date": data.get("updated_at", "")[:10],
                "duration": f"{count} messages",
            })
        return results


conversation_service = ConversationService()
