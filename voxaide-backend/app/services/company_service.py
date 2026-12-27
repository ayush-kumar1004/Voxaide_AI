import os
import re
import uuid
from typing import Optional, List, Dict, Any
from app.models.company import Company, CompanyMember, AgentConfig
from app.core.database import get_firestore_client
from app.core.logging import logger

class CompanyService:
    """Manages company multi-tenancy, memberships, and agent configurations."""

    def __init__(self):
        # In-memory store fallback for offline tests and decoupled execution
        self._companies_mem: Dict[str, Dict[str, Any]] = {}
        self._members_mem: Dict[str, Dict[str, Any]] = {}
        self._configs_mem: Dict[str, Dict[str, Any]] = {}
        self._agents_mem: Dict[str, Dict[str, Dict[str, Any]]] = {}
        if os.getenv("APP_ENV") == "testing":
            self._seed_defaults()

    def _seed_defaults(self):
        demo_id = "demo_company"
        demo_user = "user_demo_company"
        demo_comp = Company(
            id=demo_id,
            name="VoxAide Demo Enterprises",
            slug="demo-company",
            description="Leading AI Voice and Support Solutions provider.",
            industry="Technology",
            phone_number="+14155552671",
            timezone="Asia/Kolkata",
            business_hours={
                "monday_friday": "09:00 - 18:00",
                "saturday": "10:00 - 14:00",
                "sunday": "Closed"
            },
            owner_user_id=demo_user
        )
        self._companies_mem[demo_id] = demo_comp.model_dump()
        self._companies_mem[demo_id]["subscription"] = {"plan_id": "growth", "status": "active"}
        self._members_mem[f"{demo_id}_{demo_user}"] = {
            "company_id": demo_id,
            "user_id": demo_user,
            "role": "owner"
        }
        
        support_agent = AgentConfig(
            company_id=demo_id,
            agent_id="agent_support_01",
            agent_name="Sarah - Customer Support",
            role="Order Tracking & Support",
            voice_model="en-US-JennyNeural",
            allowed_tables=["orders", "products"],
            status="active",
            system_instructions=(
                "You are Sarah, the official AI customer support assistant for VoxAide Demo Enterprises. "
                "Help callers with order status, tracking shipments, and resolving customer inquiries. "
                "Always be courteous, professional, and accurate."
            ),
            greeting="Hello! I'm Sarah from VoxAide Support. How can I help with your order today?"
        )
        sales_agent = AgentConfig(
            company_id=demo_id,
            agent_id="agent_sales_01",
            agent_name="Alex - Inbound Sales",
            role="Sales & Product Inquiries",
            voice_model="en-US-GuyNeural",
            allowed_tables=["products"],
            status="active",
            system_instructions=(
                "You are Alex, an energetic inbound sales assistant for VoxAide Demo Enterprises. "
                "Help callers choose the best voice AI subscription plans and schedule live product demonstrations."
            ),
            greeting="Welcome to VoxAide Sales! My name is Alex. How can I help grow your business today?"
        )
        self._agents_mem[demo_id] = {
            support_agent.agent_id: support_agent.model_dump(),
            sales_agent.agent_id: sales_agent.model_dump()
        }
        self._configs_mem[demo_id] = support_agent.model_dump()

    def _generate_slug(self, name: str) -> str:
        slug = re.sub(r'[^a-zA-Z0-9]+', '-', name.lower()).strip('-')
        return slug or f"company-{uuid.uuid4().hex[:6]}"

    def create_company(
        self,
        name: str,
        owner_user_id: str,
        slug: Optional[str] = None,
        description: Optional[str] = "",
        industry: Optional[str] = "General",
        phone_number: Optional[str] = None,
        timezone: str = "Asia/Kolkata",
        business_hours: Optional[Dict[str, str]] = None,
        workspace_id: Optional[str] = None
    ) -> Company:
        company_id = workspace_id or f"cmp_{uuid.uuid4().hex}"
        company_slug = slug or self._generate_slug(name)

        company = Company(
            id=company_id,
            name=name,
            slug=company_slug,
            description=description,
            industry=industry,
            phone_number=phone_number,
            timezone=timezone,
            business_hours=business_hours or {
                "monday_friday": "09:00 - 18:00",
                "saturday": "10:00 - 14:00",
                "sunday": "Closed"
            },
            owner_user_id=owner_user_id
        )

        # Default Agent Config for new company
        agent_config = AgentConfig(
            company_id=company_id,
            agent_name=f"{name} Assistant",
            system_instructions=(
                f"You are the official AI customer support assistant for {name}. "
                "Help callers with service information, business hours, and inquiries. "
                "Always be courteous, professional, and accurate."
            ),
            greeting=f"Thank you for contacting {name}. How can I assist you today?"
        )

        db = get_firestore_client()
        if db:
            batch = db.batch()
            batch.create(db.collection("companies").document(company_id), company.model_dump())
            batch.create(db.collection("company_members").document(f"{company_id}_{owner_user_id}"), {
                "company_id": company_id, "user_id": owner_user_id, "role": "owner"
            })
            batch.create(db.collection("agent_configs").document(company_id), agent_config.model_dump())
            batch.commit()
        elif os.getenv("APP_ENV") != "testing":
            raise RuntimeError("Workspace storage unavailable")

        # Always update memory fallback
        self._companies_mem[company_id] = company.model_dump()
        self._members_mem[f"{company_id}_{owner_user_id}"] = {
            "company_id": company_id,
            "user_id": owner_user_id,
            "role": "owner"
        }
        self._configs_mem[company_id] = agent_config.model_dump()

        logger.info("Company created successfully", company_id=company_id, owner_id=owner_user_id)
        return company

    def get_company(self, company_id: str) -> Optional[Company]:
        db = get_firestore_client()
        if db:
            try:
                doc = db.collection("companies").document(company_id).get()
                if doc.exists:
                    return Company(**doc.to_dict())
                return None
            except Exception as e:
                logger.error("Error fetching company from Firestore", error=str(e), company_id=company_id)
                return None

        if company_id in self._companies_mem:
            return Company(**self._companies_mem[company_id])
        
        return None

    def membership(self, user_id: str, company_id: str):
        key = f"{company_id}_{user_id}"
        db = get_firestore_client()
        if db:
            try:
                member = db.collection("company_members").document(key).get().to_dict()
            except Exception:
                logger.error("Membership lookup failed")
                return None
        elif os.getenv("APP_ENV") == "testing":
            member = self._members_mem.get(key)
        else:
            return None
        if (member and member.get("company_id") == company_id
                and member.get("user_id") == user_id
                and member.get("status", "active") == "active"):
            company = self.get_company(company_id)
            return member if company and company.status == "active" else None
        return None

    def verify_user_access(self, user_id: str, company_id: str) -> bool:
        return self.membership(user_id, company_id) is not None

    def add_member(self, company_id: str, user_id: str, role: str = "agent"):
        db = get_firestore_client()
        member_data = {
            "company_id": company_id,
            "user_id": user_id,
            "role": role
        }
        if db:
            try:
                db.collection("company_members").document(f"{company_id}_{user_id}").set(member_data)
            except Exception as e:
                logger.error("Error adding member in Firestore", error=str(e))

        self._members_mem[f"{company_id}_{user_id}"] = member_data

    def list_agents(self, company_id: str) -> List[AgentConfig]:
        """Lists all agents configured for a specific company tenant."""
        db = get_firestore_client()
        if db is not None:
            additional = db.collection("companies").document(company_id).collection("agents").stream()
            return [self.get_agent_config(company_id), *(AgentConfig(**doc.to_dict()) for doc in additional)]
        agents_dict = self._agents_mem.get(company_id, {})
        if agents_dict:
            return [AgentConfig(**data) for data in agents_dict.values()]
        
        # Check fallback single config
        if company_id in self._configs_mem:
            return [AgentConfig(**self._configs_mem[company_id])]
        
        # Return default starter agent
        default_agent = self.get_agent_config(company_id)
        return [default_agent]

    def get_agent(self, company_id: str, agent_id: Optional[str] = None) -> AgentConfig:
        """Retrieves a specific agent by ID, or the company's primary agent."""
        db = get_firestore_client()
        if db is not None:
            if agent_id and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", agent_id):
                doc = db.collection("companies").document(company_id).collection("agents").document(agent_id).get()
                if doc.exists:
                    return AgentConfig(**doc.to_dict())
            return self.get_agent_config(company_id)
        agents_dict = self._agents_mem.get(company_id, {})
        if agent_id and agent_id in agents_dict:
            return AgentConfig(**agents_dict[agent_id])

        if agents_dict:
            first_key = next(iter(agents_dict))
            return AgentConfig(**agents_dict[first_key])

        return self.get_agent_config(company_id)

    def create_agent(self, company_id: str, **agent_data) -> AgentConfig:
        """Creates and registers a new agent for the company."""
        agent_id = agent_data.get("agent_id") or f"agent_{uuid.uuid4().hex[:8]}"
        agent_data["agent_id"] = agent_id
        agent_data["company_id"] = company_id

        agent = AgentConfig(**agent_data)
        db = get_firestore_client()
        if db is not None:
            db.collection("companies").document(company_id).collection("agents").document(agent_id).create(agent.model_dump())
            return agent
        self._agents_mem.setdefault(company_id, {})[agent_id] = agent.model_dump()
        self._configs_mem[company_id] = agent.model_dump() # Sync primary
        logger.info("Created new custom agent", company_id=company_id, agent_id=agent_id, name=agent.agent_name)
        return agent

    def update_agent(self, company_id: str, agent_id: str, **updates) -> Optional[AgentConfig]:
        """Updates an existing agent's configuration."""
        db = get_firestore_client()
        if db is not None:
            if self.get_agent_config(company_id).agent_id == agent_id:
                return self.update_agent_config(company_id, **updates)
            ref = db.collection("companies").document(company_id).collection("agents").document(agent_id)
            doc = ref.get()
            if not doc.exists:
                return None
            updated = AgentConfig(**(doc.to_dict() | updates))
            updated.updated_at = AgentConfig.model_fields["updated_at"].default_factory()
            ref.update({key: getattr(updated, key) for key in [*updates, "updated_at"]})
            return updated

        agents = self._agents_mem.get(company_id, {})
        if agent_id not in agents:
            if not agents and self.get_agent_config(company_id).agent_id == agent_id:
                return self.update_agent_config(company_id, **updates)
            return None

        current_data = agents[agent_id] | updates
        current_data["updated_at"] = AgentConfig.model_fields["updated_at"].default_factory()

        agent = AgentConfig(**current_data)
        self._agents_mem[company_id][agent_id] = agent.model_dump()
        return agent

    def delete_agent(self, company_id: str, agent_id: str) -> bool:
        """Deletes an agent."""
        db = get_firestore_client()
        if db is not None:
            if self.get_agent_config(company_id).agent_id == agent_id:
                return False
            ref = db.collection("companies").document(company_id).collection("agents").document(agent_id)
            if not ref.get().exists:
                return False
            ref.delete()
            return True
        if company_id in self._agents_mem and agent_id in self._agents_mem[company_id]:
            del self._agents_mem[company_id][agent_id]
            logger.info("Deleted agent", company_id=company_id, agent_id=agent_id)
            return True
        return False

    def get_agent_config(self, company_id: str) -> AgentConfig:
        db = get_firestore_client()
        if db:
            try:
                doc = db.collection("agent_configs").document(company_id).get()
                if doc.exists:
                    return AgentConfig(**doc.to_dict())
            except Exception as e:
                logger.error("Error fetching agent config from Firestore", error=str(e), company_id=company_id)

        if company_id in self._configs_mem:
            return AgentConfig(**self._configs_mem[company_id])

        # Return default config if none explicitly configured yet
        company = self.get_company(company_id)
        comp_name = company.name if company else "Company"
        return AgentConfig(company_id=company_id, agent_name=f"{comp_name} Assistant")

    def update_agent_config(self, company_id: str, **updates) -> AgentConfig:
        config = self.get_agent_config(company_id)
        config_data = config.model_dump()
        config_data.update(updates)
        updated_config = AgentConfig(**config_data)
        updated_config.updated_at = AgentConfig.model_fields["updated_at"].default_factory()

        db = get_firestore_client()
        if db is not None:
            ref = db.collection("agent_configs").document(company_id)
            patch = {key: getattr(updated_config, key) for key in [*updates, "updated_at"]}
            ref.set({"company_id": company_id, **patch}, merge=True)

        self._configs_mem[company_id] = updated_config.model_dump()
        return updated_config

company_service = CompanyService()
