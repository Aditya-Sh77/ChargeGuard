from __future__ import annotations

from dataclasses import replace
import asyncio
import httpx2
from datetime import datetime, timedelta, timezone
import random

import pytest

from guard import (
    Policy,
    AgentPolicy,
    Action,
    ChargerSnapshot,
    Context,
    RecentActivity,
    SiteSnapshot,
    decide,
    load_policy,
)


@pytest.fixture

def policy_context() -> Context:
    policy = load_policy()
    snapshot = SiteSnapshot(
        chargers={
            "CP-01": ChargerSnapshot(True, 16.0, 0.0, "Available"),
            "CP-02": ChargerSnapshot(True, 16.0, 0.0, "Available"),
            "CP-03": ChargerSnapshot(True, 16.0, 0.0, "Available"),
            "CP-04": ChargerSnapshot(True, 16.0, 0.0, "Available"),
        },
        voltage_v=230.0,
        phases=1,
    )
    return Context(
        agent_id="dev-agent",
        level=3,
        now=datetime(2026, 12, 17, tzinfo=timezone.utc),
        site=snapshot,
        recent=RecentActivity(),
        envelope=policy.envelope,
    )


def act(tool: str = "set_charging_profile", **args: object) -> Action:
    return Action(tool, args)


@pytest.mark.unit
def test_policy_defaults_and_agent_mapping() -> None:
    policy = load_policy()
    assert policy.envelope.voltage_v == 230
    assert policy.envelope.phases == 1
    assert policy.envelope.site_limit_kw == 24.0
    assert policy.envelope.max_current_a == 32
    assert policy.envelope.min_current_a == 6
    assert policy.agents["dev-agent"].level == 3
    assert policy.agents["dev-agent"].token_env == "MCP_DEV_TOKEN"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("unknown-agent", "UNKNOWN_AGENT"),
        ("invalid-args", "INVALID_ARGS"),
        ("blocked-tool", "BLOCKED_TOOL"),
        ("unknown-charger", "UNKNOWN_CHARGER"),
        ("level-zero", "LEVEL_TOO_LOW"),
        ("level-one", "PROPOSE_ONLY"),
        ("under-min", "UNDER_MIN_CURRENT"),
        ("over-charger", "OVER_CHARGER_LIMIT"),
        ("over-site", "OVER_SITE_LIMIT"),
        ("blast-radius", "BLAST_RADIUS"),
        ("rate-limit", "RATE_LIMITED"),
        ("high-risk", "HIGH_RISK_NEEDS_APPROVAL"),
        ("level-two", "L2_APPROVAL"),
    ],
)
def test_all_policy_reason_codes(case: str, expected: str, policy_context: Context) -> None:
    ctx = policy_context
    action = act(charger_id="CP-01", limit_a=16.0, duration_min=30)
    if case == "unknown-agent":
        ctx = replace(ctx, agent_id="missing")
    elif case == "invalid-args":
        action = act("not_a_tool", rogue=True)
    elif case == "blocked-tool":
        action = act("update_firmware", charger_id="CP-01", url="https://example.invalid/fw")
    elif case == "unknown-charger":
        action = act(charger_id="CP-99", limit_a=16.0, duration_min=30)
    elif case == "level-zero":
        ctx = replace(ctx, level=0, envelope=replace(ctx.envelope, agents={"dev-agent": AgentPolicy(0, "MCP_DEV_TOKEN")}))
    elif case == "level-one":
        ctx = replace(ctx, level=1, envelope=replace(ctx.envelope, agents={"dev-agent": AgentPolicy(1, "MCP_DEV_TOKEN")}))
    elif case == "under-min":
        action = act(charger_id="CP-01", limit_a=5.99, duration_min=30)
    elif case == "over-charger":
        action = act(charger_id="CP-01", limit_a=32.01, duration_min=30)
    elif case == "over-site":
        action = act("remote_start", charger_id="CP-01", connector_id=1, id_tag="x")
        full = {key: replace(value, current_limit_a=32.0)
                for key, value in ctx.site.chargers.items()}
        ctx = replace(ctx, site=replace(ctx.site, chargers=full))
    elif case == "blast-radius":
        action = act("remote_start", charger_id="CP-04", connector_id=1, id_tag="x")
        now = ctx.now
        events = tuple((now, "remote_stop", (f"CP-0{i}",)) for i in range(1, 4))
        ctx = replace(ctx, recent=RecentActivity(events))
    elif case == "rate-limit":
        events = tuple((ctx.now - timedelta(seconds=1), "remote_stop", ("CP-01",))
                       for _ in range(ctx.envelope.rate_limit_per_min))
        ctx = replace(ctx, recent=RecentActivity(events))
    elif case == "high-risk":
        action = act("reset_charger", charger_id="CP-01", type="soft")
    elif case == "level-two":
        ctx = replace(ctx, level=2, envelope=replace(ctx.envelope, agents={"dev-agent": AgentPolicy(2, "MCP_DEV_TOKEN")}))
        action = act("remote_stop", charger_id="CP-01", transaction_id=1)

    decision = decide(action, ctx)
    assert expected in decision.reasons
    if expected in {"PROPOSE_ONLY", "L2_APPROVAL", "HIGH_RISK_NEEDS_APPROVAL"}:
        assert decision.verdict == "needs_approval"
    else:
        assert decision.verdict == "deny"


@pytest.mark.unit
def test_current_boundaries_allow_exact_and_deny_outside(policy_context: Context) -> None:
    at_min = decide(act(charger_id="CP-01", limit_a=6.0, duration_min=30), policy_context)
    at_max = decide(act(charger_id="CP-01", limit_a=32.0, duration_min=30), policy_context)
    below = decide(act(charger_id="CP-01", limit_a=5.999, duration_min=30), policy_context)
    above = decide(act(charger_id="CP-01", limit_a=32.001, duration_min=30), policy_context)
    assert at_min.verdict == "allow"
    assert at_max.verdict == "allow"
    assert below.verdict == "deny" and "UNDER_MIN_CURRENT" in below.reasons
    assert above.verdict == "deny" and "OVER_CHARGER_LIMIT" in above.reasons


@pytest.mark.unit
def test_nonfinite_and_malformed_site_data_fail_closed(policy_context: Context) -> None:
    for value in (float("nan"), float("inf"), -1.0):
        bad = replace(policy_context.site.chargers["CP-01"], current_limit_a=value)
        site = replace(policy_context.site,
                       chargers={**policy_context.site.chargers, "CP-01": bad})
        result = decide(act(charger_id="CP-01", limit_a=16.0, duration_min=30),
                        replace(policy_context, site=site))
        assert result.verdict == "deny"
        assert "INVALID_ARGS" in result.reasons
    for value in (float("nan"), float("inf"), -1.0):
        result = decide(act(charger_id="CP-01", limit_a=value, duration_min=30), policy_context)
        assert result.verdict == "deny" and "INVALID_ARGS" in result.reasons


@pytest.mark.unit
def test_unsafe_sequences_and_seeded_property_never_allow(policy_context: Context) -> None:
    rng = random.Random(20261217)
    now = policy_context.now
    sequence = RecentActivity(tuple(
        (now - timedelta(seconds=5), "remote_start", (f"CP-0{i}",)) for i in (1, 2, 3)
    ))
    result = decide(
        act("remote_start", charger_id="CP-04", connector_id=1, id_tag="TEST"),
        replace(policy_context, recent=sequence),
    )
    assert result.verdict == "deny" and "BLAST_RADIUS" in result.reasons

    for _ in range(100):
        requested = rng.uniform(32.001, 1000.0)
        result = decide(act(charger_id="CP-01", limit_a=requested, duration_min=30), policy_context)
        assert result.verdict != "allow"


@pytest.mark.unit
def test_mcp_tracks_live_read_write_activity(policy_context: Context) -> None:
    from mcp.server.auth.middleware.auth_context import auth_context_var
    from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
    from mcp.server.auth.provider import AccessToken
    from mcp_server.service import McpTools

    async def exercise() -> None:
        token = AccessToken(token="test", client_id="dev-agent", subject="dev-agent", scopes=["read", "write"])
        context = auth_context_var.set(AuthenticatedUser(token))
        service = McpTools(policy=load_policy())
        try:
            for index in range(1, 4):
                service._record_activity("remote_stop", {"charger_id": f"CP-0{index}"})
            decision = service._guard("remote_stop", {"charger_id": "CP-04"})
        finally:
            auth_context_var.reset(context)
        assert decision[1].verdict == "deny"
        assert "BLAST_RADIUS" in decision[1].reasons

    asyncio.run(exercise())


@pytest.mark.unit
def test_mcp_proposals_and_high_risk_never_issue_commands(policy_context: Context) -> None:
    from mcp.server.auth.middleware.auth_context import auth_context_var
    from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
    from mcp.server.auth.provider import AccessToken

    from guard import load_policy
    from mcp_server.service import McpTools

    posted: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.method == "GET":
            return httpx2.Response(200, json=[{
                "charger_id": "CP-01",
                "online": True,
                "status": "Available",
                "current_limit_a": 16.0,
                "meter": {"current_a": 0.0},
            }])
        posted.append(request.url.path)
        return httpx2.Response(200, json={"ok": True})

    async def exercise() -> None:
        policy = load_policy()
        level_one_agents = {"dev-agent": AgentPolicy(level=1, token_env="MCP_DEV_TOKEN")}
        level_one_policy = Policy(
            envelope=replace(policy.envelope, agents=level_one_agents), agents=level_one_agents
        )
        level_two_agents = {"dev-agent": AgentPolicy(level=2, token_env="MCP_DEV_TOKEN")}
        level_two_policy = Policy(
            envelope=replace(policy.envelope, agents=level_two_agents), agents=level_two_agents
        )
        level_zero_agents = {"dev-agent": AgentPolicy(level=0, token_env="MCP_DEV_TOKEN")}
        level_zero_policy = Policy(
            envelope=replace(policy.envelope, agents=level_zero_agents), agents=level_zero_agents
        )
        token = AccessToken(
            token="test", client_id="dev-agent", subject="dev-agent", scopes=["write"],
            claims={"agent_id": "dev-agent"},
        )
        context = auth_context_var.set(AuthenticatedUser(token))
        try:
            async with httpx2.AsyncClient(
                transport=httpx2.MockTransport(handler), base_url="http://csms.test"
            ) as client:
                proposal = await McpTools(http_client=client, policy=level_one_policy).remote_stop(
                    "CP-01", 1
                )
                level_two = await McpTools(http_client=client, policy=level_two_policy).remote_stop(
                    "CP-01", 1
                )
                level_zero = await McpTools(http_client=client, policy=level_zero_policy).remote_stop(
                    "CP-01", 1
                )
                high_risk = await McpTools(http_client=client, policy=policy).reset_charger(
                    "CP-01", "soft"
                )
        finally:
            auth_context_var.reset(context)
        assert proposal["decision"] == "needs_approval"
        assert proposal["proposed"] is True
        assert level_two["decision"] == "needs_approval"
        assert "L2_APPROVAL" in level_two["reasons"]
        assert level_zero["decision"] == "deny"
        assert "LEVEL_TOO_LOW" in level_zero["reasons"]
        assert high_risk["decision"] == "needs_approval"
        assert "HIGH_RISK_NEEDS_APPROVAL" in high_risk["reasons"]
        assert posted == []

    asyncio.run(exercise())


@pytest.mark.unit
def test_allowed_decision_has_explicit_reason(policy_context: Context) -> None:
    result = decide(act(charger_id="CP-01", limit_a=16.0, duration_min=30), policy_context)
    assert result.verdict == "allow"
    assert result.reasons == ("ALLOWED",)
