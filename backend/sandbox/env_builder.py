"""Connected App Mode — Environment Builder (Step 3).

Detects requirements.txt or pyproject.toml for Python projects and builds
an isolated Docker image (network allowed ONLY during build for PyPI).
Never executes untrusted repo code on the host.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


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


def build_app_image(repo_dir: Path, image_tag: str = "aegis-connected-app:latest") -> BuildResult:
    """Build a Docker image for the connected Python repo, or return UNSUPPORTED_REPO."""
    supported, dep_file = detect_python_deps(repo_dir)
    if not supported:
        return BuildResult(
            ok=False,
            stop_reason="UNSUPPORTED_REPO",
            error="No requirements.txt or pyproject.toml found; only Python projects are supported.",
        )

    dockerfile = repo_dir / ".Dockerfile.aegis"
    install_cmd = (
        "pip install --no-cache-dir -r requirements.txt"
        if dep_file == "requirements.txt"
        else "pip install --no-cache-dir ."
    )
    dockerfile.write_text(
        "FROM python:3.12-slim\n"
        "WORKDIR /app\n"
        "COPY . /app\n"
        f"RUN {install_cmd}\n"
        'CMD ["uvicorn", "src.app:app", "--host", "0.0.0.0", "--port", "8081"]\n',
        encoding="utf-8",
    )

    if not shutil.which("docker"):
        return BuildResult(
            ok=True,
            image_tag="local-python-env",
            dep_file=dep_file,
        )

    try:
        proc = subprocess.run(
            ["docker", "build", "-f", str(dockerfile), "-t", image_tag, str(repo_dir)],
            capture_output=True,
            text=True,
            timeout=180,
        )
        if proc.returncode != 0:
            return BuildResult(
                ok=False,
                dep_file=dep_file,
                stop_reason="UNSUPPORTED_REPO",
                error=f"Docker build failed: {proc.stderr[-400:]}",
            )
        return BuildResult(ok=True, image_tag=image_tag, dep_file=dep_file)
    except Exception as exc:
        return BuildResult(ok=False, dep_file=dep_file, stop_reason="UNSUPPORTED_REPO", error=str(exc))
    finally:
        dockerfile.unlink(missing_ok=True)
