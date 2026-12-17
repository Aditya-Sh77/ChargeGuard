from __future__ import annotations

import asyncio
import os

import uvicorn

from sim.api import create_app
from sim.fleet import ChargerFleet


async def run() -> None:
    fleet = ChargerFleet()
    fleet.start()
    config = uvicorn.Config(
        create_app(fleet),
        host=os.getenv("SIM_API_HOST", "127.0.0.1"),
        port=int(os.getenv("SIM_CONTROL_PORT", os.getenv("SIM_API_PORT", "8090"))),
        log_level="info",
    )
    try:
        await uvicorn.Server(config).serve()
    finally:
        await fleet.stop()


def main() -> None:
    asyncio.run(run())
