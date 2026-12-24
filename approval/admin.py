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

    return app


def main() -> None:
    import uvicorn

    host = os.getenv("ADMIN_HOST", "127.0.0.1")
    if not ipaddress.ip_address(host).is_loopback:
        raise ValueError("ADMIN_HOST must be a loopback address")
    uvicorn.run(create_admin_app(), host=host, port=int(os.getenv("ADMIN_PORT", "8081")))


if __name__ == "__main__":
    main()
