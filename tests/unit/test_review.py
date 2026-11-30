import subprocess

import pytest
from fastapi.testclient import TestClient

from backend.api import routes
from backend.main import app
from backend.monitoring.controller import RunController
from backend.monitoring.review import (
    ReviewOperationError,
    _safe_git_message,
    apply_review_patch,
    review_branch,
    validate_review_patch,
)
from backend.policy import PolicyDecision, PolicyFirewall


PATCH = """diff --git a/src/app.py b/src/app.py
--- a/src/app.py
+++ b/src/app.py
@@ -1 +1 @@
-before = True
+after = True
"""


def _git(repo, *args):
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True)


def _repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("before = True\n", encoding="utf-8")
    _git(repo, "add", "src/app.py")
    _git(repo, "commit", "-m", "baseline")
    patch_path = tmp_path / "fix.patch"
    patch_path.write_text(PATCH, encoding="utf-8")
    return repo, patch_path


def test_review_patch_is_committed_only_on_scoped_branch_and_is_idempotent(tmp_path):
    repo, patch_path = _repo(tmp_path)

    first = apply_review_patch(repo, patch_path, "run_123", {"src"})
    assert first["branch"] == "aegis-fix/run_123"
    assert first["pushed"] is False
    assert subprocess.run(["git", "branch", "--show-current"], cwd=repo, capture_output=True, text=True).stdout.strip() == "aegis-fix/run_123"
    assert subprocess.run(["git", "show", "HEAD:src/app.py"], cwd=repo, capture_output=True, text=True).stdout == "after = True\n"

    second = apply_review_patch(repo, patch_path, "run_123", {"src"})
    assert second["commit"] == first["commit"]
    assert subprocess.run(["git", "rev-list", "--count", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip() == "2"


def test_accept_pushes_only_the_scoped_branch_to_the_bundled_remote(tmp_path):
    repo, patch_path = _repo(tmp_path)
    bundled_remote = tmp_path / "scenarios" / "demo_remote"
    bundled_remote.parent.mkdir()
    subprocess.run(["git", "init", "--bare", "-b", "main", str(bundled_remote)], check=True, capture_output=True, text=True)
    _git(repo, "remote", "add", "origin", str(bundled_remote))
    _git(repo, "push", "-u", "origin", "main")

    result = apply_review_patch(repo, patch_path, "run_push", {"src"}, bundled_remote=bundled_remote)
    remote_branch = subprocess.run(
        ["git", "--git-dir", str(bundled_remote), "show-ref", "--verify", "refs/heads/aegis-fix/run_push"],
        capture_output=True,
        text=True,
    )

    assert result["pushed"] is True
    assert remote_branch.returncode == 0
    assert "main" not in str(result["branch"])


def test_review_patch_rejects_out_of_scope_and_dirty_targets(tmp_path):
    with pytest.raises(ReviewOperationError, match="outside approved"):
        validate_review_patch(PATCH.replace("src/app.py", "tests/test_app.py"), {"src"})

    repo, patch_path = _repo(tmp_path)
    (repo / "src" / "app.py").write_text("local edit\n", encoding="utf-8")
    with pytest.raises(ReviewOperationError, match="existing tracked changes"):
        apply_review_patch(repo, patch_path, "run_123", {"src"})


def test_review_branch_and_push_policy_block_unscoped_branches():
    assert review_branch("run_abc") == "aegis-fix/run_abc"
    with pytest.raises(ReviewOperationError):
        review_branch("../main")

    firewall = PolicyFirewall()
    assert firewall.evaluate("push_branch", {"branch_name": "main"}).decision == PolicyDecision.BLOCK
    assert firewall.evaluate("push_branch", {"branch_name": "aegis-fix/run_abc"}).decision == PolicyDecision.NEEDS_APPROVAL


def test_git_errors_redact_github_token():
    result = subprocess.CompletedProcess(["git"], 1, "", "remote rejected: secret-token-value")
    assert "secret-token-value" not in _safe_git_message(result, "secret-token-value")


def _pending_run(tmp_path, controller, run_id="run_review"):
    repo, patch_path = _repo(tmp_path)
    managed = controller.register_run(run_id=run_id, scenario="test", mode="REPLAY")
    managed.status = "FIXED"
    managed.stop_reason = "FIXED"
    managed.review_status = "PENDING"
    managed.review_branch = review_branch(run_id)
    managed.review_patch_path = patch_path
    managed.review_target = repo
    managed.review_allowed_dirs = {"src"}
    return managed, repo, patch_path


def test_review_api_rejects_with_reason_and_is_idempotent(tmp_path, monkeypatch):
    controller = RunController(tmp_path / "traces")
    monkeypatch.setattr(routes, "controller", controller)
    managed, repo, patch_path = _pending_run(tmp_path, controller)
    client = TestClient(app)
    headers = {"X-Admin-Token": routes._settings.admin_token}

    missing_reason = client.post(f"/api/runs/{managed.run_id}/review", headers=headers, json={"action": "reject"})
    assert missing_reason.status_code == 422

    first = client.post(
        f"/api/runs/{managed.run_id}/review",
        headers=headers,
        json={"action": "reject", "reason": "Not safe for this release"},
    )
    second = client.post(
        f"/api/runs/{managed.run_id}/review",
        headers=headers,
        json={"action": "reject", "reason": "Not safe for this release"},
    )
    assert first.status_code == second.status_code == 200
    assert first.json()["status"] == "REJECTED"
    assert managed.status == "REJECTED"
    assert not patch_path.exists()
    assert (repo / "src" / "app.py").read_text(encoding="utf-8") == "before = True\n"
    assert sum(event["type"] == "review_decision" for event in managed.audit.read_events()) == 1
    assert client.post(
        f"/api/runs/{managed.run_id}/review",
        headers=headers,
        json={"action": "accept"},
    ).status_code == 409


def test_review_api_requires_admin_token_and_fixed_pending_state(tmp_path, monkeypatch):
    controller = RunController(tmp_path / "traces")
    monkeypatch.setattr(routes, "controller", controller)
    managed, _, _ = _pending_run(tmp_path, controller)
    client = TestClient(app)

    assert client.post(
        f"/api/runs/{managed.run_id}/review",
        json={"action": "accept"},
    ).status_code == 401

    managed.status = "ESCALATED"
    response = client.post(
        f"/api/runs/{managed.run_id}/review",
        headers={"X-Admin-Token": routes._settings.admin_token},
        json={"action": "accept"},
    )
    assert response.status_code == 409


def test_review_api_accepts_once_and_never_returns_or_audits_github_token(tmp_path, monkeypatch):
    controller = RunController(tmp_path / "traces")
    monkeypatch.setattr(routes, "controller", controller)
    managed, _, _ = _pending_run(tmp_path, controller, "run_accept")
    token = "github-secret-review-token"
    monkeypatch.setenv("GITHUB_TOKEN", token)
    calls = []

    def fake_apply(repo, patch_path, run_id, allowed_dirs, github_token, bundled_remote):
        calls.append(github_token)
        return {
            "branch": f"aegis-fix/{run_id}",
            "commit": "abc1234",
            "base_branch": "main",
            "pushed": False,
            "message": "Committed locally.",
        }

    monkeypatch.setattr(routes, "apply_review_patch", fake_apply)
    client = TestClient(app)
    headers = {"X-Admin-Token": routes._settings.admin_token}
    first = client.post(f"/api/runs/{managed.run_id}/review", headers=headers, json={"action": "accept"})
    second = client.post(f"/api/runs/{managed.run_id}/review", headers=headers, json={"action": "accept"})

    assert first.status_code == second.status_code == 200
    assert first.json()["status"] == "ACCEPTED"
    assert calls == [token]
    audit_text = managed.audit.jsonl_path.read_text(encoding="utf-8")
    assert token not in first.text
    assert token not in audit_text
    assert "main" not in first.json()["branch"]


def test_demo_app_restarts_only_after_an_explicit_accept(tmp_path, monkeypatch):
    controller = RunController(tmp_path / "traces")
    monkeypatch.setattr(routes, "controller", controller)
    managed, repo, _ = _pending_run(tmp_path, controller, "run_demo")
    calls = {"restart": 0, "trigger": 0}

    class FakeDemoManager:
        live_dir = repo

        async def restart(self):
            calls["restart"] += 1
            return True

        async def trigger_bad_request(self, count):
            calls["trigger"] += count
            return [200] * count

    monkeypatch.setattr(routes, "_demo_app_manager", FakeDemoManager())
    monkeypatch.setattr(
        routes,
        "apply_review_patch",
        lambda *args, **kwargs: {
            "branch": "aegis-fix/run_demo",
            "commit": "abc1234",
            "base_branch": "main",
            "pushed": False,
            "message": "Committed locally.",
        },
    )
    assert calls == {"restart": 0, "trigger": 0}

    response = TestClient(app).post(
        f"/api/runs/{managed.run_id}/review",
        headers={"X-Admin-Token": routes._settings.admin_token},
        json={"action": "accept"},
    )

    assert response.status_code == 200
    assert calls == {"restart": 1, "trigger": 1}
    assert "HTTP 200" in response.json()["result"]
