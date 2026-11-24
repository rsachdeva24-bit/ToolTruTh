import os
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker, DeclarativeBase
from dotenv import load_dotenv
load_dotenv()
def normalize_database_url(url):
    # Render supplies a generic URL; this project installs psycopg 3, not psycopg2.
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    return url

DATABASE_URL=normalize_database_url(os.getenv("DATABASE_URL","sqlite:///./tooltruth.db"))
connect_args={"check_same_thread":False} if DATABASE_URL.startswith("sqlite") else {}
engine=create_engine(DATABASE_URL,pool_pre_ping=True,connect_args=connect_args)
SessionLocal=sessionmaker(bind=engine,autocommit=False,autoflush=False)
class Base(DeclarativeBase): pass
def get_db():
    db=SessionLocal()
    try: yield db
    finally: db.close()
def init_db():
    from models import Admin, UploadLog, Version, BenchmarkRun, PrototypeRun, ComparisonStat, TravelFlight
    from gateway.models import EventLog, EvidenceNode, EvidenceEdge, ShopifyWebhookEvent, AgentObservation, AgentIntent, RoomClaim, ProviderWrite, ProviderWriteLock
    Base.metadata.create_all(bind=engine)
    inspector=inspect(engine)
    # Existing installations are upgraded in place without destroying data.
    # (New TABLES are created by create_all above; only new COLUMNS need this list.)
    column_additions=[
        ("upload_log","preview_key","VARCHAR(500)"),
        ("upload_log","preview_content_type","VARCHAR(120)"),
        ("event_logs","dependencies_json","TEXT"),
        ("evidence_nodes","provider","VARCHAR(40) DEFAULT 'simulator'"),
        ("evidence_nodes","resource_id","VARCHAR(255)"),
        ("evidence_nodes","location_id","VARCHAR(255)"),
        ("evidence_nodes","source_updated_at","TIMESTAMP"),
        ("evidence_nodes","fetched_at","TIMESTAMP"),
    ]
    existing={}
    for table, column, sql_type in column_additions:
        if table not in existing:
            existing[table]={c["name"] for c in inspector.get_columns(table)}
        if column not in existing[table]:
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}"))
            existing[table].add(column)
