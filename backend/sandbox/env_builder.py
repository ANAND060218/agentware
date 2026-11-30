"""Connected App Mode — Environment Builder (Step 3).

Detects requirements.txt or pyproject.toml for Python projects and builds
an isolated Docker image (network allowed ONLY during build for PyPI).
Never executes untrusted repo code on the host.

The build context is streamed to `docker build -` as a tar, so it works even
when the backend itself runs inside a container (the Docker daemon does not
need to see the backend's filesystem paths).
"""

from __future__ import annotations

import io
import shutil
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path

from backend.monitoring.repo_profile import IGNORED_REPO_DIRS

_EXCLUDED_NAMES = {
    ".env",
    ".env.canary",
    ".env.local",
    ".env.production",
    ".git",
    ".github",
    ".Dockerfile.aegis",
    "Dockerfile",
}
_EXCLUDED_SUFFIXES = (".pyc", ".pyo")


@dataclass
class BuildResult:
    ok: bool
    image_tag: str = ""
    dep_file: str = ""
    error: str = ""
    stop_reason: str = ""


def detect_python_deps(repo_dir: Path) -> tuple[bool, str]:
    """Check for requirements.txt or pyproject.toml."""
    if (repo_dir / "requirements.txt").is_file():
        return True, "requirements.txt"
    if (repo_dir / "pyproject.toml").is_file():
        return True, "pyproject.toml"
    return False, ""


def auto_create_requirements_txt(repo_dir: Path) -> bool:
    """Auto-create a minimal requirements.txt for Python repos without one.
    
    This allows the GitHub Connected App flow to work with any Python repo,
    even if it doesn't have a requirements.txt. We detect common imports
    and create a minimal file.
    """
    import re
    
    # Common package mappings
    IMPORT_PATTERNS = {
        r"^import\s+fastapi|^from\s+fastapi": "fastapi",
        r"^import\s+flask|^from\s+flask": "flask",
        r"^import\s+django|^from\s+django": "django",
        r"^import\s+requests|^from\s+requests": "requests",
        r"^import\s+httpx|^from\s+httpx": "httpx",
        r"^import\s+pydantic|^from\s+pydantic": "pydantic",
        r"^import\s+sqlalchemy|^from\s+sqlalchemy": "sqlalchemy",
        r"^import\s+uvicorn|^from\s+uvicorn": "uvicorn",
        r"^import\s+pytest|^from\s+pytest": "pytest",
        r"^import\s+numpy|^from\s+numpy": "numpy",
        r"^import\s+pandas|^from\s+pandas": "pandas",
    }
    
    found_packages = set()
    
    # Scan Python files for imports
    for py_file in repo_dir.rglob("*.py"):
        if ".git" in py_file.parts or "__pycache__" in py_file.parts:
            continue
        try:
            content = py_file.read_text(encoding="utf-8", errors="ignore")
            for pattern, package in IMPORT_PATTERNS.items():
                if re.search(pattern, content, re.IGNORECASE | re.MULTILINE):
                    found_packages.add(package)
        except Exception:
            continue
    
    # Always include pytest for testing
    found_packages.add("pytest")
    found_packages.add("httpx")  # For FastAPI TestClient
    
    # Create requirements.txt
    if found_packages:
        req_file = repo_dir / "requirements.txt"
        req_file.write_text("\n".join(sorted(found_packages)) + "\n", encoding="utf-8")
        return True
    
    # Fallback: create a minimal requirements.txt
    req_file = repo_dir / "requirements.txt"
    req_file.write_text("pytest\nhttpx\n", encoding="utf-8")
    return True


def _dockerfile(dep_file: str) -> str:
    install = (
        "pip install --no-cache-dir -r requirements.txt"
        if dep_file == "requirements.txt"
        else "pip install --no-cache-dir ."
    )
    return (
        "FROM python:3.12-slim\n"
        "ENV PYTHONDONTWRITEBYTECODE=1\n"
        "ENV PYTHONUNBUFFERED=1\n"
        "ENV PYTHONPATH=/app:/app/src\n"
        "WORKDIR /app\n"
        "COPY . /app\n"
        f"RUN {install}\n"
        "RUN pip install --no-cache-dir pytest\n"
    )


def _build_context(repo_dir: Path, dep_file: str) -> bytes:
    """Create a filtered tar of the repo; secrets, VCS data and caches are excluded."""
    repo_dir = repo_dir.resolve()
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        dockerfile = _dockerfile(dep_file).encode("utf-8")
        info = tarfile.TarInfo(name="Dockerfile")
        info.size = len(dockerfile)
        info.mode = 0o644
        tar.addfile(info, io.BytesIO(dockerfile))

        for path in sorted(repo_dir.rglob("*")):
            rel = path.relative_to(repo_dir)
            if any(part in IGNORED_REPO_DIRS for part in rel.parts):
                continue
            if rel.name in _EXCLUDED_NAMES or rel.name.endswith(_EXCLUDED_SUFFIXES):
                continue
            if path.is_symlink():
                continue
            if path.is_dir():
                continue
            tar.add(path, arcname=rel.as_posix(), recursive=False)
    return buffer.getvalue()


def build_app_image(repo_dir: Path, image_tag: str = "aegis-connected-app:latest") -> BuildResult:
    """Build a Docker image for the connected Python repo, or return UNSUPPORTED_REPO."""
    supported, dep_file = detect_python_deps(repo_dir)
    if not supported:
        # Try to auto-create requirements.txt from imports
        if auto_create_requirements_txt(repo_dir):
            supported, dep_file = detect_python_deps(repo_dir)
            if supported:
                # Continue with the auto-created file
                pass
        
    if not supported:
        return BuildResult(
            ok=False,
            stop_reason="UNSUPPORTED_REPO",
            error="No requirements.txt or pyproject.toml found; only Python projects are supported.",
        )

    if not shutil.which("docker"):
        return BuildResult(
            ok=False,
            dep_file=dep_file,
            stop_reason="UNSUPPORTED_REPO",
            error="Docker CLI is not available; refusing to execute repository tests on the host.",
        )

    try:
        context = _build_context(repo_dir, dep_file)
        proc = subprocess.run(
            ["docker", "build", "-t", image_tag, "-"],
            input=context,
            capture_output=True,
            timeout=300,
        )
        if proc.returncode != 0:
            stderr = proc.stderr.decode("utf-8", errors="replace") if isinstance(proc.stderr, bytes) else str(proc.stderr)
            return BuildResult(
                ok=False,
                dep_file=dep_file,
                stop_reason="UNSUPPORTED_REPO",
                error=f"Docker build failed: {stderr[-600:]}",
            )
        return BuildResult(ok=True, image_tag=image_tag, dep_file=dep_file)
    except subprocess.TimeoutExpired:
        return BuildResult(
            ok=False,
            dep_file=dep_file,
            stop_reason="UNSUPPORTED_REPO",
            error="Docker build timed out after 300s.",
        )
    except Exception as exc:
        return BuildResult(ok=False, dep_file=dep_file, stop_reason="UNSUPPORTED_REPO", error=str(exc))
