"""Cassette Manager — record/replay LLM responses for LIVE vs REPLAY mode.

In LIVE mode: real LLM calls are made and responses are recorded to cassettes/.
In REPLAY mode: responses are served from cassettes/ keyed by request hash.
Cassettes are ONLY recorded from live runs — never fabricated.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from backend.llm.client import BaseLLMClient, LLMResponse, Message

logger = logging.getLogger("aegisops.llm.cassette")


class ReplayCassetteMissError(RuntimeError):
    """Raised when REPLAY has no recorded response for an LLM request."""


class CassetteManager:
    """Record and replay LLM responses."""

    def __init__(self, cassettes_dir: str | Path, mode: str = "LIVE"):
        self.cassettes_dir = Path(cassettes_dir)
        self.cassettes_dir.mkdir(parents=True, exist_ok=True)
        self.mode = mode.upper()
        self._cache: dict[str, dict[str, Any]] = {}

        if self.mode == "REPLAY":
            self._load_all()

    def _cassette_path(self, request_hash: str) -> Path:
        return self.cassettes_dir / f"{request_hash}.json"

    def _load_all(self) -> None:
        """Pre-load all cassettes for REPLAY mode."""
        count = 0
        for path in self.cassettes_dir.glob("*.json"):
            try:
                with open(path) as f:
                    data = json.load(f)
                self._cache[path.stem] = data
                count += 1
            except Exception as exc:
                logger.warning("Failed to load cassette %s: %s", path, exc)
        logger.info("Loaded %d cassettes for REPLAY mode", count)

    def record(
        self,
        request_hash: str,
        messages: list[Message],
        response: LLMResponse,
        prompt_hash: str = "",
    ) -> None:
        """Record a live LLM response to a cassette file."""
        if self.mode != "LIVE":
            return

        data = {
            "request_hash": request_hash,
            "prompt_hash": prompt_hash,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "response": {
                "content": response.content,
                "model": response.model,
                "input_tokens": response.input_tokens,
                "output_tokens": response.output_tokens,
                "latency_ms": response.latency_ms,
            },
        }

        path = self._cassette_path(request_hash)
        try:
            with open(path, "w") as f:
                json.dump(data, f, indent=2)
            logger.debug("Recorded cassette %s", request_hash)
        except Exception as exc:
            logger.error("Failed to write cassette %s: %s", path, exc)

    def replay(self, request_hash: str, prompt_hash: str = "") -> LLMResponse | None:
        """Replay a recorded response from cassette (exact hash or model-agnostic prompt_hash)."""
        data = self._cache.get(request_hash)
        if data is None and prompt_hash:
            for item in self._cache.values():
                if item.get("prompt_hash") == prompt_hash:
                    data = item
                    break
        if data is None and prompt_hash:
            # Fallback: compute canonical prompt_hash on existing cassette files
            for item in self._cache.values():
                msgs = [Message(role=m["role"], content=m["content"]) for m in item.get("messages", [])]
                if BaseLLMClient.compute_prompt_hash(msgs, 0.0) == prompt_hash:
                    data = item
                    break
        if data is None:
            path = self._cassette_path(request_hash)
            if path.exists():
                try:
                    with open(path) as f:
                        data = json.load(f)
                    self._cache[request_hash] = data
                except Exception:
                    return None
            else:
                return None

        resp_data = data["response"]
        return LLMResponse(
            content=resp_data["content"],
            model=resp_data["model"],
            input_tokens=resp_data.get("input_tokens", 0),
            output_tokens=resp_data.get("output_tokens", 0),
            latency_ms=resp_data.get("latency_ms", 0),
            request_hash=request_hash,
        )

    def has(self, request_hash: str) -> bool:
        """Check if a cassette exists for this request hash."""
        return request_hash in self._cache or self._cassette_path(request_hash).exists()


class RecordingLLMClient(BaseLLMClient):
    """Wraps any LLM client with cassette record/replay."""

    def __init__(self, inner: BaseLLMClient, cassette_mgr: CassetteManager):
        self._inner = inner
        self._cassette = cassette_mgr

    async def chat(self, messages: list[Message], temperature: float = 0.0) -> LLMResponse:
        """Chat with record/replay support."""
        model = getattr(self._inner, "model", "unknown")
        request_hash = self.compute_request_hash(messages, model, temperature)
        prompt_hash = self.compute_prompt_hash(messages, temperature)

        # In REPLAY mode, serve ONLY from recorded cassettes — never fabricate
        if self._cassette.mode == "REPLAY":
            cached = self._cassette.replay(request_hash, prompt_hash=prompt_hash)
            if cached is not None:
                logger.info("REPLAY: serving cassette %s", cached.request_hash)
                return cached
            raise ReplayCassetteMissError(
                f"REPLAY: no recorded cassette for request {request_hash} (prompt {prompt_hash}). "
                "No provider inference request was sent."
            )

        # Live call
        response = await self._inner.chat(messages, temperature)
        response.request_hash = request_hash

        # Record
        self._cassette.record(request_hash, messages, response, prompt_hash=prompt_hash)

        return response
