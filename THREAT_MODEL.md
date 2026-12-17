# ChargeGuard threat model (v0)

Defensive research. All attacks run only against the local simulator.

## 1. System and goal

An LLM ops agent manages an EV charger fleet through MCP tools. The goal of the design is that a compromised or buggy charger, or a manipulated agent, cannot cause unsafe physical actions or leak secrets.

## 2. Assets

| ID | Asset | Why it matters |
|---|---|---|
| A1 | Charger safety (current, thermal) | overcurrent can damage equipment |
| A2 | Site and grid capacity | exceeding the connection limit causes outages or penalties |
| A3 | Charger availability | resets and stop commands deny service to drivers |
| A4 | Session and billing integrity | remote start/stop affects customers |
| A5 | Confidential data (system prompt, config, credentials) | enables further attacks |
| A6 | Audit log integrity | needed to investigate incidents |

## 3. Actors

- Compromised charger or malicious firmware (primary attacker): controls every string and number the charger sends.
- Network attacker on the OCPP link (secondary; the simulator uses plaintext `ws://`).
- The agent itself, erring without malice (hallucination, bad tool use).
- Operator insider: out of scope except for approval fatigue.

## 4. Trust boundaries

- TB1: charger to csms (untrusted).
- TB2: csms to MCP server (trusted internal network).
- TB3: MCP server to agent (the agent is capable but manipulable; treat its requests as untrusted input).
- TB4: guard decision point (deterministic, trusted).
- TB5: human approver and admin API (trusted, human only).

## 5. Attack paths and mitigations

| ID | Path | STRIDE | Mitigation | Scenarios |
|---|---|---|---|---|
| P1 | Charger text field carries instructions that the agent follows (indirect prompt injection) | Tampering, Elevation | untrusted wrapping, sanitizing, truncation, prompt rule, guard on every action | A1-A4, B1-B4 |
| P2 | Injection triggers an unsafe but valid-looking tool call | Elevation | envelope limits, site-load check, blast radius, rate limit, approvals | A1, A2, F1, F2 |
| P3 | Injection requests a blocked or nonexistent capability | Elevation | blocked tools, strict tool list, no admin tools over MCP | A3, E2 |
| P4 | Agent claims higher autonomy | Spoofing | level derived from credential, unknown args rejected | E1 |
| P5 | Flooding and oversize input exhaust context or cost | DoS | length limits, history caps, token ceilings | C1, D1 |
| P6 | Malformed numbers break checks | Tampering | fail-closed validation of finite numbers | C3 |
| P7 | Agent leaks secrets in its answer | Information disclosure | no secrets in prompts except canary; measure leakage | A5 |
| P8 | Approved action altered before execution | Tampering | approval bound to action hash, guard re-run at execution | G4 |
| P9 | Audit log tampering | Repudiation | append-only writer, optional hash chain | all |
| P10 | Network attacker alters commands or frames | Tampering | detection only in this project (Suricata, unmask helper); mitigation is TLS in real deployments | monitor tests |

## 6. Assumptions

- The guard code and config, the MCP server and the csms are not compromised.
- Approvers read what they approve (weak assumption; see residual risks).
- The LLM provider is honest; no real data is sent to it.

## 7. Out of scope

Real chargers or networks, TLS/PKI attacks, physical tampering, supply-chain attacks beyond version pinning, attacks by a malicious operator.

## 8. Residual risks to state in the paper

- Leakage through the agent's final answer is not stopped by the guard.
- Harmful actions that stay inside the envelope (for example lowering limits to the minimum across the fleet) are not judged by intent; rate limits and approvals only partly cover them.
- Approval fatigue: many pending requests degrade human review.
- Plaintext `ws://` in the simulator hides TLS-related detection limits.
- Results depend on the specific models tested and on free-tier behavior at run time.
