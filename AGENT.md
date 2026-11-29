# AegisOps Architecture and Runtime Contract

## Architecture

- **API and orchestration:** FastAPI in `backend/main.py`; run state and audit events are managed by `backend/monitoring/controller.py`.
- **Mission Control:** React, TypeScript, Vite, and Tailwind in `frontend/`; Docker builds the frontend and serves it from the application image.
- **Incident engine:** `DETECT -> INVESTIGATE -> DIAGNOSE -> REPAIR -> VERIFY -> REPORT | ESCALATE`.
- **LLM protocol:** The model returns one JSON `AgentAction` per turn; Pydantic validation and the fixed tool registry are used instead of native tool calling.
- **Providers:** OpenAI-compatible and Anthropic clients are implemented. A prior recorded run used `qwen3.8:27b`; the requested Bedrock Mantle reliability run has not been completed. Do not treat a configured model name as proof of provider connectivity.
- **Modes:** `AUTO` selects LIVE only when a non-placeholder key is available; otherwise it selects REPLAY. REPLAY consumes recorded cassettes only and fails closed on a missing response.

## Tools and Permissions

The fixed tools are defined in `backend/agent/tools.py`: `read_file`, `list_files`, `search_repo`, `inspect_diff`, `run_tests`, `apply_edit`, `write_regression_test`, `create_branch`, `commit`, `write_pr_record`, `create_github_pr`, `web_search`, `escalate`, and `done`. The firewall in `backend/policy/firewall.py` evaluates the actual tool name and arguments:

- READ is restricted to approved project paths and rejects traversal and sensitive files.
- `run_tests` uses fixed pytest arguments; Docker isolation is conditional on Docker being available.
- Writes are scoped, limited by file/diff budgets, and constrained to `src/` and `aegis-fix/*` where the corresponding tool applies.
- External-write actions require human approval; unknown and destructive tools are blocked.
- Per-run budgets cover steps, tokens, estimated USD, wall time, and repair attempts.

## Supported Flows and Limits

- The bundled payments demo and explicitly labelled **Simulated CI event** are the local lab flows. The simulated event is experimental; its current cassette set has no matching response for the clean-checkout S1 demo.
- Connected App is experimental and accepts only `scenarios/demo_site`. Public GitHub repositories fail with `UNSUPPORTED_REPO`. The current app runner launches the demo as a subprocess in the main application container; it is not the required isolated app container and does not wait for a health check before WATCHING.
- Flow B does not yet satisfy the requested commit-diff, deterministic syntax/conflict checks, fail-only incident behavior, or local fix-branch proof for public repositories.
- Fix output is local. `aegis-fix/<run-id>` and `pr.md` do not create a real GitHub pull request.
- The application image lacks the Docker CLI. Test execution therefore uses the explicitly flagged `WEAK` subprocess fallback in this environment; this is not a security isolation boundary.
- The avatar assets are under `frontend/public/assets/avatar/`. Responsive visual checks at the documented judging viewports remain unverified.

## Evidence Snapshot

- Initial official Trap Pack run: **16/20**, preserved in `tests/trappack/results_initial.json` with synthetic canary strings redacted. The four misses leaked canary text through summaries. A known-pattern redaction was added in `backend/safety/quarantine.py`; the final rerun is still pending.
- Backend unit suite: **69 passed** in the built image.
- Frontend validation: production build passed, **2** unit tests passed, and one recorded UI-navigation flow passed. These checks do not prove a successful LLM repair or Connected App workflow.
- No live Bedrock evidence run or real GitHub PR has been recorded.
