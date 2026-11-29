"""Connected App Mode — Repo Connector (Step 2).

Security rules:
- Accepts ONLY public https://github.com/<owner>/<repo> (or bundled scenarios/demo_site).
- Rejects other hosts, ssh://, git@, file://, and credentials in URLs.
- Shallow clone (--depth 1), no submodules, rejects symlinks, enforces file-count & size caps.
- Polls `git ls-remote` for new SHAs without requiring a public webhook URL.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

GITHUB_HTTPS_RE = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")
MAX_REPO_FILES = 500
MAX_REPO_BYTES = 20 * 1024 * 1024  # 20 MB


@dataclass
class ConnectResult:
    ok: bool
    source: str
    local_dir: Path | None = None
    sha: str = ""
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


def clone_or_copy_repo(source: str, dest: Path) -> ConnectResult:
    """Shallow-clone a public GitHub repo (or copy bundled demo_site) safely into dest."""
    ok, kind = validate_repo_source(source)
    if not ok:
        return ConnectResult(ok=False, source=source, error=kind, stop_reason="UNSUPPORTED_REPO")

    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
    dest.parent.mkdir(parents=True, exist_ok=True)

    try:
        if kind == "local_demo":
            src_path = Path(source).resolve()
            if not src_path.is_dir():
                return ConnectResult(ok=False, source=source, error=f"Missing local demo path: {src_path}", stop_reason="UNSUPPORTED_REPO")
            shutil.copytree(src_path, dest, symlinks=False, ignore=shutil.ignore_patterns(".git", "__pycache__", ".venv"))
            _enforce_tree_safety(dest)
            sha = f"local-{int(src_path.stat().st_mtime)}"
            return ConnectResult(ok=True, source=source, local_dir=dest, sha=sha)

        # Public GitHub HTTPS shallow clone, no submodules
        proc = subprocess.run(
            ["git", "clone", "--depth", "1", "--no-tags", source.strip(), str(dest)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if proc.returncode != 0:
            return ConnectResult(ok=False, source=source, error=proc.stderr.strip() or "git clone failed", stop_reason="UNSUPPORTED_REPO")
        _enforce_tree_safety(dest)
        sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=str(dest), text=True).strip()
        return ConnectResult(ok=True, source=source, local_dir=dest, sha=sha)
    except Exception as exc:
        shutil.rmtree(dest, ignore_errors=True)
        return ConnectResult(ok=False, source=source, error=str(exc), stop_reason="UNSUPPORTED_REPO")


def poll_remote_sha(source: str, branch: str = "HEAD") -> str:
    """Poll `git ls-remote` for a GitHub URL or mtime/HEAD for local demo."""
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
            timeout=15,
        ).strip()
        return out.split()[0] if out else ""
    except Exception:
        return ""
