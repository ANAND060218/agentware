"""Demo Payments Service — a real FastAPI app with a real runtime bug.

This is the app AegisOps watches in Connected App Mode. It is not a mock:
the bad request below produces a real 500 and a real traceback in the log.

Bug (S1): create_payment() calls description.strip() without checking for
None. A request that omits `description` raises AttributeError and returns
HTTP 500.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse

# Make `payments` importable whether the app is started as `src.main:app`
# from the repo root or as `main:app` from src/.
_SRC_DIR = Path(__file__).resolve().parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from payments import router as payments_router  # noqa: E402

# ── Logging to file (the watcher reads this) ───────────────────────
_DEFAULT_LOG = Path(__file__).resolve().parent.parent / "logs" / "payments.log"
LOG_PATH = Path(os.getenv("DEMO_SERVICE_LOG_PATH", str(_DEFAULT_LOG)))
LOG_PATH.parent.mkdir(parents=True, exist_ok=True)

_handlers: list[logging.Handler]
if os.getenv("DEMO_SERVICE_LOG_PATH"):
    _handlers = [logging.FileHandler(str(LOG_PATH), encoding="utf-8")]
else:
    _handlers = [logging.StreamHandler(sys.stdout)]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
    handlers=_handlers,
)
logger = logging.getLogger("payments-service")

app = FastAPI(
    title="Demo Payments Service",
    description="A real FastAPI service for AegisOps to monitor, repair and redeploy.",
    version="1.1.0",
)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Log the full traceback to the watched file, then return a real 500."""
    logger.exception("Unhandled error on %s %s: %s", request.method, request.url.path, exc)
    return JSONResponse(status_code=500, content={"detail": "Internal Server Error"})


app.include_router(payments_router)


@app.get("/health")
async def health():
    return {"status": "ok", "service": "payments", "version": "1.1.0"}


@app.get("/", response_class=HTMLResponse)
async def demo_page() -> str:
    """A tiny real page a human can click to break and verify the app."""
    return """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>Payments Demo App — AegisOps</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin:0; min-height:100vh; display:grid; place-items:center;
         background:radial-gradient(circle at 50% 0%,#14202b,#070a0e 70%);
         color:#d7e2ee; font-family:ui-monospace,SFMono-Regular,Menlo,monospace; }
  main { width:min(760px,92vw); padding:32px; border:1px solid #23313d;
         border-radius:16px; background:#0b1117cc; box-shadow:0 24px 80px #0008; }
  h1 { margin:0 0 6px; font-size:22px; letter-spacing:.12em; color:#f3b24a; }
  p.sub { margin:0 0 22px; color:#718096; font-size:12px; line-height:1.6; }
  .row { display:flex; gap:10px; flex-wrap:wrap; margin:14px 0; }
  button, a.btn { border:1px solid #2b3b49; background:#121b24; color:#cfe0ef;
         padding:10px 14px; border-radius:8px; font:inherit; font-size:12px;
         cursor:pointer; text-decoration:none; }
  button:hover, a.btn:hover { border-color:#f3b24a; color:#f3b24a; }
  button.bad { border-color:#7f2d2d; background:#2a1111; color:#ff9b9b; }
  button.good { border-color:#245c3f; background:#0f2419; color:#8ee6b0; }
  pre { margin:16px 0 0; padding:14px; min-height:120px; white-space:pre-wrap;
        background:#05080b; border:1px solid #1c2731; border-radius:10px;
        font-size:12px; color:#9fb3c8; overflow:auto; }
  .hint { color:#5b6b7a; font-size:11px; margin-top:10px; }
</style>
</head>
<body>
<main>
  <h1>PAYMENTS DEMO APP</h1>
  <p class="sub">This is a real FastAPI service. Clicking the red button sends a real
  request that omits <code>description</code> and produces a real 500. AegisOps is
  watching this app's log.</p>
  <div class="row">
    <button class="bad" onclick="hit(false)">Create payment without description (500)</button>
    <button class="good" onclick="hit(true)">Create valid payment (200)</button>
    <a class="btn" href="/docs" target="_blank" rel="noreferrer">API docs ↗</a>
    <a class="btn" href="/health" target="_blank" rel="noreferrer">Health ↗</a>
  </div>
  <pre id="out">Ready. No request sent yet.</pre>
  <div class="hint">Expected before the fix: red button → HTTP 500 + traceback in the log.
  After AegisOps fixes and redeploys: the same button → HTTP 200.</div>
</main>
<script>
async function hit(withDescription) {
  const out = document.getElementById('out');
  out.textContent = 'POST /payments/ ...';
  const body = { amount: 50, currency: 'EUR', customer_id: 'cust_demo' };
  if (withDescription) body.description = 'AegisOps demo';
  try {
    const res = await fetch('/payments/', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    const text = await res.text();
    out.textContent = 'HTTP ' + res.status + '\\n\\n' + text;
  } catch (err) {
    out.textContent = 'Request failed: ' + err;
  }
}
</script>
</body>
</html>"""
