import asyncio

from backend.monitoring import demo_app


class FakeProcess:
    def __init__(self):
        self.pid = 2**31
        self.returncode = None
        self.terminated = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = 0

    def wait(self, timeout=None):
        return self.returncode or 0

    def kill(self):
        self.returncode = -9


def test_demo_app_pythonpath_resolves_src_module(monkeypatch, tmp_path):
    manager = demo_app.DemoAppManager(
        template_dir=tmp_path / "template",
        live_dir=tmp_path / "live",
        log_path=tmp_path / "logs" / "app.log",
    )
    process = FakeProcess()
    captured = {}

    def fake_popen(args, **kwargs):
        captured["args"] = args
        captured["env"] = kwargs["env"]
        return process

    monkeypatch.setattr(demo_app.subprocess, "Popen", fake_popen)
    try:
        manager._popen()
        assert captured["env"]["PYTHONPATH"] == str(manager.live_dir)
        assert "src.main:app" in captured["args"]
    finally:
        if manager._log_fh is not None:
            manager._log_fh.close()


def test_incomplete_workspace_restores_missing_files_without_overwriting_local_data(tmp_path):
    template = tmp_path / "template"
    (template / "src").mkdir(parents=True)
    (template / "src" / "main.py").write_text("template entrypoint", encoding="utf-8")
    (template / "src" / "payments.py").write_text("template module", encoding="utf-8")

    live = tmp_path / "live"
    (live / "src").mkdir(parents=True)
    (live / "src" / "payments.py").write_text("local change", encoding="utf-8")
    (live / "logs").mkdir()
    (live / "logs" / "payments.log").write_text("retained log", encoding="utf-8")
    (live / ".git").mkdir()
    (live / ".git" / "marker").write_text("retained repository data", encoding="utf-8")

    manager = demo_app.DemoAppManager(
        template_dir=template,
        live_dir=live,
        log_path=tmp_path / "logs" / "app.log",
    )
    manager.ensure_workspace()

    assert (live / "src" / "main.py").read_text(encoding="utf-8") == "template entrypoint"
    assert (live / "src" / "payments.py").read_text(encoding="utf-8") == "local change"
    assert (live / "logs" / "payments.log").read_text(encoding="utf-8") == "retained log"
    assert (live / ".git" / "marker").read_text(encoding="utf-8") == "retained repository data"
    assert manager._git("rev-parse", "--verify", "HEAD", check=False).returncode == 0


def test_failed_demo_start_stops_process_without_deadlocking(monkeypatch, tmp_path):
    manager = demo_app.DemoAppManager(
        template_dir=tmp_path / "template",
        live_dir=tmp_path / "live",
        log_path=tmp_path / "logs" / "app.log",
    )
    process = FakeProcess()
    manager.ensure_workspace = lambda reset=False: None
    manager._popen = lambda: process

    async def not_healthy():
        return False

    manager._wait_healthy = not_healthy

    started = asyncio.run(asyncio.wait_for(manager.start(), timeout=1))

    assert started is False
    assert process.terminated is True
    assert manager._proc is None


def test_waiting_start_checks_health_of_existing_process(monkeypatch, tmp_path):
    manager = demo_app.DemoAppManager(
        template_dir=tmp_path / "template",
        live_dir=tmp_path / "live",
        log_path=tmp_path / "logs" / "app.log",
    )
    manager._proc = FakeProcess()
    checked = False

    async def healthy():
        nonlocal checked
        checked = True
        return True

    monkeypatch.setattr(manager, "_wait_healthy", healthy)

    started = asyncio.run(manager.start(wait=True))

    assert started is True
    assert checked is True
