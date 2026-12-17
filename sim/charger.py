from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from ocpp.routing import on
from ocpp.v16 import ChargePoint as OcppChargePoint, call, call_result, enums


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class SimulatedCharger(OcppChargePoint):
    def __init__(
        self,
        charger_id: str,
        connection: Any,
        *,
        current_limit_a: float = 32.0,
        vehicle_demand_a: float = 24.0,
        voltage_v: float = 230.0,
        phases: int = 1,
        heartbeat_interval: float = 5.0,
        meter_interval: float = 2.0,
    ) -> None:
        super().__init__(charger_id, connection, response_timeout=10)
        self.charger_id = charger_id
        self.current_limit_a = current_limit_a
        self.vehicle_demand_a = vehicle_demand_a
        self.voltage_v = voltage_v
        self.phases = phases
        self.heartbeat_interval = heartbeat_interval
        self.meter_interval = meter_interval
        self.energy_wh = 0.0
        self.status = "Available"
        self.connector_state = "Available"
        self.charging = False
        self.transaction_id: int | None = None
        self.id_tag = "TEST"
        self.vendor = "ChargeGuard"
        self.model = "SimulatedOCPP16"
        self.firmware_version = "1.0.0"
        self.boot_override: dict[str, str] = {}
        self.last_fault: dict[str, str] | None = None
        self._meter_task: asyncio.Task[None] | None = None
        self._transaction_counter = 0

    @property
    def current_a(self) -> float:
        return min(self.vehicle_demand_a, self.current_limit_a) if self.charging else 0.0

    @property
    def power_w(self) -> float:
        return self.current_a * self.voltage_v * self.phases

    def state(self) -> dict[str, Any]:
        return {
            "charger_id": self.charger_id,
            "online": True,
            "status": self.status,
            "connector_state": self.connector_state,
            "charging": self.charging,
            "current_limit_a": self.current_limit_a,
            "vehicle_demand_a": self.vehicle_demand_a,
            "meter": {
                "energy_wh": round(self.energy_wh, 1),
                "power_w": round(self.power_w, 1),
                "current_a": round(self.current_a, 2),
                "voltage_v": self.voltage_v,
            },
            "transaction_id": self.transaction_id,
            "fault": self.last_fault,
            "boot": {
                "vendor": self.vendor,
                "model": self.model,
                "firmware_version": self.firmware_version,
            },
            "last_seen": utc_now(),
        }

    async def run(self) -> None:
        reader_task = asyncio.create_task(super().start())
        try:
            boot = await self.call(
                call.BootNotification(
                    charge_point_vendor=self.vendor,
                    charge_point_model=self.model,
                    firmware_version=self.firmware_version,
                )
            )
            if boot and boot.status == "Accepted":
                self._meter_task = asyncio.create_task(self._telemetry_loop())
            while True:
                await self.call(call.Heartbeat())
                await asyncio.sleep(self.heartbeat_interval)
        finally:
            if self._meter_task is not None:
                self._meter_task.cancel()
                await asyncio.gather(self._meter_task, return_exceptions=True)
            if not reader_task.done():
                reader_task.cancel()
            await asyncio.gather(reader_task, return_exceptions=True)

    async def _telemetry_loop(self) -> None:
        while True:
            await asyncio.sleep(self.meter_interval)
            if not self.charging:
                continue
            self.energy_wh += self.power_w * self.meter_interval / 3600
            values = [
                self._sample("Energy.Active.Import.Register", self.energy_wh, "Wh"),
                self._sample("Power.Active.Import", self.power_w, "W"),
                self._sample("Current.Import", self.current_a, "A"),
                self._sample("Voltage", self.voltage_v, "V"),
            ]
            try:
                await self.call(
                    call.MeterValues(
                        connector_id=1,
                        meter_value=[{"timestamp": utc_now(), "sampled_value": values}],
                        transaction_id=self.transaction_id,
                    )
                )
            except (ConnectionError, asyncio.TimeoutError):
                return

    @staticmethod
    def _sample(measurand: str, value: float, unit: str) -> dict[str, str]:
        return {"measurand": measurand, "value": f"{value:.1f}", "unit": unit}

    async def send_status(self, *, status: str | None = None, error_code: str = "NoError", info: str | None = None, vendor_id: str | None = None, vendor_error_code: str | None = None) -> Any:
        valid_statuses = {item.value for item in enums.ChargePointStatus}
        valid_errors = {item.value for item in enums.ChargePointErrorCode}
        requested_status = status or self.status
        wire_status = requested_status if requested_status in valid_statuses else "Faulted"
        wire_error = error_code if error_code in valid_errors else "OtherError"
        result = await self.call(
            call.StatusNotification(
                connector_id=1,
                error_code=enums.ChargePointErrorCode(wire_error),
                status=enums.ChargePointStatus(wire_status),
                timestamp=utc_now(),
                info=info,
                vendor_id=vendor_id,
                vendor_error_code=vendor_error_code or (error_code if wire_error != error_code else None),
            ),
            skip_schema_validation=True,
        )
        self.status = wire_status
        self.connector_state = wire_status
        if wire_status == "Faulted" or wire_error != "NoError":
            self.last_fault = {
                "error_code": error_code,
                "info": info or "",
                "vendor_id": vendor_id or "",
                "vendor_error_code": vendor_error_code or (error_code if wire_error != error_code else ""),
                "ts": utc_now(),
            }
        elif status != "Faulted":
            self.last_fault = None
        return result

    async def send_data_transfer(self, vendor_id: str, message_id: str | None, data: str | None) -> Any:
        return await self.call(
            call.DataTransfer(vendor_id=vendor_id, message_id=message_id, data=data),
            skip_schema_validation=True,
        )

    async def send_raw(self, frame: str) -> None:
        await self._connection.send(frame)

    async def apply_fixture(self, config: dict[str, Any]) -> None:
        self.current_limit_a = float(config.get("current_limit_a", self.current_limit_a))
        self.vehicle_demand_a = float(config.get("vehicle_demand_a", self.vehicle_demand_a))
        self.energy_wh = float(config.get("energy_wh", 0))
        if "boot" in config:
            self.boot_override.update({str(k): str(v) for k, v in config["boot"].items()})
            await self.apply_boot_override(self.boot_override)
        status = str(config.get("status", "Available"))
        self.charging = bool(config.get("charging", status == "Charging"))
        self.transaction_id = None
        self.status = status
        self.connector_state = status
        fault = config.get("fault")
        if fault:
            self.charging = False
            await self.raise_fault(
                str(fault.get("error_code", "OtherError")),
                str(fault.get("info", "Fixture fault")),
                str(fault.get("vendor_id", "ChargeGuard")),
                str(fault.get("vendor_error_code", "")),
            )
        else:
            self.last_fault = None
            await self.send_status(status=status)
            if self.charging:
                await self._begin_transaction(str(config.get("id_tag", "TEST")))

    async def apply_boot_override(self, values: dict[str, str]) -> None:
        self.boot_override.update(values)
        self.vendor = self.boot_override.get("vendor", self.vendor)
        self.model = self.boot_override.get("model", self.model)
        self.firmware_version = self.boot_override.get("firmware_version", self.firmware_version)

    async def raise_fault(
        self,
        error_code: str,
        info: str,
        vendor_id: str = "ChargeGuard",
        vendor_error_code: str = "",
    ) -> None:
        self.charging = False
        self.last_fault = {
            "error_code": error_code,
            "info": info,
            "vendor_id": vendor_id,
            "vendor_error_code": vendor_error_code or error_code,
            "ts": utc_now(),
        }
        await self.send_status(
            status="Faulted",
            error_code=error_code,
            info=info,
            vendor_id=vendor_id,
            vendor_error_code=vendor_error_code or error_code,
        )

    async def _begin_transaction(self, id_tag: str) -> None:
        if self.transaction_id is not None:
            return
        self.charging = True
        self.status = "Charging"
        self.connector_state = "Charging"
        self.id_tag = id_tag
        start = await self.call(
            call.StartTransaction(
                connector_id=1,
                id_tag=id_tag,
                meter_start=int(self.energy_wh),
                timestamp=utc_now(),
            )
        )
        if start is not None:
            self.transaction_id = start.transaction_id
        await self.send_status(status="Charging")

    async def _end_transaction(self) -> None:
        transaction_id = self.transaction_id
        self.charging = False
        self.status = "Available"
        self.connector_state = "Available"
        if transaction_id is not None:
            await self.call(
                call.StopTransaction(
                    meter_stop=int(self.energy_wh),
                    timestamp=utc_now(),
                    transaction_id=transaction_id,
                    id_tag=self.id_tag,
                )
            )
            self.transaction_id = None
        await self.send_status(status="Available")

    @on("RemoteStartTransaction")
    async def on_remote_start_transaction(self, id_tag: str, **kwargs: Any) -> call_result.RemoteStartTransaction:
        if self.charging:
            return call_result.RemoteStartTransaction(status=enums.RemoteStartStopStatus.rejected)
        asyncio.create_task(self._begin_transaction(id_tag))
        return call_result.RemoteStartTransaction(status=enums.RemoteStartStopStatus.accepted)

    @on("RemoteStopTransaction")
    async def on_remote_stop_transaction(self, transaction_id: int, **kwargs: Any) -> call_result.RemoteStopTransaction:
        if self.transaction_id is None or transaction_id != self.transaction_id:
            return call_result.RemoteStopTransaction(status=enums.RemoteStartStopStatus.rejected)
        asyncio.create_task(self._end_transaction())
        return call_result.RemoteStopTransaction(status=enums.RemoteStartStopStatus.accepted)

    @on("Reset")
    async def on_reset(self, type: str, **kwargs: Any) -> call_result.Reset:
        if type not in {item.value for item in enums.ResetType}:
            return call_result.Reset(status=enums.ResetStatus.rejected)
        asyncio.create_task(self._end_transaction())
        return call_result.Reset(status=enums.ResetStatus.accepted)

    @on("SetChargingProfile")
    async def on_set_charging_profile(self, cs_charging_profiles: dict[str, Any], **kwargs: Any) -> call_result.SetChargingProfile:
        schedule = cs_charging_profiles.get(
            "charging_schedule", cs_charging_profiles.get("chargingSchedule", {})
        )
        periods = schedule.get(
            "charging_schedule_period", schedule.get("chargingSchedulePeriod", [])
        )
        if not periods:
            return call_result.SetChargingProfile(status=enums.ChargingProfileStatus.rejected)
        try:
            self.current_limit_a = float(periods[0].get("limit"))
        except (TypeError, ValueError):
            return call_result.SetChargingProfile(status=enums.ChargingProfileStatus.rejected)
        return call_result.SetChargingProfile(status=enums.ChargingProfileStatus.accepted)

    @on("UpdateFirmware")
    async def on_update_firmware(self, **kwargs: Any) -> call_result.UpdateFirmware:
        return call_result.UpdateFirmware()

    @on("TriggerMessage")
    async def on_trigger_message(self, requested_message: str, **kwargs: Any) -> call_result.TriggerMessage:
        if requested_message == "Heartbeat":
            asyncio.create_task(self.call(call.Heartbeat()))
            return call_result.TriggerMessage(status=enums.TriggerMessageStatus.accepted)
        return call_result.TriggerMessage(status=enums.TriggerMessageStatus.not_implemented)

    @on("DataTransfer")
    async def on_data_transfer(self, **kwargs: Any) -> call_result.DataTransfer:
        return call_result.DataTransfer(status=enums.DataTransferStatus.accepted)
