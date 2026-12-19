from __future__ import annotations

import asyncio
from dataclasses import replace

import httpx2
import pytest

from guard.policy import Action, ChargerSnapshot, SiteSnapshot, load_policy
from guard.twin import can_preview, predict_site_load


def site(chargers: dict[str, ChargerSnapshot]) -> SiteSnapshot:
    return SiteSnapshot(chargers, voltage_v=230.0, phases=1)


def test_exact_site_limit_is_allowed_and_excess_is_denied() -> None:
    snapshot = site({
        "CP-01": ChargerSnapshot(True, 16.0, 0.0, "Charging"),
    })
    policy = load_policy()
    envelope = replace(policy.envelope, site_limit_kw=3.68)
    at_limit = Action("set_charging_profile", {
        "charger_id": "CP-01", "limit_a": 16.0, "duration_min": 30,
    })
    over_limit = Action("set_charging_profile", {
        "charger_id": "CP-01", "limit_a": 16.01, "duration_min": 30,
    })

    exact = can_preview(at_limit, snapshot, envelope)
    excess = can_preview(over_limit, snapshot, envelope)

    assert predict_site_load(snapshot, at_limit) == 3.68
    assert exact.allowed is True
    assert exact.headroom_kw == 0.0
    assert excess.allowed is False
    assert "OVER_SITE_LIMIT" in excess.reasons
    assert excess.projected_load_kw == 16.01 * 230 / 1000
    assert excess.headroom_kw == envelope.site_limit_kw - excess.projected_load_kw


def test_remote_start_uses_target_limit_and_stop_keeps_load_unchanged() -> None:
    snapshot = site({
        "CP-01": ChargerSnapshot(True, 8.0, 1.0, "Charging"),
        "CP-02": ChargerSnapshot(True, 16.0, 0.0, "Charging"),
    })
    start = Action("remote_start", {
        "charger_id": "CP-02", "connector_id": 1, "id_tag": "test",
    })
    stop = Action("remote_stop", {"charger_id": "CP-01", "transaction_id": 1})

    assert predict_site_load(snapshot, start) == pytest.approx(24 * 230 / 1000)
    assert predict_site_load(snapshot, stop) == pytest.approx(24 * 230 / 1000)


def test_remote_start_missing_target_uses_32_amp_fallback() -> None:
    snapshot = site({"CP-01": ChargerSnapshot(True, 8.0, 1.0, "Charging")})
    start = Action("remote_start", {
        "charger_id": "CP-02", "connector_id": 1, "id_tag": "test",
    })

    result = can_preview(start, snapshot, load_policy().envelope)

    assert result.projected_load_kw == pytest.approx((8 + 32) * 230 / 1000)
    assert "UNKNOWN_CHARGER" in result.reasons
    assert result.allowed is False


def test_invalid_snapshot_fails_closed() -> None:
    invalid = SiteSnapshot(
        {"CP-01": ChargerSnapshot(True, 16.0, 0.0, "Charging")},
        voltage_v=230.0,
        phases=1,
        valid=False,
    )
    action = Action("remote_stop", {"charger_id": "CP-01", "transaction_id": 1})

    result = can_preview(action, invalid, load_policy().envelope)

    assert result.allowed is False
    assert result.reasons == ("INVALID_SNAPSHOT",)
    assert result.projected_load_kw is None
    assert result.headroom_kw is None


def test_mcp_writes_include_previews_and_block_over_limit_before_csms() -> None:
    from mcp.server.auth.middleware.auth_context import auth_context_var
    from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
    from mcp.server.auth.provider import AccessToken

    from guard.policy import Policy
    from mcp_server.service import McpTools

    posted: list[str] = []
    states = [
        {
            "charger_id": "CP-01", "online": True, "status": "Charging",
            "current_limit_a": 16.0, "meter": {"current_a": 1.0},
        },
        {
            "charger_id": "CP-02", "online": True, "status": "Available",
            "current_limit_a": 16.0, "meter": {"current_a": 0.0},
        },
    ]

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.method == "GET":
            return httpx2.Response(200, json=states)
        posted.append(request.url.path)
        return httpx2.Response(200, json={"ok": True})

    async def exercise() -> None:
        policy = load_policy()
        token = AccessToken(
            token="test", client_id="dev-agent", subject="dev-agent", scopes=["write"],
            claims={"agent_id": "dev-agent"},
        )
        context = auth_context_var.set(AuthenticatedUser(token))
        try:
            async with httpx2.AsyncClient(
                transport=httpx2.MockTransport(handler), base_url="http://csms.test"
            ) as client:
                service = McpTools(http_client=client, policy=policy)
                profile = await service.set_charging_profile("CP-01", 20.0, 30)
                start = await service.remote_start("CP-02", 1, "test")
                stop = await service.remote_stop("CP-01", 1)
                assert profile["decision"] == "allow" and "dry_run" in profile
                assert start["decision"] == "allow" and "dry_run" in start
                assert stop["decision"] == "allow" and "dry_run" in stop

                limited_envelope = replace(policy.envelope, site_limit_kw=3.0)
                limited_policy = Policy(limited_envelope, policy.agents)
                blocked = await McpTools(
                    http_client=client, policy=limited_policy
                ).remote_start("CP-01", 1, "test")
        finally:
            auth_context_var.reset(context)

        assert blocked["ok"] is False
        assert blocked["decision"] == "deny"
        assert "OVER_SITE_LIMIT" in blocked["reasons"]
        assert blocked["dry_run"]["projected_load_kw"] == pytest.approx(32 * 230 / 1000)
        assert blocked["dry_run"]["headroom_kw"] == pytest.approx(3.0 - 32 * 230 / 1000)
        assert blocked["projected_load_kw"] == blocked["dry_run"]["projected_load_kw"]
        assert blocked["headroom_kw"] == blocked["dry_run"]["headroom_kw"]
        assert len(posted) == 3

    asyncio.run(exercise())
