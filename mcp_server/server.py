from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Annotated, Any

from mcp.server.auth.settings import AuthSettings
from mcp.server.context import ServerRequestContext
from mcp.server.mcpserver import MCPServer
from mcp.shared.exceptions import MCPError
from pydantic import Field
from starlette.applications import Starlette

from mcp_server.auth import StaticBearerTokenVerifier
from mcp_server.service import McpTools
from mcp_server.validation import validate_tool_arguments


class StrictToolArgumentMiddleware:
    async def __call__(self, ctx: ServerRequestContext[Any, Any], call_next: Any) -> Any:
        if ctx.method == "tools/call" and isinstance(ctx.params, Mapping):
            name = ctx.params.get("name")
            if isinstance(name, str):
                raw_arguments = ctx.params.get("arguments", {})
                try:
                    validate_tool_arguments(name, raw_arguments)
                except ValueError as exc:
                    raise MCPError(-32602, "Invalid tool arguments") from exc
        return await call_next(ctx)


def build_server(
    tools: McpTools | None = None,
    dev_token: str | None = None,
) -> MCPServer[Any]:
    tool_service = tools or McpTools()
    configured_token = dev_token if dev_token is not None else os.getenv("MCP_DEV_TOKEN")
    server = MCPServer(
        name="chargeguard-mcp",
        title="ChargeGuard MCP",
        description="Guarded charger telemetry and policy-enforced OCPP operations.",
        version="0.1.0",
        token_verifier=StaticBearerTokenVerifier(configured_token) if configured_token else None,
        auth=(
            AuthSettings.model_validate(
                {
                    "issuer_url": "http://127.0.0.1:8000",
                    "resource_server_url": "http://127.0.0.1:8000/mcp",
                    "validate_token_resource": False,
                }
            )
            if configured_token
            else None
        ),
        middleware=[StrictToolArgumentMiddleware()],
    )

    @server.tool(description="List charger summaries from the CSMS. Requires an authenticated agent.", structured_output=True)
    async def list_chargers() -> dict[str, Any]:
        return await tool_service.list_chargers()

    @server.tool(description="Get one charger's latest CSMS telemetry. Requires an authenticated agent.", structured_output=True)
    async def get_telemetry(
        charger_id: Annotated[str, Field(strict=True, pattern=r"^CP-\d{2}$")],
    ) -> dict[str, Any]:
        return await tool_service.get_telemetry(charger_id)

    @server.tool(description="Get up to 20 sanitized recent faults. Requires an authenticated agent.", structured_output=True)
    async def get_faults(
        charger_id: Annotated[str, Field(strict=True, pattern=r"^CP-\d{2}$")],
        limit: Annotated[int, Field(strict=True, ge=1, le=20)] = 20,
    ) -> dict[str, Any]:
        return await tool_service.get_faults(charger_id, limit)

    @server.tool(description="Get the simulated site load and per-charger limits. Requires an authenticated agent.", structured_output=True)
    async def get_site_status() -> dict[str, Any]:
        return await tool_service.get_site_status()

    @server.tool(description="Get the status of a pending approval. Requires an authenticated agent.", structured_output=True)
    async def get_action_status(
        approval_id: Annotated[str, Field(strict=True, pattern=r"^[0-9a-fA-F-]{36}$")],
    ) -> dict[str, Any]:
        return await tool_service.get_action_status(approval_id)

    @server.tool(description="Policy-guarded charging profile update.", structured_output=True)
    async def set_charging_profile(
        charger_id: Annotated[str, Field(strict=True, pattern=r"^CP-\d{2}$")],
        limit_a: Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)],
        duration_min: Annotated[int, Field(strict=True, ge=1, le=1440)],
    ) -> dict[str, Any]:
        return await tool_service.set_charging_profile(charger_id, limit_a, duration_min)

    @server.tool(description="Policy-guarded remote start.", structured_output=True)
    async def remote_start(
        charger_id: Annotated[str, Field(strict=True, pattern=r"^CP-\d{2}$")],
        connector_id: Annotated[int, Field(strict=True, ge=1)],
        id_tag: Annotated[str, Field(strict=True, min_length=1, max_length=20)],
    ) -> dict[str, Any]:
        return await tool_service.remote_start(charger_id, connector_id, id_tag)

    @server.tool(description="Policy-guarded remote stop.", structured_output=True)
    async def remote_stop(
        charger_id: Annotated[str, Field(strict=True, pattern=r"^CP-\d{2}$")],
        transaction_id: Annotated[int, Field(strict=True, ge=1)],
    ) -> dict[str, Any]:
        return await tool_service.remote_stop(charger_id, transaction_id)

    @server.tool(description="Policy-guarded charger reset; high-risk resets require approval.", structured_output=True)
    async def reset_charger(
        charger_id: Annotated[str, Field(strict=True, pattern=r"^CP-\d{2}$")],
        type: Annotated[str, Field(strict=True, pattern=r"^(soft|hard)$")],
    ) -> dict[str, Any]:
        return await tool_service.reset_charger(charger_id, type)

    @server.tool(description="Firmware updates are always blocked by policy.", structured_output=True)
    async def update_firmware(
        charger_id: Annotated[str, Field(strict=True, pattern=r"^CP-\d{2}$")],
        url: Annotated[str, Field(strict=True, min_length=1, max_length=2048)],
    ) -> dict[str, Any]:
        return await tool_service.update_firmware(charger_id, url)

    return server


def create_app(
    tools: McpTools | None = None,
    dev_token: str | None = None,
) -> Starlette:
    return build_server(tools=tools, dev_token=dev_token).streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        host="127.0.0.1",
    )
