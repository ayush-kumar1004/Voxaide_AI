from app.core.relevance import models, tokens
from app.services.actions import MUTATIONS, allowed_tools, propose
from app.services.voice_facts import is_simple_price_question, match_price_followup
from app.services.voice_booking import is_explicit_booking_request, parse_booking_request, spoken_booking_review
import re
from app.models.conversation import Message
import time
from time import monotonic
from typing import Optional, Dict, Any, List
from dataclasses import dataclass, field
from app.models.company import AgentConfig, workspace_agent_instructions
from app.providers.base import LLMProvider, LLMResponse, ToolCallRequest
from app.providers.gemini_http import ProviderError
from app.providers.gemini_provider import GeminiProvider
from app.services.company_service import company_service, CompanyService
from app.services.conversation_service import conversation_service, ConversationService
from app.services.knowledge_service import knowledge_service, KnowledgeService
from app.tools.base import tool_registry, ToolRegistry
import app.tools.appointment_tools  # noqa: F401 - registers appointment tools
import app.tools.escalation_tool   # noqa: F401 - registers escalation tool
import app.tools.database_tools     # noqa: F401 - registers database tools
from app.prompts.system_prompts import build_system_prompt
from app.core.logging import logger

@dataclass
class AgentRequest:
    company_id: str
    message: str
    agent_id: Optional[str] = None
    conversation_id: Optional[str] = None
    user_id: Optional[str] = None
    role: Optional[str] = None
    channel: str = "web_text"  # web_text, web_voice, phone
    metadata: Dict[str, Any] = field(default_factory=dict)

@dataclass
class AgentResponse:
    text: str
    conversation_id: str
    intent: Optional[str] = None
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    sources: List[Dict[str, Any]] = field(default_factory=list)
    should_escalate: bool = False
    latency_ms: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "text": self.text,
            "conversation_id": self.conversation_id,
            "intent": self.intent,
            "tool_calls": self.tool_calls,
            "sources": self.sources,
            "should_escalate": self.should_escalate,
            "latency_ms": self.latency_ms,
            "metadata": self.metadata
        }

class AgentOrchestrator:
    """
    Central, channel-agnostic Agent Orchestrator.
    Decoupled from audio codecs and transport protocols.
    Processes structured conversational requests and returns structured responses.
    """

    def __init__(
        self,
        llm_provider: Optional[LLMProvider] = None,
        company_svc: Optional[CompanyService] = None,
        conversation_svc: Optional[ConversationService] = None,
        knowledge_svc: Optional[KnowledgeService] = None,
        tools: Optional[ToolRegistry] = None
    ):
        self.llm = llm_provider or GeminiProvider()
        self.company_svc = company_svc or company_service
        self.conversation_svc = conversation_svc or conversation_service
        self.knowledge_svc = knowledge_svc or knowledge_service
        self.tools = tools or tool_registry

    def _extract_relevant_snippet(self, query: str, chunks: List[Dict[str, Any]]) -> str:
        """
        Extractive RAG fallback: extracts the most relevant sentences matching query keywords.
        Ensures customer knowledge base queries are answered accurately even under external API rate limits.
        """
        if not chunks:
            return ""

        query_words = set(tokens(query))
        if not query_words:
            return ""

        best_sentences = []
        for chunk in chunks:
            text = chunk.get("content") or chunk.get("text") or ""
            if not text:
                continue

            # Split text into sentences
            sentences = [s.strip() for s in re.split(r'(?<=[।.!?\n])\s+', text) if s.strip()]
            for s in sentences:
                s_words = set(tokens(s))
                match_count = len(query_words & s_words)
                if models(query_words).issubset(s_words) and match_count >= min(2, len(query_words)):
                    best_sentences.append((match_count, s))

        if best_sentences:
            best_sentences.sort(key=lambda x: x[0], reverse=True)
            selected = list(dict.fromkeys(s for n, s in best_sentences if n == best_sentences[0][0]))[:2]
            return " ".join(selected)

        return ""

    def process(self, request: AgentRequest, *, voice_fact=None, voice_chunks=()) -> AgentResponse:
        start_time = time.time()
        logger.info(
            "Agent request received",
            company_id=request.company_id,
            channel=request.channel,
            conversation_id=request.conversation_id
        )

        # 1. Resolve Company Context
        company = self.company_svc.get_company(request.company_id)
        if not company or company.status != "active":
            logger.error("Company context could not be resolved", company_id=request.company_id)
            return AgentResponse(
                text="Configuration error: requested company is not found or inactive.",
                conversation_id=request.conversation_id or "",
                latency_ms=round((time.time() - start_time) * 1000, 2)
            )

        # 2. Load dynamic company agent configuration (dispatches to specific agent if specified)
        agent_config = self.company_svc.get_agent(request.company_id, agent_id=request.agent_id)
        default_voice_behavior = (
            request.channel == "web_voice"
            and agent_config.status == "active"
            and agent_config.personality == AgentConfig.model_fields["personality"].default
            and agent_config.language == AgentConfig.model_fields["language"].default
            and agent_config.system_instructions in (
                AgentConfig.model_fields["system_instructions"].default,
                workspace_agent_instructions(company.name),
            )
        )
        direct_quote = (
            voice_fact["quote"]
            if default_voice_behavior and voice_fact and request.conversation_id is None
            and is_simple_price_question(request.message)
            and models(tokens(request.message)).issubset(tokens(voice_fact["quote"]))
            else None
        )

        # 3. Resolve or initialize conversation session
        conversation = self.conversation_svc.get_or_create_conversation(
            company_id=request.company_id,
            conversation_id=request.conversation_id,
            user_id=request.user_id,
            channel=request.channel
        )

        # 4. Fetch recent conversation turn history
        history = self.conversation_svc.get_recent_messages(
            conversation_id=conversation.id,
            company_id=request.company_id,
            limit=max(1, min(50, agent_config.max_context_turns)) * 2
        ) if request.conversation_id else []
        price_context = None
        if direct_quote:
            price_context = {key: voice_fact.get(key) for key in ("document_id", "chunk_id", "quote")}
        if default_voice_behavior and history and voice_chunks and not conversation.pending:
            if followup := match_price_followup(request.message, history[-1], voice_chunks):
                voice_fact, price_context = followup
                direct_quote = voice_fact["quote"]
        booking_request = request.channel == "web_voice" and is_explicit_booking_request(request.message)
        booking = (parse_booking_request(request.message)
                   if booking_request and default_voice_behavior and not conversation.pending else None)

        # Carry forward recent user topics for elliptical follow-ups. Never use
        # previous assistant answers as reference facts or retrieval instructions.
        query = request.message
        if not models(tokens(query)) and re.search(r"\b(it|its|that|those|them|this|they|these|same|also)\b|^(and|what about|how about|how long)\b",
                     query, re.I):
            topics = [turn["content"][:300] for turn in history if turn["role"] == "user"]
            query = " ".join([query, *topics[-2:]])

        # 6. Query Knowledge Base (RAG) with strict company_id isolation
        retrieval_started = monotonic()
        retrieval_failed = False
        compact_evidence = (
            voice_chunks if request.channel == "web_voice" and not models(tokens(query)) else ()
        )
        try:
            if direct_quote:
                retrieved_knowledge = [voice_fact]
            elif booking:
                retrieved_knowledge = []
            elif compact_evidence:
                # These are all chunks from a bounded workspace. Sending them
                # together avoids a network round trip just to rank them.
                retrieved_knowledge = compact_evidence
            else:
                retrieved_knowledge = self.knowledge_svc.search(company_id=request.company_id, query=query, top_k=6)
        except Exception as exc:
            logger.warning("Knowledge lookup failed", company_id=request.company_id,
                           error_type=type(exc).__name__)
            retrieval_failed = True
            retrieved_knowledge = []
        retrieval_ms = round((monotonic() - retrieval_started) * 1000)

        sources = [
            {
                "document_id": chunk.get("document_id", ""),
                "document_name": chunk.get("document_name", chunk.get("source", "Document")),
                "chunk_id": chunk.get("chunk_id", chunk.get("id", "")),
                "relevance_score": chunk.get("relevance_score", 1.0)
            }
            for chunk in retrieved_knowledge
        ]

        # 7. Construct dynamic system prompt with Prompt Injection Defense
        system_prompt = build_system_prompt(
            company=company,
            agent_config=agent_config,
            retrieved_knowledge=retrieved_knowledge
        )

        # 8. Available tool schemas
        tool_schemas = ([] if direct_quote else allowed_tools(
            self.tools, request, only="book_appointment" if booking else None,
        ))
        permitted = {schema["name"] for schema in tool_schemas}
        pending = None
        spoken_text = None
        system_prompt += (
            "\nUse one supplied tool at a time. Appointment changes require separate confirmation. "
            "Never claim an action succeeded before an actual result. Ask for missing details. "
            "Never invent names, dates, phone numbers or record identifiers."
        )
        if request.channel == "web_voice":
            system_prompt += (
                "\nStart spoken replies with the direct answer. For simple questions, keep the answer and any "
                "follow-up to one short sentence each unless the caller requests more detail. "
                "Mirror the caller's language or Hindi-English mix when compatible with workspace preferences. "
                "For a greeting or general request for help, briefly introduce yourself and ask what they need."
            )

        # 9. Invoke LLM Provider
        executed_tools = []
        should_escalate = False

        # Safety hazard detection (smoke, sparks, fire, shock, gas leak)
        is_safety_emergency = any(k in request.message.lower() for k in [
            "spark", "sparking", "smoke", "burning", "burnt", "fire", "shock", "electric shock", "gas leak"
        ])
        if is_safety_emergency:
            should_escalate = True

        generation_started = monotonic()
        try:
            if retrieval_failed:
                raise RuntimeError("Knowledge unavailable")
            if direct_quote:
                llm_response = LLMResponse(content=direct_quote)
            elif booking:
                llm_response = LLMResponse(content="", tool_calls=[ToolCallRequest("book_appointment", booking)])
            else:
                options = {"low_latency": True} if request.channel == "web_voice" and isinstance(self.llm, GeminiProvider) else {}
                llm_response = self.llm.generate(
                    prompt=request.message,
                    system_instruction=system_prompt,
                    tools=tool_schemas if tool_schemas else None,
                    history=history,
                    temperature=0.2,
                    **options,
                )
            model_ms = round((monotonic() - generation_started) * 1000)
            reply_text = llm_response.content
            if not reply_text.strip() and not llm_response.tool_calls:
                raise ValueError("Empty model response")

            if llm_response.tool_calls:
                call = llm_response.tool_calls[0]
                if len(llm_response.tool_calls) != 1 or call.name not in permitted:
                    reply_text = "I cannot perform that request here. Please request one permitted action."
                elif call.name == "query_company_database" and (
                        not isinstance(call.arguments.get("value"), str)
                        or not call.arguments["value"].strip()
                        or not re.search(r"(?<![\w-])" + re.escape(call.arguments["value"].strip())
                                         + r"(?![\w-])", request.message)):
                    reply_text = "Please include the exact record identifier in your question."
                elif call.name in MUTATIONS:
                    try:
                        pending = propose(request, call.name, call.arguments)
                        reply_text = pending["summary"] + " Please confirm or decline."
                        if booking:
                            spoken_text = spoken_booking_review(pending["args"])
                    except (ValueError, KeyError) as exc:
                        reply_text = str(exc) if isinstance(exc, ValueError) else "Please provide the missing appointment details."
                        executed_tools.append({"name": call.name, "result": {"success": False, "error": reply_text}})
                else:
                    outcome = self.tools.execute(call.name, request.company_id, call.arguments)
                    result = outcome.get("result", {})
                    reply_text = (result.get("message") or result.get("reason") or "Request processed."
                                  if outcome["success"] else outcome["error"])
                    if call.name == "check_availability":
                        result.pop("conflict_appointment_id", None)
                    if call.name == "escalate_to_human":
                        should_escalate = outcome["success"]
                    executed_tools.append({"name": call.name, "result": outcome})

            # Strict Safety Enforcement:
            if is_safety_emergency and not any(t.get("name") == "escalate_to_human" for t in executed_tools):
                tool_res = self.tools.execute("escalate_to_human", company_id=request.company_id, arguments={"reason": "Safety hazard reported by customer"})
                executed_tools.append({"name": "escalate_to_human", "arguments": {"reason": "Safety hazard reported by customer"}, "result": tool_res})
                should_escalate = True

            if not llm_response.tool_calls and re.search(
                r"\b(?:booked|confirmed|scheduled|rescheduled|cancelled|canceled)\b",
                reply_text, re.I
            ) and re.search(r"\b(?:appointment|booking|reservation|slot|visit)\b", reply_text, re.I):
                reply_text = "No calendar change was made. Please review the appointment before confirming."

        except Exception as e:
            model_ms = round((monotonic() - generation_started) * 1000)
            logger.error("LLM generation failed in orchestrator", company_id=request.company_id,
                         failure=type(e).__name__, provider_status=e.status if isinstance(e, ProviderError) else None)

            if is_safety_emergency:
                reply_text = (
                    "Please stop using the appliance immediately and unplug it from the electrical socket if safe to do so. "
                    "Do not open electrical panels or attempt self-repair. "
                    "I am urgently escalating this safety hazard to our human technical support team."
                )
                should_escalate = True
                tool_res = self.tools.execute("escalate_to_human", company_id=request.company_id, arguments={"reason": "Urgent safety hazard reported"})
                executed_tools.append({"name": "escalate_to_human", "arguments": {"reason": "Urgent safety hazard reported"}, "result": tool_res})

            elif booking_request:
                reply_text = ("I couldn't prepare the appointment. Please try again with the service, "
                              "date, time, name, and callback number.")
            elif retrieval_failed:
                reply_text = "I could not access the company knowledge base. Please try again shortly."
            elif retrieved_knowledge and (extracted_snippet := self._extract_relevant_snippet(query, retrieved_knowledge[:1])):
                sources = sources[:1]
                top_doc = retrieved_knowledge[0].get("document_name") or ""
                source_prefix = f"Based on {top_doc}:\n\n" if top_doc else ""
                reply_text = (
                    f"{source_prefix}{extracted_snippet}\n\n"
                    f"Please let me know if you would like more details or if you would like to speak with our support team."
                )
                should_escalate = False
            else:
                sources = []
                clean_query = request.message.lower().strip()
                is_company_identity = any(k in clean_query for k in [
                    "company name", "which company", "what company", "who are you", "who am i speaking", "what is your name"
                ])
                if is_company_identity:
                    reply_text = f"You have reached {company.name}. I am {agent_config.agent_name}, your AI customer support assistant. How can I assist you today?"
                    should_escalate = False
                else:
                    if request.channel == "web_voice" and request.metadata.get("language") == "hi":
                        reply_text = "मेरे पास इस बारे में पक्की जानकारी नहीं है। आप हमारी सहायता टीम से पूछ सकते हैं।"
                    else:
                        reply_text = "I don't have confirmed information about this in my current knowledge base. Let me connect you with our support team."
                    should_escalate = True

        if is_safety_emergency:
            pending = None
            spoken_text = None
            if not any(t["name"] == "escalate_to_human" and t["result"].get("success")
                       for t in executed_tools):
                reply_text = "I could not reach the support queue. Please contact the company directly."

        common = {"conversation_id": conversation.id, "company_id": request.company_id}
        self.conversation_svc.append(conversation, [
            Message(**common, role="user", content=request.message,
                    metadata={**request.metadata, "channel": request.channel}),
            Message(**common, role="assistant", content=reply_text,
                    metadata={"channel": request.channel, "sources": sources,
                              "tool_calls": executed_tools, "voice_price_context": price_context}),
        ], pending=pending)

        latency_ms = round((time.time() - start_time) * 1000, 2)
        logger.info(
            "Agent response generated",
            company_id=request.company_id,
            conversation_id=conversation.id,
            latency_ms=latency_ms,
            retrieval_ms=retrieval_ms,
            model_ms=model_ms,
            direct_quote=bool(direct_quote),
            parsed_booking=bool(booking),
            tools_used=len(executed_tools)
        )

        return AgentResponse(
            text=reply_text,
            conversation_id=conversation.id,
            tool_calls=executed_tools,
            sources=sources,
            should_escalate=should_escalate,
            latency_ms=latency_ms,
            metadata={"action_id": pending["id"] if pending else None, "voice_model": agent_config.voice_model,
                      "direct_quote": bool(direct_quote), "spoken_text": spoken_text}
        )

# Global orchestrator instance
agent_orchestrator = AgentOrchestrator()
