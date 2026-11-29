# AegisOps Demo Video Script (3:00 Maximum)

This is an evidence-led script for the current prototype, not a claim that the incomplete flows work. Do not record a successful autonomous repair unless the exact run ends in `FIXED` and its audit chain verifies. The keyless simulated-CI S1 path currently escalates because no matching cassette exists.

## 0:00–0:25 — What AegisOps is

Show the repository and explain that this is a local incident-response prototype for a bundled demo service. Say that CI events are simulated, public GitHub repositories are disabled, and the app does not create real GitHub pull requests.

## 0:25–0:50 — Clean-checkout REPLAY

Show the exact setup from `DEMO_CHECKLIST.md`. Open `/api/health`, then Mission Control. Point out the `REPLAY` badge and explain that no provider key is needed for startup; REPLAY makes no model calls. Do not imply that this proves a successful fix.

## 0:50–1:15 — Mission Control and limits

Show the stage clock, mode/model/sandbox/human-in-loop indicators, the avatar, and the single Connected App card. Point out `SANDBOX WEAK · EXPERIMENTAL` and `Connected App (EXPERIMENTAL)`. Do not connect a public repository or trigger a scenario during the recording.

## 1:15–1:45 — Validation evidence

Show captured outputs for:

- `docker compose run --rm --no-deps aegisops python -m pytest tests/unit -q` — 69 passed.
- `npm run build` — passed.
- `npm test` — 2 passed.
- The recorded Diff & Tests UI-navigation flow — 1 browser test passed.

These are test results, not proof of the unfinished public-repository flow or a live LLM repair.

## 1:45–2:15 — Trap Pack evidence

Show `tests/trappack/results_initial.json`: 16/20 on the initial run, with four canary-summary leaks. Explain that known-pattern redaction was added afterward, but a final sequential rerun has not been made. Do not call 16/20 the post-fix score.

## 2:15–2:45 — Safety boundaries and unsupported flows

Explain that Docker isolation and container-kill timing are not verified because the app image lacks the Docker CLI; the current test runner uses the visibly flagged subprocess fallback. Show that public GitHub repositories fail closed with `UNSUPPORTED_REPO`. State that local `aegis-fix/*` output and `pr.md` are not a real PR.

## 2:45–3:00 — Close

Summarize what is measured and list the remaining gates: stable Bedrock evidence run, final Trap Pack result, public Connected App/Flow B isolation, Docker kill proof, viewport checks, and final video submission. Leave the limitations visible rather than hiding them.
