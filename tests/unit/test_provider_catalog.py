"""Provider catalog, model discovery, and credential response boundaries."""

from __future__ import annotations

import dataclasses

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.api import routes
from backend import main as main_module
from backend.main import app


def test_provider_catalog_offers_recommended_families_without_claiming_availability():
    catalog = routes.PROVIDER_CATALOG
    ids = {provider["id"] for provider in catalog}
    assert {
        "openai",
        "bedrock-mantle",
        "anthropic",
        "gemini",
        "ollama",
        "openai-compatible",
    }.issubset(ids)
    compatible = next(provider for provider in catalog if provider["id"] == "openai-compatible")
    assert {"glm-4.7", "kimi-k2.5", "qwen3-coder-plus", "mistral-large-latest"}.issubset(
        set(compatible["models"])
    )


def test_provider_url_validation_blocks_credentials_and_insecure_remote_urls():
    assert routes._validate_provider_url("bedrock-mantle", "http://bedrock.example/v1")
    assert routes._validate_provider_url(
        "openai-compatible", "https://user:password@example.com/v1"
    )
    assert routes._validate_provider_url(
        "openai-compatible", "https://example.com/v1?token=not-allowed"
    )
    assert routes._validate_provider_url(
        "ollama", "http://localhost:11434/v1"
    ) is None


@pytest.mark.asyncio
async def test_anthropic_model_discovery_uses_native_models_api_and_does_not_echo_key(monkeypatch):
    seen = {}
    real_async_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["api_key"] = request.headers.get("x-api-key")
        seen["authorization"] = request.headers.get("authorization")
        seen["version"] = request.headers.get("anthropic-version")
        return httpx.Response(200, json={"data": [{"id": "claude-sonnet-4-5"}]})

    def mocked_client(**kwargs):
        return real_async_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(routes.httpx, "AsyncClient", mocked_client)
    models, error = await routes._fetch_provider_models(
        "anthropic", "https://api.anthropic.com", "test-secret"
    )

    assert models == ["claude-sonnet-4-5"]
    assert error is None
    assert seen["url"] == "https://api.anthropic.com/v1/models?limit=1000"
    assert seen["api_key"] == "test-secret"
    assert seen["authorization"] is None
    assert seen["version"] == "2023-06-01"


@pytest.mark.asyncio
async def test_bedrock_mantle_model_discovery_uses_models_endpoint(monkeypatch):
    seen = {}
    real_async_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["authorization"] = request.headers.get("authorization")
        return httpx.Response(200, json={"data": [{"id": "openai.gpt-oss-20b-1:0"}]})

    def mocked_client(**kwargs):
        return real_async_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(routes.httpx, "AsyncClient", mocked_client)
    models, error = await routes._fetch_provider_models(
        "bedrock-mantle",
        "https://bedrock-mantle.us-east-1.api.aws/v1",
        "test-bedrock-key",
    )

    assert models == ["openai.gpt-oss-20b-1:0"]
    assert error is None
    assert seen["url"] == "https://bedrock-mantle.us-east-1.api.aws/v1/models"
    assert seen["authorization"] == "Bearer test-bedrock-key"


def test_config_response_never_contains_provider_credentials():
    response = TestClient(app).get("/api/config")

    assert response.status_code == 200
    config = response.json()
    assert "api_key" not in config
    assert "quarantine_api_key" not in config
    assert "has_api_key" in config


def test_provider_test_never_returns_or_echoes_credentials(monkeypatch):
    class FakeClient:
        async def chat(self, messages, temperature=0.0):
            return type("Response", (), {"content": "OK", "model": "test-model"})()

        async def close(self):
            return None

    monkeypatch.setattr("backend.llm.client.create_client", lambda *args: FakeClient())
    secret = "provider-test-secret"
    response = TestClient(app).post(
        "/api/models/test",
        headers={"X-Admin-Token": routes._settings.admin_token},
        json={
            "provider": "bedrock-mantle",
            "base_url": "https://bedrock-mantle.us-east-1.api.aws/v1",
            "api_key": secret,
            "model": "openai.gpt-oss-20b-1:0",
        },
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True, "model": "openai.gpt-oss-20b-1:0"}
    assert secret not in response.text


def test_provider_test_sanitizes_provider_error_body(monkeypatch):
    secret = "provider-error-secret"

    class FakeClient:
        async def chat(self, messages, temperature=0.0):
            request = httpx.Request("POST", "https://provider.example/v1/chat/completions")
            response = httpx.Response(401, text=f"invalid token: {secret}", request=request)
            raise httpx.HTTPStatusError("unauthorized", request=request, response=response)

        async def close(self):
            return None

    monkeypatch.setattr("backend.llm.client.create_client", lambda *args: FakeClient())
    response = TestClient(app).post(
        "/api/models/test",
        headers={"X-Admin-Token": routes._settings.admin_token},
        json={
            "provider": "openai",
            "base_url": "https://api.openai.com/v1",
            "api_key": "test-key",
            "model": "gpt-4.1-mini",
        },
    )

    assert response.status_code == 200
    assert response.json() == {"ok": False, "error": "Provider returned HTTP 401"}
    assert secret not in response.text


def test_saving_provider_secret_persists_locally_but_never_returns_it(monkeypatch, tmp_path):
    original_settings = routes._settings
    original_main_settings = main_module.settings
    isolated = dataclasses.replace(
        original_settings,
        base_dir=tmp_path,
        admin_token="test-admin",
        planner_llm=dataclasses.replace(
            original_settings.planner_llm,
            provider="openai",
            base_url="https://api.openai.com/v1",
            api_key="",
            model="gpt-4.1-mini",
        ),
    )
    (tmp_path / ".env").write_text("AEGIS_MODE=LIVE\n", encoding="utf-8")
    monkeypatch.setattr(routes, "_settings", isolated)
    monkeypatch.setattr(main_module, "settings", isolated)
    secret = "local-test-secret"

    response = TestClient(app).post(
        "/api/config",
        headers={"X-Admin-Token": "test-admin"},
        json={
            "mode": "LIVE",
            "provider": "bedrock-mantle",
            "base_url": "https://bedrock-mantle.us-east-1.api.aws/v1",
            "api_key": secret,
            "model": "openai.gpt-oss-20b-1:0",
        },
    )

    assert response.status_code == 200
    assert secret not in response.text
    assert secret in (tmp_path / ".env").read_text(encoding="utf-8")


def test_tool_settings_only_disable_optional_tools_and_persist_locally(monkeypatch, tmp_path):
    isolated = dataclasses.replace(
        routes._settings,
        base_dir=tmp_path,
        admin_token="tools-admin",
        disabled_tools=frozenset(),
    )
    (tmp_path / ".env").write_text("LLM_API_KEY=test-key\n", encoding="utf-8")
    monkeypatch.setattr(routes, "_settings", isolated)
    monkeypatch.setattr(routes._connected_app, "settings", isolated)
    client = TestClient(app)
    headers = {"X-Admin-Token": "tools-admin"}

    response = client.post(
        "/api/tools/config",
        headers=headers,
        json={"disabled_tools": ["read_file", "search_repo"]},
    )

    assert response.status_code == 200
    tools = {tool["name"]: tool for tool in response.json()["tools"]}
    assert tools["read_file"]["enabled"] is False
    assert tools["search_repo"]["enabled"] is False
    assert tools["run_tests"]["enabled"] is True
    assert tools["run_tests"]["disableable"] is False
    assert tools["commit"]["enabled"] is True
    assert tools["commit"]["disableable"] is False
    saved_env = (tmp_path / ".env").read_text(encoding="utf-8")
    assert 'AEGIS_DISABLED_TOOLS="read_file,search_repo"' in saved_env

    locked = client.post(
        "/api/tools/config",
        headers=headers,
        json={"disabled_tools": ["run_tests"]},
    )
    assert locked.status_code == 400
    assert "run_tests" in locked.json()["detail"]

    locked_workflow = client.post(
        "/api/tools/config",
        headers=headers,
        json={"disabled_tools": ["commit"]},
    )
    assert locked_workflow.status_code == 400
    assert "commit" in locked_workflow.json()["detail"]
