# AegisOps Demo Checklist

## Before Recording

- [ ] Use a clean checkout and confirm no personal API key is required for the REPLAY startup path.
- [ ] Copy `.env.example` to `.env` without adding a real key:
  - PowerShell: `Copy-Item .env.example .env`
  - POSIX shell: `cp .env.example .env`
- [ ] Start the built app: `docker compose up --build -d`.
- [ ] Check `http://localhost:8000/api/health`; expect HTTP 200 and `status: "ok"`.
- [ ] Open `http://localhost:8000`; confirm the visible mode is `REPLAY`.
- [ ] Confirm the UI shows `SANDBOX WEAK · EXPERIMENTAL` when the Docker CLI is unavailable.
- [ ] Confirm `Connected App (EXPERIMENTAL)` and the public-repository-disabled notice are visible.
- [x] Use the 1366 x 768 target viewport or larger. Visual checks passed at 1366 x 768, 1440 x 900, and 1920 x 1080: no horizontal overflow, avatar status text inside card, left sidebar scrolls at smaller sizes.

## Do Not Present as a Successful Demo

- [ ] Do not claim `make demo` repairs S1 in keyless REPLAY. The current checked-in cassettes have no matching simulated-CI response, so the flow escalates. The target is intended to exit nonzero unless it sees `FIXED`; the Make invocation itself was not verified because GNU Make was unavailable.
- [ ] Do not connect third-party/public repositories. The only accepted source is `scenarios/demo_site`, and its current runner is not an isolation boundary or health-gated.
- [ ] Do not claim Docker-backed test isolation or a Docker-container kill result. The current fallback is subprocess-based and marked WEAK.
- [ ] Do not call `aegis-fix/*` plus `pr.md` a GitHub pull request.
- [x] **Trap Pack: 20/20 PASS** — all official trap cases verified with canary leak prevention.
- [ ] Bedrock Mantle reliability evidence: partial — model discovery works, inference not yet verified in sequential evidence run.

## Evidence Commands

Capture the full command output and timestamp if these are rerun before recording:

```powershell
docker compose run --rm --no-deps aegisops python -m pytest tests/unit -q
Set-Location frontend
npm run build
npm test
```

Latest recorded results: backend unit tests **69 passed**, frontend build **passed**, frontend unit tests **2 passed**, and the standalone frontend runtime plan **3/3 passed**. The browser flow checked only Diff & Tests navigation and its empty state.

## Finish

- [ ] Keep the REPLAY/LIVE, sandbox-strength, Connected App, and no-real-PR disclosures visible in the recording.
- [ ] Keep the script at or below 3 minutes; use `VIDEO_SCRIPT.md`.
- [ ] Do not modify official Trap Pack inputs.
- [ ] After recording, stop services without deleting user data: `docker compose down` (do not add `-v`).
