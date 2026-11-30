"""AegisOps LLM Adapter — provider-agnostic, JSON-action protocol.

Architecture:
  - BaseLLMClient: abstract interface for chat completion
  - OpenAICompatibleClient: works with OpenAI, Bedrock Mantle, Gemini, Ollama
  - AnthropicClient: thin adapter for Anthropic's Messages API
  - JSONActionProtocol: validates model output as a strict Pydantic schema,
    with 1 repair retry on malformed JSON
  - CostTracker: accumulates token usage × models.yaml pricing
"""

from backend.llm.client import BaseLLMClient, OpenAICompatibleClient, AnthropicClient
from backend.llm.protocol import JSONActionProtocol, AgentAction, ActionType
from backend.llm.cost import CostTracker

__all__ = [
    "BaseLLMClient",
    "OpenAICompatibleClient",
    "AnthropicClient",
    "JSONActionProtocol",
    "AgentAction",
    "ActionType",
    "CostTracker",
]
