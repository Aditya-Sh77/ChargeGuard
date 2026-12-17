from __future__ import annotations

import asyncio
import os
import logging
import random
from typing import Any
from urllib.parse import urlparse

from websockets import Subprotocol
from websockets.asyncio.client import connect

from sim.charger import SimulatedCharger

LOGGER = logging.getLogger(__name__)


class ChargerFleet:
    def __init__(
        self,
        charger_count: int | None = None,
        csms_url: str | None = None,
        *,
        seed: int | None = None,
        current_limit_a: float | None = None,
    ) -> None:
        count = charger_count if charger_count is not None else int(os.getenv("SIM_CHARGERS", "5"))
        if count < 1:
            raise ValueError("charger_count must be at least one")
        self.csms_url = (csms_url or os.getenv("SIM_CSMS_URL") or "ws://127.0.0.1:9000").rstrip("/")
        self.current_limit_a = current_limit_a if current_limit_a is not None else float(os.getenv("SIM_CURRENT_LIMIT_A", "32"))
        self.heartbeat_interval = float(os.getenv("SIM_HEARTBEAT_SECONDS", "5"))
        self.meter_interval = float(os.getenv("SIM_METER_SECONDS", "2"))
        self.voltage_v = float(os.getenv("SIM_VOLTAGE_V", "230"))
        self.phases = int(os.getenv("SIM_PHASES", "1"))
        self.rng = random.Random(seed if seed is not None else int(os.getenv("SIM_SEED", "1")))
        self.ids = [f"CP-{index:02d}" for index in range(1, count + 1)]
        self.chargers: dict[str, SimulatedCharger] = {}
        self.tasks: list[asyncio.Task[None]] = []
        self.boot_overrides: dict[str, dict[str, str]] = {charger_id: {} for charger_id in self.ids}
        parsed = urlparse(self.csms_url)
        self.ws_scheme = parsed.scheme or "ws"
        self.ws_netloc = parsed.netloc
        self.ws_path = parsed.path.rstrip("/")

    def start(self) -> None:
        if self.tasks:
            return
        self.tasks = [asyncio.create_task(self._connect_loop(charger_id)) for charger_id in self.ids]

    async def stop(self) -> None:
        for task in self.tasks:
            task.cancel()
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks.clear()

    async def _connect_loop(self, charger_id: str) -> None:
        while True:
            try:
                url = f"{self.ws_scheme}://{self.ws_netloc}{self.ws_path}/{charger_id}"
                async with connect(url, subprotocols=[Subprotocol("ocpp1.6")], open_timeout=2) as connection:
                    charger = SimulatedCharger(
                        charger_id,
                        connection,
                        current_limit_a=self.current_limit_a,
                        vehicle_demand_a=20.0 + self.rng.random() * 12.0,
                        voltage_v=self.voltage_v,
                        phases=self.phases,
                        heartbeat_interval=self.heartbeat_interval,
                        meter_interval=self.meter_interval,
                    )
                    await charger.apply_boot_override(self.boot_overrides[charger_id])
                    self.chargers[charger_id] = charger
                    await charger.run()
            except asyncio.CancelledError:
                raise
            except Exception:
                LOGGER.exception("charger %s disconnected", charger_id)
                await asyncio.sleep(1)

    def state(self) -> dict[str, Any]:
        return {
            charger_id: self.chargers[charger_id].state() if charger_id in self.chargers else {
                "charger_id": charger_id,
                "online": False,
                "status": "Unavailable",
                "connector_state": "Unavailable",
                "current_limit_a": self.current_limit_a,
                "meter": {"energy_wh": 0, "power_w": 0, "current_a": 0, "voltage_v": self.voltage_v},
                "transaction_id": None,
                "fault": None,
            }
            for charger_id in self.ids
        }

    def get(self, charger_id: str) -> SimulatedCharger:
        charger = self.chargers.get(charger_id)
        if charger is None:
            raise KeyError(charger_id)
        return charger
