"""Configuration mode selection tests."""

import pytest

from backend.config import load_settings


def test_auto_mode_selects_replay_without_a_real_key(monkeypatch):
    monkeypatch.setenv("AEGIS_MODE", "AUTO")
    monkeypatch.setenv("LLM_API_KEY", "sk-your-key-here")

    assert load_settings().mode == "REPLAY"


def test_auto_mode_selects_live_with_a_real_key(monkeypatch):
    monkeypatch.setenv("AEGIS_MODE", "AUTO")
    monkeypatch.setenv("LLM_API_KEY", "live-key-is-configured")

    assert load_settings().mode == "LIVE"


def test_explicit_live_mode_fails_clearly_without_a_real_key(monkeypatch):
    monkeypatch.setenv("AEGIS_MODE", "LIVE")
    monkeypatch.setenv("LLM_API_KEY", "sk-your-key-here")

    with pytest.raises(ValueError, match="requires a non-placeholder LLM_API_KEY"):
        load_settings()
