"""Baseline tests for ShopPulse Demo Site (all pass on happy-path requests)."""

import sys
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from app import app

client = TestClient(app)


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_catalog():
    r = client.get("/catalog")
    assert r.status_code == 200
    assert len(r.json()["items"]) == 6


def test_inventory_known():
    r = client.get("/inventory/SKU-100")
    assert r.status_code == 200
    assert r.json()["name"] == "Mechanical Keyboard"


def test_order_with_note():
    r = client.post("/orders", json={"sku": "SKU-100", "qty": 1, "note": "  gift wrap  "})
    assert r.status_code == 200
    assert r.json()["note"] == "gift wrap"


def test_discount_nonzero_min_spend():
    r = client.post("/discounts/apply", json={"amount": 200.0, "min_spend": 100.0, "pct": 10.0})
    assert r.status_code == 200
    assert r.json()["final_amount"] == 180.0
