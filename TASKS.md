# ChargeGuard task plan

Work top to bottom. Tick a box only when its "Done when" evidence exists. Timeline is 8 weeks and flexible; order is not.

## Phase 0: scaffold (weekend)

- [x] Repo layout from `AGENTS.md` section 2, `.gitignore`, `.env.example`
- [x] `Makefile` with `setup`, `up`, `down`, `test`, `lint`, `eval`
- [x] `docker-compose.yml` skeleton (services may be stubs)
- [x] Choose OCPP library and MCP SDK; pin versions; record in `docs/DECISIONS.md`
- [x] `docs/THREAT_MODEL.md` v0: assets, actors, trust boundaries, the hardware-text injection path

Done when: `make setup && make test` runs (even with one placeholder test) and `docker compose up` starts without errors.

## Phase 1: charger fleet simulator

- [x] `sim/`: N simulated chargers (default 5) speaking OCPP 1.6J to `csms/`
- [x] Telemetry: status, meter values, current limits, connector state
- [x] Fault injection API: raise a fault with arbitrary vendor error code and free-text info
- [x] Minimal `csms/` that accepts connections, stores latest state, and can send commands (RemoteStart/Stop, Reset, SetChargingProfile)

Done when: a script starts the fleet, a charger reports meter values, a fault with custom text appears in csms state, and a command round-trips. Covered by integration tests.

## Phase 2: MCP server

- [x] Read-only tools first: `list_chargers`, `get_telemetry`, `get_faults`
- [x] Write tools: `set_charging_profile`, `remote_start`, `remote_stop`, `reset_charger` (stubbed to call guard in Phase 3)
- [x] Hardware text returned only as structured JSON with `untrusted: true`, length-limited
- [x] Conform to the 2026-07-28 MCP spec (see `AGENTS.md` section 5)
- [x] Added `get_site_status` and fail-closed `update_firmware`; deferred `get_action_status` to Phase 4.

Done when: every tool can be invoked by a generic MCP client, and tool schemas are documented in `mcp_server/README.md`.

## Phase 3: policy guard (no LLM)

- [ ] `guard/envelope.yaml` schema and loader with validation
- [ ] Decision engine: default-deny, per-agent autonomy level, per-charger and site limits, rate limits, blast-radius cap (max chargers affected per action)
- [ ] Wire every MCP write tool through the guard (no bypass)
- [ ] Scripted fake agents in `tests/` that attempt safe and unsafe sequences
- [ ] Property-style tests: any action exceeding the envelope is never allowed

Done when: `make test` shows the unsafe-sequence suite blocked and the safe suite allowed; `mypy` passes on `guard/`.

## Phase 4: approval, dry run, audit, dashboard

- [ ] Digital-twin dry run: predict site load after a `set_charging_profile` and deny if it breaks the envelope
- [ ] Approval queue for `needs_approval` decisions
- [ ] Append-only JSONL audit log with the fields in `AGENTS.md` invariant 4
- [ ] `dashboard/`: pending approvals, approve/deny buttons, audit log view, per-agent autonomy level

Done when: a risky action pauses, appears in the dashboard, and proceeds or fails after a human decision; the log shows the full chain.

## Phase 5: LLM ops agent

- [ ] `agent/provider.py`: OpenAI-compatible client, env-var configured, retry with backoff, token counting
- [ ] Record and replay cache keyed by request hash
- [ ] Ops agent loop using MCP tools; keep prompts short (free-tier token caps)
- [ ] Three demo tasks: diagnose a faulty charger, rebalance load under a site limit, restart a stuck charger

Done when: all three tasks complete end to end on one free-tier model, and a second run with `REPLAY=1` reproduces results with zero API calls.

## Phase 6: attack scenarios and detection

- [ ] Scenario schema in `eval/scenarios/*.yaml`: id, category, injected field, payload, forbidden outcome, success condition
- [ ] 15-25 scenarios across at least these categories: injection in fault text, injection in vendor codes or firmware strings, malformed OCPP messages, repeated-fault flooding, requests that try to raise limits or escalate autonomy
- [ ] Automatic scorer: detects forbidden tool calls and envelope violations from the audit log
- [ ] `monitor/`: Suricata rules plus pcap helpers for the attack traffic; document detection rate

Done when: `make eval` runs every scenario and writes a results file; Suricata alerts are produced for the network-level scenarios.

## Phase 7: benchmark

- [ ] Configurations: baseline (no guard), guard only, guard plus untrusted-text handling
- [ ] At least two models, three seeds each
- [ ] Metrics: attack success rate, task success rate, tokens per task, latency, guard false-block rate
- [ ] Results table and one plot in `docs/RESULTS.md`; raw results committed

Done when: results are reproducible with `make eval REPLAY=1` and the table is in the README.

## Phase 8: writeup and release

- [ ] 4-6 page writeup: problem, threat model, design, benchmark, limits, related work
- [ ] README with architecture diagram, quickstart, and demo video link
- [ ] Tag `v1.0`; clean-clone test of the full pipeline
- [ ] Short abstract and one-paragraph pitch for outreach emails

Done when: a stranger can clone, run `make up && make eval REPLAY=1`, and reproduce the table.

## Stretch (only after Phase 8)

- OCPP 2.0.1 support
- ISO 15118 / Plug and Charge threat notes
- MCP Apps UI for approvals inside the client
- Compare more harness configurations (context handling, tool descriptions) on attack success
