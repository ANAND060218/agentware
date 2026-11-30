import asyncio
import shutil
from pathlib import Path

from backend.sandbox.runner import SandboxRunner

ROOT = Path("/sandbox")


async def main() -> None:
    ws = ROOT / "probe" / "repo"
    if ws.exists():
        shutil.rmtree(ws)
    shutil.copytree("/app/scenarios/demo_site", ws)
    runner = SandboxRunner(
        mode="docker",
        image="agentware-aegisops",
        volume="aegis-sandbox",
        volume_root=ROOT,
    )
    print("docker_available", await runner.docker_available_async())
    res = await runner.run_tests_async(ws, run_id="probe1", test_path="tests/", timeout=90)
    print("success", res.success, "strength", res.sandbox_strength)
    print("STDOUT", (res.stdout or "")[-800:])
    print("STDERR", (res.stderr or "")[-800:])


asyncio.run(main())
