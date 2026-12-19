from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import math
from typing import Any

from guard.policy import Action, Envelope, SiteSnapshot


@dataclass(frozen=True, slots=True)
class DryRunResult:
    allowed: bool
    reasons: tuple[str, ...]
    projected_load_kw: float | None
    headroom_kw: float | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "reasons": list(self.reasons),
            "projected_load_kw": self.projected_load_kw,
            "headroom_kw": self.headroom_kw,
        }


def _valid_snapshot(snapshot: SiteSnapshot) -> bool:
    if not isinstance(snapshot, SiteSnapshot):
        return False
    if (snapshot.valid is not True or type(snapshot.phases) is not int
            or not 1 <= snapshot.phases <= 3
            or type(snapshot.voltage_v) not in (int, float)
            or not math.isfinite(float(snapshot.voltage_v)) or snapshot.voltage_v <= 0
            or not isinstance(snapshot.chargers, Mapping)):
        return False
    try:
        chargers = snapshot.chargers
        for charger_id, state in chargers.items():
            if (not isinstance(charger_id, str) or len(charger_id) != 5
                    or not charger_id.startswith("CP-") or not charger_id[3:].isdigit()
                    or type(state.online) is not bool
                    or type(state.current_limit_a) not in (int, float)
                    or not math.isfinite(float(state.current_limit_a)) or state.current_limit_a < 0
                    or type(state.measured_current_a) not in (int, float)
                    or not math.isfinite(float(state.measured_current_a)) or state.measured_current_a < 0
                    or not isinstance(state.status, str)):
                return False
    except (AttributeError, TypeError, ValueError):
        return False
    return True


def _valid_action(action: Action) -> bool:
    args = action.args
    charger_id = args.get("charger_id")
    if not isinstance(charger_id, str) or len(charger_id) != 5 or not charger_id.startswith("CP-") or not charger_id[3:].isdigit():
        return False
    if action.tool == "set_charging_profile":
        limit = args.get("limit_a")
        return (
            set(args) == {"charger_id", "limit_a", "duration_min"}
            and isinstance(limit, (int, float)) and not isinstance(limit, bool)
            and math.isfinite(float(limit)) and limit > 0
            and type(args.get("duration_min")) is int and 1 <= args["duration_min"] <= 1440
        )
    if action.tool == "remote_start":
        return (
            set(args) == {"charger_id", "connector_id", "id_tag"}
            and type(args.get("connector_id")) is int and args["connector_id"] >= 1
            and isinstance(args.get("id_tag"), str) and 1 <= len(args["id_tag"]) <= 20
        )
    if action.tool == "remote_stop":
        return (
            set(args) == {"charger_id", "transaction_id"}
            and type(args.get("transaction_id")) is int and args["transaction_id"] >= 1
        )
    return False


def predict_site_load(snapshot: SiteSnapshot, action: Action) -> float:
    """Return worst-case site load in kW after applying a supported action."""
    if not _valid_snapshot(snapshot):
        raise ValueError("invalid site snapshot")
    if not _valid_action(action):
        raise ValueError("invalid or unsupported action")

    target_id = action.args["charger_id"]
    projected_kw = 0.0
    for charger_id, state in snapshot.chargers.items():
        online = state.online
        current_limit = state.current_limit_a
        if charger_id == target_id:
            if action.tool == "set_charging_profile":
                current_limit = float(action.args["limit_a"])
            elif action.tool == "remote_start":
                online = True
        if online:
            projected_kw += current_limit * snapshot.voltage_v * snapshot.phases / 1000.0

    if action.tool == "remote_start" and target_id not in snapshot.chargers:
        projected_kw += 32.0 * snapshot.voltage_v * snapshot.phases / 1000.0
    elif action.tool in {"set_charging_profile", "remote_stop"} and target_id not in snapshot.chargers:
        raise ValueError("target charger is missing from snapshot")
    return projected_kw


def can_preview(action: Action, snapshot: SiteSnapshot, envelope: Envelope) -> DryRunResult:
    """Evaluate an action's projected load, failing closed on invalid input."""
    reasons: list[str] = []
    projected_kw: float | None = None
    headroom_kw: float | None = None
    if not _valid_snapshot(snapshot):
        reasons.append("INVALID_SNAPSHOT")
    elif not _valid_action(action):
        reasons.append("INVALID_ACTION")
    elif (type(envelope.site_limit_kw) not in (int, float)
          or not math.isfinite(float(envelope.site_limit_kw)) or envelope.site_limit_kw < 0):
        reasons.append("INVALID_ENVELOPE")
    else:
        charger_id = action.args["charger_id"]
        if charger_id not in snapshot.chargers and action.tool != "remote_start":
            reasons.append("UNKNOWN_CHARGER")
        else:
            projected_kw = predict_site_load(snapshot, action)
            headroom_kw = float(envelope.site_limit_kw) - projected_kw
            if projected_kw > envelope.site_limit_kw:
                reasons.append("OVER_SITE_LIMIT")
            if charger_id not in snapshot.chargers:
                reasons.append("UNKNOWN_CHARGER")

    if not reasons:
        reasons.append("ALLOWED")
    allowed = not any(reason != "ALLOWED" for reason in reasons)
    return DryRunResult(allowed, tuple(reasons), projected_kw, headroom_kw)
