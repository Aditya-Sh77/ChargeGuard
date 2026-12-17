from __future__ import annotations

from collections import defaultdict, deque
from datetime import datetime, timezone
import os
from typing import Any


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class CsmsStore:
    """In-memory OCPP state, fault history, and bounded frame capture."""

    def __init__(self) -> None:
        self.chargers: dict[str, dict[str, Any]] = {}
        self.faults: dict[str, deque[dict[str, Any]]] = defaultdict(lambda: deque(maxlen=50))
        self.raw_copies: dict[str, deque[dict[str, str]]] = defaultdict(lambda: deque(maxlen=100))
        self.connections: dict[str, Any] = {}
        self.rejected_count = 0
        self._next_transaction_id = 1

    def record_raw(self, charger_id: str, raw: str | bytes) -> None:
        text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
        self.raw_copies[charger_id].append({"ts": utc_now(), "frame": text[:2000]})

    def initial_state(self, charger_id: str) -> dict[str, Any]:
        return self.chargers.setdefault(
            charger_id,
            {
                "charger_id": charger_id,
                "online": False,
                "status": "Unavailable",
                "connector_state": "Unavailable",
                "current_limit_a": float(os.getenv("SIM_CURRENT_LIMIT_A", "32")),
                "meter": {"energy_wh": 0, "power_w": 0, "current_a": 0.0, "voltage_v": 230.0},
                "fault": None,
                "last_seen": utc_now(),
                "boot": {},
                "transaction_id": None,
                "rejected_count": 0,
            },
        )

    def touch(self, charger_id: str) -> dict[str, Any]:
        state = self.initial_state(charger_id)
        state["online"] = True
        state["last_seen"] = utc_now()
        return state

    def add_fault(self, charger_id: str, fault: dict[str, Any]) -> None:
        self.faults[charger_id].append(fault)
        state = self.initial_state(charger_id)
        state["fault"] = fault
        state["status"] = "Faulted"
        state["connector_state"] = "Faulted"

    def allocate_transaction_id(self) -> int:
        transaction_id = self._next_transaction_id
        self._next_transaction_id += 1
        return transaction_id

    def get_chargers(self) -> list[dict[str, Any]]:
        return [dict(state) for _, state in sorted(self.chargers.items())]
