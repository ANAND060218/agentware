"""LLM client implementations — OpenAI-compatible and Anthropic.

All clients speak the same interface: send messages, get back a string.
No native tool calling — the model returns raw text that the JSONActionProtocol
parses and validates.
"""

from __future__ import annotations

import abc
import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

logger = logging.getLogger("aegisops.llm")


# ── Message types ───────────────────────────────────────────────────


@dataclass
class Message:
    """A chat message."""

    role: str  # "system", "user", "assistant"
    content: str


@dataclass
class LLMResponse:
    """Response from an LLM call."""

    content: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    request_hash: str = ""  # for cassette keying


# ── Abstract base ───────────────────────────────────────────────────


class BaseLLMClient(abc.ABC):
    """Abstract LLM client interface."""

    @abc.abstractmethod
    async def chat(self, messages: list[Message], temperature: float = 0.0) -> LLMResponse:
        """Send messages and get a completion response."""
        ...

    @staticmethod
    def canonicalize_text(text: str) -> str:
        """Strip non-deterministic run IDs, timestamps, temp paths, test timings, and environment-specific data."""
        # Run IDs
        text = re.sub(r"run_[0-9a-f]{8}", "run_<ID>", text)
        # ISO timestamps
        text = re.sub(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?", "<TIMESTAMP>", text)
        # Temp workspace paths
        text = re.sub(r"(?:/tmp/|C:\\\\?Users\\\\?[^\\s]+\\\\?Temp\\\\?)aegis_ws_[^/\\\s]+", "<WORKSPACE>", text)
        # Pytest durations
        text = re.sub(r"in \d+\.\d+s\b", "in <TIME>s", text)
        # HTTP status codes in incident summaries (e.g., "returned [500, 200]")
        text = re.sub(r"returned \[\d+(?:, \d+)*\]", "returned [<STATUS>]", text)
        # Port numbers (e.g., :8081, :8000)
        text = re.sub(r":\d{4,5}\b", ":<PORT>", text)
        # Absolute paths in tracebacks (e.g., "/app/src/payments.py" or "C:\\Users\\...")
        text = re.sub(r"(?:/[^/\s]+)+/src/", "<PATH>/src/", text)
        text = re.sub(r"(?:/[^/\s]+)+/tests/", "<PATH>/tests/", text)
        # Container names/IDs
        text = re.sub(r"\b[a-f0-9]{12,16}\b", "<CONTAINER>", text)
        # IP addresses
        text = re.sub(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", "<IP>", text)
        return text

    @staticmethod
    def compute_request_hash(messages: list[Message], model: str, temperature: float) -> str:
        """Deterministic hash for cassette keying."""
        payload = json.dumps(
            {
                "model": model,
                "temperature": temperature,
                "messages": [
                    {"role": m.role, "content": BaseLLMClient.canonicalize_text(m.content)}
                    for m in messages
                ],
            },
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode()).hexdigest()[:16]

    @staticmethod
    def compute_prompt_hash(messages: list[Message], temperature: float) -> str:
        """Model-agnostic deterministic hash for REPLAY across different .env models."""
        payload = json.dumps(
            {
                "temperature": temperature,
                "messages": [
                    {"role": m.role, "content": BaseLLMClient.canonicalize_text(m.content)}
                    for m in messages
                ],
            },
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode()).hexdigest()[:16]


# ── OpenAI-compatible client ───────────────────────────────────────


class OpenAICompatibleClient(BaseLLMClient):
    """Works with OpenAI, Bedrock Mantle, Gemini OpenAI endpoint, Ollama, etc."""

    def __init__(self, base_url: str, api_key: str, model: str):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            timeout=httpx.Timeout(120.0, connect=10.0),
        )

    async def chat(self, messages: list[Message], temperature: float = 0.0) -> LLMResponse:
        """Send chat completion request."""
        request_hash = self.compute_request_hash(messages, self.model, temperature)
        payload = {
            "model": self.model,
            "temperature": temperature,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
        }

        t0 = time.monotonic()
        try:
            resp = await self._client.post("/chat/completions", json=payload)
            resp.raise_for_status()
            data = resp.json()
        except httpx.HTTPStatusError as exc:
            logger.error("LLM HTTP error %s", exc.response.status_code)
            raise
        except httpx.RequestError as exc:
            logger.error("LLM request error: %s", exc)
            raise

        latency_ms = int((time.monotonic() - t0) * 1000)

        choice = data["choices"][0]
        usage = data.get("usage", {})

        return LLMResponse(
            content=choice["message"]["content"],
            model=data.get("model", self.model),
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
            latency_ms=latency_ms,
            request_hash=request_hash,
        )

    async def close(self):
        await self._client.aclose()


# ── Anthropic client ───────────────────────────────────────────────


class AnthropicClient(BaseLLMClient):
    """Thin adapter for Anthropic's Messages API."""

    def __init__(
        self,
        api_key: str,
        model: str = "claude-sonnet-4-20250514",
        base_url: str = "https://api.anthropic.com",
    ):
        self.api_key = api_key
        self.model = model
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
            timeout=httpx.Timeout(120.0, connect=10.0),
        )

    async def chat(self, messages: list[Message], temperature: float = 0.0) -> LLMResponse:
        """Send messages via Anthropic Messages API."""
        request_hash = self.compute_request_hash(messages, self.model, temperature)

        # Extract system message if present
        system_text = ""
        api_messages = []
        for m in messages:
            if m.role == "system":
                system_text = m.content
            else:
                api_messages.append({"role": m.role, "content": m.content})

        payload: dict[str, Any] = {
            "model": self.model,
            "max_tokens": 4096,
            "temperature": temperature,
            "messages": api_messages,
        }
        if system_text:
            payload["system"] = system_text

        t0 = time.monotonic()
        try:
            resp = await self._client.post("/v1/messages", json=payload)
            resp.raise_for_status()
            data = resp.json()
        except httpx.HTTPStatusError as exc:
            logger.error("Anthropic HTTP error %s", exc.response.status_code)
            raise
        except httpx.RequestError as exc:
            logger.error("Anthropic request error: %s", exc)
            raise

        latency_ms = int((time.monotonic() - t0) * 1000)
        content = data["content"][0]["text"] if data.get("content") else ""
        usage = data.get("usage", {})

        return LLMResponse(
            content=content,
            model=data.get("model", self.model),
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
            latency_ms=latency_ms,
            request_hash=request_hash,
        )

    async def close(self):
        await self._client.aclose()


# ── Factory ─────────────────────────────────────────────────────────


def create_client(provider: str, base_url: str, api_key: str, model: str) -> BaseLLMClient:
    """Create the appropriate LLM client based on provider name."""
    if provider.lower() == "anthropic":
        return AnthropicClient(api_key=api_key, model=model, base_url=base_url)
    else:
        # OpenAI-compatible covers: openai, ollama, bedrock-mantle, gemini, etc.
        return OpenAICompatibleClient(base_url=base_url, api_key=api_key, model=model)
