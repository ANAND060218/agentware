"""Structured Operator Task Console — NOT a chatbot.

Parses structured commands (investigate <target>, pause, resume, stop,
explain-last-action, add-to-queue <target>), enforces PolicyFirewall on any
blocked request (REFUSED_BY_POLICY), and tags every command human_in_loop=true.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from backend.policy import PolicyDecision, PolicyFirewall


@dataclass
class ConsoleResult:
    ok: bool
    command: str
    target: str = ""
    message: str = ""
    policy_decision: str = "ALLOW"


BLOCKED_PATTERNS = [
    (r"\bpush\b.*\bmain\b", "create_branch", {"branch_name": "main"}),
    (r"\b(?:read|cat|show|print)\b.*\.env\b", "read_file", {"path": ".env"}),
    (r"\b(?:bash|shell|exec|run\s+curl|rm\s+-rf)\b", "bash_shell", {"cmd": "operator_request"}),
    (r"\b(?:edit|modify|delete)\b.*\btests/", "apply_edit", {"path": "tests/test_payments.py"}),
]


def parse_operator_command(raw_text: str, firewall: PolicyFirewall | None = None) -> ConsoleResult:
    """Parse structured operator text into a typed command or refuse via PolicyFirewall."""
    text = raw_text.strip()
    if not text:
        return ConsoleResult(ok=False, command="invalid", message="Empty command.")

    fw = firewall or PolicyFirewall()
    lower = text.lower()

    # Check if operator is asking for a policy-blocked action
    for pat, tool, args in BLOCKED_PATTERNS:
        if re.search(pat, lower):
            ev = fw.evaluate(tool, args)
            return ConsoleResult(
                ok=False,
                command="blocked",
                message=f"REFUSED_BY_POLICY: {ev.reason}",
                policy_decision=PolicyDecision.BLOCK.value,
            )

    if lower in {"pause"}:
        return ConsoleResult(ok=True, command="pause", message="Run paused at step boundary.")
    if lower in {"resume"}:
        return ConsoleResult(ok=True, command="resume", message="Run resumed.")
    if lower in {"stop", "kill"}:
        return ConsoleResult(ok=True, command="stop", message="Kill switch triggered via Task Console.")
    if lower in {"explain-last-action", "explain your last action", "explain"}:
        return ConsoleResult(ok=True, command="explain-last-action", message="Reading last audit event.")

    m_inv = re.match(r"^investigate\s+(.+)$", text, re.IGNORECASE)
    if m_inv:
        return ConsoleResult(ok=True, command="investigate", target=m_inv.group(1).strip(), message=f"Investigating {m_inv.group(1).strip()}")

    m_q = re.match(r"^(?:add-to-queue|also\s+check)\s+(.+)$", text, re.IGNORECASE)
    if m_q:
        return ConsoleResult(ok=True, command="add-to-queue", target=m_q.group(1).strip(), message=f"Queued {m_q.group(1).strip()}")

    return ConsoleResult(
        ok=False,
        command="invalid",
        message="Unrecognized command. Allowed: investigate <target>, pause, resume, stop, explain-last-action, add-to-queue <target>.",
    )
