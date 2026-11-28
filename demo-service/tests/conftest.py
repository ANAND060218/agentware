"""Pytest configuration for demo-service tests."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# Add demo-service/src to path so we can import the app directly
_demo_src = str(Path(__file__).resolve().parent.parent / "src")
if _demo_src not in sys.path:
    sys.path.insert(0, _demo_src)

from main import app  # noqa: E402


@pytest.fixture
def client():
    """FastAPI test client for the demo payments service."""
    return TestClient(app)
