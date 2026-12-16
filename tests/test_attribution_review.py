"""Source display fallbacks preserve the actual command actor."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.auth.const import GROUP_ID_USER
from ttlock_ble import LogOperate

from tests.test_attribution_websocket import PIN, _command, _named, _record, _report

pytest_plugins = ("tests.test_attribution_websocket",)
SENSOR = "sensor.front_door_last_unlocked_by"


def _states(hass):
    return [hass.states.get(SENSOR), next(s for s in hass.states.async_all("event"))]


@pytest.mark.parametrize("source", ["Google", "  Custom Δ controller  ", "x" * 128])
@pytest.mark.parametrize("code", [None, "bad-pin", PIN])
@pytest.mark.parametrize("late", [False, True])
async def test_source_only_display_does_not_identify_a_person_or_account(
    ws, hass, mock_ttlock_connection, hass_admin_user, source, code, late
):
    # Even an account named after the source must never be chosen as the actor.
    await hass.auth.async_create_user(source.strip(), group_ids=[GROUP_ID_USER])
    response = await _command(ws, mock_ttlock_connection, code=code)
    context = response["result"]["context"]
    if late:
        await _record(hass)
        timestamp = _states(hass)[1].state
    assert (await _report(ws, context["id"], source=source))["result"]["accepted"]
    if not late:
        await _record(hass)
    await hass.async_block_till_done()
    sensor, event = _states(hass)
    assert sensor.state == source.strip()
    assert event.attributes["credential_name"] == source.strip()
    for state in [sensor, event]:
        assert state.attributes["source"] == source.strip()
        assert state.context.id == context["id"]
        assert state.context.user_id == hass_admin_user.id
        assert PIN not in repr(state.as_dict())
    if late:
        assert event.state == timestamp
    assert (await _report(ws, context["id"], source=source))["result"]["accepted"]
    await hass.async_block_till_done()
    assert _states(hass) == [sensor, event]
    # An unrelated record receives neither the preceding label nor its actor.
    await _record(hass, number=2, identity=101)
    sensor, event = _states(hass)
    assert sensor.state == "unknown"
    assert sensor.context.user_id is None
    assert event.context.user_id is None
    assert "source" not in event.attributes
    mock_ttlock_connection.async_unlock.assert_awaited_once()


async def test_standard_ha_app_keeps_its_user_name_and_original_context(
    ws, hass, mock_ttlock_connection, hass_admin_user
):
    hass_admin_user.name = "App user"
    response = await _command(ws, mock_ttlock_connection, code=None)
    context = response["result"]["context"]
    await _record(hass)
    sensor, event = _states(hass)
    assert sensor.state == "App user (via Home Assistant)"
    assert event.attributes["credential_name"] == sensor.state
    for state in [sensor, event]:
        assert state.context.id == context["id"]
        assert state.context.user_id == hass_admin_user.id
        assert state.context.parent_id == context["parent_id"]


async def test_named_keypad_keeps_display_with_separate_owner_account_behavior(
    ws, hass, mock_ttlock_connection
):
    owner = await hass.auth.async_create_user("Guest", group_ids=[GROUP_ID_USER])
    await _named(hass)
    response = await _command(ws, mock_ttlock_connection)
    assert (await _report(ws, response["result"]["context"]["id"]))["result"][
        "accepted"
    ]
    await _record(hass)
    with patch.object(
        hass.auth, "async_get_users", new=AsyncMock(wraps=hass.auth.async_get_users)
    ) as account_lookup:
        await _record(
            hass, number=2, kind=LogOperate.KEYBOARD_PASSWORD_UNLOCK, password=PIN
        )
        assert account_lookup.await_count >= 1
    sensor, event = _states(hass)
    assert sensor.state == "Guest (via Keypad)"
    assert event.attributes["credential_name"] == sensor.state
    for state in [sensor, event]:
        assert state.context.user_id == owner.id
        assert state.context.parent_id is None
        assert PIN not in repr(state.as_dict())
    entity = hass.data["sensor"].get_entity(SENSOR)
    assert entity._last_record is None
    assert hass.data["event"].get_entity(event.entity_id)._last_record is None


async def test_named_code_uses_owner_display_context_but_preserves_command_actor(
    ws, hass, mock_ttlock_connection, hass_admin_user
):
    owner = await hass.auth.async_create_user("Guest", group_ids=[GROUP_ID_USER])
    await _named(hass)
    with patch.object(
        hass.auth, "async_get_users", new=AsyncMock(wraps=hass.auth.async_get_users)
    ) as account_lookup:
        response = await _command(ws, mock_ttlock_connection)
        context = response["result"]["context"]
        assert (await _report(ws, context["id"]))["result"]["accepted"]
        await _record(hass)
        assert account_lookup.await_count >= 1
    sensor, event = _states(hass)
    assert sensor.state == "Guest (via Google)"
    assert event.attributes["credential_name"] == sensor.state
    for state in [sensor, event]:
        assert state.context.id != context["id"]
        assert state.context.user_id == owner.id
        assert state.context.parent_id == context["id"]
    from custom_components.ttlock_ble.lock_command import TtlockBleLockCommand
    from tests.test_attribution_websocket import MAC

    journal = hass.data["lock"].get_entity("lock.front_door_lock")._command_journal
    issued = journal.find_record(MAC, TtlockBleLockCommand.UNLOCK, 1234, 100, 1)
    assert issued.context.id == context["id"]
    assert issued.context.user_id == hass_admin_user.id
