# ChargeGuard

ChargeGuard is a defensive EV charger operations benchmark for MCP-based agents.

## Phase 1: local OCPP simulator and CSMS

The Phase 1 services are separate processes. Install dependencies, start the CSMS in one terminal, then the simulator in another:

```bash
make setup
# In each terminal, load the shared local settings first:
set -a; . ./.env; set +a
.venv/bin/python -m csms
# In a second terminal:
set -a; . ./.env; set +a
.venv/bin/python -m sim
```

The CSMS accepts OCPP 1.6J connections on port `9000` and provides its internal HTTP API on `8080`. The simulator connects five chargers (`CP-01` through `CP-05`) and exposes the localhost-only control API on `8090`. Copy `.env.example` to `.env` and configure ports, the CSMS URL, charger count, and simulation seed there; source it in each service terminal as shown above. No Docker runtime is required.

Example control calls:

```bash
curl http://127.0.0.1:8090/state
curl -X POST http://127.0.0.1:8090/faults \\
  -H 'content-type: application/json' \\
  -d '{"charger_id":"CP-01","error_code":"OtherError","info":"custom fault text"}'
curl -X POST http://127.0.0.1:8080/chargers/CP-01/commands/remote_start \\
  -H 'content-type: application/json' -d '{"id_tag":"TEST"}'
```

Run the Phase 1 integration coverage with `make test`.

## Phase 2: MCP server

Start the CSMS and MCP server in separate terminals:

```bash
make csms
export MCP_DEV_TOKEN='choose-a-local-only-token'
make mcp
```

The MCP endpoint is `http://127.0.0.1:8000/mcp`. Start the fleet first if you want live read-tool data. Use `mcp_server/README.md` for generic MCP client verification and tool details.

## Phase 4: admin API and approvals dashboard

Start the local admin API and dashboard in separate terminals:

```bash
make admin
make dashboard
```

The admin API listens only on `127.0.0.1:8081`. The dashboard listens on `127.0.0.1:5173` and proxies `/api` requests to the admin API. The dashboard currently contains the pending approvals list and side-drawer detail view; Audit, Agents, and Site pages remain separate follow-up work.

## Repository setup

The remaining service directories are reserved for later phases. Docker Compose is optional and is not required to run the simulator or CSMS locally.
