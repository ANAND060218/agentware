"""Demo Payments Service — FastAPI app with intentional bugs for AegisOps scenarios.

This service simulates a simple payment processing API. It contains real bugs
that the AegisOps agent must detect, diagnose, and fix autonomously.

Current bugs:
  - S1: create_payment() crashes with AttributeError when description is None
         because it calls .strip() on an Optional[str] without a None check.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from fastapi import FastAPI, HTTPException
from payments import router as payments_router

# ── Logging to file (the watcher reads this) ───────────────────────
LOG_PATH = Path(os.getenv("DEMO_SERVICE_LOG_PATH", "demo-service/logs/payments.log"))
LOG_PATH.parent.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
    handlers=[
        logging.FileHandler(str(LOG_PATH)),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("payments-service")

app = FastAPI(
    title="Demo Payments Service",
    description="A bundled target service for AegisOps to monitor and repair.",
    version="1.0.0",
)

app.include_router(payments_router)


@app.get("/health")
async def health():
    return {"status": "ok", "service": "payments"}
