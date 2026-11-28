"""AegisOps monitoring — watcher, event bus, SSE, RunController.

Log watcher: detects >= N errors in M seconds, creates incidents.
PR/CI trigger: simulated webhook for pull-request / CI-failed events.
RunController: per-run controller with cancelled flag and kill switch.
Event bus: internal pub/sub for SSE streaming to Mission Control UI.
"""
