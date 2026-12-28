"""Exact command-context metadata on the existing operation event."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import patch

import pytest
from homeassistant.core import Context
from homeassistant.helpers.dispatcher import async_dispatcher_send
from ttlock_ble import LockCommandResult, LogEntry, LogOperate

from custom_components.ttlock_ble.connection import log_signal
from custom_components.ttlock_ble.lock import TtlockBleLock


async def _call(hass, action, context, **data):
    await hass.services.async_call(
        "lock",
        action,
        {"entity_id": hass.states.async_all("lock")[0].entity_id, **data},
        blocking=True,
        context=context,
    )


async def _record(
    hass,
    mac,
    *,
    action="unlock",
    uid=42,
    record_id=7,
    number=100,
    kind=None,
    password=None,
):
    async_dispatcher_send(
        hass,
        log_signal(mac),
        LogEntry(
            record_number=number,
            record_type=kind
            if kind is not None
            else (
                LogOperate.MOBILE_UNLOCK
                if action == "unlock"
                else LogOperate.OPERATE_BLE_LOCK
            ),
            operate_date=None,
            lock_battery=80,
            uid=uid,
            record_id=record_id,
            password=password,
        ),
    )
    await hass.async_block_till_done()
    return hass.states.async_all("event")[0]


@pytest.mark.parametrize("action", ["lock", "unlock"])
@pytest.mark.parametrize("has_user", [True, False])
async def test_exact_event_exports_original_ha_context_without_changing_actor_context(
    hass,
    setup_integration,
    sample_virtual_key,
    hass_admin_user,
    mock_ttlock_connection,
    action,
    has_user,
):
    context = Context(user_id=hass_admin_user.id if has_user else None)
    getattr(mock_ttlock_connection, f"async_{action}").return_value = LockCommandResult(
        uid=42, record_id=7
    )
    await _call(hass, action, context)
    state = await _record(hass, sample_virtual_key.lockMac, action=action)
    assert state.attributes["uid"] == 42
    assert state.attributes["record_id"] == 7
    assert state.attributes["command_context_id"] == context.id
    assert state.attributes.get("command_user_id") == context.user_id
    assert state.context.user_id is None
    getattr(mock_ttlock_connection, f"async_{action}").assert_awaited_once()


@pytest.mark.parametrize(
    ("uid", "record_id", "kind"),
    [
        (42, 8, LogOperate.MOBILE_UNLOCK),
        (43, 7, LogOperate.MOBILE_UNLOCK),
        (None, 7, LogOperate.MOBILE_UNLOCK),
        (42, None, LogOperate.MOBILE_UNLOCK),
        (0, 7, LogOperate.MOBILE_UNLOCK),
        (42, 7, LogOperate.KEYBOARD_PASSWORD_UNLOCK),
        (42, 7, LogOperate.IC_UNLOCK_SUCCEED),
    ],
)
async def test_unrelated_or_unmatched_record_has_no_command_metadata(
    hass,
    setup_integration,
    sample_virtual_key,
    hass_admin_user,
    mock_ttlock_connection,
    uid,
    record_id,
    kind,
):
    context = Context(user_id=hass_admin_user.id)
    mock_ttlock_connection.async_unlock.return_value = LockCommandResult(
        uid=42, record_id=7
    )
    await _call(hass, "unlock", context)
    first = await _record(hass, sample_virtual_key.lockMac)
    assert first.attributes["command_context_id"] == context.id
    second = await _record(
        hass,
        sample_virtual_key.lockMac,
        uid=uid,
        record_id=record_id,
        number=101,
        kind=kind,
    )
    assert "command_context_id" not in second.attributes
    assert "command_user_id" not in second.attributes


async def test_duplicate_acknowledgement_is_not_exported_as_a_unique_command(
    hass,
    setup_integration,
    sample_virtual_key,
    hass_admin_user,
    mock_ttlock_connection,
):
    mock_ttlock_connection.async_unlock.return_value = LockCommandResult(
        uid=42, record_id=7
    )
    await _call(hass, "unlock", Context(user_id=hass_admin_user.id))
    await _call(hass, "unlock", Context(user_id=hass_admin_user.id))
    state = await _record(hass, sample_virtual_key.lockMac)
    assert "command_context_id" not in state.attributes
    assert "command_user_id" not in state.attributes


async def test_short_acknowledgement_does_not_export_the_callers_context(
    hass,
    setup_integration,
    sample_virtual_key,
    hass_admin_user,
    mock_ttlock_connection,
):
    mock_ttlock_connection.async_unlock.return_value = LockCommandResult()
    await _call(hass, "unlock", Context(user_id=hass_admin_user.id))
    state = await _record(hass, sample_virtual_key.lockMac)
    assert "command_context_id" not in state.attributes
    assert "command_user_id" not in state.attributes


async def test_pin_never_enters_command_metadata(
    hass,
    setup_integration,
    sample_virtual_key,
    hass_admin_user,
    mock_ttlock_connection,
):
    mock_ttlock_connection.async_unlock.return_value = LockCommandResult(
        uid=42, record_id=7
    )
    await _call(hass, "unlock", Context(user_id=hass_admin_user.id), code="864209")
    state = await _record(hass, sample_virtual_key.lockMac)
    assert "864209" not in json.dumps(dict(state.attributes))
    assert "code" not in state.attributes
    assert "source" not in state.attributes


async def test_queued_commands_keep_their_own_contexts_and_users(
    hass,
    setup_integration,
    sample_virtual_key,
    hass_admin_user,
    mock_ttlock_connection,
):
    from homeassistant.components.lock import DATA_COMPONENT

    other_user = await hass.auth.async_create_user("Bob")
    entity = hass.data[DATA_COMPONENT].get_entity(
        hass.states.async_all("lock")[0].entity_id
    )
    first_started = asyncio.Event()
    second_started = asyncio.Event()
    release_first = asyncio.Event()
    identities = iter([7, 8])
    original_lookup = TtlockBleLock._async_calling_user_name

    async def lookup(entity, user_id):
        value = await original_lookup(entity, user_id)
        if user_id == other_user.id:
            second_started.set()
        return value

    async def unlock():
        identity = next(identities)
        if identity == 7:
            first_started.set()
            await release_first.wait()
        return LockCommandResult(uid=42, record_id=identity)

    mock_ttlock_connection.async_unlock.side_effect = unlock
    first_context = Context(user_id=hass_admin_user.id)
    second_context = Context(user_id=other_user.id)
    with patch.object(TtlockBleLock, "_async_calling_user_name", lookup):
        entity.async_set_context(first_context)
        first = asyncio.create_task(entity.async_unlock())
        await asyncio.wait_for(first_started.wait(), timeout=5)
        entity.async_set_context(second_context)
        second = asyncio.create_task(entity.async_unlock())
        try:
            await asyncio.wait_for(second_started.wait(), timeout=5)
        finally:
            release_first.set()
            await asyncio.gather(first, second)

    state = await _record(hass, sample_virtual_key.lockMac)
    assert state.attributes["command_context_id"] == first_context.id
    assert state.attributes["command_user_id"] == hass_admin_user.id
    state = await _record(hass, sample_virtual_key.lockMac, record_id=8, number=101)
    assert state.attributes["command_context_id"] == second_context.id
    assert state.attributes["command_user_id"] == other_user.id
    assert mock_ttlock_connection.async_unlock.await_count == 2


async def test_failed_command_cannot_export_context_on_a_later_record(
    hass,
    setup_integration,
    sample_virtual_key,
    hass_admin_user,
    mock_ttlock_connection,
):
    from homeassistant.exceptions import HomeAssistantError
    from ttlock_ble import TTLockError

    mock_ttlock_connection.async_unlock.side_effect = TTLockError("refused")
    with pytest.raises(HomeAssistantError):
        await _call(hass, "unlock", Context(user_id=hass_admin_user.id))
    state = await _record(hass, sample_virtual_key.lockMac)
    assert "command_context_id" not in state.attributes
    assert "command_user_id" not in state.attributes
    mock_ttlock_connection.async_unlock.assert_awaited_once()


async def test_exact_identity_without_original_context_does_not_infer_one_from_name(
    hass,
    setup_integration,
    sample_virtual_key,
):
    from custom_components.ttlock_ble.data import TtlockBleIssuedCommand
    from custom_components.ttlock_ble.lock_command import TtlockBleLockCommand

    setup_integration.runtime_data.command_journal.note(
        sample_virtual_key.lockMac,
        TtlockBleIssuedCommand(
            command=TtlockBleLockCommand.UNLOCK,
            uid=42,
            record_id=7,
            user_name="Alice",
        ),
    )
    state = await _record(hass, sample_virtual_key.lockMac)
    assert state.attributes["credential_name"] == "Alice (via Home Assistant)"
    assert state.attributes["record_id"] == 7
    assert "command_context_id" not in state.attributes
    assert "command_user_id" not in state.attributes
    assert state.context.user_id is None


@pytest.mark.parametrize("action", ["lock", "unlock"])
async def test_lost_reply_exports_original_context_only_on_exact_record(
    hass,
    setup_integration,
    sample_virtual_key,
    hass_admin_user,
    mock_ttlock_connection,
    action,
):
    from homeassistant.exceptions import HomeAssistantError
    from ttlock_ble.exceptions import LinkLostError

    context = Context(user_id=hass_admin_user.id)
    error = LinkLostError("reply lost after control request")
    error.command_identity = LockCommandResult(uid=42, record_id=7)
    call = getattr(mock_ttlock_connection, f"async_{action}")
    call.side_effect = error
    with pytest.raises(HomeAssistantError):
        await _call(hass, action, context)
    call.assert_awaited_once()
    unrelated = await _record(
        hass, sample_virtual_key.lockMac, action=action, record_id=8, number=101
    )
    assert "command_context_id" not in unrelated.attributes
    confirmed = await _record(hass, sample_virtual_key.lockMac, action=action)
    assert confirmed.attributes["command_context_id"] == context.id
    assert confirmed.attributes["command_user_id"] == hass_admin_user.id
    assert confirmed.context.user_id is None
    later = await _record(
        hass, sample_virtual_key.lockMac, action=action, record_id=9, number=102
    )
    assert "command_context_id" not in later.attributes
    call.assert_awaited_once()
