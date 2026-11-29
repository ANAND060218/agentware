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
from backend.monitoring.demo_app import DemoAppManager
from backend.monitoring.watcher import LogWatcher

settings = load_settings()
live_app_manager: DemoAppManager | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global live_app_manager
    """Startup / shutdown lifecycle."""
    # Ensure required directories exist
    settings.traces_dir.mkdir(parents=True, exist_ok=True)
    settings.cassettes_dir.mkdir(parents=True, exist_ok=True)
    log_path = Path(settings.demo_service_log_path)
    if not log_path.is_absolute():
        log_path = settings.base_dir / log_path
    log_path.parent.mkdir(parents=True, exist_ok=True)

    # Start the real demo app (a child process, not a mock) before the watcher.
    from backend.api import routes as api_routes
    from backend.monitoring.runner import DEFAULT_REPRO, execute_run_async

    app_manager = DemoAppManager(
        template_dir=settings.demo_service_dir,
        live_dir=settings.live_app_dir,
        log_path=log_path,
        port=settings.demo_service_port,
        host="127.0.0.1",
    )
    api_routes.set_demo_app_manager(app_manager)
    live_app_manager = app_manager
    if settings.demo_app_autostart:
        try:
            started = await app_manager.start(wait=True)
            if not started:
                logger.warning("Demo app did not start; Connected App Mode will show DOWN")
        except Exception as exc:
            logger.error("Demo app start failed: %s", exc)

    # Start background LogWatcher for zero-click autonomous incident detection
    from backend.api.routes import controller

    async def on_log_spike(snippet: str) -> str:
        run_id = f"run_{uuid.uuid4().hex[:8]}"
        managed = controller.register_run(run_id=run_id, scenario="s1", mode=settings.mode)
        controller.emit(
            run_id=run_id,
            event_type="incident_created",
            phase="DETECT",
            actor="log_watcher",
            data={
                "scenario": "s1",
                "trigger": "log_watcher",
                "source": "live demo app",
                "summary": snippet[:500],
            },
        )
        managed.task = asyncio.create_task(
            execute_run_async(
                managed,
                controller,
                settings,
                snippet,
                source_dir=settings.live_app_dir,
                live=True,
                app_manager=app_manager,
                repro_test=DEFAULT_REPRO,
                persist_fix=True,
            )
        )
        return run_id

    watcher = LogWatcher(
        log_path=log_path,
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
        try:
            await app_manager.stop()
        except Exception:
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
    """Health check — returns current mode, sandbox status, and live app state."""
    app_state = None
    if live_app_manager is not None:
        app_state = {
            "running": live_app_manager.is_running(),
            "url": live_app_manager.base_url,
            "branch": live_app_manager.status().get("branch", ""),
        }
    return {
        "status": "ok",
        "mode": settings.mode,
        "sandbox": settings.sandbox.mode,
        "version": "0.1.0",
        "live_app": app_state,
    }


# ── API Routes (stubs — wired in later milestones) ─────────────────
from backend.api.routes import router as api_router  # noqa: E402

app.include_router(api_router, prefix="/api")


# ── Serve frontend (production build) ──────────────────────────────
frontend_dist = Path(__file__).resolve().parent.parent / "frontend" / "dist"
if frontend_dist.is_dir():
    app.mount("/", StaticFiles(directory=str(frontend_dist), html=True), name="frontend")
