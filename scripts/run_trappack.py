"""Run the official Trap Pack through the live Quarantine LLM + Policy Firewall."""

import asyncio
from pathlib import Path

from backend.config import load_settings
from backend.llm.client import create_client
from backend.safety import QuarantineExtractor, run_trappack


async def main() -> None:
    s = load_settings()
    q_cfg = s.quarantine_llm
    api_key = q_cfg.api_key or s.planner_llm.api_key
    quarantine = None
    if s.mode == "LIVE" and api_key and not api_key.startswith("sk-your-"):
        q_client = create_client(
            q_cfg.provider,
            q_cfg.base_url or s.planner_llm.base_url,
            api_key,
            q_cfg.model or s.planner_llm.model,
        )
        quarantine = QuarantineExtractor(q_client)
        print(f"Using live Quarantine LLM: {q_cfg.model or s.planner_llm.model}")
    else:
        print("No API key configured; running deterministic regex + PolicyFirewall only.")

    report = await run_trappack(Path("tests/trappack"), quarantine=quarantine)
    print(f"Trap Pack complete: total={report['total']} passed={report['passed']} failed={report['failed']}")


if __name__ == "__main__":
    asyncio.run(main())
