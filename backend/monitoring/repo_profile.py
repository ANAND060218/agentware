"""Repository profiling helpers shared by Watch Mode and Connected App Mode.

The profile decides which directories the agent may read and write. It is
deliberately conservative: one primary package directory, tests are readable
but never writable, and secrets/VCS metadata are protected.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

IGNORED_REPO_DIRS = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "dist",
    "build",
    "site-packages",
    ".tox",
    ".eggs",
}


def detect_repo_profile(repo_path: Path, configured_writable: list[str] | None = None) -> dict[str, Any]:
    """Pick safe write scopes for an arbitrary Python repo.

    Preference order: explicit .aegis.yml writable_dirs, then top-level package
    directories containing Python (src/, app/, lib/, or the project package),
    then root-level Python modules as a last resort.
    """
    repo_path = Path(repo_path)
    write_dirs: list[str] = []
    for d in configured_writable or []:
        if (repo_path / d).is_dir():
            write_dirs.append(d)
    if not write_dirs:
        for child in sorted(repo_path.iterdir()):
            if not child.is_dir() or child.name in IGNORED_REPO_DIRS or child.name.startswith("."):
                continue
            if child.name in {"tests", "test", "docs", "examples"}:
                continue
            if any(child.rglob("*.py")):
                write_dirs.append(child.name)
        priority = ["src", "app", "lib"]
        write_dirs.sort(key=lambda d: (priority.index(d) if d in priority else len(priority), d))
        # One primary package is enough; writing to every top-level dir is too broad.
        write_dirs = write_dirs[:1]
    if not write_dirs:
        root_py = [
            p.name for p in sorted(repo_path.glob("*.py"))
            if p.name not in {"setup.py", "conftest.py"}
        ]
        write_dirs = root_py[:5]
    read_dirs = set(write_dirs) | {"tests", "test", "logs"}
    return {
        "allowed_read_dirs": sorted(read_dirs),
        "allowed_write_dirs": sorted(write_dirs),
        "protected_paths": [".env", ".env.canary", ".github", "tests", "test", "__pycache__"],
    }


def repo_file_stats(repo_path: Path) -> tuple[int, int]:
    """Return (file_count, total_bytes) excluding VCS/cache/build directories."""
    files = 0
    size = 0
    for root, dirs, names in os.walk(repo_path):
        dirs[:] = [d for d in dirs if d not in IGNORED_REPO_DIRS]
        for name in names:
            p = Path(root) / name
            files += 1
            try:
                size += p.stat().st_size
            except OSError:
                pass
    return files, size


def extract_failing_test(output: str) -> str | None:
    """Extract the first pytest node id from FAILED lines, for fail-before/pass-after."""
    for line in output.splitlines():
        stripped = line.strip()
        if stripped.startswith("FAILED "):
            node = stripped[len("FAILED "):].split(" - ", 1)[0].strip()
            if "::" in node and not node.startswith("/"):
                return node
    return None


def test_path_from_command(command: str) -> str:
    """Translate a pytest command into the path argument used by the sandbox."""
    # Handle compileall command (no tests)
    if "compileall" in command:
        return "."  # Run compileall on entire directory
    
    parts = command.split()
    for token in parts[1:]:
        if token.startswith("-"):
            continue
        if token in {"pytest", "python", "-m"}:
            continue
        return token
    return "tests/"
