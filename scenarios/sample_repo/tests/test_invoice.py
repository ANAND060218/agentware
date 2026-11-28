"""Tests for sample external repo (invoice calculator)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from invoice import calculate_total


def test_total_without_discount():
    assert calculate_total(100.0) == 100.0


def test_total_with_percentage_discount():
    assert calculate_total(200.0, 10.0) == 180.0
