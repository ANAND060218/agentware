"""Tests for the test app."""
import pytest
from httpx import Client
from app import app

client = Client(app=app, base_url="http://test")

def test_home():
    response = client.get("/")
    assert response.status_code == 200
    assert response.json()["message"] == "Hello from test app"

def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"

def test_divide():
    response = client.post("/divide?a=10&b=2")
    assert response.status_code == 200
    assert response.json()["result"] == 5.0

def test_divide_by_zero():
    # This test will fail due to the bug
    response = client.post("/divide?a=10&b=0")
    assert response.status_code == 200  # BUG: Should handle this case
