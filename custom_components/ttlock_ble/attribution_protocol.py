"""
Version-one shared lock-attribution WebSocket registry.

The public hass.data namespace is shared infrastructure for participating
receivers, not TTLock entry runtime state. Never replace another receiver's
command registration or entity handler.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict, cast

import probatio
from homeassistant.auth.permissions.const import POLICY_CONTROL
from homeassistant.components import websocket_api
from homeassistant.core import callback

from .command_source import validate_source_label

if TYPE_CHECKING:
    from collections.abc import Callable

    from homeassistant.core import HomeAssistant

    ReportHandler = Callable[[str, str, str, str], bool]

REGISTRY_KEY = "lock_attribution"
COMMANDS = ("lock_attribution/capabilities", "lock_attribution/report")


class TtlockBleAttributionRegistry(TypedDict):
    """Shared v1 layout: entity IDs map to synchronous metadata-only handlers."""

    version: int
    handlers: dict[str, ReportHandler]


def _registry(hass: HomeAssistant) -> TtlockBleAttributionRegistry:
    raw = hass.data[REGISTRY_KEY]
    if (
        not isinstance(raw, dict)
        or raw.get("version") != 1
        or not isinstance(raw.get("handlers"), dict)
    ):
        msg = "Incompatible lock attribution registry"
        raise ValueError(msg)
    return cast("TtlockBleAttributionRegistry", raw)


def _can_control(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, entity_id: str
) -> bool:
    return (
        entity_id.startswith("lock.")
        and hass.states.get(entity_id) is not None
        and connection.user.permissions.check_entity(entity_id, POLICY_CONTROL)
    )


def _version(value: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value != 1:
        msg = "Unsupported lock attribution protocol version"
        raise probatio.Invalid(msg)
    return value


@callback
@websocket_api.websocket_command(
    {probatio.Required("type"): COMMANDS[0], probatio.Required("version"): _version}
)
def _capabilities(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, str | int],
) -> None:
    """List loaded receiver locks controllable by this authenticated caller."""
    entities = sorted(
        entity_id
        for entity_id in _registry(hass)["handlers"]
        if _can_control(hass, connection, entity_id)
    )
    connection.send_result(int(msg["id"]), {"version": 1, "entities": entities})


@callback
@websocket_api.websocket_command(
    {
        probatio.Required("type"): COMMANDS[1],
        probatio.Required("version"): _version,
        probatio.Required("entity_id"): str,
        probatio.Required("action"): probatio.In(
            ("lock.lock", "lock.unlock", "lock.open")
        ),
        probatio.Required("context_id"): str,
        probatio.Required("source"): str,
    }
)
def _report(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, str | int],
) -> None:
    """Deliver attribution without invoking any service or Bluetooth operation."""
    entity_id = str(msg["entity_id"])
    accepted = False
    handler = _registry(hass)["handlers"].get(entity_id)
    try:
        source = validate_source_label(str(msg["source"]))
    except ValueError:
        source = None
    if (
        handler is not None
        and source is not None
        and _can_control(hass, connection, entity_id)
    ):
        accepted = handler(
            connection.user.id, str(msg["action"]), str(msg["context_id"]), source
        )
    connection.send_result(int(msg["id"]), {"accepted": accepted})


@callback
def async_register_receiver(
    hass: HomeAssistant, entity_id: str, handler: ReportHandler
) -> Callable[[], None]:
    """Join the shared registry, refusing collisions instead of overwriting."""
    if REGISTRY_KEY not in hass.data:
        if any(
            command in hass.data.get(websocket_api.DOMAIN, {}) for command in COMMANDS
        ):
            msg = "Lock attribution commands already registered without shared registry"
            raise ValueError(msg)
        hass.data[REGISTRY_KEY] = {"version": 1, "handlers": {}}
        websocket_api.async_register_command(hass, _capabilities)
        websocket_api.async_register_command(hass, _report)
    registry = _registry(hass)
    if registry["version"] != 1 or entity_id in registry["handlers"]:
        msg = "Incompatible lock attribution registry or duplicate receiver"
        raise ValueError(msg)
    registry["handlers"][entity_id] = handler

    @callback
    def remove() -> None:
        if registry["handlers"].get(entity_id) is handler:
            registry["handlers"].pop(entity_id)

    return remove
