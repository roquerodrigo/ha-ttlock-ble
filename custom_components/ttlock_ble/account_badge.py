"""Display credential owners without changing the authenticated command actor."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.core import Context

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


async def async_badge_context(
    hass: HomeAssistant, person_name: str | None, command_context: Context | None
) -> Context | None:
    """Use one exact HA name match for a child entry context; otherwise fall back."""
    if person_name is None:
        return None
    matches = [
        user for user in await hass.auth.async_get_users() if user.name == person_name
    ]
    if len(matches) != 1:
        return None
    if command_context is not None and matches[0].id == command_context.user_id:
        return None
    return Context(
        user_id=matches[0].id,
        parent_id=command_context.id if command_context is not None else None,
    )
