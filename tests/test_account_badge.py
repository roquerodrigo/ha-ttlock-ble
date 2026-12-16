"""Credential-owner badges without changing the authenticated command actor."""

from __future__ import annotations

import pytest
from homeassistant.auth.const import GROUP_ID_USER

from custom_components.ttlock_ble.lock_command import TtlockBleLockCommand
from tests.test_attribution_websocket import (
    MAC,
    PIN,
    _command,
    _named,
    _record,
    _report,
)

pytest_plugins = ("tests.test_attribution_websocket",)

SENSOR = "sensor.front_door_last_unlocked_by"


async def _person(hass, name):
    return await hass.auth.async_create_user(name, group_ids=[GROUP_ID_USER])


@pytest.mark.parametrize("late", [False, True])
async def test_exact_owner_badge_in_native_activity(
    activity,
    ws,
    hass,
    setup_integration,
    mock_ttlock_connection,
    hass_admin_user,
    hass_ws_client,
    late,
):
    owner = await _person(hass, "Guest")
    await _named(hass)
    response = await _command(ws, mock_ttlock_connection)
    original = response["result"]["context"]
    assert original["user_id"] == hass_admin_user.id
    if not late:
        assert (await _report(ws, original["id"]))["result"]["accepted"]
    await _record(hass)
    if late:
        before_timestamp = next(s.state for s in hass.states.async_all("event"))
        assert (await _report(ws, original["id"]))["result"]["accepted"]
        await hass.async_block_till_done()
        assert next(s.state for s in hass.states.async_all("event")) == before_timestamp
    sensor = hass.states.get(SENSOR)
    event = next(s for s in hass.states.async_all("event"))
    assert sensor.state == "Guest (via Google)"
    assert event.attributes["credential_name"] == sensor.state
    for state in [sensor, event]:
        assert state.context.user_id == owner.id
        assert state.context.parent_id == original["id"]
        assert state.context.id != original["id"]
        rows = [
            row
            for row in await activity(state.entity_id)
            if row.get("entity_id") == state.entity_id
        ]
        assert rows
        assert all(row.get("context_user_id") == owner.id for row in rows), rows
    assert event.context.id == sensor.context.id
    command_rows = await activity("lock.front_door_lock")
    moving = [row for row in command_rows if row.get("state") == "unlocking"]
    assert moving, command_rows
    assert all(row.get("context_user_id") == hass_admin_user.id for row in moving)
    issued = setup_integration.runtime_data.command_journal.find_record(
        MAC, TtlockBleLockCommand.UNLOCK, 1234, 100, 1
    )
    assert issued.context.id == original["id"]
    assert issued.context.user_id == hass_admin_user.id
    assert issued.context.parent_id == original["parent_id"]
    # The credential owner's display badge cannot authorize attribution delivery.
    assert (await _report(ws, original["id"]))["result"]["accepted"]
    token = await hass.auth.async_create_refresh_token(owner, "http://test")
    owner_ws = await hass_ws_client(
        hass, access_token=hass.auth.async_create_access_token(token)
    )
    assert not (await _report(owner_ws, original["id"]))["result"]["accepted"]
    mock_ttlock_connection.async_unlock.assert_awaited_once()


@pytest.mark.parametrize(
    "names",
    [[], ["guest"], [" Guest"], ["Guest "], ["Guest Smith"], ["Guest", "Guest"]],
)
async def test_no_unique_exact_match_keeps_submitting_account(
    activity, ws, hass, mock_ttlock_connection, hass_admin_user, names
):
    for name in names:
        await _person(hass, name)
    await _named(hass)
    response = await _command(ws, mock_ttlock_connection)
    original = response["result"]["context"]
    assert (await _report(ws, original["id"]))["result"]["accepted"]
    await _record(hass)
    for state in [
        hass.states.get(SENSOR),
        next(s for s in hass.states.async_all("event")),
    ]:
        assert state.context.user_id == hass_admin_user.id
        assert state.context.id == original["id"]
        assert state.context.parent_id == original["parent_id"]
        rows = await activity(state.entity_id)
        assert rows[-1]["context_user_id"] == hass_admin_user.id
    assert hass.states.get(SENSOR).state == "Guest (via Google)"


async def test_matching_submitter_keeps_original_context(
    ws, hass, mock_ttlock_connection, hass_admin_user
):
    hass_admin_user.name = "Guest"
    await _named(hass)
    response = await _command(ws, mock_ttlock_connection)
    assert (await _report(ws, response["result"]["context"]["id"]))["result"][
        "accepted"
    ]
    await _record(hass)
    assert hass.states.get(SENSOR).context.id == response["result"]["context"]["id"]
    assert hass.states.get(SENSOR).context.user_id == hass_admin_user.id


async def test_badge_never_leaks_to_unrelated_records(
    ws, hass, mock_ttlock_connection, hass_admin_user
):
    from ttlock_ble import LogOperate

    owner = await _person(hass, "Guest")
    await _named(hass)
    response = await _command(ws, mock_ttlock_connection)
    assert (await _report(ws, response["result"]["context"]["id"]))["result"][
        "accepted"
    ]
    await _record(hass)
    assert hass.states.get(SENSOR).context.user_id == owner.id
    # A different app operation cannot inherit the credential owner's badge.
    await _record(hass, number=2, identity=101)
    assert hass.states.get(SENSOR).context.user_id is None
    assert hass.states.get(SENSOR).context.parent_id is None
    # The keypad independently resolves its own named credential owner.
    await _record(
        hass, number=3, kind=LogOperate.KEYBOARD_PASSWORD_UNLOCK, password=PIN
    )
    assert hass.states.get(SENSOR).state == "Guest (via Keypad)"
    assert hass.states.get(SENSOR).context.user_id == owner.id
    assert next(s for s in hass.states.async_all("event")).context.user_id == owner.id


async def test_missing_credential_name_does_not_match_source_or_caller(
    ws, hass, mock_ttlock_connection, hass_admin_user
):
    await _person(hass, "Google")
    await _person(hass, "Guest")
    response = await _command(ws, mock_ttlock_connection, code=None)
    assert (await _report(ws, response["result"]["context"]["id"]))["result"][
        "accepted"
    ]
    await _record(hass)
    assert hass.states.get(SENSOR).state == "unknown"
    assert hass.states.get(SENSOR).context.user_id == hass_admin_user.id


async def test_no_match_retains_supervisor_account(
    hass,
    hass_ws_client,
    setup_integration,
    mock_ttlock_connection,
    hass_supervisor_access_token,
    hass_supervisor_user,
):
    client = await hass_ws_client(hass, access_token=hass_supervisor_access_token)
    await _named(hass)
    response = await _command(client, mock_ttlock_connection)
    original = response["result"]["context"]
    assert original["user_id"] == hass_supervisor_user.id
    assert (await _report(client, original["id"]))["result"]["accepted"]
    await _record(hass)
    assert hass.states.get(SENSOR).context.user_id == hass_supervisor_user.id
    assert hass.states.get(SENSOR).context.id == original["id"]
