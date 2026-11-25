import os
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

load_dotenv()

from database import init_db
from routers import auth, uploads, publish, versions, files, gateway, benchmark, prototype, shopify, beds24, travel_inventory


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="ToolTruth API",
    version="2.0.0",
    description="Deterministic typed consistency gateway for AI-agent tool calls.",
    lifespan=lifespan,
)

origins = [
    x.strip()
    for x in os.getenv(
        "CORS_ORIGINS",
        "http://localhost:5500,http://127.0.0.1:5500",
    ).split(",")
    if x.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

from routers import google_auth
app.include_router(google_auth.router)
app.include_router(auth.router)
app.include_router(uploads.router)
app.include_router(publish.router)
app.include_router(versions.router)
app.include_router(files.router)
app.include_router(gateway.router)
app.include_router(benchmark.router)
app.include_router(prototype.router)
app.include_router(shopify.router)
app.include_router(beds24.router)
app.include_router(travel_inventory.router)


@app.get("/healthz")
def healthz():
    return {"status": "ok", "service": "tooltruth-api", "version": "2.0.0"}


# Enabled only in the Render container; API routes above retain precedence.
if os.getenv("SERVE_FRONTEND", "false").lower() == "true":
    from pathlib import Path
    from fastapi.staticfiles import StaticFiles
    app.mount("/", StaticFiles(directory=Path(__file__).resolve().parent.parent / "frontend", html=True), name="frontend")
