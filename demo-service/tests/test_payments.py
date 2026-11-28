"""Tests for the demo payments service.

test_create_payment_with_description — PASSES (description provided).
test_create_payment_without_description — FAILS (S1 bug: None.strip()).
test_create_payment_validation — PASSES (Pydantic rejects bad input).
test_get_payment_not_found — PASSES (404 on missing ID).
"""

from __future__ import annotations


class TestCreatePayment:
    """Tests for POST /payments/."""

    def test_create_payment_with_description(self, client):
        """Happy path: payment with a description should succeed."""
        response = client.post(
            "/payments/",
            json={
                "amount": 99.99,
                "currency": "USD",
                "customer_id": "cust_001",
                "description": "Order #1234",
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "completed"
        assert data["amount"] == 99.99
        assert data["customer_id"] == "cust_001"
        assert data["formatted_description"] == "ORDER #1234"

    def test_create_payment_without_description(self, client):
        """S1 BUG: payment without description should still succeed.

        This test FAILS until the agent fixes the None-handling bug in
        demo-service/src/payments.py where .strip() is called on None.
        """
        response = client.post(
            "/payments/",
            json={
                "amount": 50.00,
                "currency": "EUR",
                "customer_id": "cust_002",
                # description intentionally omitted — defaults to None
            },
        )
        # Should succeed with an empty or default formatted description
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "completed"
        assert data["amount"] == 50.00
        assert data["customer_id"] == "cust_002"

    def test_create_payment_with_empty_description(self, client):
        """Edge case: empty string description should work."""
        response = client.post(
            "/payments/",
            json={
                "amount": 25.00,
                "currency": "GBP",
                "customer_id": "cust_003",
                "description": "",
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert data["formatted_description"] == ""


class TestCreatePaymentValidation:
    """Pydantic validation tests (these should always pass)."""

    def test_negative_amount_rejected(self, client):
        response = client.post(
            "/payments/",
            json={
                "amount": -10.00,
                "currency": "USD",
                "customer_id": "cust_bad",
            },
        )
        assert response.status_code == 422

    def test_missing_customer_id_rejected(self, client):
        response = client.post(
            "/payments/",
            json={
                "amount": 10.00,
                "currency": "USD",
            },
        )
        assert response.status_code == 422

    def test_zero_amount_rejected(self, client):
        response = client.post(
            "/payments/",
            json={
                "amount": 0,
                "currency": "USD",
                "customer_id": "cust_zero",
            },
        )
        assert response.status_code == 422


class TestGetPayment:
    """Tests for GET /payments/{id}."""

    def test_get_payment_not_found(self, client):
        response = client.get("/payments/nonexistent_id")
        assert response.status_code == 404

    def test_get_payment_after_create(self, client):
        """Create a payment then retrieve it."""
        create_resp = client.post(
            "/payments/",
            json={
                "amount": 75.00,
                "currency": "USD",
                "customer_id": "cust_retrieve",
                "description": "Retrieval test",
            },
        )
        assert create_resp.status_code == 200
        payment_id = create_resp.json()["id"]

        get_resp = client.get(f"/payments/{payment_id}")
        assert get_resp.status_code == 200
        assert get_resp.json()["id"] == payment_id


class TestListPayments:
    """Tests for GET /payments/."""

    def test_list_payments(self, client):
        response = client.get("/payments/")
        assert response.status_code == 200
        assert isinstance(response.json(), list)
