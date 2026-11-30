# Safety Boundaries and Verified Limits

This document distinguishes code-enforced controls from capabilities that are conditional or not yet verified. It does not treat prompts, UI labels, or the subprocess fallback as security boundaries.

## Code-Enforced Controls

1. **Fixed tools and argument policy** — `backend/agent/tools.py` defines available tools; `backend/llm/protocol.py` normalizes known argument aliases and rejects unknown or missing fields before `backend/policy/firewall.py` evaluates the same arguments passed to execution. Reads reject traversal and sensitive paths. Operators may disable optional allowlisted tools through `/api/tools/config`; verification tools, terminal actions, and local fix-persistence tools remain locked on. Writes and repair budgets are bounded. External-write tools require human approval; unknown/destructive tools are blocked.
2. **Quarantine and egress scanning** — `backend/safety/quarantine.py` wraps external text as `UntrustedArtifact`; the planner receives extracted findings rather than raw incident text. Its regex scanner is for UI highlighting only. Known canary patterns are redacted from quarantine summaries and error types. `backend/policy/egress.py` scans agent outputs and stops a run on detected egress patterns; it is not a general-purpose secret detector.
3. **Pristine test inputs** — `backend/sandbox/runner.py` supports mounting the verifier's pristine tests read-only. The Docker path requests `--network none`, read-only root, CPU/memory/PID limits, and a per-run `aegis.run` label. **The current runtime uses a WEAK subprocess fallback without these isolations.**
4. **Cancellation and audit** — `backend/monitoring/controller.py` cancels the run task and schedules process/container cleanup. `backend/db/audit.py` maintains a hash chain and `backend/cli.py verify` checks it. These controls are per run; they do not prove that every external process was killed on every platform.
5. **Configuration and operator access** — `backend/api/routes.py` protects administrative actions with the configured admin token. Credentials are not intentionally returned by the API or logged by the documented flows.

## Conditional or Unverified Boundaries

- **Current sandbox strength is WEAK.** The application image does not contain the Docker CLI, so this runtime uses a subprocess fallback. The fallback can terminate a test process but does not provide container isolation, network isolation, or Docker resource limits. The UI marks it `SANDBOX WEAK · EXPERIMENTAL`.
- **Docker-backed kill is unverified.** The unit test verified cancellation of a running subprocess, an unaffected concurrent run, and the audit chain. It did not prove that a Docker container is removed within three seconds.
- **Connected App is experimental.** Only `scenarios/demo_site` is accepted. `backend/sandbox/app_runner.py` starts the app as a subprocess inside the main application container on loopback; the current manager does not gate WATCHING on a passing health check. Do not submit a public repository or treat this as an isolation boundary.
- **Public Connected App and GitHub PR actions are not supported.** Connected App rejects public URLs with `UNSUPPORTED_REPO`; local `aegis-fix/*` output and `pr.md` are not a real GitHub PR.
- **External Repo Watch is disabled.** `/api/repos/watch` and GitHub connects requesting `watch=true` return HTTP 503 because the current watcher executes pytest in the AegisOps process, not in an isolated `--network none` container. Clone-only GitHub connects (`watch=false`) do not execute repository code.
- **Simulated CI is not a real webhook.** Its clean-checkout REPLAY demo has no matching cassette and escalates rather than fixing.
- **Trap Pack evidence is incomplete.** The initial official run was 16/20, with four canary-summary leaks. The known-pattern redaction was added after that result; a final rerun has not been performed.

## Reviewable Source Map

| Control | Implementation |
|---|---|
| Tool allowlist, argument normalization, and path constraints | `backend/agent/tools.py`, `backend/llm/protocol.py`, `backend/policy/firewall.py`, `backend/api/routes.py` |
| Known-pattern quarantine redaction | `backend/safety/quarantine.py` |
| Egress detection | `backend/policy/egress.py`, `backend/agent/engine.py` |
| Optional Docker test sandbox and WEAK fallback | `backend/sandbox/runner.py` |
| Run cancellation and cleanup scheduling | `backend/monitoring/controller.py`, `backend/sandbox/runner.py` |
| Hash-chain audit and verification | `backend/db/audit.py`, `backend/cli.py` |
| Admin-token checks | `backend/api/routes.py` |
