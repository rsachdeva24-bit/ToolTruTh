
from datetime import date, datetime, timezone
from sqlalchemy import String, Integer, DateTime, Text, ForeignKey, Date, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from database import Base
class EventLog(Base):
    __tablename__="event_logs"
    id: Mapped[int]=mapped_column(Integer,primary_key=True)
    domain: Mapped[str]=mapped_column(String(40),index=True)
    action: Mapped[str]=mapped_column(String(80))
    payload_json: Mapped[str]=mapped_column(Text)
    result_json: Mapped[str]=mapped_column(Text)
    timestamp: Mapped[datetime]=mapped_column(DateTime,default=lambda:datetime.now(timezone.utc))
    agent_id: Mapped[str]=mapped_column(String(120),default="anonymous")
    status: Mapped[str]=mapped_column(String(20),default="allowed")
    reason: Mapped[str]=mapped_column(Text,default="")
    dependencies_json: Mapped[str]=mapped_column(Text,default="[]")
class EvidenceNode(Base):
    __tablename__="evidence_nodes"
    id: Mapped[int]=mapped_column(Integer,primary_key=True)
    node_type: Mapped[str]=mapped_column(String(40))
    entity_id: Mapped[str]=mapped_column(String(120),index=True)
    claim: Mapped[str]=mapped_column(Text)
    source: Mapped[str]=mapped_column(String(255))
    confidence: Mapped[str]=mapped_column(String(30),default="1.0")
    timestamp: Mapped[datetime]=mapped_column(DateTime,default=lambda:datetime.now(timezone.utc))
    schema_version: Mapped[str]=mapped_column(String(30),default="1.0")
    # --- added for real (non-simulator) providers; all optional for old rows ---
    provider: Mapped[str]=mapped_column(String(40),default="simulator",server_default="simulator")
    resource_id: Mapped[str|None]=mapped_column(String(255),nullable=True)        # e.g. Shopify inventory item id
    location_id: Mapped[str|None]=mapped_column(String(255),nullable=True)        # e.g. Shopify location id
    source_updated_at: Mapped[datetime|None]=mapped_column(DateTime,nullable=True)  # when the SOURCE says it changed
    fetched_at: Mapped[datetime|None]=mapped_column(DateTime,nullable=True)          # when ToolTruth looked
class EvidenceEdge(Base):
    __tablename__="evidence_edges"
    id: Mapped[int]=mapped_column(Integer,primary_key=True)
    from_node_id: Mapped[int]=mapped_column(ForeignKey("evidence_nodes.id"))
    to_node_id: Mapped[int]=mapped_column(ForeignKey("evidence_nodes.id"))
    relation_type: Mapped[str]=mapped_column(String(60))
class ShopifyWebhookEvent(Base):
    """One row per Shopify webhook delivery. event_id is unique, so repeats are detected."""
    __tablename__="shopify_webhook_events"
    id: Mapped[int]=mapped_column(Integer,primary_key=True)
    event_id: Mapped[str]=mapped_column(String(120),unique=True,index=True)
    topic: Mapped[str]=mapped_column(String(80))
    shop_domain: Mapped[str]=mapped_column(String(255),default="")
    inventory_item_id: Mapped[str]=mapped_column(String(40),index=True)
    location_id: Mapped[str]=mapped_column(String(40))
    available: Mapped[int|None]=mapped_column(Integer,nullable=True)
    triggered_at: Mapped[datetime|None]=mapped_column(DateTime,nullable=True)
    source_updated_at: Mapped[datetime|None]=mapped_column(DateTime,nullable=True)
    received_at: Mapped[datetime]=mapped_column(DateTime,default=lambda:datetime.now(timezone.utc).replace(tzinfo=None))
    status: Mapped[str]=mapped_column(String(20),default="processed")   # processed | stale_ignored
    entity_id: Mapped[str|None]=mapped_column(String(120),nullable=True)
class AgentObservation(Base):
    """What ToolTruth showed one agent session about one entity, and when.

    This is how the gateway knows what an agent believes without the agent having to say it:
    the agent's view is whatever the gateway last returned to that session."""
    __tablename__="agent_observations"
    id: Mapped[int]=mapped_column(Integer,primary_key=True)
    session_id: Mapped[str]=mapped_column(String(120),index=True)
    agent_id: Mapped[str]=mapped_column(String(120),default="anonymous")
    entity_id: Mapped[str]=mapped_column(String(120),index=True)
    provider: Mapped[str]=mapped_column(String(40),default="shopify")
    snapshot_json: Mapped[str]=mapped_column(Text)                 # {"available": 10, "on_hand": 10, ..., "price": 999.0}
    observed_at: Mapped[datetime]=mapped_column(DateTime)          # when ToolTruth read the source for this answer
class AgentIntent(Base):
    """A short-lived pending claim: ToolTruth cleared this agent session to take `quantity` units.

    Kept only in ToolTruth's own database (nothing is written to the store). If another session's
    request plus the claims still pending would exceed the live stock, that is a race condition."""
    __tablename__="agent_intents"
    id: Mapped[int]=mapped_column(Integer,primary_key=True)
    session_id: Mapped[str]=mapped_column(String(120),index=True)
    agent_id: Mapped[str]=mapped_column(String(120),default="anonymous")
    entity_id: Mapped[str]=mapped_column(String(120),index=True)
    quantity: Mapped[int]=mapped_column(Integer)
    available_at_check: Mapped[int]=mapped_column(Integer)
    created_at: Mapped[datetime]=mapped_column(DateTime)
    expires_at: Mapped[datetime]=mapped_column(DateTime,index=True)


class RoomClaim(Base):
    """Expiring ToolTruth approval, not a Beds24 reservation. One plan per session/room."""
    __tablename__ = 'room_claims'
    __table_args__ = (UniqueConstraint('room_id', 'session_id'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    room_id: Mapped[int] = mapped_column(Integer, index=True)
    session_id: Mapped[str] = mapped_column(String(120))
    agent_id: Mapped[str] = mapped_column(String(120))
    arrival: Mapped[date] = mapped_column(Date)
    departure: Mapped[date] = mapped_column(Date)
    quantity: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)


class ProviderWrite(Base):
    """Durable idempotency ledger; uncertain submissions are never automatically retried."""
    __tablename__ = 'provider_writes'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_key: Mapped[str] = mapped_column(String(150), unique=True, index=True)
    provider: Mapped[str] = mapped_column(String(40))
    fingerprint: Mapped[str] = mapped_column(String(64))
    resource: Mapped[str] = mapped_column(String(255))
    session_id: Mapped[str] = mapped_column(String(120))
    state: Mapped[str] = mapped_column(String(30), default='processing')
    result_json: Mapped[str] = mapped_column(Text, default='{}')
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))


class ProviderWriteLock(Base):
    """A durable resource lease, retained on uncertain writes until reconciliation."""
    __tablename__ = 'provider_write_locks'
    resource: Mapped[str] = mapped_column(String(255), primary_key=True)
    request_key: Mapped[str] = mapped_column(String(150), unique=True)
