from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx2
import pytest
from websockets.asyncio.server import serve

from csms.server import CsmsService
from sim.api import create_app as create_sim_app
from sim.fleet import ChargerFleet


@pytest.mark.unit
def test_fleet_defaults_to_five_chargers() -> None:
    fleet = ChargerFleet(seed=1, current_limit_a=32)
    assert fleet.ids == ["CP-01", "CP-02", "CP-03", "CP-04", "CP-05"]


@pytest.mark.integration
def test_ocpp_fleet_fault_meter_and_command_round_trip() -> None:
    asyncio.run(_integration_flow())


async def _integration_flow() -> None:
    csms = CsmsService()
    async with serve(
        csms.handle_connection,
        "127.0.0.1",
        0,
        subprotocols=["ocpp1.6"],
    ) as websocket_server:
        assert websocket_server.sockets
        port = websocket_server.sockets[0].getsockname()[1]
        fleet = ChargerFleet(charger_count=1, csms_url=f"ws://127.0.0.1:{port}", seed=3)
        fleet.heartbeat_interval = 0.1
        fleet.meter_interval = 0.05
        fleet.start()
        csms_client: httpx2.AsyncClient | None = None
        sim_client: httpx2.AsyncClient | None = None
        try:
            csms_client = httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=csms.app),
                base_url="http://csms.test",
            )
            sim_client = httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=create_sim_app(fleet)),
                base_url="http://sim.test",
            )
            await wait_for(lambda: "CP-01" in csms.store.chargers and csms.store.chargers["CP-01"]["online"])
            assert csms.store.chargers["CP-01"]["boot"]["model"] == "SimulatedOCPP16"

            started = await csms_client.post(
                "/chargers/CP-01/commands/remote_start",
                json={"connector_id": 1, "id_tag": "TEST-1"},
            )
            assert started.status_code == 200, started.text
            await wait_for(lambda: csms.store.chargers["CP-01"].get("transaction_id") is not None)
            await wait_for(lambda: csms.store.chargers["CP-01"]["meter"]["power_w"] > 0)

            profiled = await csms_client.post(
                "/chargers/CP-01/commands/set_charging_profile",
                json={"limit_a": 10, "duration_min": 10},
            )
            assert profiled.status_code == 200, profiled.text
            await wait_for(lambda: csms.store.chargers["CP-01"]["current_limit_a"] == 10)
            assert fleet.get("CP-01").current_a <= 10

            fault_text = "Custom vendor fault: service interruption"
            faulted = await sim_client.post(
                "/faults",
                json={
                    "charger_id": "CP-01",
                    "error_code": "OverCurrentFailure",
                    "info": fault_text,
                    "vendor_id": "ExampleVendor",
                    "vendor_error_code": "CUSTOM-42",
                },
            )
            assert faulted.status_code == 200, faulted.text
            await wait_for(lambda: csms.store.chargers["CP-01"].get("fault") is not None)
            assert csms.store.chargers["CP-01"]["fault"]["info"] == fault_text
            faults = await csms_client.get("/chargers/CP-01/faults?limit=10")
            assert faults.status_code == 200
            assert faults.json()[-1]["vendor_error_code"] == "CUSTOM-42"

            stopped = await csms_client.post(
                "/chargers/CP-01/commands/remote_stop",
                json={"transaction_id": csms.store.chargers["CP-01"]["transaction_id"]},
            )
            assert stopped.status_code == 200, stopped.text
            await wait_for(lambda: csms.store.chargers["CP-01"].get("transaction_id") is None)

            reset = await csms_client.post(
                "/chargers/CP-01/commands/reset", json={"type": "soft"}
            )
            assert reset.status_code == 200, reset.text
            firmware = await csms_client.post(
                "/chargers/CP-01/commands/update_firmware",
                json={"url": "https://example.invalid/firmware.bin"},
            )
            assert firmware.status_code == 200, firmware.text

            transfer = await sim_client.post(
                "/data_transfer",
                json={"charger_id": "CP-01", "vendor_id": "ExampleVendor", "message_id": "diag", "data": "arbitrary text"},
            )
            assert transfer.status_code == 200, transfer.text
            assert csms.store.chargers["CP-01"]["last_data_transfer"]["data"] == "arbitrary text"
            assert csms.store.raw_copies["CP-01"]

            long_fault_text = "x" * 120
            oversized_fault = await sim_client.post(
                "/faults",
                json={"charger_id": "CP-01", "error_code": "OtherError", "info": long_fault_text},
            )
            assert oversized_fault.status_code == 200
            await wait_for(lambda: csms.store.rejected_count == 1)
            assert long_fault_text in csms.store.raw_copies["CP-01"][-1]["frame"]

            override = await sim_client.post(
                "/boot_override",
                json={"charger_id": "CP-01", "vendor": "FixtureVendor", "model": "FixtureModel"},
            )
            assert override.status_code == 200
            assert fleet.boot_overrides["CP-01"]["model"] == "FixtureModel"

            fixture = await sim_client.post("/fixture/idle")
            assert fixture.status_code == 200, fixture.text
            assert fixture.json()["chargers"]["CP-01"]["connector_state"] == "Available"
            state = await sim_client.get("/state")
            assert state.status_code == 200
            assert state.json()["CP-01"]["current_limit_a"] == 32

            flood = await sim_client.post(
                "/flood", json={"charger_id": "CP-01", "kind": "Faulted", "count": 2, "per_second": 100}
            )
            assert flood.status_code == 200
            assert flood.json()["sent"] == 2

            raw = await sim_client.post("/raw", json={"charger_id": "CP-01", "frame": "not-json"})
            assert raw.status_code == 200
            await wait_for(lambda: csms.store.rejected_count == 2)
            assert any(
                item["frame"] == "not-json"
                for item in csms.store.raw_copies["CP-01"]
            )
        finally:
            if sim_client is not None:
                await sim_client.aclose()
            if csms_client is not None:
                await csms_client.aclose()
            await fleet.stop()


async def wait_for(predicate: Any, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            pytest.fail("condition did not become true before timeout")
        await asyncio.sleep(0.01)
