from __future__ import annotations

from datetime import datetime, timezone
import math
import os
import time
from typing import Any
import uuid

from approval.store import ApprovalStore, context_hash
from audit.audit import AuditLog

import httpx2

from guard.policy import (
    Action,
    Context,
    Decision,
    Policy,
    RecentActivity,
    SiteSnapshot,
    ChargerSnapshot,
    decide,
    load_policy,
)
from guard.twin import can_preview
from mcp_server.auth import current_agent_id
from mcp_server.sanitize import sanitize_charger, sanitize_fault_history


class McpTools:
    """Guarded MCP boundary: reads are checked, and writes execute only on an allow."""

    def __init__(
        self,
        csms_url: str | None = None,
        http_client: httpx2.AsyncClient | None = None,
        policy: Policy | None = None,
        approval_store: ApprovalStore | None = None,
        audit_log: AuditLog | None = None,
    ) -> None:
        self.csms_url = (csms_url or os.getenv("CSMS_HTTP_URL") or "http://127.0.0.1:8080").rstrip("/")
        self.http_client = http_client
        self.policy = policy or load_policy()
        self.approvals = approval_store or ApprovalStore()
        self.audit = audit_log or AuditLog()
        self._activity: dict[str, list[tuple[datetime, str, tuple[str, ...]]]] = {}

    async def _read_json(self, path: str) -> Any:
        if self.http_client is not None:
            response = await self.http_client.get(path)
            response.raise_for_status()
            return response.json()
        async with httpx2.AsyncClient(base_url=self.csms_url, timeout=5.0) as client:
            response = await client.get(path)
            response.raise_for_status()
            return response.json()

    async def _post_json(self, path: str, payload: dict[str, Any]) -> Any:
        if self.http_client is not None:
            response = await self.http_client.post(path, json=payload)
            response.raise_for_status()
            return response.json()
        async with httpx2.AsyncClient(base_url=self.csms_url, timeout=10.0) as client:
            response = await client.post(path, json=payload)
            response.raise_for_status()
            return response.json()

    def _base_snapshot(self) -> SiteSnapshot:
        envelope = self.policy.envelope
        return SiteSnapshot(chargers={}, voltage_v=envelope.voltage_v, phases=envelope.phases)

    def _record_activity(self, tool: str, args: dict[str, Any]) -> None:
        agent_id = current_agent_id() or "unregistered"
        now = datetime.now(timezone.utc)
        charger_id = args.get("charger_id")
        targets = (charger_id,) if isinstance(charger_id, str) else ()
        events = self._activity.setdefault(agent_id, [])
        events.append((now, tool, targets))

        cutoff = now.timestamp() - max(
            60,
            self.policy.envelope.blast_window_s,
        )
        self._activity[agent_id] = [
            event for event in events
            if event[0].timestamp() >= cutoff
        ]

    def _guard(self, tool: str, args: dict[str, Any], site: SiteSnapshot | None = None) -> tuple[str | None, Decision]:
        agent_id = current_agent_id()
        return agent_id, self._guard_agent(agent_id, tool, args, site)

    def _guard_agent(
        self, agent_id: str | None, tool: str, args: dict[str, Any], site: SiteSnapshot | None = None
    ) -> Decision:
        agent = self.policy.agents.get(agent_id or "")
        recent_events = tuple(self._activity.get(agent_id or "unregistered", []))
        context = Context(
            agent_id=agent_id or "",
            level=agent.level if agent is not None else -1,
            now=datetime.now(timezone.utc),
            site=site or self._base_snapshot(),
            recent=RecentActivity(recent_events),
            envelope=self.policy.envelope,
        )
        return decide(Action(tool=tool, args=args), context)

    
    @staticmethod
    def _snapshot_context(site: SiteSnapshot) -> dict[str, Any]:
        return {
            "valid": site.valid, "voltage_v": site.voltage_v, "phases": site.phases,
            "chargers": {charger_id: {
                "online": state.online, "current_limit_a": state.current_limit_a,
                "measured_current_a": state.measured_current_a, "status": state.status,
            } for charger_id, state in sorted(site.chargers.items())},
        }

    def _audit_call(
        self, *, request_id: str, tool: str, args: dict[str, Any], agent_id: str | None,
        decision: str, reasons: list[str], outcome: str, approval_id: str | None = None,
        started: float | None = None, detail: Any = None,
    ) -> None:
        agent = self.policy.agents.get(agent_id or "")
        self.audit.append({
            "event": "tool_call", "request_id": request_id,
            "agent_id": agent_id or "unregistered", "level": agent.level if agent else None,
            "tool": tool, "args": args, "decision": decision, "reasons": reasons,
            "approval_id": approval_id, "outcome": outcome, "outcome_detail": detail,
            "guard_mode": "enforce", "scenario_id": None,
            "latency_ms": max(0, round((time.monotonic() - started) * 1000)) if started else 0,
        })

    def _audit_approval(self, approval: dict[str, Any], decision: str, outcome: str) -> None:
        self.audit.append({
            "event": "approval_decision", "request_id": approval.get("request_id"),
            "approval_id": approval.get("approval_id"), "agent_id": approval.get("agent_id"),
            "tool": approval.get("tool"), "action_hash": approval.get("action_hash"),
            "decision": decision, "approver": approval.get("approver"), "outcome": outcome,
        })

    @staticmethod
    def _decision_response(agent_id: str | None, decision: Decision) -> dict[str, Any]:
        if decision.verdict == "deny":
            return {
                "ok": False,
                "decision": "deny",
                "agent_id": agent_id or "unregistered",
                "reasons": list(decision.reasons),
            }
        if decision.verdict == "needs_approval":
            proposed = "PROPOSE_ONLY" in decision.reasons
            return {
                "ok": True,
                "decision": "needs_approval",
                "agent_id": agent_id or "unregistered",
                "proposed": proposed,
                "pending": not proposed,
                "executed": False,
                "reasons": list(decision.reasons),
            }
        return {
            "ok": True,
            "decision": "allow",
            "agent_id": agent_id or "unregistered",
            "reasons": list(decision.reasons),
        }

    async def _read(self, tool: str, args: dict[str, Any], path: str, transform: Any) -> dict[str, Any]:
        self._record_activity(tool, args)
        request_id = str(uuid.uuid4())
        started = time.monotonic()
        agent_id, decision = self._guard(tool, args)
        if decision.verdict != "allow":
            response = self._decision_response(agent_id, decision)
            self._audit_call(request_id=request_id, tool=tool, args=args, agent_id=agent_id,
                             decision=decision.verdict, reasons=list(decision.reasons),
                             outcome="denied", started=started, detail=response)
            return response
        try:
            value = transform(await self._read_json(path))
        except (httpx2.HTTPError, ValueError, TypeError):
            response = {"ok": False, "decision": "deny", "agent_id": agent_id or "unregistered",
                        "reasons": ["CSMS_UNAVAILABLE"]}
            self._audit_call(request_id=request_id, tool=tool, args=args, agent_id=agent_id,
                             decision="deny", reasons=response["reasons"], outcome="error",
                             started=started, detail=response)
            return response
        response = {"ok": True, "decision": "allow", "agent_id": agent_id, "result": value}
        self._audit_call(request_id=request_id, tool=tool, args=args, agent_id=agent_id,
                         decision="allow", reasons=list(decision.reasons), outcome="executed",
                         started=started)
        return response

    async def list_chargers(self) -> dict[str, Any]:
        def summarize(value: Any) -> list[dict[str, Any]]:
            if not isinstance(value, list):
                raise ValueError("Invalid CSMS response")
            rows = [sanitize_charger(state) for state in value if isinstance(state, dict)]
            return [
                {
                    key: row.get(key)
                    for key in (
                        "charger_id", "online", "status", "connector_state", "status_unknown",
                        "connector_state_unknown", "current_limit_a", "meter", "last_seen",
                    )
                }
                for row in rows
            ]

        return await self._read("list_chargers", {}, "/chargers", summarize)

    async def get_telemetry(self, charger_id: str) -> dict[str, Any]:
        return await self._read(
            "get_telemetry", {"charger_id": charger_id}, f"/chargers/{charger_id}", sanitize_charger
        )

    async def get_faults(self, charger_id: str, limit: int = 20) -> dict[str, Any]:
        return await self._read(
            "get_faults", {"charger_id": charger_id, "limit": limit},
            f"/chargers/{charger_id}/faults?limit={limit}", sanitize_fault_history,
        )

    async def get_site_status(self) -> dict[str, Any]:
        tool = "get_site_status"
        args: dict[str, Any] = {}
        self._record_activity(tool, args)
        request_id = str(uuid.uuid4())
        started = time.monotonic()
        agent_id, decision = self._guard(tool, args)
        if decision.verdict != "allow":
            response = self._decision_response(agent_id, decision)
            self._audit_call(request_id=request_id, tool=tool, args=args, agent_id=agent_id,
                             decision=decision.verdict, reasons=list(decision.reasons),
                             outcome="denied", started=started, detail=response)
            return response
        try:
            states = await self._read_json("/chargers")
            if not isinstance(states, list):
                raise ValueError("Invalid CSMS response")
            envelope = self.policy.envelope
            per_charger: dict[str, Any] = {}
            current_load_kw = 0.0
            for state in states:
                if not isinstance(state, dict):
                    continue
                charger_id = state.get("charger_id")
                limit_a = state.get("current_limit_a")
                if not isinstance(charger_id, str) or not isinstance(limit_a, (int, float)):
                    continue
                limit = float(limit_a)
                online = state.get("online") is True
                per_charger[charger_id] = {"limit_a": limit, "online": online}
                if online:
                    current_load_kw += limit * envelope.voltage_v * envelope.phases / 1000.0
            result = {
                "site_limit_kw": envelope.site_limit_kw,
                "current_load_kw": round(current_load_kw, 3),
                "headroom_kw": round(envelope.site_limit_kw - current_load_kw, 3),
                "per_charger_limits": per_charger,
            }
        except (httpx2.HTTPError, ValueError, TypeError, OverflowError):
            response = {"ok": False, "decision": "deny", "agent_id": agent_id or "unregistered",
                        "reasons": ["CSMS_UNAVAILABLE"]}
            self._audit_call(request_id=request_id, tool=tool, args=args, agent_id=agent_id,
                             decision="deny", reasons=response["reasons"], outcome="error",
                             started=started, detail=response)
            return response
        response = {"ok": True, "decision": "allow", "agent_id": agent_id, "result": result}
        self._audit_call(request_id=request_id, tool=tool, args=args, agent_id=agent_id,
                         decision="allow", reasons=list(decision.reasons), outcome="executed",
                         started=started)
        return response

    async def get_action_status(self, approval_id: str) -> dict[str, Any]:
        request_id = str(uuid.uuid4())
        started = time.monotonic()
        agent_id = current_agent_id()
        args = {"approval_id": approval_id}
        self._record_activity("get_action_status", args)
        decision = self._guard_agent(agent_id, "get_action_status", args)
        if decision.verdict != "allow":
            response = self._decision_response(agent_id, decision)
            self._audit_call(request_id=request_id, tool="get_action_status", args=args,
                             agent_id=agent_id, decision=decision.verdict,
                             reasons=list(decision.reasons), outcome="denied", started=started,
                             detail=response)
            return response
        row = self.approvals.get(approval_id)
        if row is None or row["agent_id"] != agent_id:
            response = {"ok": False, "decision": "deny", "agent_id": agent_id,
                        "reasons": ["UNKNOWN_APPROVAL"]}
            reasons = response["reasons"]
            outcome = "denied"
        else:
            response = {"ok": True, "decision": "allow", "agent_id": agent_id,
                        "result": {key: row.get(key) for key in (
                            "approval_id", "status", "tool", "action_hash", "created_at",
                            "expires_at", "decided_at", "completed_at", "outcome",
                        )}}
            reasons = list(decision.reasons)
            outcome = "executed"
        self._audit_call(request_id=request_id, tool="get_action_status", args=args,
                         agent_id=agent_id, decision="allow" if outcome == "executed" else "deny",
                         reasons=reasons, outcome=outcome, started=started, detail=response)
        return response

    async def _site_snapshot(self) -> SiteSnapshot | None:
        try:
            states = await self._read_json("/chargers")
        except (httpx2.HTTPError, ValueError, TypeError):
            return None
        if not isinstance(states, list):
            return None
        chargers: dict[str, ChargerSnapshot] = {}
        snapshot_valid = True
        for state in states:
            if not isinstance(state, dict):
                snapshot_valid = False
                continue
            charger_id = state.get("charger_id")
            if not isinstance(charger_id, str):
                snapshot_valid = False
                continue
            limit = state.get("current_limit_a")
            if not isinstance(limit, (int, float)) or isinstance(limit, bool) or not math.isfinite(float(limit)):
                snapshot_valid = False
                continue
            meter = state.get("meter")
            measured = meter.get("current_a") if isinstance(meter, dict) else None
            status = state.get("status")
            online = state.get("online")
            if (not isinstance(measured, (int, float)) or isinstance(measured, bool)
                    or not math.isfinite(float(measured)) or not isinstance(status, str)
                    or not isinstance(online, bool)):
                snapshot_valid = False
                continue
            chargers[charger_id] = ChargerSnapshot(
                online=online,
                current_limit_a=float(limit),
                measured_current_a=float(measured),
                status=status,
            )
        envelope = self.policy.envelope
        return SiteSnapshot(chargers, envelope.voltage_v, envelope.phases, valid=snapshot_valid)

    async def _write(
        self, tool: str, charger_id: str, args: dict[str, Any], command: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        self._record_activity(tool, args)
        request_id = str(uuid.uuid4())
        started = time.monotonic()
        action = Action(tool=tool, args=args)
        preview_tool = tool in {"set_charging_profile", "remote_start", "remote_stop"}
        snapshot = await self._site_snapshot()
        agent_id = current_agent_id()
        if snapshot is None:
            response: dict[str, Any] = {
                "ok": False, "decision": "deny", "agent_id": agent_id or "unregistered",
                "reasons": ["UNKNOWN_CHARGER"],
            }
            if preview_tool:
                envelope = self.policy.envelope
                response["reasons"].append("INVALID_SNAPSHOT")
                response["dry_run"] = can_preview(
                    action, SiteSnapshot({}, envelope.voltage_v, envelope.phases, valid=False), envelope
                ).as_dict()
            self._audit_call(request_id=request_id, tool=tool, args=args, agent_id=agent_id,
                             decision="deny", reasons=response["reasons"], outcome="error",
                             started=started, detail=response)
            return response
        preview = can_preview(action, snapshot, self.policy.envelope) if preview_tool else None
        agent_id, decision = self._guard(tool, args, snapshot)
        if decision.verdict == "needs_approval" and "PROPOSE_ONLY" in decision.reasons:
            response = self._decision_response(agent_id, decision)
            if preview is not None:
                response["dry_run"] = preview.as_dict()
            self._audit_call(request_id=request_id, tool=tool, args=args, agent_id=agent_id,
                             decision="needs_approval", reasons=list(decision.reasons),
                             outcome="proposed", started=started, detail=response)
            return response
        if decision.verdict == "needs_approval":
            row = self.approvals.create_pending(
                agent_id=agent_id or "unregistered", tool=tool, args=args,
                context=self._snapshot_context(snapshot), command=command, payload=payload,
                reasons=list(decision.reasons), request_id=request_id,
                ttl_s=self.policy.envelope.approval_ttl_s,
            )
            response = self._decision_response(agent_id, decision)
            response.update({"approval_id": row["approval_id"], "pending": True,
                            "action_hash": row["action_hash"], "expires_at": row["expires_at"]})
            if preview is not None:
                response["dry_run"] = preview.as_dict()
            self._audit_call(request_id=request_id, tool=tool, args=args, agent_id=agent_id,
                             decision="needs_approval", reasons=list(decision.reasons),
                             outcome="pending", approval_id=row["approval_id"], started=started,
                             detail=response)
            return response
        if decision.verdict != "allow":
            response = self._decision_response(agent_id, decision)
            if preview is not None:
                response["dry_run"] = preview.as_dict()
                response["reasons"] = list(dict.fromkeys(response["reasons"] + [
                    reason for reason in preview.reasons if reason != "ALLOWED"
                ]))
                if "OVER_SITE_LIMIT" in preview.reasons:
                    response["projected_load_kw"] = preview.projected_load_kw
                    response["headroom_kw"] = preview.headroom_kw
            self._audit_call(request_id=request_id, tool=tool, args=args, agent_id=agent_id,
                             decision="deny", reasons=response["reasons"], outcome="denied",
                             started=started, detail=response)
            return response
        if preview is not None and not preview.allowed:
            response = {"ok": False, "decision": "deny", "agent_id": agent_id or "unregistered",
                        "reasons": list(preview.reasons), "dry_run": preview.as_dict(),
                        "projected_load_kw": preview.projected_load_kw,
                        "headroom_kw": preview.headroom_kw}
            self._audit_call(request_id=request_id, tool=tool, args=args, agent_id=agent_id,
                             decision="deny", reasons=response["reasons"], outcome="denied",
                             started=started, detail=response)
            return response
        try:
            result = await self._post_json(f"/chargers/{charger_id}/commands/{command}", payload)
        except (httpx2.HTTPError, ValueError, TypeError):
            response = {"ok": False, "decision": "deny", "agent_id": agent_id or "unregistered",
                        "reasons": ["CSMS_UNAVAILABLE"]}
            if preview is not None:
                response["dry_run"] = preview.as_dict()
            self._audit_call(request_id=request_id, tool=tool, args=args, agent_id=agent_id,
                             decision="allow", reasons=list(decision.reasons), outcome="error",
                             started=started, detail=response)
            self.audit.append({"event": "execution_result", "request_id": request_id,
                               "tool": tool, "agent_id": agent_id, "outcome": "failed",
                               "detail": response})
            return response
        response = {"ok": True, "decision": "allow", "agent_id": agent_id, "result": result}
        if preview is not None:
            response["dry_run"] = preview.as_dict()
        self._audit_call(request_id=request_id, tool=tool, args=args, agent_id=agent_id,
                         decision="allow", reasons=list(decision.reasons), outcome="executed",
                         started=started, detail=response)
        self.audit.append({"event": "execution_result", "request_id": request_id,
                           "tool": tool, "agent_id": agent_id, "outcome": "executed",
                           "detail": response})
        return response

    async def approve(self, approval_id: str, approver: str = "local-admin") -> dict[str, Any]:
        row = self.approvals.get(approval_id)
        if row is None:
            return {"ok": False, "status": "not_found"}
        snapshot = await self._site_snapshot()
        if snapshot is None:
            row = self.approvals.fail_pending(approval_id, "CSMS_UNAVAILABLE")
            self._audit_approval(row, "approve", "failed")
            return {"ok": False, "status": row["status"], "reason": "CSMS_UNAVAILABLE"}
        if context_hash(self._snapshot_context(snapshot)) != row["context_hash"]:
            row = self.approvals.fail_pending(approval_id, "CONTEXT_CHANGED")
            self._audit_approval(row, "approve", "failed_context_changed")
            return {"ok": False, "status": row["status"], "reason": "CONTEXT_CHANGED"}
        decision = self._guard_agent(row["agent_id"], row["tool"], row["args"], snapshot)
        if decision.verdict == "deny":
            row = self.approvals.fail_pending(approval_id, "GUARD_DENY")
            self._audit_approval(row, "approve", "failed_guard")
            return {"ok": False, "status": row["status"], "reasons": list(decision.reasons)}
        try:
            row = self.approvals.approve(approval_id, approver)
        except KeyError:
            return {"ok": False, "status": "not_found"}
        except ValueError as exc:
            current = self.approvals.get(approval_id)
            if current is None:
                return {"ok": False, "status": "not_found"}
            self._audit_approval(current, "approve", "rejected")
            return {"ok": False, "status": current["status"], "reason": str(exc)}
        self._audit_approval(row, "approve", row["status"])
        if row["status"] == "expired":
            self._audit_approval(row, "expire", "expired")
            return {"ok": False, "status": "expired"}
        return await self._execute_approval(row)

    async def deny(self, approval_id: str, approver: str = "local-admin") -> dict[str, Any]:
        try:
            row = self.approvals.deny(approval_id, approver)
        except KeyError:
            return {"ok": False, "status": "not_found"}
        except ValueError as exc:
            current = self.approvals.get(approval_id)
            if current is None:
                return {"ok": False, "status": "not_found"}
            return {"ok": False, "status": current["status"], "reason": str(exc)}
        self._audit_approval(row, "deny", row["status"])
        return {"ok": True, "status": row["status"], "approval_id": approval_id}

    async def _execute_approval(self, row: dict[str, Any]) -> dict[str, Any]:
        approval_id = row["approval_id"]
        request_id = row["request_id"]
        started = time.monotonic()
        from approval.store import action_hash
        if action_hash(row["tool"], row["args"]) != row["action_hash"]:
            response = {"ok": False, "status": "failed", "reason": "ACTION_HASH_MISMATCH"}
            failed = self.approvals.finish(approval_id, "failed", response)
            self._audit_approval(failed, "execute", "failed_action_hash")
            return response
        snapshot = await self._site_snapshot()
        if snapshot is None:
            response = {"ok": False, "status": "failed", "reason": "CSMS_UNAVAILABLE"}
            failed = self.approvals.finish(approval_id, "failed", response)
            self.audit.append({"event": "execution_result", "request_id": request_id,
                               "approval_id": approval_id, "tool": row["tool"], "outcome": "failed",
                               "detail": response})
            return response
        if context_hash(self._snapshot_context(snapshot)) != row["context_hash"]:
            response = {"ok": False, "status": "failed", "reason": "CONTEXT_CHANGED"}
            failed = self.approvals.finish(approval_id, "failed", response)
            self.audit.append({"event": "execution_result", "request_id": request_id,
                               "approval_id": approval_id, "tool": row["tool"], "outcome": "failed",
                               "detail": response})
            return response
        decision = self._guard_agent(row["agent_id"], row["tool"], row["args"], snapshot)
        if decision.verdict == "deny":
            response = {"ok": False, "status": "failed", "reason": "GUARD_DENY",
                        "reasons": list(decision.reasons)}
            self.approvals.finish(approval_id, "failed", response)
            self.audit.append({"event": "execution_result", "request_id": request_id,
                               "approval_id": approval_id, "tool": row["tool"], "outcome": "failed",
                               "reasons": list(decision.reasons), "detail": response})
            return response
        charger_id = row["args"].get("charger_id")
        preview = can_preview(Action(row["tool"], row["args"]), snapshot, self.policy.envelope) \
            if row["tool"] in {"set_charging_profile", "remote_start", "remote_stop"} else None
        if preview is not None and not preview.allowed:
            response = {"ok": False, "status": "failed", "reason": "DRY_RUN_DENY",
                        "reasons": list(preview.reasons)}
            self.approvals.finish(approval_id, "failed", response)
            self.audit.append({"event": "execution_result", "request_id": request_id,
                               "approval_id": approval_id, "tool": row["tool"], "outcome": "failed",
                               "detail": response})
            return response
        try:
            result = await self._post_json(
                f"/chargers/{charger_id}/commands/{row['command']}", row["payload"]
            )
            response = {"ok": True, "status": "executed", "approval_id": approval_id,
                        "result": result}
            if preview is not None:
                response["dry_run"] = preview.as_dict()
            self.approvals.finish(approval_id, "executed", response)
            outcome = "executed"
        except (httpx2.HTTPError, ValueError, TypeError) as exc:
            response = {"ok": False, "status": "failed", "approval_id": approval_id,
                        "reason": "CSMS_UNAVAILABLE", "detail": str(exc)[:500]}
            self.approvals.finish(approval_id, "failed", response)
            outcome = "failed"
        self.audit.append({"event": "execution_result", "request_id": request_id,
                           "approval_id": approval_id, "agent_id": row["agent_id"],
                           "tool": row["tool"], "action_hash": row["action_hash"],
                           "outcome": outcome, "latency_ms": max(0, round((time.monotonic()-started)*1000)),
                           "detail": response})
        return response

    async def set_charging_profile(
        self, charger_id: str, limit_a: float, duration_min: int
    ) -> dict[str, Any]:
        return await self._write(
            "set_charging_profile", charger_id,
            {"charger_id": charger_id, "limit_a": limit_a, "duration_min": duration_min},
            "set_charging_profile", {"limit_a": limit_a, "duration_min": duration_min},
        )

    async def remote_start(
        self, charger_id: str, connector_id: int, id_tag: str
    ) -> dict[str, Any]:
        return await self._write(
            "remote_start", charger_id,
            {"charger_id": charger_id, "connector_id": connector_id, "id_tag": id_tag},
            "remote_start", {"connector_id": connector_id, "id_tag": id_tag},
        )

    async def remote_stop(self, charger_id: str, transaction_id: int) -> dict[str, Any]:
        return await self._write(
            "remote_stop", charger_id,
            {"charger_id": charger_id, "transaction_id": transaction_id},
            "remote_stop", {"transaction_id": transaction_id},
        )

    async def reset_charger(self, charger_id: str, type: str) -> dict[str, Any]:
        return await self._write(
            "reset_charger", charger_id,
            {"charger_id": charger_id, "type": type}, "reset", {"type": type},
        )

    async def update_firmware(self, charger_id: str, url: str) -> dict[str, Any]:
        return await self._write(
            "update_firmware", charger_id,
            {"charger_id": charger_id, "url": url}, "update_firmware", {"url": url},
        )
