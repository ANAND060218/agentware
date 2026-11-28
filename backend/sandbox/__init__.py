"""AegisOps sandbox — Docker and subprocess runners.

Docker: --network none, read-only root, tmpfs workdir, CPU/mem/pids limits,
        timeout, label aegis.run=<id>.
Subprocess fallback: rlimits, flagged WEAK in UI.
"""
