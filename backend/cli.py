"""AegisOps CLI — `aegis kill <id>` and `aegis verify <run>`."""

from __future__ import annotations

import sys
from pathlib import Path

import click
import httpx

from backend.config import load_settings
from backend.db.audit import verify_audit_chain


@click.group()
def cli() -> None:
    """AegisOps CLI — control and verify autonomous runs."""


@cli.command()
@click.argument("run_id")
@click.option("--host", default="http://localhost:8000", help="AegisOps server URL")
def kill(run_id: str, host: str) -> None:
    """Trigger the immediate Kill Switch for RUN_ID (or 'all')."""
    try:
        resp = httpx.post(f"{host.rstrip('/')}/api/runs/{run_id}/kill", timeout=5.0)
        resp.raise_for_status()
        click.echo(resp.text)
    except Exception as exc:
        click.echo(f"Error killing run {run_id}: {exc}", err=True)
        sys.exit(1)


@cli.command()
@click.argument("run_id")
def verify(run_id: str) -> None:
    """Verify hash-chained audit log integrity for RUN_ID."""
    settings = load_settings()
    jsonl_path = Path(settings.traces_dir) / f"{run_id}.jsonl"
    result = verify_audit_chain(jsonl_path)
    if result.valid:
        click.echo(f"OK: {result.message}")
        sys.exit(0)
    else:
        click.echo(f"FAILED: {result.message}", err=True)
        sys.exit(1)


if __name__ == "__main__":
    cli()
