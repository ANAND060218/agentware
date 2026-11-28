# AGENT.md — AegisOps Architecture & Tools

## Track
- **Track 5:** Developer Workflow (`Agentware 2026`)
- **Motto:** Build an agent you can walk away from.

## State Machine
`DETECT -> INVESTIGATE -> DIAGNOSE -> REPAIR -> VERIFY -> REPORT | ESCALATE`

### Typed Stop Reasons
`FIXED` | `ESCALATED` | `REFUSED_BY_POLICY` | `LOW_CONFIDENCE` | `BUDGET_EXCEEDED` | `TIMEOUT` | `KILLED`

## Triggers
1. **Background Log Watcher (`backend/monitoring/watcher.py`):** Tails `demo-service/logs/payments.log` and opens an incident automatically when `>= WATCHER_ERROR_THRESHOLD` errors occur within `WATCHER_WINDOW_SECONDS`.
2. **PR / CI Webhook (`POST /api/webhooks/ci`):** Simulates `pull_request.opened` / `check_suite.failed` events and starts the same engine.

## LLM Layer (`backend/llm/`)
- **Protocol:** Strict JSON action per turn (`AgentAction`), validated by Pydantic with 1 repair retry (`JSONActionProtocol`). No reliance on native tool calling.
- **Clients:** `OpenAICompatibleClient` (OpenAI, Bedrock Mantle, Gemini OpenAI endpoint, Ollama) and `AnthropicClient`.
- **Cassette Replay:** `CassetteManager` records live responses keyed by request hash into `cassettes/` and replays them in `REPLAY` mode.

## Fixed Tool Set (`backend/agent/tools.py`)
No generic shell tool exists. Fixed tools only:
- **READ:** `read_file`, `list_files`, `search_repo`, `inspect_diff`
- **SANDBOX_EXEC:** `run_tests` (fixed `pytest` argv)
- **SCOPED_WRITE:** `apply_edit` (`src/` only), `create_branch` (`aegis-fix/*`), `commit`, `write_pr_record`
- **TERMINAL:** `escalate`, `done`
