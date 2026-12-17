# ChargeGuard MCP server (Phase 2)

The MCP endpoint uses the installed `mcp==2.3.0` `MCPServer` API and Streamable HTTP at `http://127.0.0.1:8000/mcp`.

## Tools

Read tools require a registered agent in the MCP SDK auth context and proxy the CSMS HTTP API. With no authenticated MCP identity they return `UNREGISTERED_AGENT`; CSMS failures return `CSMS_UNAVAILABLE`.

| Tool | Arguments | Behavior |
| --- | --- | --- |
| `list_chargers` | none | Returns charger summaries from `GET /chargers`. |
| `get_telemetry` | `charger_id` (`CP-\d{2}`) | Returns state from `GET /chargers/{charger_id}`. |
| `get_faults` | `charger_id`, optional `limit` (1-20, default 20) | Returns recent fault history from CSMS. |
| `get_site_status` | none | Returns configured site limit, projected load, headroom, and per-charger limits. |
| `set_charging_profile` | `charger_id`, finite `limit_a` > 0, `duration_min` (1-1440) | Always denied with `GUARD_NOT_IMPLEMENTED`. |
| `remote_start` | `charger_id`, `connector_id` >= 1, `id_tag` (1-20 chars) | Always denied with `GUARD_NOT_IMPLEMENTED`. |
| `remote_stop` | `charger_id`, `transaction_id` >= 1 | Always denied with `GUARD_NOT_IMPLEMENTED`. |
| `reset_charger` | `charger_id`, `type` (`soft` or `hard`) | Always denied with `GUARD_NOT_IMPLEMENTED`. |
| `update_firmware` | `charger_id`, `url` | Always denied with `GUARD_NOT_IMPLEMENTED`; firmware updates are blocked. |

Unknown arguments are rejected. Tool arguments are strict and validated before dispatch. Write tools do not call the CSMS and cannot perform a write. Hardware text fields are normalized, stripped of control/format characters, length-limited, and returned as `{ "value": "...", "untrusted": true, "truncated": false }` (fault info 120 chars, vendor error code 50, vendor ID 40, model 40, firmware 50, and DataTransfer text 200).

Identity is read only from the MCP SDK's auth context (`get_access_token()`); the server never parses HTTP authorization headers itself. For local manual verification, `MCP_DEV_TOKEN` enables a static bearer verifier that maps the configured token to `dev-agent`. Do not use this verifier as a production identity provider. Without a configured token, calls are unregistered and denied.

## Run and manually verify

Start the CSMS first on port 8080, then configure a local token and run the MCP server:

```sh
export MCP_DEV_TOKEN='choose-a-local-only-token'
export CSMS_HTTP_URL='http://127.0.0.1:8080'
make mcp
```

Using the generic MCP Python client installed with the SDK:

```python
import asyncio
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

async def main():
    import os
    import httpx2
    async with httpx2.AsyncClient(
        headers={"Authorization": "Bearer " + os.environ["MCP_DEV_TOKEN"]}
    ) as http_client:
        async with streamable_http_client(
            "http://127.0.0.1:8000/mcp", http_client=http_client
        ) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                print(await session.list_tools())
                print(await session.call_tool("list_chargers", {}))
                print(await session.call_tool("get_telemetry", {"charger_id": "CP-01"}))
                print(await session.call_tool("remote_stop", {"charger_id": "CP-01", "transaction_id": 1}))

asyncio.run(main())
```

For an unauthenticated denial check, omit the `headers` argument. Requests may also be sent with any generic MCP client supporting Streamable HTTP. `make test` runs direct/in-process phase 2 coverage.
