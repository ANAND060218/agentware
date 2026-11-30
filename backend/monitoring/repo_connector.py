"""Connected App Mode — Repo Connector (Step 2).

Security rules:
- Accepts ONLY public https://github.com/<owner>/<repo> (or bundled scenarios/demo_site).
- Rejects other hosts, ssh://, git@, file://, and credentials in URLs.
- Shallow clone (--depth 1), no submodules, rejects symlinks, enforces file-count & size caps.
- Polls `git ls-remote` for new SHAs without requiring a public webhook URL.
- Syncs new commits into an existing clone without touching the user's source tree.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

GITHUB_HTTPS_RE = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")
MAX_REPO_FILES = 500
MAX_REPO_BYTES = 20 * 1024 * 1024  # 20 MB

_GIT_ENV = {
    **os.environ,
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_ASKPASS": "echo",
    "GIT_CONFIG_NOSYSTEM": "1",
}


@dataclass
class ConnectResult:
    ok: bool
    source: str
    local_dir: Path | None = None
    sha: str = ""
    branch: str = ""
    error: str = ""
    stop_reason: str = ""


def validate_repo_source(source: str) -> tuple[bool, str]:
    """Validate that source is either the bundled demo_site or a public https://github.com/<owner>/<repo> URL."""
    s = source.strip()
    if not s:
        return False, "Empty repository source."

    # Allow bundled local demo_site (default zero-credential path)
    if s in {"scenarios/demo_site", "scenarios/sample_repo"}:
        return True, "local_demo"

    parsed = urlparse(s)
    if parsed.scheme != "https":
        return False, f"REJECTED: only https://github.com/<owner>/<repo> is allowed (got scheme '{parsed.scheme or 'none'}')."
    if parsed.username or parsed.password:
        return False, "REJECTED: credentials in URL are not allowed."
    if (parsed.hostname or "").lower() != "github.com":
        return False, f"REJECTED: only github.com is allowed (got '{parsed.hostname}')."
    if not GITHUB_HTTPS_RE.match(s):
        return False, "REJECTED: URL must match https://github.com/<owner>/<repo>."
    return True, "github_https"


def _enforce_tree_safety(root: Path, max_files: int = MAX_REPO_FILES, max_bytes: int = MAX_REPO_BYTES) -> None:
    """Reject symlinks and enforce file-count and total-size caps."""
    count = 0
    total = 0
    for p in root.rglob("*"):
        if ".git" in p.parts or "__pycache__" in p.parts:
            continue
        if p.is_symlink():
            raise ValueError(f"SECURITY BLOCKED: symlink detected in repo ({p.name})")
        if p.is_file():
            count += 1
            total += p.stat().st_size
            if count > max_files:
                raise ValueError(f"REPO_TOO_LARGE: exceeds {max_files} files")
            if total > max_bytes:
                raise ValueError(f"REPO_TOO_LARGE: exceeds {max_bytes // (1024*1024)} MB")


def _git_head(repo: Path) -> tuple[str, str]:
    try:
        sha = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=str(repo), text=True, timeout=15
        ).strip()
        branch = subprocess.check_output(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=str(repo), text=True, timeout=15
        ).strip()
        return sha, branch
    except Exception:
        return "", ""


def clone_or_copy_repo(source: str, dest: Path) -> ConnectResult:
    """Shallow-clone a public GitHub repo (or copy bundled demo_site) safely into dest."""
    import time
    ok, kind = validate_repo_source(source)
    if not ok:
        return ConnectResult(ok=False, source=source, error=kind, stop_reason="UNSUPPORTED_REPO")

    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
        # Wait for filesystem to sync
        time.sleep(0.5)
    dest.parent.mkdir(parents=True, exist_ok=True)

    try:
        if kind == "local_demo":
            src_path = Path(source).resolve()
            if not src_path.is_dir():
                return ConnectResult(ok=False, source=source, error=f"Missing local demo path: {src_path}", stop_reason="UNSUPPORTED_REPO")
            shutil.copytree(
                src_path,
                dest,
                symlinks=False,
                ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache", ".venv", "*.pyc"),
            )
            _enforce_tree_safety(dest)
            sha = f"local-{int(src_path.stat().st_mtime)}"
            return ConnectResult(ok=True, source=source, local_dir=dest, sha=sha, branch="local")

        # Public GitHub HTTPS shallow clone, no submodules, no prompts.
        proc = subprocess.run(
            [
                "git", "clone", "--depth", "1", "--single-branch", "--no-tags",
                "--no-recurse-submodules", source.strip(), str(dest),
            ],
            capture_output=True,
            text=True,
            timeout=300,
            env=_GIT_ENV,
        )
        if proc.returncode != 0:
            return ConnectResult(ok=False, source=source, error=(proc.stderr or proc.stdout).strip()[:600], stop_reason="UNSUPPORTED_REPO")
        _enforce_tree_safety(dest)
        sha, branch = _git_head(dest)
        return ConnectResult(ok=True, source=source, local_dir=dest, sha=sha, branch=branch)
    except Exception as exc:
        shutil.rmtree(dest, ignore_errors=True)
        return ConnectResult(ok=False, source=source, error=str(exc), stop_reason="UNSUPPORTED_REPO")


def sync_repo(source: str, dest: Path) -> ConnectResult:
    """Update an existing clone to the latest remote commit, or recopy a local demo.

    The working tree is never the user's source tree: GitHub clones are ours and
    local demo copies are isolated under the sandbox workspace.
    """
    ok, kind = validate_repo_source(source)
    if not ok:
        return ConnectResult(ok=False, source=source, error=kind, stop_reason="UNSUPPORTED_REPO")
    if not dest.exists():
        return clone_or_copy_repo(source, dest)

    try:
        if kind == "local_demo":
            src_path = Path(source).resolve()
            if not src_path.is_dir():
                return ConnectResult(ok=False, source=source, error=f"Missing local demo path: {src_path}", stop_reason="UNSUPPORTED_REPO")
            for item in src_path.iterdir():
                if item.name in {".git", "__pycache__", ".pytest_cache", ".venv"}:
                    continue
                target = dest / item.name
                if item.is_dir():
                    shutil.copytree(
                        item,
                        target,
                        dirs_exist_ok=True,
                        symlinks=False,
                        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.pyc"),
                    )
                else:
                    shutil.copy2(item, target)
            _enforce_tree_safety(dest)
            return ConnectResult(
                ok=True,
                source=source,
                local_dir=dest,
                sha=f"local-{int(src_path.stat().st_mtime)}",
                branch="local",
            )

        fetch = subprocess.run(
            ["git", "fetch", "--depth", "1", "origin"],
            cwd=str(dest),
            capture_output=True,
            text=True,
            timeout=120,
            env=_GIT_ENV,
        )
        if fetch.returncode != 0:
            return ConnectResult(ok=False, source=source, error=(fetch.stderr or fetch.stdout).strip()[:600], stop_reason="SYNC_FAILED")
        reset = subprocess.run(
            ["git", "reset", "--hard", "FETCH_HEAD"],
            cwd=str(dest),
            capture_output=True,
            text=True,
            timeout=60,
            env=_GIT_ENV,
        )
        if reset.returncode != 0:
            return ConnectResult(ok=False, source=source, error=(reset.stderr or reset.stdout).strip()[:600], stop_reason="SYNC_FAILED")
        # Remove untracked files from previous runs, but never touch .git.
        subprocess.run(
            ["git", "clean", "-fd"],
            cwd=str(dest),
            capture_output=True,
            text=True,
            timeout=60,
            env=_GIT_ENV,
        )
        _enforce_tree_safety(dest)
        sha, branch = _git_head(dest)
        return ConnectResult(ok=True, source=source, local_dir=dest, sha=sha, branch=branch)
    except Exception as exc:
        return ConnectResult(ok=False, source=source, error=str(exc), stop_reason="SYNC_FAILED")


def poll_remote_sha(source: str, branch: str = "HEAD") -> str:
    """Poll `git ls-remote` for a GitHub URL or mtime for the local demo."""
    ok, kind = validate_repo_source(source)
    if not ok:
        return ""
    if kind == "local_demo":
        p = Path(source)
        return f"local-{int(p.stat().st_mtime)}" if p.exists() else ""
    try:
        out = subprocess.check_output(
            ["git", "ls-remote", source.strip(), branch],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=20,
            env=_GIT_ENV,
        ).strip()
        return out.split()[0] if out else ""
    except Exception:
        return ""
