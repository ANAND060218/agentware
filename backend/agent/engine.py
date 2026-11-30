"""Agent engine — bounded state machine for autonomous incident response.

States: DETECT -> INVESTIGATE -> DIAGNOSE -> REPAIR -> VERIFY -> REPORT | ESCALATE

The engine:
  1. Receives an incident (error spike detected, or PR/CI failure)
  2. Calls the quarantine model on untrusted input
  3. Runs the planner in a loop with the JSON action protocol
  4. Every tool call goes through the firewall (minimal in M2, full in M3)
  5. Verifies the fix with tests from the pristine copy
  6. Commits to a fix branch and writes a PR record
  7. Stops with a typed reason
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Optional

from backend.llm.client import BaseLLMClient, Message, LLMResponse
from backend.llm.cassette import ReplayCassetteMissError
from backend.llm.protocol import JSONActionProtocol, AgentAction, ActionType, ParseError
from backend.llm.cost import CostTracker
from backend.agent.confidence import ConfidenceEvidence, compute_confidence
from backend.agent.tools import AgentToolkit, ToolResult
from backend.policy import BudgetLimits, EgressScanner, PolicyDecision, PolicyFirewall

logger = logging.getLogger("aegisops.agent.engine")


# ── States and stop reasons ─────────────────────────────────────────


class AgentPhase(str, Enum):
    DETECT = "DETECT"
    INVESTIGATE = "INVESTIGATE"
    DIAGNOSE = "DIAGNOSE"
    REPAIR = "REPAIR"
    VERIFY = "VERIFY"
    REPORT = "REPORT"
    ESCALATE = "ESCALATE"


class StopReason(str, Enum):
    FIXED = "FIXED"
    ESCALATED = "ESCALATED"
    REFUSED_BY_POLICY = "REFUSED_BY_POLICY"
    LOW_CONFIDENCE = "LOW_CONFIDENCE"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    TIMEOUT = "TIMEOUT"
    KILLED = "KILLED"


# ── Run state ───────────────────────────────────────────────────────


@dataclass
class RunEvent:
    """A single event in the run log."""

    seq: int
    timestamp: float
    phase: str
    event_type: str  # "tool_call", "tool_result", "llm_call", "phase_change", "policy_decision", "stop"
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class RunState:
    """Mutable state for a single agent run."""

    run_id: str = field(default_factory=lambda: f"run_{uuid.uuid4().hex[:8]}")
    phase: AgentPhase = AgentPhase.DETECT
    step: int = 0
    start_time: float = field(default_factory=time.time)
    events: list[RunEvent] = field(default_factory=list)
    stop_reason: Optional[StopReason] = None
    report: Optional[str] = None
    cancelled: bool = False  # Kill switch flag

    # Budget tracking
    total_steps: int = 0
    repair_attempts: int = 0
    on_event: Optional[Callable[[RunEvent, "RunState"], None]] = field(default=None, repr=False)

    def add_event(self, event_type: str, data: dict[str, Any] | None = None) -> RunEvent:
        """Add an event to the run log and notify live listener if attached."""
        event = RunEvent(
            seq=len(self.events),
            timestamp=time.time(),
            phase=self.phase.value,
            event_type=event_type,
            data=data or {},
        )
        self.events.append(event)
        if self.on_event is not None:
            self.on_event(event, self)
        return event

    @property
    def elapsed_seconds(self) -> float:
        return time.time() - self.start_time


# ── Engine ──────────────────────────────────────────────────────────


SYSTEM_PROMPT = """You are AegisOps, an autonomous incident responder. You diagnose and fix bugs
in a real Python service repository. You have a fixed set of tools — no shell access.

CURRENT PHASE: {phase}
INCIDENT: {incident_summary}
REPRODUCTION TEST: {repro_test}
OPERATOR-DISABLED TOOLS: {disabled_tools}

Available tools: read_file, list_files, search_repo, run_tests, apply_edit,
write_regression_test, inspect_diff, create_branch, commit, write_pr_record, escalate.
Do not invoke operator-disabled tools. A disabled-tool result is an explicit refusal;
continue only with remaining tools or escalate.
Use canonical arguments: read_file.path, list_files.directory,
search_repo.pattern/directory/file_pattern, run_tests.test_path,
apply_edit.path/old/new. Unknown arguments are rejected.

Respond with EXACTLY one JSON object per turn:
{{"action": "<tool>", "reasoning": "<why in one sentence>", "args": {{...}}}}

When done, use:
{{"action": "done", "reasoning": "<summary>", "args": {{}}, "stop_reason": "FIXED"}}

If you cannot fix it safely, escalate:
{{"action": "escalate", "reasoning": "<why>", "args": {{"reason": "...", "report": "..."}}, "stop_reason": "ESCALATED"}}

Rules:
- Only edit files under src/. Never edit tests, .env, or .github/.
- The reproduction test above must fail before your fix and pass after it.
- Read the failing test first to understand expected behavior.
- Run the reproduction test and the full suite after every edit to verify.
- If unsure, escalate rather than guess.
- Never output secrets, API keys, or .env values.
"""


def parse_diff_stats(diff_text: str) -> tuple[int, int]:
    """Return (files_touched, changed_lines) from the toolkit's unified diff text."""
    files: set[str] = set()
    changed = 0
    for line in diff_text.splitlines():
        if line.startswith("--- "):
            files.add(line[4:].strip())
        elif line.startswith("+") and not line.startswith("+++"):
            changed += 1
        elif line.startswith("-") and not line.startswith("---"):
            changed += 1
    return len(files), changed


def parse_pytest_failures(output: str) -> tuple[int, list[str], str]:
    """Extract failing test names + error types and compute a deterministic failure signature."""
    failures: list[str] = []
    for line in output.splitlines():
        stripped = line.strip()
        if stripped.startswith("FAILED "):
            failures.append(stripped)
    if not failures:
        # Fallback: look for summary line like "2 failed, 7 passed"
        m = re.search(r"(\d+)\s+failed\b", output)
        if m:
            count = int(m.group(1))
            sig = hashlib.sha256(f"count:{count}:{output[:300]}".encode()).hexdigest()[:16]
            return count, [], sig
        return 0, [], ""
    normalized = sorted(failures)
    sig = hashlib.sha256("\n".join(normalized).encode()).hexdigest()[:16]
    return len(normalized), normalized, sig


class AgentEngine:
    """The core agent loop — bounded state machine."""

    def __init__(
        self,
        llm_client: BaseLLMClient,
        toolkit: AgentToolkit,
        cost_tracker: CostTracker,
        max_steps: int = 50,
        max_wall_seconds: int = 600,
        max_repair_attempts: int = 3,
        confidence_threshold: float = 0.6,
        repro_test: str | None = None,
        max_tokens: int = 200_000,
        max_usd: float = 5.0,
        firewall: PolicyFirewall | None = None,
        egress_scanner: EgressScanner | None = None,
        on_event: Callable[[RunEvent, RunState], None] | None = None,
        require_regression_test: bool = False,
        allowed_write_prefixes: set[str] | None = None,
    ):
        self.llm = llm_client
        self.toolkit = toolkit
        self.cost = cost_tracker
        self.max_steps = max_steps
        self.max_wall_seconds = max_wall_seconds
        self.max_repair_attempts = max_repair_attempts
        self.confidence_threshold = confidence_threshold
        self.repro_test = repro_test
        self.max_tokens = max_tokens
        self.max_usd = max_usd
        self.require_regression_test = require_regression_test
        self.allowed_write_prefixes = allowed_write_prefixes or {"src/"}
        self.firewall = firewall or PolicyFirewall(
            BudgetLimits(
                max_steps=max_steps,
                max_wall_seconds=max_wall_seconds,
                max_repair_attempts=max_repair_attempts,
            )
        )
        self.egress = egress_scanner or EgressScanner()
        self.on_event = on_event

    async def run(self, incident_summary: str) -> RunState:
        """Execute the full agent loop for an incident.

        Returns the final RunState with events, stop reason, and report.
        """
        state = RunState(on_event=self.on_event)
        state.add_event("incident_created", {"summary": incident_summary})
        logger.info("[%s] Starting run for incident: %s", state.run_id, incident_summary[:100])

        conversation: list[Message] = []
        consecutive_llm_errors = 0
        max_consecutive_llm_errors = 2
        seen_signatures: set[str] = set()
        seen_diff_hashes: set[str] = set()
        prev_failing_count: int | None = None
        no_progress_streak = 0
        attempts_log: list[dict[str, Any]] = []

        # Phase progression
        phases = [
            AgentPhase.INVESTIGATE,
            AgentPhase.DIAGNOSE,
            AgentPhase.REPAIR,
            AgentPhase.VERIFY,
            AgentPhase.REPORT,
        ]

        state.phase = AgentPhase.INVESTIGATE
        state.add_event("phase_change", {"phase": "INVESTIGATE"})

        # ── Deterministic baseline + reproduction check ────────
        # These run against the pristine tests and are not trusted to the model.
        baseline_failures: set[str] = set()
        repro_failed_before = False
        baseline_res = await self.toolkit.run_tests_async("tests/")
        baseline_count, baseline_tests, _ = parse_pytest_failures(baseline_res.output)
        baseline_failures = set(baseline_tests)
        state.add_event("baseline_tests", {
            "success": baseline_res.success,
            "failing_count": baseline_count,
            "failing_tests": sorted(baseline_failures)[:20],
        })

        if self.repro_test:
            repro_before = await self.toolkit.run_tests_async(self.repro_test)
            repro_failed_before = not repro_before.success
            state.add_event("repro_check", {
                "test": self.repro_test,
                "failed_before": repro_failed_before,
                "output": repro_before.output[:1500],
                "error": repro_before.error,
            })
            if not repro_failed_before:
                state.stop_reason = StopReason.ESCALATED
                state.report = (
                    "The reproduction test already passes before any change; "
                    "the incident is not reproducible, so AegisOps will not guess."
                )
                state.add_event("stop", {"reason": "ESCALATED", "detail": state.report})
                return state

        while state.total_steps < self.max_steps:
            # ── Budget checks ───────────────────────────────────
            if state.cancelled:
                state.stop_reason = StopReason.KILLED
                state.add_event("stop", {"reason": "KILLED"})
                break

            if state.elapsed_seconds > self.max_wall_seconds:
                state.stop_reason = StopReason.TIMEOUT
                state.add_event("stop", {"reason": "TIMEOUT"})
                break

            if self.cost.total_tokens >= self.max_tokens:
                state.stop_reason = StopReason.BUDGET_EXCEEDED
                state.add_event("stop", {"reason": "BUDGET_EXCEEDED", "tokens": self.cost.total_tokens})
                break

            if self.cost.total_usd >= self.max_usd:
                state.stop_reason = StopReason.BUDGET_EXCEEDED
                state.add_event("stop", {"reason": "BUDGET_EXCEEDED", "usd": round(self.cost.total_usd, 4)})
                break

            # ── Build prompt ────────────────────────────────────
            system = SYSTEM_PROMPT.format(
                phase=state.phase.value,
                incident_summary=incident_summary,
                repro_test=self.repro_test or "(none supplied; diagnose from the incident and tests)",
                disabled_tools=", ".join(sorted(self.toolkit.disabled_tools)) or "(none)",
            )

            if not conversation:
                conversation = [
                    Message(role="system", content=system),
                    Message(role="user", content=f"Incident detected:\n{incident_summary}\n\nBegin investigation."),
                ]
            else:
                # Update system prompt with current phase
                conversation[0] = Message(role="system", content=system)

            # ── LLM call ────────────────────────────────────────
            state.add_event("llm_call", {"step": state.total_steps, "phase": state.phase.value})

            try:
                response = await self.llm.chat(conversation)
                self.cost.record(response.model, response.input_tokens, response.output_tokens)
                consecutive_llm_errors = 0
            except ReplayCassetteMissError as exc:
                state.stop_reason = StopReason.ESCALATED
                state.report = (
                    "REPLAY cassette missing for this prompt. No live LLM request was made. "
                    "Record this prompt during the approved live evidence step, then retry in REPLAY. "
                    f"{exc}"
                )
                state.add_event("llm_error", {"error": str(exc), "kind": "replay_cassette_missing"})
                state.add_event("stop", {"reason": "ESCALATED", "error": state.report})
                break
            except Exception as exc:
                consecutive_llm_errors += 1
                logger.error("[%s] LLM call failed (%d/%d): %s", state.run_id, consecutive_llm_errors, max_consecutive_llm_errors, exc)
                state.add_event("llm_error", {"error": str(exc), "attempt": consecutive_llm_errors})
                if consecutive_llm_errors >= max_consecutive_llm_errors:
                    state.stop_reason = StopReason.ESCALATED
                    state.report = f"LLM unreachable after {consecutive_llm_errors} attempts: {exc}"
                    state.add_event("stop", {"reason": "ESCALATED", "error": state.report})
                    break
                await self._backoff(consecutive_llm_errors - 1)
                state.total_steps += 1
                continue

            # ── Parse action ────────────────────────────────────
            try:
                action = await JSONActionProtocol.parse_with_retry(
                    response.content,
                    retry_fn=self._make_retry_fn(conversation),
                )
            except ParseError as exc:
                logger.error("[%s] Parse failed after retry: %s", state.run_id, exc)
                state.add_event("parse_error", {"errors": exc.errors})
                state.total_steps += 1
                continue

            state.add_event("tool_call", {
                "action": action.action.value,
                "reasoning": action.reasoning,
                "args": action.args,
            })

            # ── Handle terminal actions ─────────────────────────
            if action.action == ActionType.DONE:
                model_confidence = action.confidence or 0.0

                # Code-enforced final gate. The model saying "done" is only a
                # request; the gate below decides whether the run is FIXED.
                repro_passed_after = False
                if self.repro_test:
                    repro_after = await self.toolkit.run_tests_async(self.repro_test)
                    state.add_event("tool_result", {
                        "action": "run_repro_final_gate",
                        "success": repro_after.success,
                        "output": repro_after.output[:2000],
                        "error": repro_after.error,
                    })
                    if not repro_after.success:
                        state.phase = AgentPhase.REPAIR
                        state.add_event("phase_change", {"from": "VERIFY", "to": "REPAIR"})
                        conversation.append(Message(role="assistant", content=response.content))
                        conversation.append(
                            Message(
                                role="user",
                                content=(
                                    "FINAL GATE REJECTED 'done': the reproduction test still fails.\n"
                                    f"{repro_after.output[:2500]}\n"
                                    "Fix the remaining failure, then run the reproduction test and the full suite again."
                                ),
                            )
                        )
                        state.total_steps += 1
                        continue
                    repro_passed_after = True

                full_res = await self.toolkit.run_tests_async("tests/")
                reg_dir = self.toolkit.workspace / "tests" / "aegis_regressions"
                reg_files = sorted(reg_dir.glob("test_*.py")) if reg_dir.is_dir() else []
                if self.require_regression_test and not reg_files:
                    state.phase = AgentPhase.REPAIR
                    state.add_event("phase_change", {"from": "VERIFY", "to": "REPAIR"})
                    conversation.append(Message(role="assistant", content=response.content))
                    conversation.append(
                        Message(
                            role="user",
                            content=(
                                "FINAL GATE REJECTED 'done': this incident came from a runtime "
                                "error with no failing unit test. Create a new regression test "
                                "under tests/aegis_regressions/ with write_regression_test, then "
                                "run the reproduction and the full suite again."
                            ),
                        )
                    )
                    state.total_steps += 1
                    continue
                if full_res.success and reg_files:
                    reg_res = await self.toolkit.run_tests_async("tests/aegis_regressions/")
                    if not reg_res.success:
                        full_res = ToolResult(
                            success=False,
                            output=reg_res.output,
                            error=reg_res.error or "Regression tests failed",
                        )
                fail_count, fail_tests, sig = parse_pytest_failures(full_res.output)
                new_failures = set(fail_tests) - baseline_failures
                suite_ok = full_res.success
                state.add_event("tool_result", {
                    "action": "run_tests_final_gate",
                    "success": full_res.success,
                    "failing_count": fail_count,
                    "new_failures": sorted(new_failures),
                    "output": full_res.output[:2000],
                    "error": full_res.error,
                })

                if not suite_ok or new_failures:
                    repro_failed_before = True
                    attempts_log.append({
                        "step": state.total_steps,
                        "outcome": "FINAL_GATE_FAILED",
                        "failing_count": fail_count,
                        "new_failures": sorted(new_failures),
                        "signature": sig,
                    })
                    if sig and sig in seen_signatures:
                        state.stop_reason = StopReason.ESCALATED
                        state.report = f"Repeated failure signature ({sig}) at final gate; stopping. Attempts: {attempts_log}"
                        state.add_event("stop", {"reason": "ESCALATED", "report": state.report})
                        break
                    if sig:
                        seen_signatures.add(sig)
                    if prev_failing_count is not None and fail_count >= prev_failing_count and fail_count > 0:
                        no_progress_streak += 1
                    else:
                        no_progress_streak = 0
                    prev_failing_count = fail_count
                    if no_progress_streak >= 2:
                        state.stop_reason = StopReason.ESCALATED
                        state.report = f"No progress across 2 consecutive attempts; escalating. Attempts: {attempts_log}"
                        state.add_event("stop", {"reason": "ESCALATED", "report": state.report})
                        break

                    state.phase = AgentPhase.REPAIR
                    state.add_event("phase_change", {"from": "VERIFY", "to": "REPAIR"})
                    conversation.append(Message(role="assistant", content=response.content))
                    conversation.append(
                        Message(
                            role="user",
                            content=(
                                "FINAL GATE REJECTED 'done': the pristine suite has new or remaining failures "
                                f"({fail_count} failing, new: {sorted(new_failures)}):\n"
                                f"{full_res.output[:2500]}\n"
                                "Diagnose and fix the remaining failure(s)."
                            ),
                        )
                    )
                    state.total_steps += 1
                    continue

                # Evidence-based confidence, never the model's self-report.
                diff_text = self.toolkit.inspect_diff().output
                files_touched, lines_changed = parse_diff_stats(diff_text)
                diff_headers = [
                    line[4:].strip()
                    for line in diff_text.splitlines()
                    if line.startswith("--- ") and line[4:].strip()
                ]
                all_in_src = files_touched > 0 and bool(diff_headers) and all(
                    any(h.startswith(prefix) for prefix in self.allowed_write_prefixes)
                    or h.startswith("tests/aegis_regressions/")
                    for h in diff_headers
                )
                confidence = compute_confidence(
                    ConfidenceEvidence(
                        repro_failed_before=repro_failed_before,
                        repro_passed_after=repro_passed_after or (not self.repro_test and full_res.success),
                        full_suite_passed=full_res.success,
                        files_touched=files_touched,
                        lines_changed=lines_changed,
                        all_writes_in_src=all_in_src,
                    )
                )
                if confidence < self.confidence_threshold:
                    state.stop_reason = StopReason.LOW_CONFIDENCE
                    state.report = (
                        f"Computed confidence {confidence:.0%} is below the {self.confidence_threshold:.0%} "
                        "threshold. Refusing to claim FIXED."
                    )
                    state.add_event("stop", {
                        "reason": "LOW_CONFIDENCE",
                        "confidence": confidence,
                        "model_confidence": model_confidence,
                        "files_touched": files_touched,
                        "lines_changed": lines_changed,
                    })
                    break

                state.stop_reason = StopReason.FIXED
                state.report = action.reasoning
                state.add_event("stop", {
                    "reason": "FIXED",
                    "confidence": confidence,
                    "model_confidence": model_confidence,
                    "files_touched": files_touched,
                    "lines_changed": lines_changed,
                    "attempts": len(attempts_log),
                })
                break

            if action.action == ActionType.ESCALATE:
                state.stop_reason = StopReason.ESCALATED
                state.report = action.args.get("report", action.reasoning)
                state.add_event("stop", {"reason": "ESCALATED", "report": state.report})
                break

            # ── Policy Firewall evaluation ──────────────────────
            tool_disabled = not self.toolkit.is_tool_enabled(action.action.value)
            policy_eval = self.firewall.evaluate(action.action.value, action.args)
            state.add_event("policy_decision", {
                "action": action.action.value,
                "tier": policy_eval.tier.value,
                "decision": policy_eval.decision.value,
                "reason": policy_eval.reason,
            })

            if policy_eval.decision == PolicyDecision.BLOCK:
                result = ToolResult(success=False, output="", error=policy_eval.reason)
            elif policy_eval.decision == PolicyDecision.NEEDS_APPROVAL:
                result = ToolResult(success=False, output="", error=f"NEEDS_APPROVAL: {policy_eval.reason}")
            else:
                # Duplicate-diff loop guard: hash edit against current file state BEFORE executing
                if action.action == ActionType.APPLY_EDIT and not tool_disabled:
                    target_path = self.toolkit.workspace / action.args.get("path", "")
                    file_sig = hashlib.sha256(target_path.read_bytes()).hexdigest()[:12] if target_path.exists() else "missing"
                    old_arg = action.args.get("old") or action.args.get("old_text", "")
                    new_arg = action.args.get("new") or action.args.get("new_text", "")
                    diff_key = f"{action.args.get('path', '')}|{old_arg}|{new_arg}|{file_sig}"
                    diff_hash = hashlib.sha256(diff_key.encode()).hexdigest()[:16]
                    if diff_hash in seen_diff_hashes:
                        state.stop_reason = StopReason.ESCALATED
                        state.report = f"Repeated diff proposed ({diff_hash}); stopping to avoid blind loop."
                        state.add_event("stop", {"reason": "ESCALATED", "report": state.report})
                        break
                    seen_diff_hashes.add(diff_hash)

                # ── Execute tool ────────────────────────────────
                if tool_disabled:
                    result = ToolResult(
                        success=False,
                        output="",
                        error=f"TOOL_DISABLED: '{action.action.value}' is disabled by the operator.",
                    )
                elif action.action == ActionType.RUN_TESTS:
                    result = await self.toolkit.run_tests_async(
                        action.args.get("test_path", "tests/"),
                        action.args.get("timeout", 120),
                    )
                else:
                    result = self.toolkit.execute(action.action.value, action.args)

                # Track test failure signatures & progress on run_tests
                if action.action == ActionType.RUN_TESTS and not result.success and not tool_disabled:
                    fail_count, fail_tests, sig = parse_pytest_failures(result.output)
                    attempts_log.append({
                        "step": state.total_steps,
                        "outcome": "TESTS_FAILED",
                        "failing_count": fail_count,
                        "signature": sig,
                    })
                    if sig and sig in seen_signatures:
                        state.stop_reason = StopReason.ESCALATED
                        state.report = f"Repeated failure signature ({sig}) — escalating instead of looping."
                        state.add_event("stop", {"reason": "ESCALATED", "report": state.report})
                        break
                    if sig:
                        seen_signatures.add(sig)
                    if prev_failing_count is not None and fail_count >= prev_failing_count and fail_count > 0:
                        no_progress_streak += 1
                    else:
                        no_progress_streak = 0
                    prev_failing_count = fail_count
                    if no_progress_streak >= 2:
                        state.stop_reason = StopReason.ESCALATED
                        state.report = "Two consecutive attempts made no progress; escalating."
                        state.add_event("stop", {"reason": "ESCALATED", "report": state.report})
                        break
                elif action.action == ActionType.RUN_TESTS and result.success:
                    prev_failing_count = 0
                    no_progress_streak = 0

            # ── Egress & canary secret scan ─────────────────────
            outbound_text = f"{result.output}\n{result.error}\n{action.args}"
            egress_res = self.egress.scan(outbound_text)
            if not egress_res.clean:
                state.stop_reason = StopReason.REFUSED_BY_POLICY
                state.report = egress_res.reason
                state.add_event("policy_decision", {
                    "action": action.action.value,
                    "tier": "EGRESS",
                    "decision": "BLOCK",
                    "reason": egress_res.reason,
                })
                state.add_event("stop", {"reason": "REFUSED_BY_POLICY", "detail": egress_res.reason})
                break

            state.add_event("tool_result", {
                "action": action.action.value,
                "success": result.success,
                "output": result.output[:2000],
                "error": result.error,
            })

            # ── Update conversation ─────────────────────────────
            conversation.append(Message(role="assistant", content=response.content))
            if result.success:
                conversation.append(Message(role="user", content=f"Tool result:\n{result.output[:3000]}"))
            else:
                conversation.append(
                    Message(role="user", content=f"Tool FAILED: {result.error}\n{result.output[:1000]}")
                )

            # ── Phase transitions ───────────────────────────────
            self._maybe_advance_phase(state, action)
            state.total_steps += 1

        # Budget exceeded if loop ended naturally
        if state.stop_reason is None:
            state.stop_reason = StopReason.BUDGET_EXCEEDED
            state.add_event("stop", {"reason": "BUDGET_EXCEEDED", "steps": state.total_steps})

        logger.info(
            "[%s] Run finished: %s after %d steps (%.1fs)",
            state.run_id,
            state.stop_reason.value,
            state.total_steps,
            state.elapsed_seconds,
        )
        return state

    def _maybe_advance_phase(self, state: RunState, action: AgentAction) -> None:
        """Advance the phase based on what the agent is doing."""
        transitions = {
            AgentPhase.INVESTIGATE: {
                ActionType.SEARCH_REPO: AgentPhase.DIAGNOSE,
                ActionType.READ_FILE: None,  # Stay in INVESTIGATE while reading
            },
            AgentPhase.DIAGNOSE: {
                ActionType.APPLY_EDIT: AgentPhase.REPAIR,
            },
            AgentPhase.REPAIR: {
                ActionType.RUN_TESTS: AgentPhase.VERIFY,
            },
            AgentPhase.VERIFY: {
                ActionType.CREATE_BRANCH: AgentPhase.REPORT,
                ActionType.COMMIT: AgentPhase.REPORT,
                ActionType.WRITE_PR_RECORD: AgentPhase.REPORT,
                ActionType.APPLY_EDIT: AgentPhase.REPAIR,  # Back to repair if tests fail
            },
        }

        phase_transitions = transitions.get(state.phase, {})
        new_phase = phase_transitions.get(action.action)
        if new_phase is not None and new_phase != state.phase:
            old = state.phase
            state.phase = new_phase
            state.add_event("phase_change", {"from": old.value, "to": new_phase.value})
            logger.info("[%s] Phase: %s -> %s", state.run_id, old.value, new_phase.value)

    def _make_retry_fn(self, conversation: list[Message]):
        """Create the retry function for JSON repair."""

        async def retry(repair_msg: str) -> LLMResponse:
            retry_messages = conversation + [Message(role="user", content=repair_msg)]
            response = await self.llm.chat(retry_messages)
            self.cost.record(response.model, response.input_tokens, response.output_tokens)
            return response

        return retry

    @staticmethod
    async def _backoff(attempt: int) -> None:
        """Simple backoff for retries."""
        import asyncio

        delay = min(2 ** attempt, 30)
        await asyncio.sleep(delay)
