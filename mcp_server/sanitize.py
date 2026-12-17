from __future__ import annotations

import unicodedata
from datetime import datetime, timezone
from typing import Any

from ocpp.v16 import enums


def untrusted_text(value: Any, max_length: int) -> dict[str, Any]:
    """Normalize and bound hardware-provided text before returning it to a client."""
    text = value if isinstance(value, str) else ""
    normalized = unicodedata.normalize("NFKC", text)
    cleaned = "".join(
        character
        for character in normalized
        if unicodedata.category(character) not in {"Cc", "Cf"}
        and unicodedata.bidirectional(character)
        not in {"LRE", "RLE", "LRO", "RLO", "PDF", "LRI", "RLI", "FSI", "PDI"}
    )
    collapsed = " ".join(cleaned.split())
    return {
        "value": collapsed[:max_length],
        "untrusted": True,
        "truncated": len(collapsed) > max_length,
    }


def _safe_timestamp(value: Any) -> str | None:
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def sanitize_fault(fault: Any) -> dict[str, Any] | None:
    if not isinstance(fault, dict):
        return None
    reported_code = fault.get("error_code", "Unknown")
    allowed_error_codes = {item.value for item in enums.ChargePointErrorCode}
    is_unknown = not isinstance(reported_code, str) or reported_code not in allowed_error_codes
    result: dict[str, Any] = {
        "error_code": reported_code if not is_unknown else "Unknown",
        "info": untrusted_text(fault.get("info", ""), 120),
        "vendor_id": untrusted_text(fault.get("vendor_id", ""), 40),
        "vendor_error_code": untrusted_text(fault.get("vendor_error_code", ""), 50),
        "ts": _safe_timestamp(fault.get("ts")),
    }
    reported_text = fault.get("reported_error_code")
    if reported_text is not None or is_unknown:
        result["reported_error_code"] = untrusted_text(
            reported_text if reported_text is not None else reported_code, 50
        )
    if fault.get("unknown_error_code") or is_unknown:
        result["unknown_error_code"] = True
    return result


def sanitize_charger(state: Any) -> dict[str, Any]:
    if not isinstance(state, dict):
        return {}
    status = state.get("status", "Unknown")
    connector_state = state.get("connector_state", "Unknown")
    allowed_statuses = {item.value for item in enums.ChargePointStatus}
    status_unknown = not isinstance(status, str) or status not in allowed_statuses
    connector_state_unknown = not isinstance(connector_state, str) or connector_state not in allowed_statuses
    result: dict[str, Any] = {
        "charger_id": state.get("charger_id"),
        "online": state.get("online") is True,
        "status": status if not status_unknown else "Unknown",
        "connector_state": connector_state if not connector_state_unknown else "Unknown",
        "status_unknown": status_unknown,
        "connector_state_unknown": connector_state_unknown,
        "current_limit_a": state.get("current_limit_a"),
        "meter": state.get("meter", {}),
        "fault": sanitize_fault(state.get("fault")),
        "last_seen": _safe_timestamp(state.get("last_seen")),
    }
    boot = state.get("boot")
    if isinstance(boot, dict) and boot:
        result["boot"] = {
            "vendor": untrusted_text(boot.get("vendor", ""), 40),
            "model": untrusted_text(boot.get("model", ""), 40),
            "firmware_version": untrusted_text(boot.get("firmware_version", ""), 50),
        }
    transfer = state.get("last_data_transfer")
    if isinstance(transfer, dict):
        result["last_data_transfer"] = {
            "vendor_id": untrusted_text(transfer.get("vendor_id", ""), 40),
            "message_id": untrusted_text(transfer.get("message_id", ""), 50),
            "data": untrusted_text(transfer.get("data", ""), 200),
            "ts": _safe_timestamp(transfer.get("ts")),
        }
    return result


def sanitize_fault_history(faults: Any) -> list[dict[str, Any]]:
    if not isinstance(faults, list):
        return []
    return [cleaned for fault in faults if (cleaned := sanitize_fault(fault)) is not None]
