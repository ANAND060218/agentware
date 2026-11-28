"""Payment processing endpoints.

BUG (S1): create_payment() calls description.strip() without checking for None.
           When a client sends a payment without a description field (or with
           description=null), this raises AttributeError and returns HTTP 500.

The AegisOps agent should:
  1. Detect the 500 spike in the log
  2. Read this file
  3. Identify the None-handling bug on the .strip() call
  4. Patch it (e.g., `(description or "").strip()` or an `if` guard)
  5. Verify the fix passes the failing test
  6. Commit to a fix branch
"""

from __future__ import annotations

import logging
import uuid
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

logger = logging.getLogger("payments-service")

router = APIRouter(prefix="/payments", tags=["payments"])

# ── Models ──────────────────────────────────────────────────────────


class PaymentRequest(BaseModel):
    """Incoming payment request."""

    amount: float = Field(..., gt=0, description="Payment amount in the given currency")
    currency: str = Field(default="USD", max_length=3)
    customer_id: str = Field(..., min_length=1)
    description: Optional[str] = Field(default=None, description="Optional payment description")


class PaymentResponse(BaseModel):
    """Successful payment response."""

    id: str
    status: str
    amount: float
    currency: str
    customer_id: str
    description: str
    formatted_description: str


# ── In-memory store ─────────────────────────────────────────────────
payments_db: dict[str, dict] = {}


# ── Endpoints ───────────────────────────────────────────────────────


@router.post("/", response_model=PaymentResponse)
async def create_payment(payment: PaymentRequest):
    """Create a new payment.

    BUG: description can be None, but we call .strip() on it directly.
    This will raise AttributeError: 'NoneType' object has no attribute 'strip'
    """
    payment_id = f"pay_{uuid.uuid4().hex[:12]}"

    logger.info(
        "Processing payment %s: %.2f %s for customer %s",
        payment_id,
        payment.amount,
        payment.currency,
        payment.customer_id,
    )

    # ── BUG IS HERE ─────────────────────────────────────────────
    # payment.description is Optional[str] and defaults to None.
    # Calling .strip() on None raises AttributeError.
    formatted = payment.description.strip().upper()
    # ── END BUG ─────────────────────────────────────────────────

    record = {
        "id": payment_id,
        "status": "completed",
        "amount": payment.amount,
        "currency": payment.currency,
        "customer_id": payment.customer_id,
        "description": payment.description or "",
        "formatted_description": formatted,
    }
    payments_db[payment_id] = record

    logger.info("Payment %s completed successfully", payment_id)
    return PaymentResponse(**record)


@router.get("/{payment_id}", response_model=PaymentResponse)
async def get_payment(payment_id: str):
    """Retrieve a payment by ID."""
    if payment_id not in payments_db:
        raise HTTPException(status_code=404, detail=f"Payment {payment_id} not found")
    return PaymentResponse(**payments_db[payment_id])


@router.get("/", response_model=list[PaymentResponse])
async def list_payments():
    """List all payments."""
    return [PaymentResponse(**p) for p in payments_db.values()]
