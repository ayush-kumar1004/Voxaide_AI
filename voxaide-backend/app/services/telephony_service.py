import re
from google.api_core.exceptions import AlreadyExists
from firebase_admin import firestore
import os
import uuid
import xml.etree.ElementTree as ET
from typing import Dict, Any, List, Optional
from datetime import datetime, timezone

from app.services.company_service import company_service
from app.services.audio_service import audio_service
from app.core.database import get_firestore_client
from app.core.logging import logger

class TelephonyService:
    """
    Manages telephony phone numbers, TwiML generation, and call logging.
    Strictly tenant-scoped by company_id.
    """

    def __init__(self):
        # In-memory storage for phone number routing and call logs
        self._phone_numbers: Dict[str, Dict[str, Any]] = {}  # {phone_number: {company_id, ...}}
        self._call_logs: Dict[str, Dict[str, Any]] = {}       # {call_sid: CallRecord}

    def register_phone_number(
        self,
        company_id: str,
        phone_number: str,
        label: str = "Main Support Line",
        provider: str = "twilio"
    ) -> Dict[str, Any]:
        """Maps a virtual telephone number to a company tenant."""
        clean_number = phone_number.strip().replace(" ", "").replace("-", "")
        if not re.fullmatch(r"\+[1-9]\d{6,14}", clean_number):
            raise ValueError("Use an international phone number including country code.")
        record = {
            "id": f"num_{uuid.uuid4().hex[:8]}",
            "company_id": company_id,
            "phone_number": clean_number,
            "label": label,
            "provider": provider,
            "status": "active",
            "created_at": datetime.now(timezone.utc).isoformat()
        }

        db = get_firestore_client()
        if db:
            batch = db.batch()
            batch.create(db.collection("phone_routes").document(clean_number), record)
            batch.create(db.collection("companies").document(company_id).collection("phone_numbers").document(record["id"]), record)
            batch.commit()
        self._phone_numbers[clean_number] = record

        logger.info("Registered phone number for company", company_id=company_id, phone_number=clean_number)
        return record

    def get_company_for_phone_number(self, phone_number: str) -> Optional[str]:
        """Resolves the company_id assigned to an incoming phone number."""
        clean_number = phone_number.strip().replace(" ", "").replace("-", "")
        if not clean_number or "/" in clean_number:
            return None
        db = get_firestore_client()
        if db:
            record = db.collection("phone_routes").document(clean_number).get().to_dict()
            return record.get("company_id") if record and record.get("status") == "active" else None
        record = self._phone_numbers.get(clean_number)
        if record:
            return record.get("company_id")
        return None

    def list_phone_numbers(self, company_id: str) -> List[Dict[str, Any]]:
        """Lists all phone numbers assigned to a company."""
        db = get_firestore_client()
        if db:
            return [doc.to_dict() for doc in db.collection("companies").document(company_id).collection("phone_numbers").stream()]
        return [n for n in self._phone_numbers.values() if n.get("company_id") == company_id]

    def record_call_start(
        self,
        call_sid: str,
        company_id: str,
        from_number: str,
        to_number: str,
        direction: str = "inbound"
    ) -> Dict[str, Any]:
        """Records initiation of a voice call."""
        record = {
            "call_sid": call_sid,
            "company_id": company_id,
            "from_number": from_number,
            "to_number": to_number,
            "direction": direction,
            "status": "in-progress",
            "duration_seconds": 0,
            "turns": [],
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat()
        }
        db = get_firestore_client()
        if db:
            batch = db.batch()
            batch.create(db.collection("call_routes").document(call_sid), {"company_id": company_id})
            batch.create(self._log_ref(db, company_id, call_sid), record)
            try:
                batch.commit()
            except AlreadyExists:
                return self.call(call_sid)
        else:
            if os.getenv("APP_ENV") != "testing":
                raise RuntimeError("Call storage unavailable")
            self._call_logs.setdefault(call_sid, record)
        return record

    @staticmethod
    def _log_ref(db, cid, sid):
        return db.collection("companies").document(cid).collection("call_logs").document(sid)

    def call(self, sid):
        if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", sid):
            return None
        db = get_firestore_client()
        if db:
            route = db.collection("call_routes").document(sid).get().to_dict()
            if route:
                return self._log_ref(db, route["company_id"], sid).get().to_dict()
            return None
        return self._call_logs.get(sid)


    def record_call_turn(self, call_sid: str, user_text: str, assistant_text: str):
        """Appends a conversational turn to a call record."""
        record = self.call(call_sid)
        if not record:
            return
        now = datetime.now(timezone.utc).isoformat()
        turns = [{"role": "user", "text": user_text[:2000], "timestamp": now},
                 {"role": "assistant", "text": assistant_text[:4000], "timestamp": now}]
        db = get_firestore_client()
        if db:
            self._log_ref(db, record["company_id"], call_sid).update(
                {"turns": firestore.ArrayUnion(turns), "updated_at": now})
        else:
            record["turns"].extend(turns)
            record["updated_at"] = now

    def record_call_end(self, call_sid: str, duration_seconds: int = 0, status: str = "completed"):
        record = self.call(call_sid)
        if not record:
            return
        changes = dict(duration_seconds=max(duration_seconds, record["duration_seconds"]),
                       status=status, updated_at=datetime.now(timezone.utc).isoformat())
        db = get_firestore_client()
        if db:
            self._log_ref(db, record["company_id"], call_sid).update(changes)
        else:
            record.update(changes)

    def list_call_logs(self, company_id: str) -> List[Dict[str, Any]]:
        db = get_firestore_client()
        if db:
            calls = [d.to_dict() for d in db.collection("companies").document(company_id)
                     .collection("call_logs").stream()]
        else:
            calls = [c for c in self._call_logs.values() if c["company_id"] == company_id]
        calls.sort(key=lambda c: c.get("created_at", ""), reverse=True)
        return calls

    def generate_twiml_greeting(self, company_id: str, host_url: str, stream_mode: bool = False) -> str:
        """
        Generates initial TwiML XML for an inbound call.
        Supports either Twilio Media Streams (WebSocket) or HTTP <Gather>.
        """
        company = company_service.get_company(company_id)
        config = company_service.get_agent_config(company_id)

        greeting = config.greeting if config else f"Welcome to {company.name if company else 'VoxAide'}. How may I help you today?"
        response = ET.Element("Response")

        if stream_mode:
            # Twilio Media Streams bidirectional real-time audio WebSocket
            clean_host = host_url.rstrip("/").replace("http://", "").replace("https://", "")
            wss_url = f"wss://{clean_host}/api/telephony/media-stream"
            connect = ET.SubElement(response, "Connect")
            ET.SubElement(connect, "Stream", url=wss_url)
            # If streaming closes while the call is still active, continue in Gather mode.
            ET.SubElement(response, "Redirect", method="POST").text = host_url.rstrip("/") + "/api/telephony/voice/inbound"
            return ET.tostring(response, encoding="utf-8", method="xml").decode("utf-8")

        gather_action = f"{host_url.rstrip('/')}/api/telephony/voice/gather?company_id={company_id}"
        gather = ET.SubElement(
            response,
            "Gather",
            input="speech",
            action=gather_action,
            method="POST",
            speechTimeout="auto",
            language="en-US"
        )
        say = ET.SubElement(gather, "Say", voice="Polly.Joanna-Neural")
        say.text = greeting

        # Fallback if no speech detected
        fallback_say = ET.SubElement(response, "Say")
        fallback_say.text = "We did not receive any input. Goodbye!"
        ET.SubElement(response, "Hangup")

        return ET.tostring(response, encoding="utf-8", method="xml").decode("utf-8")

    def simulate_phone_call(
        self,
        company_id: str,
        caller_phone: str,
        user_message: str,
        call_sid: Optional[str] = None,
        base_url: str = ""
    ) -> Dict[str, Any]:
        """
        Executes a simulated phone call turn for browser-based testing and validation.
        Routes speech through the agent orchestrator, synthesizes speech, and logs the call.
        """
        from app.services.agent_orchestrator import agent_orchestrator, AgentRequest

        existing = self.call(call_sid)
        if not existing or existing["company_id"] != company_id or not call_sid.startswith("sim_call_"):
            call_sid = None
        active_sid = call_sid or f"sim_call_{uuid.uuid4().hex[:10]}"

        # Initialize call record if new
        if not self.call(active_sid):
            self.record_call_start(
                call_sid=active_sid,
                company_id=company_id,
                from_number=caller_phone or "+1 (555) 019-2834",
                to_number="+1 (800) VOX-AIDE",
                direction="inbound-simulated"
            )

        # Process through Agent Orchestrator
        agent_req = AgentRequest(
            company_id=company_id,
            message=user_message,
            conversation_id=f"call_{active_sid}",
            channel="phone",
            metadata={"caller_phone": caller_phone, "simulated": True}
        )
        agent_res = agent_orchestrator.process(agent_req)

        # Synthesize audio
        audio_url = audio_service.synthesize_speech_url(
            text=agent_res.text,
            base_url=base_url
        )

        # Log turn
        self.record_call_turn(
            call_sid=active_sid,
            user_text=user_message,
            assistant_text=agent_res.text
        )

        # Auto-detect goodbye/completion
        lower_res = agent_res.text.lower()
        is_completed = any(p in lower_res for p in ["goodbye", "have a great day", "bye for now"])
        if is_completed:
            self.record_call_end(active_sid, duration_seconds=45, status="completed")

        return {
            "call_sid": active_sid,
            "response": agent_res.text,
            "audio_url": audio_url,
            "latency_ms": agent_res.latency_ms,
            "is_completed": is_completed,
            "status": "completed" if is_completed else "in-progress"
        }

    def generate_twiml_turn(
        self,
        reply_text: str,
        company_id: str,
        host_url: str,
        should_hangup: bool = False, action_id: Optional[str] = None
    ) -> str:
        """
        Generates conversational turn TwiML: speaks the agent's reply,
        and if call is continuing, presents the next <Gather>.
        """
        response = ET.Element("Response")
        gather_action = f"{host_url.rstrip('/')}/api/telephony/voice/gather?company_id={company_id}"

        if action_id:
            gather = ET.SubElement(response, "Gather", input="dtmf", numDigits="1", timeout="10",
                                   action=gather_action + "&decision=" + action_id, method="POST")
            ET.SubElement(gather, "Say").text = reply_text + " Press 1 to confirm or 2 to decline."
            ET.SubElement(response, "Say").text = "No action was taken. Goodbye."
        elif should_hangup:
            say = ET.SubElement(response, "Say", voice="Polly.Joanna-Neural")
            say.text = reply_text
            ET.SubElement(response, "Hangup")
        else:
            gather = ET.SubElement(
                response,
                "Gather",
                input="speech",
                action=gather_action,
                method="POST",
                speechTimeout="auto",
                language="en-US"
            )
            say = ET.SubElement(gather, "Say", voice="Polly.Joanna-Neural")
            say.text = reply_text

            # If user remains silent after prompt
            retry_say = ET.SubElement(response, "Say", voice="Polly.Joanna-Neural")
            retry_say.text = "Are you still there? If you need more assistance, feel free to speak or call back anytime. Thank you!"
            ET.SubElement(response, "Hangup")

        return ET.tostring(response, encoding="utf-8", method="xml").decode("utf-8")

# Global telephony service instance
telephony_service = TelephonyService()
