# Decisions

Format: ID, date, decision, reason, alternatives. Add a new entry for every design change.

## D-001 (2026-12-16): OCPP 1.6J first
Simpler, widely deployed, enough for the research question. Alternative: 2.0.1 (stretch goal).

## D-002 (2026-12-16): Guard is a pure, synchronous function
Deterministic and exhaustively testable. Rate-limit and site state are passed in via context. Alternative: stateful guard (rejected: harder to test and reason about).

## D-003 (2026-12-16): Guard lives in the MCP server layer, not the csms
Single choke point for every agent action (invariant 2). The csms HTTP API is internal only.

## D-004 (2026-12-16): Agent level comes from credential, never from arguments
Prevents self-escalation (scenario E1).

## D-005 (2026-12-16): Tool surface is high-level
The agent supplies a few validated arguments; the server builds OCPP payloads. Reduces what an injected instruction can express.

## D-006 (2026-12-16): Eval-only baseline switches
`GUARD_MODE=off` and `TELEMETRY_MODE=raw` exist only to measure the unprotected baseline. They are selectable only from the eval runner, never default, and print a warning. This is the single sanctioned exception to "no bypass".

## D-007 (2026-12-16): Offline Suricata on pcap, plus unmask helper
Reproducible on any laptop. WebSocket client frames are masked, so content rules need a decoder. To be verified in Phase 6.

## D-008 (2026-12-16): Free-tier OpenAI-compatible providers, record/replay
Zero cost and reproducible. Native function calling preferred; JSON-action fallback if a model lacks it (record the choice when made).

## D-009 (2026-12-16): Audit log is JSONL with optional hash chain
Simple, greppable, tamper-evident.

## D-010 (2026-12-16): SQLite for approvals
No extra service; adequate for a single-node demo.

## D-012 (2026-12-17): Phase 3 guard as pure synchronous policy
The guard receives `now`, site snapshot, recent activity, envelope, and agent identity as inputs and only returns a verdict. This makes boundaries testable and prevents clock/state side effects inside policy checks. Approval storage and execution are deferred to Phase 4. Alternative: stateful guard (rejected for hidden state and harder property testing).

## D-011 (2026-12-17): Library and SDK versions
Pinned for Phase 0: OCPP 2.2.0, MCP SDK 2.3.0, FastAPI 0.168.1, Uvicorn 0.38.0, and WebSockets 17.4. Suricata is deferred to Phase 6 because Docker/Suricata is not installed and the task explicitly requires validation against the installed image. Alternatives: OCPP 1.6 support remains the protocol target through the OCPP 1.6J feature set; MCP 1.x was not used because the available 2.3.0 package is newer and matches the repository's current date.
