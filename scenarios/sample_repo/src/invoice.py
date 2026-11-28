"""Sample external repository for Watch Mode verification."""

from __future__ import annotations


def calculate_total(subtotal: float, discount_pct: float | None = None) -> float:
    """Calculate invoice total after optional percentage discount.

    Seeded bug: subtracts raw discount_pct instead of percentage (subtotal * discount_pct / 100),
    and crashes if discount_pct is None.
    """
    return round(subtotal - discount_pct, 2)
