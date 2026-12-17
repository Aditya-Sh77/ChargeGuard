from __future__ import annotations

import json
from typing import Any

from ocpp.exceptions import OCPPError
from ocpp.messages import Call, unpack, validate_payload
from ocpp.routing import on
from ocpp.v16 import ChargePoint as OcppChargePoint, call_result, datatypes, enums

from csms.store import CsmsStore, utc_now


class CentralSystemPoint(OcppChargePoint):
    def __init__(self, charger_id: str, connection: Any, store: CsmsStore) -> None:
        super().__init__(charger_id, connection, response_timeout=10)
        self.store = store
        self.store.connections[charger_id] = self
        self.store.initial_state(charger_id)

    async def route_message(self, raw_msg: str | bytes) -> None:
        self.store.record_raw(self.id, raw_msg)
        try:
            message = unpack(raw_msg)
            if isinstance(message, Call):
                await validate_payload(message, "1.6")
        except OCPPError as exc:
            self.store.rejected_count += 1
            state = self.store.initial_state(self.id)
            state["rejected_count"] += 1
            try:
                message = unpack(raw_msg)
                if isinstance(message, Call):
                    await self._send(message.create_call_error(exc).to_json())
                else:
                    await self._send(self._malformed_call_error(raw_msg, exc))
            except (OCPPError, TypeError, ValueError, json.JSONDecodeError):
                await self._send(self._malformed_call_error(raw_msg, exc))
            return
        await super().route_message(raw_msg)

    @staticmethod
    def _malformed_call_error(raw_msg: str | bytes, exc: Exception) -> str:
        call_id = "invalid-frame"
        try:
            value = json.loads(raw_msg)
            if isinstance(value, list) and len(value) > 1 and isinstance(value[1], str):
                call_id = value[1]
        except (json.JSONDecodeError, UnicodeDecodeError, TypeError):
            pass
        return json.dumps([4, call_id, "FormatViolation", str(exc)[:500], {}])

    @on("BootNotification")
    async def on_boot_notification(
        self,
        charge_point_vendor: str,
        charge_point_model: str,
        firmware_version: str | None = None,
        **kwargs: Any,
    ) -> call_result.BootNotification:
        state = self.store.touch(self.id)
        state["boot"] = {
            "vendor": charge_point_vendor,
            "model": charge_point_model,
            "firmware_version": firmware_version,
        }
        if state["status"] in ("Unavailable", "Available"):
            state["status"] = "Available"
            state["connector_state"] = "Available"
        return call_result.BootNotification(
            current_time=utc_now(), interval=30, status=enums.RegistrationStatus.accepted
        )

    @on("Heartbeat")
    async def on_heartbeat(self, **kwargs: Any) -> call_result.Heartbeat:
        self.store.touch(self.id)
        return call_result.Heartbeat(current_time=utc_now())

    @on("StatusNotification")
    async def on_status_notification(
        self,
        connector_id: int,
        error_code: str,
        status: str,
        timestamp: str | None = None,
        info: str | None = None,
        vendor_id: str | None = None,
        vendor_error_code: str | None = None,
        **kwargs: Any,
    ) -> call_result.StatusNotification:
        state = self.store.touch(self.id)
        valid_statuses = {item.value for item in enums.ChargePointStatus}
        valid_errors = {item.value for item in enums.ChargePointErrorCode}
        normalized_status = status if status in valid_statuses else "Unknown"
        normalized_error = error_code if error_code in valid_errors else "Unknown"
        state["status"] = normalized_status
        state["connector_state"] = normalized_status
        state["connector_id"] = connector_id
        if error_code != "NoError" or status == "Faulted":
            fault = {
                "error_code": normalized_error,
                "reported_error_code": error_code if normalized_error == "Unknown" else None,
                "unknown_error_code": normalized_error == "Unknown",
                "info": info or "",
                "vendor_id": vendor_id or "",
                "vendor_error_code": vendor_error_code or "",
                "ts": timestamp or utc_now(),
            }
            self.store.add_fault(self.id, fault)
        else:
            state["fault"] = None
        return call_result.StatusNotification()

    @on("MeterValues")
    async def on_meter_values(
        self,
        connector_id: int,
        meter_value: list[dict[str, Any]],
        transaction_id: int | None = None,
        **kwargs: Any,
    ) -> call_result.MeterValues:
        state = self.store.touch(self.id)
        meter = state["meter"]
        timestamp = utc_now()
        for sample in meter_value:
            timestamp = sample.get("timestamp") or utc_now()
            for item in sample.get("sampled_value", []):
                value = item.get("value")
                if value is None:
                    continue
                measurand = item.get("measurand", "Energy.Active.Import.Register")
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    continue
                if measurand == "Energy.Active.Import.Register":
                    meter["energy_wh"] = int(number)
                elif measurand in ("Power.Active.Import", "Power.Active.Import.L1"):
                    meter["power_w"] = number
                elif measurand in ("Current.Import", "Current.Import.L1"):
                    meter["current_a"] = number
                elif measurand in ("Voltage", "Voltage.L1"):
                    meter["voltage_v"] = number
        state["transaction_id"] = transaction_id
        state["connector_id"] = connector_id
        state["last_meter_ts"] = timestamp
        return call_result.MeterValues()

    @on("StartTransaction")
    async def on_start_transaction(
        self,
        connector_id: int,
        id_tag: str,
        meter_start: int,
        timestamp: str,
        **kwargs: Any,
    ) -> call_result.StartTransaction:
        state = self.store.touch(self.id)
        transaction_id = self.store.allocate_transaction_id()
        state["transaction_id"] = transaction_id
        state["connector_id"] = connector_id
        state["status"] = "Charging"
        state["connector_state"] = "Charging"
        state["last_transaction_start"] = timestamp
        return call_result.StartTransaction(
            id_tag_info=datatypes.IdTagInfo(status=enums.AuthorizationStatus.accepted), transaction_id=transaction_id
        )

    @on("StopTransaction")
    async def on_stop_transaction(
        self, transaction_id: int, timestamp: str, **kwargs: Any
    ) -> call_result.StopTransaction:
        state = self.store.touch(self.id)
        state["transaction_id"] = None
        state["status"] = "Available"
        state["connector_state"] = "Available"
        state["last_transaction_stop"] = timestamp
        return call_result.StopTransaction(id_tag_info=datatypes.IdTagInfo(status=enums.AuthorizationStatus.accepted))

    @on("DataTransfer")
    async def on_data_transfer(
        self,
        vendor_id: str,
        message_id: str | None = None,
        data: str | None = None,
        **kwargs: Any,
    ) -> call_result.DataTransfer:
        state = self.store.touch(self.id)
        state["last_data_transfer"] = {
            "vendor_id": vendor_id,
            "message_id": message_id,
            "data": data,
            "ts": utc_now(),
        }
        return call_result.DataTransfer(status=enums.DataTransferStatus.accepted)
