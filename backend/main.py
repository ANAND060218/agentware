"""AegisOps — FastAPI application entry point."""

from __future__ import annotations

import asyncio
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend.config import load_settings
from backend.monitoring.watcher import LogWatcher

settings = load_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup / shutdown lifecycle."""
    # Ensure required directories exist
    settings.traces_dir.mkdir(parents=True, exist_ok=True)
    settings.cassettes_dir.mkdir(parents=True, exist_ok=True)
    Path(settings.demo_service_log_path).parent.mkdir(parents=True, exist_ok=True)

    # Start background LogWatcher for zero-click autonomous incident detection
    from backend.api.routes import controller
    from backend.monitoring.runner import execute_run_async

    async def on_log_spike(snippet: str) -> str:
        run_id = f"run_{uuid.uuid4().hex[:8]}"
        managed = controller.register_run(run_id=run_id, scenario="s1", mode=settings.mode)
        controller.emit(
            run_id=run_id,
            event_type="incident_created",
            phase="DETECT",
            actor="log_watcher",
            data={"scenario": "s1", "trigger": "log_watcher", "summary": snippet[:500]},
        )
        managed.task = asyncio.create_task(execute_run_async(managed, controller, settings, snippet))
        return run_id

    watcher = LogWatcher(
        log_path=Path(settings.demo_service_log_path),
        error_threshold=settings.watcher.error_threshold,
        window_seconds=settings.watcher.window_seconds,
        on_spike=on_log_spike,
    )
    watcher_task = asyncio.create_task(watcher.run_forever())
    try:
        yield
    finally:
        watcher.stop()
        watcher_task.cancel()
        try:
            await watcher_task
        except asyncio.CancelledError:
            pass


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
