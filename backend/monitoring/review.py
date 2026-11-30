"""Human-approved application of verified repair patches."""

from __future__ import annotations

import base64
import os
import re
import subprocess
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse


class ReviewOperationError(ValueError):
    """A review action could not be applied safely."""


_RUN_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_BRANCH_RE = re.compile(r"^aegis-fix/[A-Za-z0-9._-]+$")


def review_branch(run_id: str) -> str:
    if not _RUN_ID_RE.fullmatch(run_id) or run_id in {".", ".."}:
        raise ReviewOperationError("Invalid run ID for a review branch.")
    branch = f"aegis-fix/{run_id}"
    if not _BRANCH_RE.fullmatch(branch):
        raise ReviewOperationError("Review branch must stay within aegis-fix/<run-id>.")
    return branch


def _git(repo: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=str(repo),
            capture_output=True,
            text=True,
            timeout=60,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ReviewOperationError("Git review operation timed out.") from exc


def validate_review_patch(patch: str, allowed_dirs: set[str]) -> list[str]:
    files: list[str] = []
    for line in patch.splitlines():
        if not line.startswith("+++ "):
            continue
        raw = line[4:].split("\t", 1)[0]
        if raw == "/dev/null" or not raw.startswith("b/"):
            raise ReviewOperationError("Patch contains an unsupported file operation.")
        rel = raw[2:]
        path = PurePosixPath(rel)
        if (
            not rel
            or "\\" in rel
            or path.is_absolute()
            or ".." in path.parts
            or ".git" in path.parts
            or not any(rel == root or rel.startswith(root.rstrip("/") + "/") for root in allowed_dirs)
        ):
            raise ReviewOperationError(f"Patch path is outside approved write scopes: {rel}")
        files.append(rel)

    unique_files = list(dict.fromkeys(files))
    if not unique_files:
        raise ReviewOperationError("Patch contains no supported file changes.")
    if len(unique_files) > 3:
        raise ReviewOperationError("Patch touches more than the 3-file review limit.")
    return unique_files


def _safe_git_message(result: subprocess.CompletedProcess[str], token: str | None) -> str:
    message = (result.stderr or result.stdout or "Git operation failed.").strip()
    if token:
        encoded = base64.b64encode(f"x-access-token:{token}".encode("utf-8")).decode("ascii")
        for secret in (token, f"x-access-token:{token}", encoded):
            message = message.replace(secret, "[redacted]")
    return message[:600]


def _push_env(token: str) -> dict[str, str]:
    env = os.environ.copy()
    encoded = base64.b64encode(f"x-access-token:{token}".encode("utf-8")).decode("ascii")
    env["GIT_CONFIG_COUNT"] = "1"
    env["GIT_CONFIG_KEY_0"] = "http.https://github.com/.extraheader"
    env["GIT_CONFIG_VALUE_0"] = f"AUTHORIZATION: basic {encoded}"
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def apply_review_patch(
    repo: Path,
    patch_path: Path,
    run_id: str,
    allowed_dirs: set[str],
    github_token: str | None = None,
    bundled_remote: Path | None = None,
) -> dict[str, str | bool]:
    """Apply a pending patch on a new scoped branch, committing only after review."""
    target = repo.resolve()
    patch_path = patch_path.resolve()
    branch = review_branch(run_id)

    root_result = _git(target, "rev-parse", "--show-toplevel")
    if root_result.returncode != 0:
        raise ReviewOperationError("Review target is not a Git repository; no changes were applied.")
    repo = Path(root_result.stdout.strip()).resolve()
    try:
        prefix = target.relative_to(repo).as_posix()
    except ValueError as exc:
        raise ReviewOperationError("Review target is outside its Git repository.") from exc
    if prefix == ".":
        prefix = ""
    if not patch_path.is_file():
        raise ReviewOperationError("The review patch is no longer available.")

    patch = patch_path.read_text(encoding="utf-8")
    files = validate_review_patch(patch, allowed_dirs)
    if any(not (target / rel).resolve().is_relative_to(target) for rel in files):
        raise ReviewOperationError("Patch contains a path outside the review repository.")

    current = _git(repo, "branch", "--show-current")
    if current.returncode != 0:
        raise ReviewOperationError("Could not determine the current repository branch.")
    base_branch = current.stdout.strip()
    if not base_branch:
        raise ReviewOperationError("Review must start from a named non-AegisOps base branch.")
    resuming_review_branch = base_branch == branch
    if base_branch.startswith("aegis-fix/") and not resuming_review_branch:
        raise ReviewOperationError("Review must start from a non-AegisOps base branch.")

    status = _git(repo, "status", "--porcelain", "--untracked-files=no")
    if status.returncode != 0:
        raise ReviewOperationError("Could not inspect the review target working tree.")
    if status.stdout.strip():
        raise ReviewOperationError("Review target has existing tracked changes; clean it before accepting.")

    branch_ref = _git(repo, "show-ref", "--verify", f"refs/heads/{branch}")
    if branch_ref.returncode == 0:
        subject = _git(repo, "log", "-1", "--format=%s", branch)
        expected = f"AegisOps review {run_id}"
        if subject.returncode != 0 or subject.stdout.strip() != expected:
            raise ReviewOperationError("The scoped review branch already exists with unexpected content.")
        if not resuming_review_branch:
            switched = _git(repo, "switch", branch)
            if switched.returncode != 0:
                raise ReviewOperationError("Could not resume the existing scoped review branch.")
    else:
        patch_prefix = [f"--directory={prefix}"] if prefix else []
        check = _git(repo, "apply", "--check", *patch_prefix, str(patch_path))
        if check.returncode != 0:
            raise ReviewOperationError(f"Patch no longer applies cleanly: {_safe_git_message(check, None)}")

        created = _git(repo, "switch", "-c", branch)
        if created.returncode != 0:
            raise ReviewOperationError(f"Could not create the scoped review branch: {_safe_git_message(created, None)}")

        applied = _git(repo, "apply", "--index", *patch_prefix, str(patch_path))
        if applied.returncode != 0:
            _git(repo, "switch", base_branch)
            raise ReviewOperationError(f"Patch application failed: {_safe_git_message(applied, None)}")

        committed = _git(repo, "-c", "user.name=AegisOps", "-c", "user.email=aegisops@local", "commit", "-m", f"AegisOps review {run_id}")
        if committed.returncode != 0:
            _git(repo, "switch", base_branch)
            raise ReviewOperationError(f"Could not commit the reviewed patch: {_safe_git_message(committed, None)}")

    commit = _git(repo, "rev-parse", "--short", "HEAD")
    if commit.returncode != 0:
        raise ReviewOperationError("Could not identify the reviewed commit.")

    remote = _git(repo, "remote", "get-url", "origin")
    remote_url = remote.stdout.strip() if remote.returncode == 0 else ""
    parsed_remote = urlparse(remote_url)
    pushed = False
    result_message = f"Committed {commit.stdout.strip()} on {branch}."

    is_github_https = (
        parsed_remote.scheme == "https"
        and (parsed_remote.hostname or "").lower() == "github.com"
        and not parsed_remote.username
        and not parsed_remote.password
    )
    local_remote = False
    if bundled_remote is not None and remote_url:
        remote_path = Path(remote_url)
        if not remote_path.is_absolute():
            remote_path = (repo / remote_path).resolve()
        local_remote = remote_path.resolve() == bundled_remote.resolve() and remote_path.exists()

    if is_github_https and github_token and any(char.isspace() or ord(char) < 33 for char in github_token):
        result_message += " GitHub push skipped because GITHUB_TOKEN contains invalid characters."
    elif is_github_https and github_token:
        pushed_result = _git(repo, "push", "origin", branch, env=_push_env(github_token))
        if pushed_result.returncode != 0:
            _git(repo, "switch", base_branch)
            raise ReviewOperationError(
                f"Local branch was committed, but GitHub push failed: {_safe_git_message(pushed_result, github_token)}"
            )
        pushed = True
        result_message += " Pushed the review branch to GitHub."
    elif local_remote:
        pushed_result = _git(repo, "push", "origin", branch)
        if pushed_result.returncode != 0:
            _git(repo, "switch", base_branch)
            raise ReviewOperationError(f"Local branch was committed, but bundled remote push failed: {_safe_git_message(pushed_result, None)}")
        pushed = True
        result_message += " Pushed the review branch to the bundled local remote."
    elif is_github_https:
        result_message += " GitHub push skipped because GITHUB_TOKEN is not configured."
    elif parsed_remote.username or parsed_remote.password:
        result_message += " Remote push skipped because origin contains URL credentials."
    elif remote_url:
        result_message += " Remote push skipped because origin is not a supported GitHub or bundled local remote."
    else:
        result_message += " No remote is configured; the branch is available locally."

    return {
        "branch": branch,
        "commit": commit.stdout.strip(),
        "base_branch": base_branch,
        "pushed": pushed,
        "message": result_message,
    }
