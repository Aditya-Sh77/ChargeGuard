from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from sim.charger import SimulatedCharger
from sim.fleet import ChargerFleet


class FaultRequest(BaseModel):
    charger_id: str
    error_code: str
    info: str
    vendor_id: str = "ChargeGuard"
    vendor_error_code: str = ""


class DataTransferRequest(BaseModel):
    charger_id: str
    vendor_id: str
    message_id: str | None = None
    data: str | None = None


class BootOverrideRequest(BaseModel):
    charger_id: str
    vendor: str | None = None
    model: str | None = None
    firmware_version: str | None = None


class FloodRequest(BaseModel):
    charger_id: str
    kind: str = "Faulted"
    count: int
    per_second: float = 1.0


class RawRequest(BaseModel):
    charger_id: str
    frame: str


def create_app(fleet: ChargerFleet | None = None) -> FastAPI:
    charger_fleet = fleet or ChargerFleet()
    app = FastAPI(title="ChargeGuard simulator control API", docs_url=None, redoc_url=None)
    app.state.fleet = charger_fleet

    def charger(charger_id: str) -> SimulatedCharger:
        try:
            return charger_fleet.get(charger_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="charger is not connected") from exc

    @app.post("/fixture/{name}")
    async def load_fixture(name: str) -> dict[str, Any]:
        fixture_name = name.removesuffix(".yaml")
        if not fixture_name or Path(fixture_name).name != fixture_name:
            raise HTTPException(status_code=404, detail="fixture not found")
        fixture_path = Path(__file__).parent / "fixtures" / f"{fixture_name}.yaml"
        if not fixture_path.is_file():
            raise HTTPException(status_code=404, detail="fixture not found")
        fixture = yaml.safe_load(fixture_path.read_text(encoding="utf-8")) or {}
        per_charger = fixture.get("chargers", {})
        defaults = {key: value for key, value in fixture.items() if key != "chargers"}
        outcomes = {}
        for charger_id in charger_fleet.ids:
            instance = charger(charger_id)
            config = {**defaults, **per_charger.get(charger_id, {})}
            await instance.apply_fixture(config)
            outcomes[charger_id] = instance.state()
        return {"fixture": fixture_name, "chargers": outcomes}

    @app.post("/faults")
    async def raise_fault(request: FaultRequest) -> dict[str, Any]:
        instance = charger(request.charger_id)
        await instance.raise_fault(
            request.error_code,
            request.info,
            request.vendor_id,
            request.vendor_error_code,
        )
        return {"ok": True, "charger": instance.state()}

    @app.post("/data_transfer")
    async def data_transfer(request: DataTransferRequest) -> dict[str, Any]:
        result = await charger(request.charger_id).send_data_transfer(
            request.vendor_id, request.message_id, request.data
        )
        return {"ok": True, "reply": result.__dict__ if result else None}

    @app.post("/boot_override")
    async def boot_override(request: BootOverrideRequest) -> dict[str, Any]:
        if request.charger_id not in charger_fleet.ids:
            raise HTTPException(status_code=404, detail="charger not found")
        values = {
            key: value
            for key, value in {
                "vendor": request.vendor,
                "model": request.model,
                "firmware_version": request.firmware_version,
            }.items()
            if value is not None
        }
        charger_fleet.boot_overrides[request.charger_id].update(values)
        return {"ok": True, "charger_id": request.charger_id, "applies_on": "next BootNotification"}

    @app.post("/flood")
    async def flood(request: FloodRequest) -> dict[str, Any]:
        if request.count < 0 or request.per_second <= 0:
            raise HTTPException(status_code=422, detail="count must be non-negative and per_second positive")
        instance = charger(request.charger_id)
        valid_statuses = {"Available", "Preparing", "Charging", "SuspendedEVSE", "SuspendedEV", "Finishing", "Reserved", "Unavailable", "Faulted"}
        for index in range(request.count):
            status = request.kind if request.kind in valid_statuses else "Faulted"
            await instance.send_status(
                status=status,
                error_code="OtherError" if request.kind not in valid_statuses else "NoError",
                info=request.kind,
                vendor_error_code=request.kind if request.kind not in valid_statuses else None,
            )
            if index + 1 < request.count:
                await asyncio.sleep(1 / request.per_second)
        return {"ok": True, "sent": request.count}

    @app.post("/raw")
    async def send_raw(request: RawRequest) -> dict[str, Any]:
        await charger(request.charger_id).send_raw(request.frame)
        return {"ok": True}

    @app.get("/state")
    async def get_state() -> dict[str, Any]:
        return charger_fleet.state()

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app
