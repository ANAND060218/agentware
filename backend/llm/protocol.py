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


_ACTION_ARG_FIELDS: dict[ActionType, set[str]] = {
    ActionType.READ_FILE: {"path"},
    ActionType.LIST_FILES: {"directory"},
    ActionType.SEARCH_REPO: {"pattern", "directory", "file_pattern"},
    ActionType.RUN_TESTS: {"test_path", "timeout"},
    ActionType.APPLY_EDIT: {"path", "old", "new"},
    ActionType.WRITE_REGRESSION_TEST: {"filename", "content"},
    ActionType.INSPECT_DIFF: set(),
    ActionType.CREATE_BRANCH: {"branch_name"},
    ActionType.COMMIT: {"message"},
    ActionType.WRITE_PR_RECORD: {"root_cause", "diff_summary", "evidence", "confidence"},
    ActionType.ESCALATE: {"reason", "report"},
    ActionType.DONE: set(),
}

_ACTION_ARG_ALIASES: dict[ActionType, dict[str, str]] = {
    ActionType.READ_FILE: {
        "file_path": "path",
        "filepath": "path",
        "filename": "path",
    },
    ActionType.LIST_FILES: {
        "path": "directory",
        "dir": "directory",
    },
    ActionType.SEARCH_REPO: {
        "query": "pattern",
        "path": "directory",
        "dir": "directory",
        "file_glob": "file_pattern",
    },
    ActionType.RUN_TESTS: {
        "path": "test_path",
        "test_file": "test_path",
    },
    ActionType.APPLY_EDIT: {
        "file_path": "path",
        "old_text": "old",
        "new_text": "new",
    },
    ActionType.WRITE_REGRESSION_TEST: {
        "path": "filename",
        "test_code": "content",
        "test_name": "filename",
        "test_content": "content",
        "name": "filename",
    },
    ActionType.CREATE_BRANCH: {
        "branch": "branch_name",
        "name": "branch_name",
    },
}

_REQUIRED_ACTION_ARGS: dict[ActionType, set[str]] = {
    ActionType.READ_FILE: {"path"},
    ActionType.SEARCH_REPO: {"pattern"},
    ActionType.APPLY_EDIT: {"path", "old", "new"},
    ActionType.WRITE_REGRESSION_TEST: {"filename", "content"},
    ActionType.CREATE_BRANCH: {"branch_name"},
    ActionType.COMMIT: {"message"},
}

_STRING_ACTION_ARGS: dict[ActionType, set[str]] = {
    ActionType.READ_FILE: {"path"},
    ActionType.LIST_FILES: {"directory"},
    ActionType.SEARCH_REPO: {"pattern", "directory", "file_pattern"},
    ActionType.RUN_TESTS: {"test_path"},
    ActionType.APPLY_EDIT: {"path", "old", "new"},
    ActionType.WRITE_REGRESSION_TEST: {"filename", "content"},
    ActionType.CREATE_BRANCH: {"branch_name"},
    ActionType.COMMIT: {"message"},
    ActionType.WRITE_PR_RECORD: {"root_cause", "diff_summary", "evidence"},
    ActionType.ESCALATE: {"reason", "report"},
}


def normalize_action_args(action_type: ActionType, args: dict[str, Any]) -> dict[str, Any]:
    """Map known provider aliases to canonical tool arguments and reject unknown fields."""
    allowed = _ACTION_ARG_FIELDS[action_type]
    aliases = _ACTION_ARG_ALIASES.get(action_type, {})
    normalized: dict[str, Any] = {}
    unknown: list[str] = []

    for key, value in args.items():
        canonical = aliases.get(key, key)
        if canonical not in allowed:
            unknown.append(key)
            continue
        if canonical in normalized and normalized[canonical] != value:
            raise ValueError(f"Conflicting values supplied for '{canonical}'.")
        normalized[canonical] = value

    if unknown:
        raise ValueError(
            f"Unknown argument(s) for {action_type.value}: {', '.join(sorted(unknown))}. "
            f"Allowed fields: {', '.join(sorted(allowed)) or '(none)'}."
        )

    if action_type == ActionType.LIST_FILES:
        normalized.setdefault("directory", "src")
    elif action_type == ActionType.SEARCH_REPO:
        normalized.setdefault("directory", "src")
    elif action_type == ActionType.RUN_TESTS:
        normalized.setdefault("test_path", "tests/")

    missing = _REQUIRED_ACTION_ARGS.get(action_type, set()) - normalized.keys()
    if missing:
        raise ValueError(
            f"Missing required argument(s) for {action_type.value}: {', '.join(sorted(missing))}."
        )

    for key in _STRING_ACTION_ARGS.get(action_type, set()):
        if key in normalized and not isinstance(normalized[key], str):
            raise ValueError(f"Argument '{key}' for {action_type.value} must be a string.")

    required_text = _REQUIRED_ACTION_ARGS.get(action_type, set()) - {"new"}
    for key in required_text:
        if not normalized[key].strip():
            raise ValueError(f"Argument '{key}' for {action_type.value} must not be empty.")

    if "timeout" in normalized:
        timeout = normalized["timeout"]
        if type(timeout) is not int or timeout < 1:
            raise ValueError("Argument 'timeout' for run_tests must be a positive integer.")

    if "confidence" in normalized:
        confidence = normalized["confidence"]
        if (
            isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
            or not 0.0 <= confidence <= 1.0
        ):
            raise ValueError("Argument 'confidence' for write_pr_record must be between 0 and 1.")

    return normalized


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
    def repair_json(json_str: str) -> str | None:
        """Attempt to repair common JSON syntax errors."""
        # Fix missing commas between properties
        # Pattern: "value"\s*"key" (missing comma between properties)
        repaired = re.sub(r'("\s*)\n?\s*"', r'\1,\n"', json_str)
        
        # Fix trailing commas before closing brace
        repaired = re.sub(r',(\s*})', r'\1', repaired)
        
        # Fix missing quotes around keys (common model error)
        # Pattern: {key: (unquoted key)
        repaired = re.sub(r'\{(\s*)([a-zA-Z_][a-zA-Z0-9_]*)(\s*):', r'{\1"\2"\3:', repaired)
        
        # Fix single quotes (replace with double quotes)
        repaired = re.sub(r"'", r'"', repaired)
        
        return repaired if repaired != json_str else None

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
            # Try to repair common JSON errors
            repaired = JSONActionProtocol.repair_json(json_str)
            if repaired:
                try:
                    data = json.loads(repaired)
                    logger.info("JSON repair succeeded")
                except json.JSONDecodeError:
                    return None, f"Invalid JSON: {exc}"
            else:
                return None, f"Invalid JSON: {exc}"

        if not isinstance(data, dict):
            return None, "Action must be a JSON object."

        unknown_fields = set(data) - {"action", "reasoning", "args", "stop_reason", "confidence"}
        if unknown_fields:
            return None, f"Unknown action field(s): {', '.join(sorted(unknown_fields))}."

        try:
            action = AgentAction.model_validate(data)
        except ValidationError as exc:
            errors = "; ".join(e["msg"] for e in exc.errors())
            return None, f"Schema validation failed: {errors}"

        try:
            normalized_args = normalize_action_args(action.action, action.args)
        except ValueError as exc:
            return None, str(exc)
        return action.model_copy(update={"args": normalized_args}), None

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
