from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class StrictArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class NoArguments(StrictArguments):
    pass


class ChargerArguments(StrictArguments):
    charger_id: str = Field(pattern=r"^CP-\d{2}$")


class FaultArguments(ChargerArguments):
    limit: int = Field(default=20, ge=1, le=20)


class ActionStatusArguments(StrictArguments):
    approval_id: str = Field(pattern=r"^[0-9a-fA-F-]{36}$")


class SetChargingProfileArguments(ChargerArguments):
    limit_a: float = Field(gt=0, allow_inf_nan=False)
    duration_min: int = Field(ge=1, le=1440)


class RemoteStartArguments(ChargerArguments):
    connector_id: int = Field(ge=1)
    id_tag: str = Field(min_length=1, max_length=20)


class RemoteStopArguments(ChargerArguments):
    transaction_id: int = Field(ge=1)


class ResetArguments(ChargerArguments):
    type: Literal["soft", "hard"]


class UpdateFirmwareArguments(ChargerArguments):
    url: str = Field(min_length=1, max_length=2048)


class ApprovalStatusArguments(StrictArguments):
    approval_id: str = Field(pattern=r"^[0-9a-fA-F-]{36}$")


TOOL_ARGUMENTS: dict[str, type[StrictArguments]] = {
    "list_chargers": NoArguments,
    "get_telemetry": ChargerArguments,
    "get_faults": FaultArguments,
    "set_charging_profile": SetChargingProfileArguments,
    "remote_start": RemoteStartArguments,
    "remote_stop": RemoteStopArguments,
    "reset_charger": ResetArguments,
    "get_site_status": NoArguments,
    "update_firmware": UpdateFirmwareArguments,
    "get_action_status": ApprovalStatusArguments,
}


def validate_tool_arguments(name: str, arguments: Any) -> dict[str, Any]:
    model = TOOL_ARGUMENTS.get(name)
    if model is None or not isinstance(arguments, dict):
        raise ValueError("Invalid tool arguments")
    try:
        return model.model_validate(arguments).model_dump()
    except ValidationError as exc:
        raise ValueError("Invalid tool arguments") from exc
