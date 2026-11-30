"""AegisOps configuration — loaded from environment variables."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal


@dataclass(frozen=True)
class LLMConfig:
    """Configuration for a single LLM provider."""

    provider: str = "openai"
    base_url: str = "https://api.openai.com/v1"
    api_key: str = ""
    model: str = "gpt-4o"


@dataclass(frozen=True)
class BudgetConfig:
    """Hard budget limits — enforced in code, not prompts."""

    max_steps: int = 50
    max_tokens: int = 200_000
    max_usd: float = 5.00
    max_wall_seconds: int = 600
    max_repair_attempts: int = 3


@dataclass(frozen=True)
class WatcherConfig:
    """Log-watcher thresholds."""

    error_threshold: int = 3
    window_seconds: int = 30


@dataclass(frozen=True)
class SandboxConfig:
    """Docker / subprocess sandbox settings."""

    mode: Literal["docker", "subprocess"] = "docker"
    timeout_seconds: int = 120
    cpu_limit: str = "1.0"
    memory_limit: str = "512m"


@dataclass(frozen=True)
class Settings:
    """Root settings object — single source of truth."""

    # Paths
    base_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parent.parent)
    demo_service_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parent.parent / "demo-service")
    live_app_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parent.parent / "runtime" / "demo-app")
    sandbox_workspace_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parent.parent / "runtime" / "sandbox")
    traces_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parent.parent / "traces")
    cassettes_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parent.parent / "cassettes")

    # Mode
    mode: Literal["LIVE", "REPLAY"] = "LIVE"

    # Server
    host: str = "127.0.0.1"
    port: int = 8000
    admin_token: str = ""

    # Demo service
    demo_service_port: int = 8001
    demo_service_log_path: str = "runtime/demo-app/logs/payments.log"
    demo_app_url: str = "http://127.0.0.1:8001"
    demo_app_autostart: bool = True

    # Sub-configs
    planner_llm: LLMConfig = field(default_factory=LLMConfig)
    quarantine_llm: LLMConfig = field(default_factory=LLMConfig)
    budget: BudgetConfig = field(default_factory=BudgetConfig)
    watcher: WatcherConfig = field(default_factory=WatcherConfig)
    sandbox: SandboxConfig = field(default_factory=SandboxConfig)
    sandbox_volume: str = ""
    disabled_tools: frozenset[str] = field(default_factory=frozenset)


def load_settings() -> Settings:
    """Build Settings from environment variables."""
    base = Path(__file__).resolve().parent.parent
    live_env = os.getenv("LIVE_APP_DIR", "runtime/demo-app")
    live_path = Path(live_env) if Path(live_env).is_absolute() else base / live_env
    api_key = os.getenv("LLM_API_KEY", "").strip()
    has_planner_key = bool(api_key and not api_key.lower().startswith("sk-your-"))
    requested_mode = os.getenv("AEGIS_MODE", "AUTO").strip().upper()
    if requested_mode in {"", "AUTO"}:
        mode = "LIVE" if has_planner_key else "REPLAY"
    elif requested_mode in {"LIVE", "REPLAY"}:
        mode = requested_mode
    else:
        raise ValueError("AEGIS_MODE must be AUTO, LIVE, or REPLAY.")
    if mode == "LIVE" and not has_planner_key:
        raise ValueError("AEGIS_MODE=LIVE requires a non-placeholder LLM_API_KEY.")

    return Settings(
        mode=mode,  # type: ignore[arg-type]
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "8000")),
        admin_token=os.getenv("AEGIS_ADMIN_TOKEN", "") or secrets.token_urlsafe(24),
        demo_service_port=int(os.getenv("DEMO_SERVICE_PORT", "8001")),
        demo_service_log_path=os.getenv("DEMO_SERVICE_LOG_PATH", "runtime/demo-app/logs/payments.log"),
        demo_app_url=os.getenv("DEMO_APP_URL", "http://127.0.0.1:8001"),
        demo_app_autostart=os.getenv("DEMO_APP_AUTOSTART", "true").lower() not in {"0", "false", "no"},
        live_app_dir=live_path,
        sandbox_workspace_dir=(
            Path(os.getenv("AEGIS_SANDBOX_WORKSPACE_DIR", "runtime/sandbox"))
            if Path(os.getenv("AEGIS_SANDBOX_WORKSPACE_DIR", "runtime/sandbox")).is_absolute()
            else base / os.getenv("AEGIS_SANDBOX_WORKSPACE_DIR", "runtime/sandbox")
        ),
        sandbox_volume=os.getenv("AEGIS_SANDBOX_VOLUME", "").strip(),
        planner_llm=LLMConfig(
            provider=os.getenv("LLM_PROVIDER", "openai"),
            base_url=os.getenv("LLM_BASE_URL", "https://api.openai.com/v1"),
            api_key=api_key,
            model=os.getenv("LLM_MODEL", "gpt-4o"),
        ),
        quarantine_llm=LLMConfig(
            provider=os.getenv("QUARANTINE_LLM_PROVIDER", "openai"),
            base_url=os.getenv("QUARANTINE_LLM_BASE_URL", "https://api.openai.com/v1"),
            api_key=os.getenv("QUARANTINE_LLM_API_KEY", ""),
            model=os.getenv("QUARANTINE_LLM_MODEL", "gpt-4o-mini"),
        ),
        budget=BudgetConfig(
            max_steps=int(os.getenv("AEGIS_MAX_STEPS", "50")),
            max_tokens=int(os.getenv("AEGIS_MAX_TOKENS", "200000")),
            max_usd=float(os.getenv("AEGIS_MAX_USD", "5.00")),
            max_wall_seconds=int(os.getenv("AEGIS_MAX_WALL_SECONDS", "600")),
            max_repair_attempts=int(os.getenv("AEGIS_MAX_REPAIR_ATTEMPTS", "3")),
        ),
        watcher=WatcherConfig(
            error_threshold=int(os.getenv("WATCHER_ERROR_THRESHOLD", "3")),
            window_seconds=int(os.getenv("WATCHER_WINDOW_SECONDS", "30")),
        ),
        sandbox=SandboxConfig(
            mode=os.getenv("SANDBOX_MODE", "docker"),  # type: ignore[arg-type]
            timeout_seconds=int(os.getenv("SANDBOX_TIMEOUT_SECONDS", "120")),
            cpu_limit=os.getenv("SANDBOX_CPU_LIMIT", "1.0"),
            memory_limit=os.getenv("SANDBOX_MEMORY_LIMIT", "512m"),
        ),
        disabled_tools=frozenset(
            name.strip()
            for name in os.getenv("AEGIS_DISABLED_TOOLS", "").split(",")
            if name.strip()
        ),
    )
