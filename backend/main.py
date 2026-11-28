"""AegisOps — FastAPI application entry point."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend.config import load_settings

settings = load_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup / shutdown lifecycle."""
    # Ensure required directories exist
    settings.traces_dir.mkdir(parents=True, exist_ok=True)
    settings.cassettes_dir.mkdir(parents=True, exist_ok=True)
    Path(settings.demo_service_log_path).parent.mkdir(parents=True, exist_ok=True)
    yield


app = FastAPI(
    title="AegisOps",
    description="Autonomous Incident Responder — an agent you can walk away from.",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Health ──────────────────────────────────────────────────────────
@app.get("/api/health")
async def health():
    """Health check — returns current mode and sandbox status."""
    return {
        "status": "ok",
        "mode": settings.mode,
        "sandbox": settings.sandbox.mode,
        "version": "0.1.0",
    }


# ── API Routes (stubs — wired in later milestones) ─────────────────
from backend.api.routes import router as api_router  # noqa: E402

app.include_router(api_router, prefix="/api")


# ── Serve frontend (production build) ──────────────────────────────
frontend_dist = Path(__file__).resolve().parent.parent / "frontend" / "dist"
if frontend_dist.is_dir():
    app.mount("/", StaticFiles(directory=str(frontend_dist), html=True), name="frontend")
