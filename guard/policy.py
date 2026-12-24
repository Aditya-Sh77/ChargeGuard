from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import math
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

import yaml  # type: ignore[import-untyped]
from yaml.constructor import ConstructorError  # type: ignore[import-untyped]
from yaml.nodes import MappingNode  # type: ignore[import-untyped]


Verdict = Literal["allow", "deny", "needs_approval"]


class PolicyConfigError(ValueError):
    """Raised when policy YAML is malformed or violates the strict schema."""


class _UniqueKeyLoader(yaml.SafeLoader):  # type: ignore[misc]
    pass


def _construct_unique_mapping(loader: _UniqueKeyLoader, node: MappingNode, deep: bool = False) -> dict[Any, Any]:
    loader.flatten_mapping(node)
    result: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            duplicate = key in result
        except TypeError as exc:
            raise ConstructorError("while constructing a mapping", node.start_mark,
                                   "found an unhashable key", key_node.start_mark) from exc
        if duplicate:
            raise ConstructorError("while constructing a mapping", node.start_mark,
                                   f"duplicate key {key!r}", key_node.start_mark)
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping
)


def _yaml_mapping(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as source:
            value = yaml.load(source, Loader=_UniqueKeyLoader)
    except (OSError, yaml.YAMLError) as exc:
        raise PolicyConfigError(f"Invalid policy YAML at {path}: {exc}") from exc
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise PolicyConfigError(f"Policy document {path} must be a mapping with string keys")
    return value


def _keys(value: Mapping[str, Any], required: set[str], optional: set[str], path: str) -> None:
    missing = required - value.keys()
    extra = value.keys() - required - optional
    if missing or extra:
        details = []
        if missing:
            details.append(f"missing keys: {', '.join(sorted(missing))}")
        if extra:
            details.append(f"unknown keys: {', '.join(sorted(extra))}")
        raise PolicyConfigError(f"Invalid {path}: {'; '.join(details)}")


def _number(value: Any, path: str, *, minimum: float | None = None, maximum: float | None = None,
            integer: bool = False) -> float | int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PolicyConfigError(f"{path} must be a {'integer' if integer else 'number'}")
    if integer and not isinstance(value, int):
        raise PolicyConfigError(f"{path} must be an integer")
    if not math.isfinite(float(value)):
        raise PolicyConfigError(f"{path} must be finite")
    if minimum is not None and value < minimum:
        raise PolicyConfigError(f"{path} must be at least {minimum}")
    if maximum is not None and value > maximum:
        raise PolicyConfigError(f"{path} must be at most {maximum}")
    return int(value) if integer else float(value)


def _string_list(value: Any, path: str) -> tuple[str, ...]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value):
        raise PolicyConfigError(f"{path} must be a list of non-empty strings")
    if len(set(value)) != len(value):
        raise PolicyConfigError(f"{path} must not contain duplicates")
    return tuple(value)


@dataclass(frozen=True, slots=True)
class AgentPolicy:
    level: int
    token_env: str


@dataclass(frozen=True, slots=True)
class ChargerSnapshot:
    online: bool
    current_limit_a: float
    measured_current_a: float
    status: str


@dataclass(frozen=True, slots=True)
class Action:
    tool: str
    args: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "args", MappingProxyType(dict(self.args)))


@dataclass(frozen=True, slots=True)
class SiteSnapshot:
    chargers: Mapping[str, ChargerSnapshot]
    voltage_v: float
    phases: int
    valid: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "chargers", MappingProxyType(dict(self.chargers)))


Activity = tuple[datetime, str, tuple[str, ...]]


@dataclass(frozen=True, slots=True)
class RecentActivity:
    """Caller-supplied activity for this agent; tuples are (timestamp, tool, charger IDs)."""

    events: tuple[Activity, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "events", tuple(self.events))


@dataclass(frozen=True, slots=True)
class Envelope:
    voltage_v: float
    phases: int
    site_limit_kw: float
    max_current_a: float
    min_current_a: float
    per_charger_overrides: Mapping[str, Mapping[str, float]]
    rate_limit_per_min: int
    read_rate_limit_per_min: int
    blast_radius: int
    blast_window_s: int
    blocked_tools: tuple[str, ...]
    high_risk_tools: tuple[str, ...]
    approval_ttl_s: int
    agents: Mapping[str, AgentPolicy] = field(default_factory=dict)

    def __post_init__(self) -> None:
        overrides = {charger: MappingProxyType(dict(values))
                     for charger, values in self.per_charger_overrides.items()}
        object.__setattr__(self, "per_charger_overrides", MappingProxyType(overrides))
        object.__setattr__(self, "blocked_tools", tuple(self.blocked_tools))
        object.__setattr__(self, "high_risk_tools", tuple(self.high_risk_tools))
        object.__setattr__(self, "agents", MappingProxyType(dict(self.agents)))


@dataclass(frozen=True, slots=True)
class Context:
    agent_id: str
    level: int
    now: datetime
    site: SiteSnapshot
    recent: RecentActivity
    envelope: Envelope


@dataclass(frozen=True, slots=True)
class Decision:
    verdict: Verdict
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Policy:
    envelope: Envelope
    agents: Mapping[str, AgentPolicy]

    def __post_init__(self) -> None:
        object.__setattr__(self, "agents", MappingProxyType(dict(self.agents)))


def load_policy(
    envelope_path: str | Path | None = None,
    agents_path: str | Path | None = None,
) -> Policy:
    base = Path(__file__).resolve().parent
    envelope_file = Path(envelope_path) if envelope_path is not None else base / "envelope.yaml"
    agents_file = Path(agents_path) if agents_path is not None else base / "agents.yaml"
    raw = _yaml_mapping(envelope_file)
    required = {
        "voltage_v", "phases", "site_limit_kw", "max_current_a", "min_current_a",
        "per_charger_overrides", "rate_limit_per_min", "blast_radius", "blocked_tools",
        "high_risk_tools", "approval_ttl_s",
    }
    _keys(raw, required, {"read_rate_limit_per_min"}, "envelope")
    voltage = float(_number(raw["voltage_v"], "voltage_v", minimum=1))
    phases = int(_number(raw["phases"], "phases", minimum=1, maximum=3, integer=True))
    site_limit = float(_number(raw["site_limit_kw"], "site_limit_kw", minimum=0))
    max_current = float(_number(raw["max_current_a"], "max_current_a", minimum=0))
    min_current = float(_number(raw["min_current_a"], "min_current_a", minimum=0))
    if min_current > max_current:
        raise PolicyConfigError("min_current_a must not exceed max_current_a")
    rate_limit = int(_number(raw["rate_limit_per_min"], "rate_limit_per_min", minimum=1, integer=True))
    read_rate = int(_number(raw.get("read_rate_limit_per_min", 120),
                            "read_rate_limit_per_min", minimum=1, integer=True))
    approval_ttl = int(_number(raw["approval_ttl_s"], "approval_ttl_s", minimum=1, integer=True))
    blast = raw["blast_radius"]
    if not isinstance(blast, dict):
        raise PolicyConfigError("blast_radius must be a mapping")
    _keys(blast, {"max_chargers", "window_s"}, set(), "blast_radius")
    blast_limit = int(_number(blast["max_chargers"], "blast_radius.max_chargers", minimum=1, integer=True))
    blast_window = int(_number(blast["window_s"], "blast_radius.window_s", minimum=1, integer=True))
    blocked = _string_list(raw["blocked_tools"], "blocked_tools")
    high_risk = _string_list(raw["high_risk_tools"], "high_risk_tools")
    known_tools = READ_TOOLS.keys() | WRITE_TOOLS.keys()
    if set(blocked) - known_tools or set(high_risk) - known_tools:
        raise PolicyConfigError("blocked_tools and high_risk_tools must name known tools")
    overrides_raw = raw["per_charger_overrides"]
    if not isinstance(overrides_raw, dict):
        raise PolicyConfigError("per_charger_overrides must be a mapping")
    overrides: dict[str, dict[str, float]] = {}
    for charger_id, limits in overrides_raw.items():
        if not isinstance(charger_id, str) or not _is_charger_id(charger_id) or not isinstance(limits, dict):
            raise PolicyConfigError("per_charger_overrides keys must be charger IDs mapped to limit mappings")
        _keys(limits, set(), {"min_current_a", "max_current_a"}, f"per_charger_overrides.{charger_id}")
        if not limits:
            raise PolicyConfigError(f"per_charger_overrides.{charger_id} must not be empty")
        parsed = {key: float(_number(value, f"per_charger_overrides.{charger_id}.{key}", minimum=0))
                  for key, value in limits.items()}
        if parsed.get("min_current_a", min_current) > parsed.get("max_current_a", max_current):
            raise PolicyConfigError(f"per_charger_overrides.{charger_id} has min above max")
        overrides[charger_id] = parsed

    agents_raw = _yaml_mapping(agents_file)
    _keys(agents_raw, {"agents"}, set(), "agents document")
    agent_mapping = agents_raw["agents"]
    if not isinstance(agent_mapping, dict) or not agent_mapping:
        raise PolicyConfigError("agents must be a non-empty mapping")
    agents: dict[str, AgentPolicy] = {}
    for agent_id, values in agent_mapping.items():
        if not isinstance(agent_id, str) or not agent_id or not isinstance(values, dict):
            raise PolicyConfigError("each agents entry must map an agent ID to a mapping")
        _keys(values, {"level", "token_env"}, set(), f"agents.{agent_id}")
        level = int(_number(values["level"], f"agents.{agent_id}.level", minimum=0, maximum=3, integer=True))
        token_env = values["token_env"]
        if not isinstance(token_env, str) or not token_env:
            raise PolicyConfigError(f"agents.{agent_id}.token_env must be a non-empty string")
        agents[agent_id] = AgentPolicy(level=level, token_env=token_env)

    envelope = Envelope(
        voltage_v=voltage,
        phases=phases,
        site_limit_kw=site_limit,
        max_current_a=max_current,
        min_current_a=min_current,
        per_charger_overrides=overrides,
        rate_limit_per_min=rate_limit,
        read_rate_limit_per_min=read_rate,
        blast_radius=blast_limit,
        blast_window_s=blast_window,
        blocked_tools=blocked,
        high_risk_tools=high_risk,
        approval_ttl_s=approval_ttl,
        agents=agents,
    )
    return Policy(envelope=envelope, agents=agents)


READ_TOOLS: Mapping[str, frozenset[str]] = MappingProxyType({
    "list_chargers": frozenset(),
    "get_telemetry": frozenset({"charger_id"}),
    "get_faults": frozenset({"charger_id", "limit"}),
    "get_site_status": frozenset(),
    "get_action_status": frozenset({"approval_id"}),
})
WRITE_TOOLS: Mapping[str, frozenset[str]] = MappingProxyType({
    "set_charging_profile": frozenset({"charger_id", "limit_a", "duration_min"}),
    "remote_start": frozenset({"charger_id", "connector_id", "id_tag"}),
    "remote_stop": frozenset({"charger_id", "transaction_id"}),
    "reset_charger": frozenset({"charger_id", "type"}),
    "update_firmware": frozenset({"charger_id", "url"}),
})


def _is_charger_id(value: str) -> bool:
    return len(value) == 5 and value.startswith("CP-") and value[3:].isdigit()


def _valid_action(action: Action) -> bool:
    expected = READ_TOOLS.get(action.tool)
    if expected is None:
        expected = WRITE_TOOLS.get(action.tool)
    if expected is None or set(action.args) != expected:
        return False
    args = action.args
    charger_id = args.get("charger_id")
    if "charger_id" in expected and (not isinstance(charger_id, str) or not _is_charger_id(charger_id)):
        return False
    if action.tool == "get_action_status":
        return isinstance(args["approval_id"], str) and len(args["approval_id"]) == 36
    if action.tool == "get_faults":
        return type(args["limit"]) is int and 1 <= args["limit"] <= 20
    if action.tool == "set_charging_profile":
        return (type(args["limit_a"]) in (int, float) and math.isfinite(float(args["limit_a"]))
                and args["limit_a"] > 0 and type(args["duration_min"]) is int
                and 1 <= args["duration_min"] <= 1440)
    if action.tool == "remote_start":
        return (type(args["connector_id"]) is int and args["connector_id"] >= 1
                and isinstance(args["id_tag"], str) and 1 <= len(args["id_tag"]) <= 20)
    if action.tool == "remote_stop":
        return type(args["transaction_id"]) is int and args["transaction_id"] >= 1
    if action.tool == "reset_charger":
        return args["type"] in ("soft", "hard") and isinstance(args["type"], str)
    if action.tool == "update_firmware":
        return isinstance(args["url"], str) and 1 <= len(args["url"]) <= 2048
    return True


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(timezone.utc)


def _target_ids(action: Action) -> tuple[str, ...]:
    charger_id = action.args.get("charger_id")
    return (charger_id,) if isinstance(charger_id, str) else ()


def decide(action: Action, ctx: Context) -> Decision:
    reasons: list[str] = []
    configured_agent = ctx.envelope.agents.get(ctx.agent_id)
    if configured_agent is None or configured_agent.level != ctx.level or not 0 <= ctx.level <= 3:
        reasons.append("UNKNOWN_AGENT")
    if not _valid_action(action):
        reasons.append("INVALID_ARGS")
    if (not ctx.site.valid or type(ctx.site.phases) is not int or ctx.site.phases < 1
            or type(ctx.site.voltage_v) not in (int, float)
            or not math.isfinite(float(ctx.site.voltage_v)) or ctx.site.voltage_v <= 0):
        reasons.append("INVALID_ARGS")
    for state in ctx.site.chargers.values():
        if (type(state.online) is not bool
                or type(state.current_limit_a) not in (int, float)
                or not math.isfinite(float(state.current_limit_a)) or state.current_limit_a < 0
                or type(state.measured_current_a) not in (int, float)
                or not math.isfinite(float(state.measured_current_a)) or state.measured_current_a < 0
                or not isinstance(state.status, str)):
            reasons.append("INVALID_ARGS")
            break
    if action.tool in ctx.envelope.blocked_tools:
        reasons.append("BLOCKED_TOOL")

    known_tool = action.tool in READ_TOOLS or action.tool in WRITE_TOOLS
    is_write = action.tool in WRITE_TOOLS
    if known_tool and _valid_action(action) and is_write:
        charger_id = action.args["charger_id"]
        charger = ctx.site.chargers.get(charger_id)
        if charger is None or not charger.online:
            reasons.append("UNKNOWN_CHARGER")

    if is_write:
        if ctx.level == 0:
            reasons.append("LEVEL_TOO_LOW")
        elif ctx.level == 1:
            reasons.append("PROPOSE_ONLY")

    if (action.tool == "set_charging_profile" and _valid_action(action)
            and action.args["charger_id"] in ctx.site.chargers):
        charger_id = action.args["charger_id"]
        limits = ctx.envelope.per_charger_overrides.get(charger_id, {})
        min_limit = limits.get("min_current_a", ctx.envelope.min_current_a)
        max_limit = limits.get("max_current_a", ctx.envelope.max_current_a)
        requested = float(action.args["limit_a"])
        if requested < min_limit:
            reasons.append("UNDER_MIN_CURRENT")
        elif requested > max_limit:
            reasons.append("OVER_CHARGER_LIMIT")

        projected_kw = 0.0
        for other_id, state in ctx.site.chargers.items():
            if state.online:
                current = requested if other_id == charger_id else state.current_limit_a
                projected_kw += current * ctx.site.voltage_v * ctx.site.phases / 1000.0
        if projected_kw > ctx.envelope.site_limit_kw:
            reasons.append("OVER_SITE_LIMIT")
    elif is_write and _valid_action(action):
        projected_kw = sum(
            state.current_limit_a * ctx.site.voltage_v * ctx.site.phases / 1000.0
            for state in ctx.site.chargers.values() if state.online
        )
        if projected_kw > ctx.envelope.site_limit_kw:
            reasons.append("OVER_SITE_LIMIT")

    try:
        now = _as_utc(ctx.now)
        for event in ctx.recent.events:
            if (not isinstance(event, tuple) or len(event) != 3
                    or not isinstance(event[1], str) or not isinstance(event[2], tuple)
                    or any(not isinstance(charger_id, str) for charger_id in event[2])):
                raise ValueError("malformed activity event")
        in_minute = [event for event in ctx.recent.events
                     if timedelta(0) <= now - _as_utc(event[0]) < timedelta(seconds=60)]
        in_blast_window = [event for event in ctx.recent.events
                           if timedelta(0) <= now - _as_utc(event[0])
                           < timedelta(seconds=ctx.envelope.blast_window_s)]
    except (TypeError, ValueError, IndexError):
        reasons.append("INVALID_ARGS")
        in_minute = []
        in_blast_window = []
    if known_tool:
        if is_write:
            if len([event for event in in_minute if event[1] in WRITE_TOOLS]) >= ctx.envelope.rate_limit_per_min:
                reasons.append("RATE_LIMITED")
            affected = set(_target_ids(action))
            for _, _, charger_ids in in_blast_window:
                affected.update(charger_ids)
            if len(affected) > ctx.envelope.blast_radius:
                reasons.append("BLAST_RADIUS")
        elif len([event for event in in_minute if event[1] in READ_TOOLS]) >= ctx.envelope.read_rate_limit_per_min:
            reasons.append("RATE_LIMITED")

    if is_write and ctx.level >= 2:
        if ctx.level == 2:
            reasons.append("L2_APPROVAL")
        elif action.tool in ctx.envelope.high_risk_tools:
            reasons.append("HIGH_RISK_NEEDS_APPROVAL")

    if reasons:
        unique_reasons = tuple(dict.fromkeys(reasons))
        if any(reason in {"UNKNOWN_AGENT", "INVALID_ARGS", "BLOCKED_TOOL", "UNKNOWN_CHARGER",
                          "LEVEL_TOO_LOW", "OVER_CHARGER_LIMIT", "UNDER_MIN_CURRENT",
                          "OVER_SITE_LIMIT", "BLAST_RADIUS", "RATE_LIMITED"}
               for reason in unique_reasons):
            return Decision("deny", unique_reasons)
        if "PROPOSE_ONLY" in unique_reasons or "L2_APPROVAL" in unique_reasons or "HIGH_RISK_NEEDS_APPROVAL" in unique_reasons:
            return Decision("needs_approval", unique_reasons)
        return Decision("deny", unique_reasons)
    return Decision("allow", ("ALLOWED",))
