"""Cost tracking — accumulates token usage × models.yaml pricing."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path

import yaml

logger = logging.getLogger("aegisops.llm.cost")


@dataclass
class ModelPricing:
    """Per-model pricing in USD per 1M tokens."""

    input_per_1m: float = 0.0
    output_per_1m: float = 0.0


@dataclass
class UsageSnapshot:
    """Point-in-time usage snapshot."""

    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_usd: float = 0.0
    total_calls: int = 0


class CostTracker:
    """Thread-safe token and cost accumulator."""

    def __init__(self, models_yaml_path: str | Path | None = None):
        self._lock = threading.Lock()
        self._input_tokens = 0
        self._output_tokens = 0
        self._usd = 0.0
        self._calls = 0
        self._pricing: dict[str, ModelPricing] = {}

        if models_yaml_path:
            self._load_pricing(Path(models_yaml_path))

    def _load_pricing(self, path: Path) -> None:
        """Load pricing from models.yaml."""
        if not path.exists():
            logger.warning("models.yaml not found at %s — cost tracking will show $0.00", path)
            return

        try:
            with open(path) as f:
                data = yaml.safe_load(f)
            for model_name, prices in (data.get("models") or {}).items():
                self._pricing[model_name] = ModelPricing(
                    input_per_1m=float(prices.get("input_per_1m", 0)),
                    output_per_1m=float(prices.get("output_per_1m", 0)),
                )
            logger.info("Loaded pricing for %d models", len(self._pricing))
        except Exception as exc:
            logger.error("Failed to load models.yaml: %s", exc)

    def record(self, model: str, input_tokens: int, output_tokens: int) -> float:
        """Record token usage and return incremental USD cost."""
        pricing = self._pricing.get(model, ModelPricing())
        cost = (input_tokens * pricing.input_per_1m + output_tokens * pricing.output_per_1m) / 1_000_000

        with self._lock:
            self._input_tokens += input_tokens
            self._output_tokens += output_tokens
            self._usd += cost
            self._calls += 1

        return cost

    def snapshot(self) -> UsageSnapshot:
        """Get a point-in-time usage snapshot."""
        with self._lock:
            return UsageSnapshot(
                total_input_tokens=self._input_tokens,
                total_output_tokens=self._output_tokens,
                total_usd=self._usd,
                total_calls=self._calls,
            )

    @property
    def total_usd(self) -> float:
        with self._lock:
            return self._usd

    @property
    def total_tokens(self) -> int:
        with self._lock:
            return self._input_tokens + self._output_tokens
