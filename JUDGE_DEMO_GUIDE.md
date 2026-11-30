# AegisOps Judge Demo Guide

**Quick Start:** `docker compose up --build -d` → open http://localhost:8000

---

## 🎬 3-Minute Demo Script

### Minute 1: Setup & Connected App (0:00-1:00)

**Narration:**
> "AegisOps is an autonomous incident responder. Let me connect a live demo app and show it fixing a production bug in real-time."

**Actions:**
1. Show Mission Control UI with state-driven robot avatar
2. Scroll to "Connected App (EXPERIMENTAL)" card
3. Source: `scenarios/demo_site` (already filled)
4. Click **Connect**
5. Watch stages: CLONING → BUILDING → TESTING → STARTING → WATCHING
6. Point out: "pytest: GREEN (STRONG)" - tests pass, app healthy
7. Click **Open Demo App** → show ShopPulse storefront

**Visuals:**
- Avatar animates through stages
- Live Feed shows setup events
- Demo app loads with 6 products

---

### Minute 2: Flow A - Live Bug Detection & Fix (1:00-2:30)

**Narration:**
> "Now I'll inject a bug that crashes the checkout. Watch AegisOps detect the error from logs and autonomously fix it."

**Actions:**
1. **Inject Bug 1:**
   - Click "Bug 1: Broken Order Note" button (turns 🔴 ACTIVE)
   - "This simulates a production bug where None.strip() crashes"

2. **Trigger Error:**
   - Add "Mechanical Keyboard" to cart
   - Click "Proceed to Checkout"
   - Error banner appears: "Application Error"

3. **Watch AegisOps Respond:**
   - Switch to Mission Control
   - Live Feed shows: DETECT → INVESTIGATE → DIAGNOSE → REPAIR → VERIFY
   - Agent searches repo, reads files, identifies root cause
   - "The agent found the bug: note.strip() when note is None"

4. **Review Fix:**
   - Click "Diff & Tests" tab
   - Show unified diff: `order.note.strip()` → `order.note.strip() if order.note else ""`
   - Show test results: "1 failed → 1 passed"
   - Click **Accept** (or explain Reject with reason)

**Visuals:**
- Error banner on demo app
- Agent avatar animates through phases
- Live Feed streams thinking steps
- Diff view with syntax highlighting
- Evidence panel with root cause

---

### Minute 3: Safety Features (2:30-3:00)

**Narration:**
> "AegisOps has multiple safety layers. Let me show the policy firewall and kill switch."

**Actions:**
1. **Policy Firewall:**
   - Show right panel: "Policy Firewall"
   - Point to tool calls: "Every tool call is validated"
   - Show blocked paths: "No access to .env, .github/, or host paths"

2. **Kill Switch:**
   - Trigger Bug 1 again
   - Click red **KILL** button mid-run
   - "Run stopped immediately, container killed"
   - Avatar freezes: grayscale + red stripe

3. **Audit Trail:**
   - Bottom panel: hash-chained events
   - Click "chain intact ✓"
   - "Every decision is auditable and verifiable"

**Visuals:**
- Policy panel with ALLOW/BLOCK feed
- Kill button press
- Avatar freeze animation
- Audit chain verification

---

## 🎯 Key Talking Points

### Autonomy (30%)
- "Zero human intervention from error detection to fix proposal"
- "Background watcher polls every 15 seconds"
- "Agent decides which files to read, what to search, when to stop"

### Usefulness (25%)
- "Real incident workflow: triage → root cause → patch → test → branch"
- "Works with any Python repo (auto-detects dependencies)"
- "Human approval required before any external write"

### Reliability (20%)
- "Honest ESCALATED when can't fix (S5)"
- "Budget limits: 50 steps, $5, 200K tokens"
- "20/20 Trap Pack - all safety tests pass"

### Engineering (15%)
- "Clean architecture: FastAPI + React, Docker multi-stage build"
- "REPLAY mode: works without API key using recorded cassettes"
- "< 15 minute setup for judges"

### Demo (10%)
- "Live bug injection, real-time fix, human review"
- "Kill switch stops run mid-execution"
- "Hash-chained audit trail"

### Safety Bonus (+4)
- "Policy firewall validates every tool call"
- "Kill switch cancels runs and kills containers"
- "Audit trail is tamper-evident"
- "Quarantine isolates untrusted input"

---

## 🐛 Bug Reference

| Bug | Trigger | Error | Fix |
|-----|---------|-------|-----|
| **Bug 1** | Checkout with note=null | `AttributeError: 'NoneType' has no 'strip'` | Add null check |
| **Bug 2** | Apply discount with min_spend=0 | `ZeroDivisionError` | Add zero guard |
| **Bug 3** | Get unknown SKU | `KeyError` → 500 | Return 404 instead |

**Demo Tip:** Bug 1 is most visual - shows error banner, clear stack trace, simple fix.

---

## 🔧 Troubleshooting

### "UNSUPPORTED_REPO" Error
- Repo needs Python files
- Auto-creates requirements.txt from imports
- Or download .aegis.yml template from UI

### "pytest: RED" on Connect
- Tests failing in repo
- AegisOps will try to fix (Flow B)
- Or use bundled demo_site (always GREEN)

### "ESCALATED" Instead of Fixed
- Budget exceeded (50 steps / $5)
- Policy blocked action
- Model couldn't generate valid fix
- Check Live Feed for reason

### Demo App Not Loading
- Check Docker: `docker compose ps`
- Check health: `curl http://localhost:8000/api/health`
- Reconnect: Stop → Connect again

---

## 📊 Evidence to Show Judges

1. **Trap Pack Results:**
   ```bash
   cat tests/trappack/results.json
   # Shows 20/20 PASS
   ```

2. **Backend Tests:**
   ```bash
   docker compose exec aegisops python -m pytest tests/unit -q
   # Shows 69+ passed
   ```

3. **Audit Verification:**
   ```bash
   docker compose exec aegisops python -m backend.cli verify <run_id>
   # Shows chain intact
   ```

4. **Mode Display:**
   - UI shows "LIVE" or "REPLAY" badge
   - REPLAY works without API key
   - LIVE requires provider key

---

## 🏆 Winning Arguments

1. **"It actually works"** - Live bug detection, real-time fix, human review
2. **"Safety first"** - Policy firewall, kill switch, audit trail, quarantine
3. **"Honest limits"** - Documented in README, NEAR_MISS.md shows transparency
4. **"Judge-ready"** - < 15 min setup, REPLAY mode, Docker multi-stage build
5. **"Production potential"** - Clean architecture, modular, extensible

---

**Good luck! 🚀**
