"""AegisOps Connected Demo Site — a realistic 6-endpoint FastAPI storefront.

3 seeded runtime bugs that only appear on specific requests (no failing unit
tests yet — Flow A writes a regression test under tests/aegis_regressions/):
  Bug 1 (/orders): note.strip() crashes with AttributeError when note is None
  Bug 2 (/discounts/apply): division by zero when min_spend == 0
  Bug 3 (/inventory/{sku}): KeyError -> 500 when sku is unknown instead of 404
"""

from __future__ import annotations

from typing import Optional
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

app = FastAPI(title="ShopPulse Demo Site", version="0.1.0")

INVENTORY: dict[str, dict] = {
    "SKU-100": {"name": "Mechanical Keyboard", "price": 120.0, "stock": 14},
    "SKU-200": {"name": "USB-C Hub", "price": 45.0, "stock": 30},
    "SKU-300": {"name": "Desk Mat", "price": 25.0, "stock": 0},
}
ORDERS: list[dict] = []


class OrderIn(BaseModel):
    sku: str
    qty: int = Field(gt=0)
    note: Optional[str] = None


class DiscountIn(BaseModel):
    amount: float = Field(gt=0)
    min_spend: float = Field(ge=0)
    pct: float = Field(ge=0, le=100)


@app.get("/", response_class=HTMLResponse)
async def home():
    return """
    <html><body style="font-family:sans-serif;max-width:640px;margin:40px auto;background:#0f172a;color:#e2e8f0;padding:24px;border-radius:12px">
      <h1>ShopPulse Demo Storefront</h1>
      <p>Live FastAPI app watched by AegisOps Connected App Mode.</p>
      <ul>
        <li><a href="/health" style="color:#38bdf8">/health</a></li>
        <li><a href="/inventory/SKU-100" style="color:#38bdf8">/inventory/SKU-100</a></li>
        <li><a href="/inventory/UNKNOWN" style="color:#f87171">/inventory/UNKNOWN (triggers Bug 3: 500 KeyError)</a></li>
        <li><code>POST /orders</code> with omitted <code>note</code> (triggers Bug 1: 500 AttributeError)</li>
        <li><code>POST /discounts/apply</code> with <code>min_spend=0</code> (triggers Bug 2: 500 ZeroDivisionError)</li>
      </ul>
    </body></html>
    """


@app.get("/health")
async def health():
    return {"status": "ok", "service": "shoppulse-demo"}


@app.get("/catalog")
async def list_catalog():
    return {"items": [{"sku": k, **v} for k, v in INVENTORY.items()]}


@app.get("/inventory/{sku}")
async def get_inventory(sku: str):
    # BUG 3: raises unhandled KeyError (500) on unknown SKU instead of 404
    item = INVENTORY[sku]
    return {"sku": sku, **item}


@app.post("/orders")
async def create_order(order: OrderIn):
    if order.sku not in INVENTORY:
        raise HTTPException(status_code=404, detail="Unknown SKU")
    # BUG 1: order.note can be None, calling .strip() raises AttributeError (500)
    clean_note = order.note.strip()
    rec = {"id": len(ORDERS) + 1, "sku": order.sku, "qty": order.qty, "note": clean_note}
    ORDERS.append(rec)
    return rec


@app.post("/discounts/apply")
async def apply_discount(body: DiscountIn):
    # BUG 2: ZeroDivisionError when min_spend == 0
    ratio = body.amount / body.min_spend
    discount = round(body.amount * (body.pct / 100.0), 2) if ratio >= 1.0 else 0.0
    return {"final_amount": round(body.amount - discount, 2), "discount": discount}
