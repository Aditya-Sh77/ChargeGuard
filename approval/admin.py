from __future__ import annotations

import ipaddress
import os
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from mcp_server.service import McpTools


def create_admin_app(tools: McpTools | None = None) -> FastAPI:
    service = tools or McpTools()
    app = FastAPI(title="ChargeGuard local admin API", docs_url=None, redoc_url=None)
    app.state.mcp_tools = service

    @app.middleware("http")
    async def localhost_only(request: Request, call_next: Any) -> Any:
        host = request.client.host if request.client else ""
        try:
            allowed = ipaddress.ip_address(host).is_loopback
        except ValueError:
            allowed = False
        if not allowed:
            return JSONResponse({"detail": "localhost access only"}, status_code=403)
        return await call_next(request)

    @app.get("/approvals")
    async def list_approvals(
        status: str | None = Query(default="pending"), limit: int = Query(default=100, ge=1, le=500)
    ) -> list[dict[str, Any]]:
        expired = service.approvals.expire_due()
        for row in expired:
            service._audit_approval(row, "expire", "expired")
        try:
            return service.approvals.list_approvals(status, limit)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="invalid status") from exc

    @app.get("/approvals/{approval_id}")
    async def get_approval(approval_id: str) -> dict[str, Any]:
        service.approvals.expire_due()
        row = service.approvals.get(approval_id)
        if row is None:
            raise HTTPException(status_code=404, detail="approval not found")
        return row

    @app.post("/approvals/{approval_id}/approve")
    async def approve(approval_id: str) -> dict[str, Any]:
        result = await service.approve(approval_id, "local-admin")
        if result.get("status") == "not_found":
            raise HTTPException(status_code=404, detail="approval not found")
        return result

    @app.post("/approvals/{approval_id}/deny")
    async def deny(approval_id: str) -> dict[str, Any]:
        result = await service.deny(approval_id, "local-admin")
        if result.get("status") == "not_found":
            raise HTTPException(status_code=404, detail="approval not found")
        return result

    @app.get("/audit")
    async def audit_tail(tail: int = Query(default=100, ge=1, le=1000)) -> list[dict[str, Any]]:
        return service.audit.tail(tail)

    @app.get("/agents")
    async def agents() -> dict[str, Any]:
        return {agent_id: {"level": policy.level} for agent_id, policy in service.policy.agents.items()}

    @app.get("/site")
    async def site() -> dict[str, Any]:
        states = await service._read_json("/chargers")
        if not isinstance(states, list):
            raise HTTPException(status_code=502, detail="invalid CSMS response")
        envelope = service.policy.envelope
        chargers: list[dict[str, Any]] = []
        current_load_kw = 0.0
        for state in states:
            if not isinstance(state, dict):
                continue
            charger_id = state.get("charger_id")
            limit = state.get("current_limit_a")
            online = state.get("online") is True
            try:
                limit_value = float(limit) if limit is not None else 0.0
            except (TypeError, ValueError):
                limit_value = 0.0
            if online:
                current_load_kw += limit_value * envelope.voltage_v * envelope.phases / 1000.0
            chargers.append({
                "charger_id": charger_id,
                "online": online,
                "status": state.get("status", "Unknown"),
                "connector_state": state.get("connector_state", "Unknown"),
                "current_limit_a": limit_value,
            })
        return {
            "site_limit_kw": envelope.site_limit_kw,
            "current_load_kw": round(current_load_kw, 3),
            "headroom_kw": round(envelope.site_limit_kw - current_load_kw, 3),
            "chargers": chargers,
        }

    return app


def main() -> None:
    import uvicorn

    host = os.getenv("ADMIN_HOST", "127.0.0.1")
    if not ipaddress.ip_address(host).is_loopback:
        raise ValueError("ADMIN_HOST must be a loopback address")
    uvicorn.run(create_admin_app(), host=host, port=int(os.getenv("ADMIN_PORT", "8081")))


if __name__ == "__main__":
    main()
