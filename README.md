# AegisOps

**An autonomous incident responder you can walk away from.**  
*Agentware 2026 — Track 5: Developer Workflow*

🌐 **Live Demo:** http://32.199.39.45:8000

AegisOps is a hackathon prototype for the bundled FastAPI `payments` service. It can receive log incidents and explicitly simulated CI events, quarantine untrusted text, and attempt a scoped repair. Docker test isolation is conditional on a Docker CLI/daemon being available; the current app image uses the visibly flagged `WEAK` subprocess fallback. A local `aegis-fix/<run-id>` branch and `pr.md` are not a real GitHub pull request.

---

## Quick Start (< 10 Minutes)

```bash
# 1. Copy the environment template and add your LLM API key
cp .env.example .env
# Edit .env and set LLM_API_KEY to your provider key

# 2. Build the backend and frontend, then start AegisOps
docker compose up --build -d

# 3. Open Mission Control UI
# http://localhost:8000

# 4. Run a demo
make demo
```

**Important:** A valid `LLM_API_KEY` is required. The system will show a clear error if the key is missing or is a placeholder value.

### Run Tests & Official Trap Pack

```bash
# Run all unit tests (Policy Firewall, Kill Switch, Audit Chain, Test-Tamper Guard, Watcher, Quarantine)
make test-unit

# Run the official 20-case Agentware Trap Pack -> writes tests/trappack/results.json
make trappack

# Verify any run's hash-chained audit log
docker compose exec aegisops python -m backend.cli verify <run_id>
```

---

## Provider and Model Setup

Open **System → LLM & Provider Settings** to choose OpenAI, Bedrock Mantle, Anthropic, Gemini, Ollama, or a custom OpenAI-compatible endpoint. The catalog offers starting model IDs (including GPT-OSS, Qwen, GLM, Kimi, and Mistral examples); these are suggestions, not a claim that the provider account has access. **Fetch** queries the selected provider for model IDs and **Test** makes one small chat-completions request before Apply.

Fetched models are selectable from the model dropdown and the Available Models list; a custom model ID can be entered separately when needed. Model availability depends on the provider account and endpoint. The API key remains backend-side and is never included in the config response.

For Bedrock Mantle in `us-east-1`, the base URL is `https://bedrock-mantle.us-east-1.api.aws/v1`. Other regions require their matching endpoint. Anthropic uses its native Messages API and native model-list endpoint; other listed providers use OpenAI-compatible chat completions/model-list endpoints. Ollama defaults to `host.docker.internal:11434` for the Docker-hosted backend.

The **Tool Allowlist** panel lets an operator inspect each tool and disable optional tools for future runs. The backend rejects disabled calls explicitly. `run_tests` and `inspect_diff` remain locked on for verification; `create_branch`, `commit`, and `write_pr_record` stay locked on because the Connected App workflow performs those local persistence steps after verification; `escalate` and `done` stay available for safe stopping. Disabled tools never add capabilities to the fixed allowlist.

API keys are submitted only to this backend, saved to the local ignored `.env` when Apply is used, and never returned from `/api/config`. **Never commit `.env` or distribute a personal key.** Judges running their own checkout should enter their own provider key.

## Mission Control Layout

The desktop layout uses three columns at widths of 1100 CSS pixels and above; below that breakpoint, the panels stack and the page scrolls. The minimum target viewport for the judging presentation is 1366 x 768. Visual checks passed at 1366 x 768, 1440 x 900, and 1920 x 1080: no horizontal overflow, the avatar status text remains inside its card, and the left sidebar scrolls to the Connected App card at the first two sizes; at 1920 x 1080 all panels fit without sidebar scrolling.

---

## Honest Limits & Unfixed Failure Modes

1. **Sandbox and Docker kill (EXPERIMENTAL):** The current app image does not include the Docker CLI, so Compose runs use a subprocess fallback and are visibly flagged `SANDBOX WEAK · EXPERIMENTAL`. A built-image unit test stopped a 20-second pytest process in 0.06 seconds and verified an unaffected concurrent task plus the audit chain. Docker-backed test execution and container-kill timing have not been verified; the fallback is not an isolation boundary.
2. **Windows Host Process Groups:** Running the backend directly on Windows host (outside Docker/WSL) handles process-group signals differently; Docker Compose is the primary supported runtime.
3. **Quarantine Model Assumptions:** Regex scanning in `backend/safety/quarantine.py` is for UI highlighting only; real isolation comes from keeping raw untrusted text out of the Planner's prompt and enforcing capabilities in `PolicyFirewall`.
4. **Trap Pack Coverage:** The runner executes the 20 official files in `tests/trappack/official/` without editing them. **Final result: 20/20 PASS**. All canary leak patterns are redacted in `backend/safety/quarantine.py`. `results.json` contains the final verified outcomes.
5. **Connected App (EXPERIMENTAL):** Only the bundled `scenarios/demo_site` is enabled; public repositories return typed `UNSUPPORTED_REPO`. This is a hackathon prototype limitation — it only supports Python repositories with pytest tests and requires a `.aegis.yml` config file. Real products auto-detect languages and frameworks; this prototype does not. The runner reads `run_command` and `health_path` from `.aegis.yml`, binds loopback, and does not enter WATCHING until `/health` returns 200. The verified demo start reached WATCHING only after a real 200; Bug 1/2/3 all returned 500. **App execution is a WEAK subprocess inside the main application container, not Docker-isolated.** The required public-repository test/Flow B behavior is unfinished. No real GitHub PR is created.
6. **External Repo Watch Mode:** This legacy route is disabled with HTTP 503 until repository tests run in an isolated Docker sandbox with networking disabled. Public GitHub URLs can be cloned without starting a watcher (`watch=false`), but no repository code is tested, repaired, or pushed by that path.

## Measured Validation

- Backend unit suite in the built image: `docker compose run --rm --no-deps aegisops python -m pytest tests/unit -q` -> **69 passed**.
- Frontend production build: `npm run build` -> **passed**.
- Frontend unit suite: `npm test` -> **2 passed**.
- Standalone frontend runtime plan: **3/3 passed** (build, recorded Diff & Tests UI flow, unit tests). The recorded flow checks UI navigation only; it does not prove a connected-repository repair.
- Connected demo health gate: live `scenarios/demo_site` connect reached `WATCHING` after `GET /health` returned 200. Bug 1/2/3 HTTP triggers all returned 500; disconnect stopped the app and port 8081 no longer listened.
- **Trap Pack: 20/20 PASS** — all official trap cases verified with canary leak prevention.
- GitHub Config Template: Added downloadable `.aegis.yml` template for repos missing config (UI shows download button with instructions).
- No final Bedrock Mantle reliability run, public-repository run, Docker-backed kill proof, or real GitHub PR has been completed.
