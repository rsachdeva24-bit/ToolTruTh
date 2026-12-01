import json
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
from database import get_db
from auth import current_admin
from gateway.interceptor import ToolCallInterceptor
from gateway.live import LiveShopifyHandler
from gateway.beds24 import Beds24Handler
from gateway.models import EventLog, EvidenceNode, EvidenceEdge
from pydantic import BaseModel, Field
class GatewayCall(BaseModel):
    domain:str
    action:str
    provider:str="simulator"   # "simulator" (default, public demo) or "shopify" (admin only)
    payload:dict=Field(default_factory=dict)
    agent_id:str="demo-agent"
    session_id:str|None=None   # set by agents (e.g. the MCP server) to turn on per-session memory
    context_snapshot:dict=Field(default_factory=dict)
router=APIRouter(prefix="/gateway",tags=["gateway"])
KNOWN_DOMAINS={"ecommerce","devops","travel"}
KNOWN_PROVIDERS={"simulator","shopify","beds24","own_travel"}
optional_bearer=HTTPBearer(auto_error=False)
def require_admin(creds:HTTPAuthorizationCredentials|None,db:Session):
    """Live providers expose a real business system, so they are never public."""
    if creds is None: raise HTTPException(401,"Admin login required for live providers")
    return current_admin(creds,db)
def save_live_decision(db, body, result):
    from datetime import datetime, timezone
    import uuid
    from models import PrototypeRun
    run_id = uuid.uuid4().hex
    now = datetime.now(timezone.utc)
    entity = result.get("entity_id") or "unknown"
    nodes = result.get("evidence_trail", [])
    if not nodes and entity != "unknown":
        rows = db.query(EvidenceNode).filter_by(entity_id=entity, provider=body.provider).order_by(EvidenceNode.id.desc()).limit(50).all()
        if rows:
            latest = rows[0].fetched_at or rows[0].timestamp
            nodes = [{"id": n.id, "claim": n.claim, "source": n.source, "confidence": n.confidence, "timestamp": n.timestamp.isoformat()} for n in reversed(rows) if (n.fetched_at or n.timestamp) == latest]
    summary = {**result, "run_id": run_id, "domain": body.domain, "action": body.action,
               "provider": body.provider, "decision_timestamp": now.isoformat(), "evidence_nodes": nodes}
    db.add(PrototypeRun(run_id=run_id, domain=body.domain, action=body.action, entity_id=entity,
        agent_id=body.agent_id, decision=result.get("decision", "request_more_evidence"),
        blocked_reason=result.get("reason") if result.get("decision") != "allow" else None,
        summary_json=json.dumps(summary, sort_keys=True), created_at=now))
    db.commit()
    return summary

@router.post("/call")
def call(body:GatewayCall,db:Session=Depends(get_db),creds:HTTPAuthorizationCredentials|None=Depends(optional_bearer)):
    # /gateway/call and /gateway/evidence are intentionally public — they back the
    # site's "Evidence Explorer" live demo (see README). We still bound the blast
    # radius of an unauthenticated caller: restrict to the known simulator domains
    # and cap the size of free-form fields so the endpoint can't be used to write
    # unbounded garbage into EventLog / EvidenceNode.
    if body.domain not in KNOWN_DOMAINS:
        raise HTTPException(400, f"Unsupported domain: {body.domain}")
    if body.provider not in KNOWN_PROVIDERS:
        raise HTTPException(400, f"Unsupported provider: {body.provider}")
    if len(body.agent_id) > 120:
        raise HTTPException(400, "agent_id too long")
    if body.session_id is not None and not 1 <= len(body.session_id) <= 120:
        raise HTTPException(400, "session_id must be 1-120 characters")
    if len(json.dumps(body.payload)) > 10_000 or len(json.dumps(body.context_snapshot)) > 10_000:
        raise HTTPException(400, "payload too large")
    for field in ("product_id", "issue_id", "deployment_id", "seat_id", "booking_id", "entity_id"):
        if field in body.payload:
            value = body.payload[field]
            if not isinstance(value, str) or not 1 <= len(value) <= 120:
                raise HTTPException(400, f"{field} must be a string of 1-120 characters")
    if body.provider == "own_travel":
        require_admin(creds, db)
        if body.domain != "travel":
            raise HTTPException(400, "Own travel inventory only supports the travel domain")
        from gateway.own_travel import call as own_travel_call
        return own_travel_call(db, body.action, body.payload, body.agent_id, body.session_id)
    if body.provider == "beds24":
        require_admin(creds, db)
        if body.domain != "travel":
            raise HTTPException(400, "Provider 'beds24' only supports the travel domain")
        if body.action in ('create_booking', 'get_write_status'):
            from gateway.execute import execute
            return execute(db, body.provider, body.action, body.payload, body.agent_id, body.session_id)
        return save_live_decision(db, body, Beds24Handler(db).call(body.action, body.payload, body.agent_id,
                                      body.context_snapshot, body.session_id))
    if body.provider == "shopify":
        require_admin(creds, db)
        if body.domain != "ecommerce":
            raise HTTPException(400, "Provider 'shopify' only supports the ecommerce domain")
        if body.action == "check_order_transition":
            from gateway.order_transition import check_order_transition
            return save_live_decision(db, body, check_order_transition(body.payload))
        if body.action in ('create_order', 'get_write_status'):
            from gateway.execute import execute
            return execute(db, body.provider, body.action, body.payload, body.agent_id, body.session_id)
        return save_live_decision(db, body, LiveShopifyHandler(db).call(body.action, body.payload, body.agent_id, body.context_snapshot,
                                          body.session_id))
    try: return ToolCallInterceptor(db).call(body.domain,body.action,body.payload,body.agent_id,body.context_snapshot)
    except ValueError as e: raise HTTPException(400,str(e))
@router.get("/events")
def events(limit:int=Query(default=50, ge=1, le=200),db:Session=Depends(get_db),_=Depends(current_admin)):
    rows=db.query(EventLog).order_by(EventLog.id.desc()).limit(min(limit,200)).all()
    return [{"id":r.id,"domain":r.domain,"action":r.action,"status":r.status,"reason":r.reason,"agent_id":r.agent_id,"timestamp":r.timestamp.isoformat()} for r in rows]
@router.get("/evidence/{entity_id}")
def evidence(entity_id:str,db:Session=Depends(get_db),creds:HTTPAuthorizationCredentials|None=Depends(optional_bearer)):
    rows=db.query(EvidenceNode).filter(EvidenceNode.entity_id==entity_id).order_by(EvidenceNode.id.asc()).all()
    # Evidence about a real store is private; simulator evidence stays public.
    if any((r.provider or "simulator")!="simulator" for r in rows): require_admin(creds,db)
    node_ids=[r.id for r in rows]
    edges=db.query(EvidenceEdge).filter(EvidenceEdge.from_node_id.in_(node_ids), EvidenceEdge.to_node_id.in_(node_ids)).all() if node_ids else []
    return {"entity_id":entity_id,"nodes":[{"id":r.id,"node_type":r.node_type,"claim":r.claim,"source":r.source,"confidence":r.confidence,"timestamp":r.timestamp.isoformat(),"schema_version":r.schema_version,"provider":r.provider,"location_id":r.location_id,"resource_id":r.resource_id,"source_updated_at":r.source_updated_at.isoformat() if r.source_updated_at else None,"fetched_at":r.fetched_at.isoformat() if r.fetched_at else None} for r in rows],"edges":[{"id":e.id,"from_node_id":e.from_node_id,"to_node_id":e.to_node_id,"relation_type":e.relation_type} for e in edges]}
@router.get("/history/{entity_id}")
def history(entity_id:str,limit:int=20,db:Session=Depends(get_db),creds:HTTPAuthorizationCredentials|None=Depends(optional_bearer)):
    """One row per observation of an entity (time, quantity, price), newest first, for the site's history table."""
    rows=db.query(EvidenceNode).filter(EvidenceNode.entity_id==entity_id).order_by(EvidenceNode.id.desc()).limit(2000).all()
    if any((r.provider or "simulator")!="simulator" for r in rows): require_admin(creds,db)
    readings={}
    for r in rows:
        when=r.fetched_at or r.timestamp
        key=(when.isoformat(),r.source)
        row=readings.setdefault(key,{"time":when.isoformat()+"Z","source":r.source,"provider":r.provider,
            "available":None,"price":None,"on_hand":None,
            "source_updated_at":r.source_updated_at.isoformat()+"Z" if r.source_updated_at else None})
        field,_,value=r.claim.partition("=")
        if field in ("quantity_available","quantity_remaining","available_seats") and row["available"] is None: row["available"]=value
        elif field in ("total_amount","ticket_price") and row["price"] is None: row["price"]=value
        elif field == "currency": row["currency"]=value
        elif field in ("price","on_hand") and row[field] is None: row[field]=value
    out=[v for v in readings.values() if v["available"] is not None or v["price"] is not None]
    out.sort(key=lambda v:v["time"],reverse=True)
    return {"entity_id":entity_id,"readings":out[:max(1,min(limit,100))]}
