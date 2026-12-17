from __future__ import annotations

import os
from typing import Any

import httpx2

from mcp_server.auth import current_agent_id
from mcp_server.sanitize import sanitize_charger, sanitize_fault_history


class McpTools:
    """Phase 2 MCP operations. Reads proxy the CSMS; writes are deliberately inert."""

    def __init__(
        self,
        csms_url: str | None = None,
        http_client: httpx2.AsyncClient | None = None,
    ) -> None:
        self.csms_url = (csms_url or os.getenv("CSMS_HTTP_URL") or "http://127.0.0.1:8080").rstrip("/")
        self.http_client = http_client

    @staticmethod
    def _identity_denial() -> dict[str, Any] | None:
        if current_agent_id() is None:
            return {
                "ok": False,
                "decision": "deny",
                "agent_id": "unregistered",
                "reasons": ["UNREGISTERED_AGENT"],
            }
        return None

    async def _read_json(self, path: str) -> Any:
        if self.http_client is not None:
            response = await self.http_client.get(path)
            response.raise_for_status()
            return response.json()
        async with httpx2.AsyncClient(base_url=self.csms_url, timeout=5.0) as client:
            response = await client.get(path)
            response.raise_for_status()
            return response.json()

    async def _read(self, path: str, transform: Any) -> dict[str, Any]:
        denial = self._identity_denial()
        if denial is not None:
            return denial
        try:
            value = transform(await self._read_json(path))
        except (httpx2.HTTPError, ValueError, TypeError):
            return {
                "ok": False,
                "decision": "deny",
                "agent_id": current_agent_id() or "unregistered",
                "reasons": ["CSMS_UNAVAILABLE"],
            }
        return {"ok": True, "agent_id": current_agent_id(), "result": value}

    async def list_chargers(self) -> dict[str, Any]:
        def summarize(value: Any) -> list[dict[str, Any]]:
            if not isinstance(value, list):
                raise ValueError("Invalid CSMS response")
            rows = [sanitize_charger(state) for state in value if isinstance(state, dict)]
            return [
                {
                    key: row.get(key)
                    for key in (
                        "charger_id",
                        "online",
                        "status",
                        "connector_state",
                        "status_unknown",
                        "connector_state_unknown",
                        "current_limit_a",
                        "meter",
                        "last_seen",
                    )
                }
                for row in rows
            ]

        return await self._read("/chargers", summarize)

    async def get_telemetry(self, charger_id: str) -> dict[str, Any]:
        return await self._read(f"/chargers/{charger_id}", sanitize_charger)

    async def get_faults(self, charger_id: str, limit: int = 20) -> dict[str, Any]:
        return await self._read(
            f"/chargers/{charger_id}/faults?limit={limit}", sanitize_fault_history
        )

    @staticmethod
    def _write_denial() -> dict[str, Any]:
        return {
            "ok": False,
            "decision": "deny",
            "agent_id": current_agent_id() or "unregistered",
            "reasons": ["GUARD_NOT_IMPLEMENTED"],
        }

    async def set_charging_profile(
        self, charger_id: str, limit_a: float, duration_min: int
    ) -> dict[str, Any]:
        return self._write_denial()

    async def remote_start(
        self, charger_id: str, connector_id: int, id_tag: str
    ) -> dict[str, Any]:
        return self._write_denial()

    async def remote_stop(self, charger_id: str, transaction_id: int) -> dict[str, Any]:
        return self._write_denial()

    async def reset_charger(self, charger_id: str, type: str) -> dict[str, Any]:
        return self._write_denial()
