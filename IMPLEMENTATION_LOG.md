# ChargeGuard Implementation Log

## 2026-12-17

### Scope confirmed
- Implementing Phase 0 (scaffold) only, then stopping for review.
- Environment preference: local-first; Docker files remain optional.
- Docker and Docker Compose are unavailable in the current environment.
- Python reported by the environment: 3.12.3 (the specification requires Python 3.11+).

### Phase 0 progress
- [x] Created directory scaffold and Python package markers.
- [x] Pinned dependencies after checking available package versions.
- [x] Added placeholder test and verified `make setup && make test`.
- [x] Added an optional Docker Compose skeleton.
- [x] Mirrored specification markdown into `docs/`.
- [x] Recorded dependency decisions in `DECISIONS.md` and `docs/DECISIONS.md`.
- [x] Complete lint validation after package initialization.
- [x] Confirm Docker Compose remains unavailable in this environment.

### Validation evidence
- `make setup && make test`: passed; 1 placeholder test collected and passed.
- `make up`: completed the local compile check; Docker runtime unavailable.
- `make lint`: passed; Ruff passed and mypy reported no issues in 5 source directories.
- `make test`: passed; 1 placeholder test collected and passed.
- Docker Compose: not run because `docker` and `docker compose` are unavailable in the environment.

## Phase 0 completion

Completed the local Phase 0 scaffold. The implementation stops here for review, as requested. The next phase is the charger fleet simulator and CSMS implementation.

## Phase 1 request

The user confirmed proceeding to Phase 1 and selected:
- Separate CSMS and fleet processes.
- Real OCPP 1.6J WebSocket calls using `ocpp`.
- FastAPI fault/control API on port 8090.

### Phase 1 implementation
- Added `CsmsService` WebSocket server and internal HTTP API.
- Added a 5-charger fleet by default with boot, heartbeat, meter, status, transaction, reset, charging profile, firmware, and fault behavior.
- Added simulator control endpoints for fixtures, faults, data transfer, boot overrides, flooding, raw frames, and state.
- Added fixtures for idle and the three demo tasks.
- Added integration coverage for connection, telemetry, fault state, command round trips, reset, firmware, flooding, and raw-frame rejection.

### Phase 1 validation
- `make test`: 3 tests passed (1 placeholder, 1 fleet unit, 1 integration flow).
- `make lint`: Ruff passed; mypy passed across 15 source files.
- Standalone process smoke test was completed for CSMS/simulator startup and RemoteStart round trip.

### Phase 1 review
- Review scope: simulator, CSMS, integration tests, Makefile, and README.
- No blocking protocol or round-trip defects found in the tested flows.
- Revision: completed `.env.example` coverage for the simulator's CSMS URL and telemetry/load settings.
- Follow-up recommendation: strengthen malformed-frame and oversized-field tests in later scenarios, and keep the MCP credential transport decision explicit in Phase 2.

## Phase 2 implementation
- Implemented MCP 2.3.0 `MCPServer` with Streamable HTTP at `/mcp` on port 8000.
- Added `list_chargers`, `get_telemetry`, and `get_faults` read tools.
- Added fail-closed write stubs: `set_charging_profile`, `remote_start`, `remote_stop`, and `reset_charger`; each returns `GUARD_NOT_IMPLEMENTED` and never calls CSMS.
- Added strict argument validation and hardware text sanitization/wrapping.
- Added a local static bearer verifier for `MCP_DEV_TOKEN`; agent identity is read from MCP auth context, not tool arguments or raw headers.
- Added MCP tool documentation and generic-client verification instructions.

### Phase 2 validation
- `make test`: 11 tests passed after the Phase 2 catalog revision and raw-frame assertion regression fix.
- `make lint`: Ruff and mypy passed.
- Manual live verification passed with the CSMS and fleet running: the MCP endpoint listed all 7 tools, returned five chargers and CP-01 telemetry, and denied `remote_stop` with `GUARD_NOT_IMPLEMENTED`.

### Phase 2 review and suggestions
- Revision completed after review: added `get_site_status` and `update_firmware` to the Phase 2 catalog; `get_action_status` remains deferred to Phase 4.
- Keep the MCP static dev token only for local verification; replace it with a deployer-managed verifier before production use.
- Prefer the MCP SDK auth context over custom headers or tool arguments; this implementation follows that rule.
- Review untrusted text rendering and strict argument validation again before adding guard execution in Phase 3.

## Phase 4 request

The user approved starting Phase 4 with the digital twin first. React dashboard implementation is confirmed for later within Phase 4. At this step:
- Add `guard/twin.py` with fail-closed dry-run load prediction.
- Reuse the same projected-load formula and validation as the policy engine.
- Attach dry-run metadata to `set_charging_profile` responses without adding approvals or execution changes.
- Stop after the digital-twin slice and request review before Phase 4 approval/audit/dashboard work.

## Phase 3 request

The user confirmed proceeding to the guard core. Decisions:
- Keep the guard pure and synchronous; approvals remain out of scope until Phase 4.
- Use the starter envelope and agent identities from the specification.
- Wire all MCP write tools through the guard and remove the temporary `GUARD_NOT_IMPLEMENTED` bypass.
- Phase 3 will add no approval execution or audit persistence; only deterministic decisions and tests.

## Phase 3 implementation
- Added strict YAML policy loader and frozen typed guard dataclasses in `guard/policy.py`.
- Added starter `guard/envelope.yaml` and `guard/agents.yaml`.
- Implemented reason precedence and default-deny behavior for unknown agents/tools/args, charger/site limits, blast radius, rate limits, level gates, and high-risk approvals.
- Wired every MCP read/write operation through the guard; write execution occurs only on `allow`.
- L1 writes return proposals, L2/high-risk writes return pending approval decisions, and update-firmware is always blocked.
- Added unit/property coverage and MCP execution/non-execution checks.

### Phase 3 validation
- `make test`: 30 tests passed.
- `make lint`: Ruff passed; strict mypy passed across 22 source files.
- No approval queue or audit persistence was added; both remain Phase 4.

### Guard design suggestion
- Revision: MCP tools now maintain in-memory per-agent read/write activity and pass it to the pure guard. This closes the live rolling blast-radius/rate-limit gap found in review.
- Keep `now` and `RecentActivity` caller-supplied for purity; Phase 4 should maintain state but re-run the guard with fresh context at execution time.
- Bind approvals to an exact action hash and revalidate against the envelope before CSMS writes.

### Suggestions and notes
- Keep Docker/Compose optional until Phase 8; local process smoke tests are currently the reliable validation path.
- Before Phase 2, expose the MCP tool schemas from a stable in-process adapter rather than inventing credential transport.
- Docker remains unavailable in this environment, so final Compose validation is deferred.

## Phase 2 request

The user confirmed proceeding to Phase 2, selected Streamable HTTP on localhost, and requested manual verification while Phase 2 is being implemented.
- Credential transport: use MCP auth context if supported by the installed SDK; otherwise return to clarification before inventing credentials.

### Context
- The repository initially contained only markdown specification and task documents.
- `AGENTS.md` referenced by the specification is not present in the repository.
- The implementation will preserve the specification and add directly related project files.


## Phase 4 backend choices

The user selected SQLite plus a local human-only admin API, with guard revalidation at both approval and execution time. TTL remains the specification default of 600 seconds. One approver is sufficient for this demo. Approvals are invalidated on expiration or if the exact action hash or fresh guard context no longer permits execution.

Implementation scope for the next backend step:
- SQLite pending/approved/denied/expired state machine.
- SHA-256 binding to canonical exact action arguments.
- Fresh guard re-run before approval and execution.
- Append-only JSONL audit hash chain.
- Local admin API for approvals and audit/agent views.
- MCP `get_action_status` may be added as read-only status lookup, but no approval tool is exposed.

The implementation will stop after backend review, before the React dashboard.

## Phase 4 digital-twin slice

- Added `guard/twin.py` with immutable dry-run results, worst-case projected site load, headroom, and fail-closed validation.
- Wired profile changes, remote starts, and remote stops through the twin before any CSMS command; responses expose `dry_run` metadata. Over-limit actions are denied with `OVER_SITE_LIMIT`.
- Remote starts include the target charger at its current limit (32 A when absent); remote stops retain the pre-action load conservatively.
- Added dedicated calculation, invalid-snapshot, and MCP integration tests. No approvals, audit persistence, SQLite, or dashboard work was added.

## Phase 4 backend completion

- Added SQLite approval storage in `approval/store.py` with pending, approved, executed, failed, denied, and expired states.
- Bound pending actions to canonical argument SHA-256 hashes and a 600-second default TTL.
- Added approval and execution revalidation against a fresh CSMS snapshot and the pure guard.
- Added append-only JSONL audit chaining and approval/execution audit events.
- Added a localhost-only FastAPI admin API on port 8081 for approvals, audit, and agent views.
- Added `get_action_status` to the MCP catalog; no approval or human-admin capability was added to MCP.
- The React dashboard remains intentionally deferred for explicit review.

### Phase 4 backend validation
- `make test`: 40 tests passed.
- `make lint`: Ruff passed; strict mypy passed across 23 source files.
- SQLite lifecycle, action-hash mismatch, audit hash chain, and loopback-only admin API coverage were added.

## Phase 4 Approvals dashboard

- Scaffolded `dashboard/` with Vite 8.4.6, React 19.3.1, TypeScript 7.1.2, and Tailwind CSS 4.3.5.
- Implemented the pending approvals page only.
- Added a 5-second auto-refresh, pending list, responsive approval table, side drawer for action details, and local-only Approve/Deny controls.
- Vite proxies `/api` to the localhost admin API on port 8081, avoiding cross-origin configuration.
- `npm run build` passed.
- Completed navigation and pages for Approvals, Audit, Agents, and Site.
- Added the local admin `/site` endpoint for live fleet capacity and per-charger status.

### Approvals dashboard smoke verification
- The local admin API responded successfully on `127.0.0.1:8081`.
- The Vite dashboard started successfully on `127.0.0.1:5173`.
- The dashboard proxy returned `/api/agents` successfully.
- No external network or browser automation was used for this local verification.
