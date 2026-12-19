# ChargeGuard MCP server

The MCP endpoint uses the installed `mcp==2.3.0` `MCPServer` API and Streamable HTTP at `http://127.0.0.1:8000/mcp`. Every registered read and write operation enters the pure policy engine in `guard/` before accessing telemetry or issuing a CSMS command.

## Policy behavior

`guard/envelope.yaml` contains the policy limits; `guard/agents.yaml` maps authenticated agent IDs to autonomy levels. The loader rejects unknown/missing keys, duplicate YAML keys, invalid types, and out-of-range values. The local static bearer verifier maps the configured `MCP_DEV_TOKEN` credential to `dev-agent` (L3). Production identity providers must supply an `agent_id` claim registered in `agents.yaml`; tool arguments cannot set identity or autonomy.

- L0 reads only; write attempts are denied.
- L1 write attempts return `needs_approval` with `proposed: true`; they are not executed.
- L2 writes return `needs_approval`; approval processing is not implemented in Phase 3 and they are not executed.
- L3 writes execute only when the guard returns `allow`; high-risk tools require approval and are not executed in this phase.
- `update_firmware` is always blocked.
- `set_charging_profile`, `remote_start`, and `remote_stop` include a digital-twin `dry_run` result before CSMS execution. The prediction sums online charger limits at configured voltage and phases; a start activates the target at its current limit (32 A if absent), while a stop conservatively leaves the load unchanged. Invalid snapshots fail closed.

The MCP service passes a fresh UTC timestamp and maintains per-agent activity in memory; activity is not persisted. Direct guard callers may supply activity to enforce rolling write-rate and blast-radius limits. No approval queue or audit persistence is implemented.

| Tool | Arguments | Behavior |
| --- | --- | --- |
| `list_chargers` | none | Guarded read; returns sanitized summaries. |
| `get_telemetry` | `charger_id` (`CP-\d{2}`) | Guarded read of one charger's state. |
| `get_faults` | `charger_id`, optional `limit` (1-20, default 20) | Guarded read of recent sanitized fault history. |
| `get_site_status` | none | Guarded read of configured limit, projected load, headroom, and per-charger limits. |
| `set_charging_profile` | `charger_id`, finite `limit_a`, `duration_min` (1-1440) | Enforces per-charger and projected site limits; includes projected load and headroom in `dry_run`. |
| `remote_start` | `charger_id`, `connector_id`, `id_tag` | Guarded write with projected target load in `dry_run`. |
| `remote_stop` | `charger_id`, `transaction_id` | Guarded write with conservative unchanged-load `dry_run`. |
| `reset_charger` | `charger_id`, `type` (`soft` or `hard`) | High-risk; requires human approval and is not executed in Phase 3. |
| `update_firmware` | `charger_id`, `url` | Always denied by policy (`BLOCKED_TOOL`). |

Unknown arguments are rejected before dispatch. Hardware text fields are normalized, stripped of control/format characters, length-limited, and returned as `{ "value": "...", "untrusted": true, "truncated": false }` (fault info 120 chars, vendor error code 50, vendor ID 40, model 40, firmware 50, and DataTransfer text 200).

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
import os
import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

async def main():
    async with httpx2.AsyncClient(
        headers={"Authorization": "Bearer " + os.environ["MCP_DEV_TOKEN"]}
    ) as http_client:
        async with streamable_http_client(
            "http://127.0.0.1:8000/mcp", http_client=http_client
        ) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                print(await session.call_tool("list_chargers", {}))
                print(await session.call_tool("get_telemetry", {"charger_id": "CP-01"}))
                print(await session.call_tool("remote_stop", {"charger_id": "CP-01", "transaction_id": 1}))

asyncio.run(main())
```

Without a registered MCP identity, guard decisions deny the call with `UNKNOWN_AGENT`. The local verifier is for development only; do not use it as a production identity provider.
