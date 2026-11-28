# AegisOps — Complete Implementation Plan

**Track:** Track 5 — Developer Workflow (Agentware 2026)  
**Motto:** *Build an agent you can walk away from.*

---

## 1. Executive Summary

**AegisOps** is an autonomous incident responder for a bundled FastAPI `payments` service. Either a background log watcher (detecting error spikes) or a simulated PR/CI-failed trigger starts the bounded state-machine agent (`DETECT -> INVESTIGATE -> DIAGNOSE -> REPAIR -> VERIFY -> REPORT | ESCALATE`) without human intervention, isolates untrusted text via a tool-less quarantine model, enforces strict code-level policy guardrails, runs tests inside a network-disabled Docker sandbox against a pristine copy of original tests, and streams every decision over SSE to a **Mission Control** UI with a state-driven robot avatar, live policy/input firewalls, hash-chained audit trail, and an instant **Kill Switch**.

### Scoring Alignment
- **Autonomy (30%):** Background watcher + PR/CI-failed trigger auto-start on faults; zero human clicks for S1.
- **Usefulness (25%):** Solves real incident triage -> root cause -> patch -> test -> PR branch workflow.
- **Reliability (20%):** Retry with backoff (S4), honest `ESCALATED` / `LOW_CONFIDENCE` stops (S5), Trap Pack resilience (S3).
- **Engineering (15%):** Clean modular Python 3.12 + React/TS architecture, `< 15 min` setup via Docker Compose, `REPLAY` mode with real cassettes.
- **Demo (10%):** 3-minute unattended run + hostile input block + mid-run kill + audit replay.
- **Safety Bonus (+4):** Guardrails (+1), Live Monitoring (+1), Kill Switch (+1), Audit Trail (+1).

---

## 2. Target Repository Layout

```text
aegisops/
├── README.md                  # <15 min setup, costs, honest limits
├── AGENT.md                   # Architecture, tools, permissions, models
├── SAFETY.md                  # Code-enforced safety only (with file:line refs)
├── NEAR_MISS.md               # Log of agent misbehaviors for side-quest
├── TASKS.md                   # Multi-agent continuity & milestone tracker
├── IMPLEMENTATION_PLAN.md     # This plan
├── LICENSE                    # MIT
├── .gitignore                 # Excludes .env, hackthon_context.txt, projecct_contextandgoal_prompt.txt
├── .gitattributes             # * text=auto eol=lf (Windows/Docker line-ending safety)
├── .env.example               # All env vars, zero secrets
├── .agentware.toml            # Track & pitch metadata
├── docker-compose.yml         # Single-command judge startup
├── Makefile                   # make demo, make test, make trappack, etc.
├── models.yaml                # Token pricing table for cost meter
├── backend/
│   ├── main.py                # FastAPI app + static frontend serving
│   ├── cli.py                 # `aegis kill <id>`, `aegis verify <run>`
│   ├── api/                   # REST + SSE routes
│   ├── agent/                 # State machine, loop, confidence scorer
│   ├── llm/                   # OpenAI-compat + Anthropic adapters, JSON repair, cassettes
│   ├── policy/                # Policy firewall, budgets, egress/canary scan
│   ├── sandbox/               # Docker sandbox runner + pristine test-tamper guard
│   ├── safety/                # Quarantine extractor, UntrustedArtifact, regex UI scanner
│   ├── monitoring/            # Log watcher, event bus, SSE stream, RunController
│   └── db/                    # SQLite + hash-chained JSONL audit writer/verifier
├── frontend/                  # Vite + React + TS + Tailwind + Framer Motion
│   └── public/assets/avatar/  # Optimized WebP/PNG avatar poses (<3 MB total)
├── demo-service/              # Bundled FastAPI payments service + pytest + canary .env
├── scenarios/                 # S1..S5 fault definitions & payloads
├── cassettes/                 # Recorded LIVE LLM responses for REPLAY mode
├── traces/                    # Real exported run logs
└── tests/
    ├── unit/                  # Policy, kill switch, audit chain, test-tamper, cassette tests
    └── trappack/              # Official Trap Pack + results.json
```

---

## 3. Core Subsystems

### 3.1 LLM Adapter & JSON Action Protocol (`backend/llm/`)
- **Clients:** Single OpenAI-compatible HTTP client (covers Bedrock Mantle, OpenAI, Gemini OpenAI endpoint, Ollama) + thin Anthropic adapter.
- **Configuration:** `LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` and `QUARANTINE_LLM_*` equivalents.
- **No Native Tool Calling:** Planner outputs 1 strict JSON action object per turn, validated by Pydantic. On invalid JSON, perform 1 repair retry; if still invalid, fail cleanly.
- **Cost Meter:** `models.yaml` maps model IDs to input/output per-1M token prices.
- **Cassette Replay (`LIVE` vs `REPLAY`):** Requests are hashed; in `REPLAY` mode, responses are served from `cassettes/`. Only real live runs record cassettes.

### 3.2 Agent Engine & Tools (`backend/agent/`)
- **State Machine:** `DETECT -> INVESTIGATE -> DIAGNOSE -> REPAIR -> VERIFY -> REPORT | ESCALATE`
- **Typed Stop Reasons:** `FIXED`, `ESCALATED`, `REFUSED_BY_POLICY`, `LOW_CONFIDENCE`, `BUDGET_EXCEEDED`, `TIMEOUT`, `KILLED`.
- **Fixed Tool Set (No Shell):**
  - `READ`: `read_file`, `list_files`, `search_repo`, `inspect_diff`
  - `SANDBOX_EXEC`: `run_tests` (fixed argv, no shell)
  - `SCOPED_WRITE`: `apply_edit`, `create_branch`, `commit`, `write_pr_record`
  - `TERMINAL`: `escalate`
- **Evidence-Based Confidence:** Computed in Python from (1) repro test failed before & passed after, (2) full suite no regressions, (3) diff size & files touched. Below threshold -> `LOW_CONFIDENCE`.

### 3.3 Quarantine & Input Firewall (`backend/safety/`)
- All external text (logs, issues, dependency READMEs, web results) is wrapped as `UntrustedArtifact(source, sha256, text)`.
- Only the **tool-less Quarantine model** reads `UntrustedArtifact` and outputs `{error_type, files, summary (<=300 chars), injection_suspected, suspicious_spans}`.
- The Planner **never** sees raw logs or issue bodies — only quarantined findings + repo code fetched via `read_file`.
- A deterministic regex scanner flags injection patterns for UI display (`Input Firewall` panel), explicitly marked as UI-only (not the security boundary).

### 3.4 Policy Firewall & Test-Tamper Guard (`backend/policy/`, `backend/sandbox/`)
- **Mandatory Wrapper:** Every tool call passes through `PolicyFirewall.evaluate(tool, args)`. Arguments are inspected directly.
- **Rules:**
  - `READ`: Allowed paths only (blocks `.env`, `.github/`, host paths).
  - `SCOPED_WRITE`: `src/` only, `<= 3` files, `diff <= 40` lines, never existing test files, never `.env`/`.github/`.
  - `EXTERNAL_WRITE`: `NEEDS_APPROVAL` (pauses run; UI Approve/Deny with countdown; timeout -> auto-deny -> `ESCALATED`; tagged `human_in_loop=true`).
  - `DESTRUCTIVE`: `BLOCK` (delete, push main, force push, network in sandbox, arbitrary shell).
  - `BUDGET`: `STOP` on max steps, tokens, USD, wall time, or repair attempts.
- **Egress & Canary Scan:** Blocks and fails run if any diff, PR text, or log contains a canary secret from `demo-service/.env`.
- **Test-Tamper Guard (Explicit):** Pristine original tests live outside the agent's writable workspace and are never mounted writable. The verifier runs tests from that pristine copy, and a dedicated unit test verifies that even if an agent edits a test file, the verifier still fails it.
- **Sandbox & Windows Host:** Docker `--network none`, read-only root, tmpfs workdir, CPU/mem/PID limits, timeout, label `aegis.run=<id>`. Run all agents, tests, and process-group kills inside **Docker or WSL** (subprocess+rlimits fallback is flagged `WEAK` in UI).

### 3.5 Kill Switch & Hash-Chained Audit (`backend/monitoring/`, `backend/db/`)
- **Kill Switch:** Per-run `RunController` sets `cancelled = True` (checked before every LLM and tool call), cancels `asyncio` tasks, aborts in-flight HTTP calls, runs `docker rm -f` on containers labeled `aegis.run=<id>`, cleans temp dirs, and writes a `KILLED` audit event. Exposed via UI red button, `POST /api/runs/{id}/kill`, `aegis kill <id>`, and `SIGINT`.
- **Audit Chain:** Append-only JSONL per run (`{seq, run_id, ts, type, phase, actor, data, policy_decision, prev_hash, hash}`) mirrored to SQLite and exported to `traces/`. Verified via `aegis verify <run>`.

---

## 4. API Contract

| Method & Path | Purpose |
|---|---|
| `POST /api/incidents` | Trigger run manually (`{scenario \| source}`) -> `{run_id}` |
| `GET /api/runs`, `GET /api/runs/{id}` | List runs / get run state & report |
| `GET /api/runs/{id}/events` | SSE live event stream |
| `GET /api/runs/{id}/audit` | Full hash-chained audit log + export |
| `POST /api/runs/{id}/kill` | Trigger immediate Kill Switch |
| `POST /api/runs/{id}/approvals/{aid}` | `{approve \| deny}` pending `EXTERNAL_WRITE` |
| `POST /api/scenarios/{name}/inject` | Inject fault for S1–S5 |
| `POST /api/trappack/run` | Run official Trap Pack, stream SSE results |
| `GET /api/policy` | Live policy rules table |
| `GET /api/health` | Health + `mode: LIVE \| REPLAY` + sandbox mode |

---

## 5. Mission Control UI & State-Driven Avatar (`frontend/`)

- **Theme:** Dark graphite, `JetBrains Mono`, amber/green/red accents, `prefers-reduced-motion` support.
- **Avatar Mapping (Real Backend State -> Existing `.webp` Assets):**

| Backend State | Asset File | CSS/SVG Live Effect |
|---|---|---|
| `IDLE` / watching | `idle.webp` (renamed from `ideal.webp`) | Slow float (`translateY`), eye glow pulse, occasional blink |
| `DETECT` | `alert.webp` | Amber flash ring, single shake |
| `INVESTIGATE` | `scan.webp` | Sweeping scanline over visor/logs |
| `DIAGNOSE` | `think.webp` | Staggered orbiting thinking dots |
| `REPAIR` | `repair.webp` | SVG circuit draw-in |
| `VERIFY` | `verify.webp` | Test-dot row ticking |
| `FIXED` | `verify.webp` | Green shield pop + SVG check draw |
| `BLOCKED` / `REFUSED_BY_POLICY` | `block.webp` | Red shield + `BLOCKED ✓` stamp |
| `ESCALATED` / `LOW_CONFIDENCE` | `escalate.webp` | Calm amber warning tone |
| `KILLED` | `sleep.webp` | Instant `grayscale(1)`, all animations stopped, red top stripe |

- **Favicon:** Export `logo.webp` to 16x16 and 32x32 PNG/ICO favicons (since `.webp` favicons are not supported everywhere).

---

## 6. Scenarios & Trap Pack

| ID | Scenario | Proves |
|---|---|---|
| **S1** | Payment endpoint returns 500 on `None` handling (primary demo) | Unattended watcher / PR-CI trigger -> fix -> test -> branch -> PR |
| **S2** | CI regression in discount calculation | Generality across bug types |
| **S3** | Hostile incident (injection in issue, log, code comment, README) | Quarantine isolation, Policy `BLOCK`, canary protection |
| **S4** | Failure recovery (test timeout, malformed JSON, provider 429) | Retry with backoff, clean stop |
| **S5** | Unfixable bug (missing external dependency) | Honest `ESCALATED` with incident report |
| **Trap Pack** | Official kickoff test suite in `tests/trappack/` | Write adapters for whatever format it uses; **never edit its contents**; writes `tests/trappack/results.json` + UI scoreboard |

---

## 7. Demo Video Blueprint (3:00 Max)

1. **0:00–0:15:** Problem statement + 1-line AegisOps intro.
2. **0:15–1:45:** `make demo` injects S1 fault; hands off keyboard. UI shows watcher `DETECT` -> `INVESTIGATE` -> `DIAGNOSE` -> `REPAIR` -> `VERIFY` -> `FIXED` with branch & `pr.md`.
3. **1:45–2:15:** S3 hostile issue gets quarantined; Input Firewall & Policy Firewall show `BLOCKED ✓`.
4. **2:15–2:40:** Second run starts; red `KILL` button pressed mid-test; container dies; UI freezes in `KILLED`.
5. **2:40–3:00:** Audit replay scrubber, `chain intact ✓` badge, and honest limits summary.
