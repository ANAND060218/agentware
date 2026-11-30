"""Configuration tests."""

import pytest

from backend.config import load_settings


def test_live_mode_requires_real_key(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-your-key-here")

    with pytest.raises(ValueError, match="LLM_API_KEY is required"):
        load_settings()


def test_live_mode_works_with_real_key(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "live-key-is-configured")

    settings = load_settings()
    assert settings.mode == "LIVE"
