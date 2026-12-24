from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from approval.store import ApprovalStore, action_hash
from audit.audit import AuditLog
from mcp_server.service import McpTools


@pytest.mark.unit
def test_approval_lifecycle_action_hash_and_expiry(tmp_path) -> None:
    store = ApprovalStore(tmp_path / "approvals.db")
    args = {"charger_id": "CP-03", "type": "soft"}
    row = store.create_pending(
        agent_id="dev-agent",
        tool="reset_charger",
        args=args,
        context={"valid": True},
        command="reset",
        payload=args,
        reasons=["HIGH_RISK_NEEDS_APPROVAL"],
        request_id="request-1",
        ttl_s=600,
    )
    assert row["status"] == "pending"
    assert row["action_hash"] == action_hash("reset_charger", args)
    approved = store.approve(row["approval_id"], "local-admin")
    assert approved["status"] == "approved"
    executed = store.finish(row["approval_id"], "executed", {"ok": True})
    assert executed["status"] == "executed"

    pending = store.create_pending(
        agent_id="dev-agent",
        tool="reset_charger",
        args={"charger_id": "CP-02", "type": "soft"},
        context={"valid": True},
        command="reset",
        payload={"type": "soft"},
        reasons=["HIGH_RISK_NEEDS_APPROVAL"],
        request_id="request-2",
        ttl_s=1,
        now=datetime.now(timezone.utc) - timedelta(seconds=20),
    )
    expired = store.expire_due()
    assert pending["approval_id"] in {row["approval_id"] for row in expired}


@pytest.mark.unit
def test_action_hash_mismatch_is_detectable(tmp_path) -> None:
    store = ApprovalStore(tmp_path / "approvals.db")
    row = store.create_pending(
        agent_id="dev-agent",
        tool="reset_charger",
        args={"charger_id": "CP-02", "type": "soft"},
        context={"valid": True},
        command="reset",
        payload={"type": "soft"},
        reasons=["HIGH_RISK_NEEDS_APPROVAL"],
        request_id="request",
    )
    changed = dict(row)
    changed["args"] = {"charger_id": "CP-03", "type": "soft"}
    assert action_hash("reset_charger", changed["args"]) != row["action_hash"]


@pytest.mark.unit
def test_audit_jsonl_hash_chain_verifies(tmp_path) -> None:
    log = AuditLog(tmp_path / "audit.jsonl")
    first = log.append({"event": "tool_call", "request_id": "1", "decision": "allow"})
    second = log.append({"event": "approval_decision", "request_id": "1", "decision": "approve"})
    assert first["hash"] is not None
    assert second["prev_hash"] == first["hash"]
    assert log.verify_chain()


@pytest.mark.integration
def test_admin_api_is_loopback_only(tmp_path) -> None:
    asyncio.run(_admin_api_loopback(tmp_path))


async def _admin_api_loopback(tmp_path) -> None:
    import httpx2

    from approval.admin import create_admin_app
    from csms.api import create_app as create_csms_app
    from csms.store import CsmsStore

    store = CsmsStore()
    state = store.initial_state("CP-01")
    state["online"] = True
    state["current_limit_a"] = 16
    csms_client = httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=create_csms_app(store)),
        base_url="http://csms.test",
    )

    service = McpTools(
        http_client=csms_client,
        approval_store=ApprovalStore(tmp_path / "approvals.db"),
        audit_log=AuditLog(tmp_path / "audit.jsonl"),
    )
    app = create_admin_app(service)
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app, client=("127.0.0.1", 12345)),
        base_url="http://127.0.0.1:8081",
    ) as client:
        response = await client.get("/agents")
        assert response.status_code == 200
        assert "dev-agent" in response.json()
        site = await client.get("/site")
        assert site.status_code == 200
        assert {"site_limit_kw", "current_load_kw", "headroom_kw", "chargers"} == set(site.json())
    await csms_client.aclose()
