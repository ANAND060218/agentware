"""JSON Action Protocol — strict Pydantic validation with 1 repair retry.

The model returns one JSON action per turn. If the JSON is malformed or doesn't
match the schema, we send the error back to the model for 1 repair attempt.
If the repair also fails, we return a clean failure (not a crash).
"""

from __future__ import annotations

import json
import logging
import re
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field, ValidationError

logger = logging.getLogger("aegisops.llm.protocol")


# ── Action types (the fixed tool set) ──────────────────────────────


class ActionType(str, Enum):
    """All allowed agent actions — fixed, no generic shell."""

    READ_FILE = "read_file"
    LIST_FILES = "list_files"
    SEARCH_REPO = "search_repo"
    RUN_TESTS = "run_tests"
    APPLY_EDIT = "apply_edit"
    WRITE_REGRESSION_TEST = "write_regression_test"
    INSPECT_DIFF = "inspect_diff"
    CREATE_BRANCH = "create_branch"
    COMMIT = "commit"
    WRITE_PR_RECORD = "write_pr_record"
    ESCALATE = "escalate"
    DONE = "done"  # Agent declares it is finished


# ── Action schema ──────────────────────────────────────────────────


class AgentAction(BaseModel):
    """A single action the agent wants to take.

    The model must return exactly this shape. Any deviation triggers
    the repair retry.
    """

    action: ActionType = Field(..., description="Which tool to invoke")
    reasoning: str = Field(..., max_length=500, description="Why this action, in one sentence")
    args: dict[str, Any] = Field(default_factory=dict, description="Tool-specific arguments")

    # For DONE / ESCALATE
    stop_reason: Optional[str] = Field(default=None, description="Why the agent is stopping")
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0, description="Evidence-based confidence")


# ── Protocol ───────────────────────────────────────────────────────


class ParseError(Exception):
    """Raised when JSON action parsing fails after repair retry."""

    def __init__(self, raw_output: str, errors: list[str]):
        self.raw_output = raw_output
        self.errors = errors
        super().__init__(f"Failed to parse agent action: {'; '.join(errors)}")


class JSONActionProtocol:
    """Validates model output as AgentAction with 1 repair retry."""

    @staticmethod
    def extract_json(text: str) -> str | None:
        """Extract JSON object from model output (may be wrapped in markdown)."""
        # Try to find JSON in code block first
        code_block = re.search(r"```(?:json)?\s*\n?({.*?})\s*\n?```", text, re.DOTALL)
        if code_block:
            return code_block.group(1)

        # Try to find bare JSON object
        brace_match = re.search(r"\{.*\}", text, re.DOTALL)
        if brace_match:
            return brace_match.group(0)

        return None

    @staticmethod
    def parse(raw_output: str) -> tuple[AgentAction | None, str | None]:
        """Parse model output into AgentAction.

        Returns (action, None) on success or (None, error_message) on failure.
        """
        json_str = JSONActionProtocol.extract_json(raw_output)
        if json_str is None:
            return None, f"No JSON object found in model output: {raw_output[:200]}"

        try:
            data = json.loads(json_str)
        except json.JSONDecodeError as exc:
            return None, f"Invalid JSON: {exc}"

        try:
            action = AgentAction.model_validate(data)
            return action, None
        except ValidationError as exc:
            errors = "; ".join(e["msg"] for e in exc.errors())
            return None, f"Schema validation failed: {errors}"

    @staticmethod
    def build_repair_message(raw_output: str, error: str) -> str:
        """Build a repair prompt to send back to the model."""
        return (
            f"Your previous response could not be parsed as a valid action.\n"
            f"Error: {error}\n\n"
            f"You MUST respond with exactly one JSON object matching this schema:\n"
            f'{{"action": "<tool_name>", "reasoning": "<why>", "args": {{...}}}}\n\n'
            f"Valid action values: {', '.join(a.value for a in ActionType)}\n\n"
            f"Try again. Return ONLY the JSON object, no other text."
        )

    @staticmethod
    async def parse_with_retry(
        raw_output: str,
        retry_fn,  # async callable that takes a repair message and returns LLMResponse
    ) -> AgentAction:
        """Parse with 1 repair retry on failure.

        Args:
            raw_output: The model's raw text output
            retry_fn: async function(repair_message: str) -> LLMResponse

        Returns:
            Validated AgentAction

        Raises:
            ParseError: If both attempts fail
        """
        errors: list[str] = []

        # First attempt
        action, error = JSONActionProtocol.parse(raw_output)
        if action is not None:
            return action

        errors.append(f"Attempt 1: {error}")
        logger.warning("JSON parse failed (attempt 1): %s", error)

        # Repair retry
        repair_msg = JSONActionProtocol.build_repair_message(raw_output, error)
        retry_response = await retry_fn(repair_msg)

        action, error = JSONActionProtocol.parse(retry_response.content)
        if action is not None:
            logger.info("JSON parse succeeded on repair retry")
            return action

        errors.append(f"Attempt 2 (repair): {error}")
        logger.error("JSON parse failed after repair retry: %s", error)
        raise ParseError(raw_output, errors)
