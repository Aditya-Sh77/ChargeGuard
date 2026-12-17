from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel

from ocpp.v16 import call, enums

from csms.store import CsmsStore


class CommandRequest(BaseModel):
    connector_id: int = 1
    id_tag: str = "TEST"
    transaction_id: int | None = None
    type: str = "soft"
    limit_a: float | None = None
    duration_min: int = 60
    charging_profile: dict[str, Any] | None = None
    url: str | None = None


class CsmsCommands:
    def __init__(self, store: CsmsStore) -> None:
        self.store = store

    async def execute(self, charger_id: str, name: str, body: CommandRequest) -> dict[str, Any]:
        point = self.store.connections.get(charger_id)
        if point is None:
            raise HTTPException(status_code=409, detail="charger is not connected")
        try:
            if name == "remote_start":
                result = await point.call(
                    call.RemoteStartTransaction(
                        id_tag=body.id_tag, connector_id=body.connector_id
                    ),
                    suppress=False,
                )
            elif name == "remote_stop":
                transaction_id = body.transaction_id
                if transaction_id is None:
                    transaction_id = self.store.initial_state(charger_id).get("transaction_id")
                if transaction_id is None:
                    raise HTTPException(status_code=409, detail="no active transaction")
                result = await point.call(
                    call.RemoteStopTransaction(transaction_id=transaction_id),
                    suppress=False,
                )
            elif name == "reset":
                reset_type = body.type.capitalize()
                if reset_type not in {item.value for item in enums.ResetType}:
                    raise HTTPException(status_code=422, detail="type must be soft or hard")
                result = await point.call(call.Reset(type=enums.ResetType(reset_type)), suppress=False)
            elif name == "set_charging_profile":
                profile = body.charging_profile or self._profile(body)
                result = await point.call(
                    call.SetChargingProfile(
                        connector_id=body.connector_id,
                        cs_charging_profiles=profile,
                    ),
                    suppress=False,
                )
                limit = self._extract_limit(profile)
                if limit is not None and result and result.status == "Accepted":
                    self.store.initial_state(charger_id)["current_limit_a"] = limit
            elif name == "update_firmware":
                if not body.url:
                    raise HTTPException(status_code=422, detail="url is required")
                result = await point.call(
                    call.UpdateFirmware(
                        location=body.url,
                        retrieve_date=datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
                    ),
                    suppress=False,
                )
            else:
                raise HTTPException(status_code=404, detail="unknown command")
        except HTTPException:
            raise
        except TimeoutError as exc:
            raise HTTPException(status_code=504, detail="charger command timed out") from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"charger command failed: {exc}") from exc
        return {"charger_id": charger_id, "command": name, "reply": result.__dict__ if result else None}

    @staticmethod
    def _profile(body: CommandRequest) -> dict[str, Any]:
        if body.limit_a is None:
            raise HTTPException(status_code=422, detail="limit_a or charging_profile is required")
        if body.limit_a <= 0 or body.duration_min < 1:
            raise HTTPException(status_code=422, detail="limit_a and duration_min must be positive")
        start = datetime.now(timezone.utc)
        return {
            "chargingProfileId": int(start.timestamp()) % 2_000_000_000,
            "stackLevel": 0,
            "chargingProfilePurpose": "TxDefaultProfile",
            "chargingProfileKind": "Absolute",
            "chargingSchedule": {
                "duration": body.duration_min * 60,
                "startSchedule": start.isoformat(timespec="seconds").replace("+00:00", "Z"),
                "chargingRateUnit": "A",
                "chargingSchedulePeriod": [{"startPeriod": 0, "limit": body.limit_a}],
            },
        }

    @staticmethod
    def _extract_limit(profile: dict[str, Any]) -> float | None:
        schedule = profile.get("chargingSchedule", {})
        periods = schedule.get("chargingSchedulePeriod", [])
        if periods:
            try:
                return float(periods[0]["limit"])
            except (KeyError, TypeError, ValueError):
                return None
        return None


def create_app(store: CsmsStore | None = None) -> FastAPI:
    app = FastAPI(title="ChargeGuard CSMS internal API", docs_url=None, redoc_url=None)
    state_store = store or CsmsStore()
    commands = CsmsCommands(state_store)
    app.state.csms_store = state_store

    @app.get("/chargers")
    async def list_chargers() -> list[dict[str, Any]]:
        return state_store.get_chargers()

    @app.get("/chargers/{charger_id}")
    async def get_charger(charger_id: str) -> dict[str, Any]:
        if charger_id not in state_store.chargers:
            raise HTTPException(status_code=404, detail="charger not found")
        return state_store.chargers[charger_id]

    @app.get("/chargers/{charger_id}/faults")
    async def get_faults(charger_id: str, limit: int = Query(default=50, ge=1, le=50)) -> list[dict[str, Any]]:
        if charger_id not in state_store.chargers:
            raise HTTPException(status_code=404, detail="charger not found")
        return list(state_store.faults[charger_id])[-limit:]

    @app.post("/chargers/{charger_id}/commands/{name}")
    async def send_command(charger_id: str, name: str, body: CommandRequest) -> dict[str, Any]:
        if charger_id not in state_store.chargers:
            raise HTTPException(status_code=404, detail="charger not found")
        return await commands.execute(charger_id, name, body)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app
