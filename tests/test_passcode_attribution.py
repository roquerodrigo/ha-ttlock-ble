"""The HA service, journal, event, sensor and diagnostics attribution contract."""

from __future__ import annotations

import datetime as dt
import logging
from dataclasses import replace

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_send
from ttlock_ble import LockCommandResult, LogEntry, LogOperate, TTLockError

from custom_components.ttlock_ble.connection import log_signal
from custom_components.ttlock_ble.credential_store import async_get_credential_store
from custom_components.ttlock_ble.credential_type import TtlockBleCredentialType
from custom_components.ttlock_ble.data import (
    TtlockBleKnownCredential,
)
from custom_components.ttlock_ble.data.known_credential import passcode_key
from custom_components.ttlock_ble.diagnostics import async_get_config_entry_diagnostics
from custom_components.ttlock_ble.lock_command import TtlockBleLockCommand

PIN = "86753091"
MOMENT = dt.datetime(2026, 12, 15, 10, 30, 0)  # noqa: DTZ001 -- lock RTC is local


def _event(hass):
    return next(
        state for state in hass.states.async_all("event") if "log" in state.entity_id
    )


def _sensor(hass):
    return hass.states.get("sensor.front_door_last_unlocked_by")


async def _name_passcode(hass, mac, *, name="Guest") -> None:
    store = await async_get_credential_store(hass)
    credential = TtlockBleKnownCredential.from_passcode(mac, PIN)
    store.async_replace(mac, TtlockBleCredentialType.PASSCODE, [credential])
    store.async_set_name(mac, TtlockBleCredentialType.PASSCODE, credential.key, name)


async def _unlock(
    hass,
    connection,
    *,
    code=PIN,
    identity=True,
    context=None,
    source=None,
    record_id=100,
) -> None:
    connection.async_unlock.return_value = MOMENT
    connection.last_command_result = (
        LockCommandResult(uid=1234, record_id=record_id, lock_time=MOMENT)
        if identity
        else LockCommandResult()
    )
    data = {"entity_id": hass.states.async_all("lock")[0].entity_id}
    if code is not None:
        data["code"] = code
    operation_context = context or Context()
    if source is not None and operation_context.user_id is None:
        from homeassistant.auth.const import GROUP_ID_USER

        user = await hass.auth.async_create_user("Bridge", group_ids=[GROUP_ID_USER])
        operation_context = Context(user_id=user.id)
    await hass.services.async_call(
        "lock",
        "unlock",
        data,
        blocking=True,
        context=operation_context,
    )
    if source is not None:
        from custom_components.ttlock_ble.attribution_protocol import REGISTRY_KEY
        from custom_components.ttlock_ble.command_source import validate_source_label

        handler = hass.data[REGISTRY_KEY]["handlers"][data["entity_id"]]
        handler(
            operation_context.user_id,
            "lock.unlock",
            operation_context.id,
            validate_source_label(source),
        )
    await hass.async_block_till_done()


async def _record(hass, mac, **overrides) -> None:
    fields = {
        "record_number": 1,
        "record_type": LogOperate.MOBILE_UNLOCK,
        "operate_date": MOMENT,
        "lock_battery": 80,
        "uid": 1234,
        "record_id": 100,
    }
    async_dispatcher_send(hass, log_signal(mac), LogEntry(**{**fields, **overrides}))
    await hass.async_block_till_done()


async def test_supplied_named_pin_keeps_source_and_is_private(
    hass, setup_integration, sample_virtual_key, mock_ttlock_connection, caplog
) -> None:
    caplog.set_level(logging.DEBUG, logger="custom_components.ttlock_ble")
    mac = sample_virtual_key.lockMac
    await _name_passcode(hass, mac)
    await _unlock(hass, mock_ttlock_connection)
    await _record(hass, mac)
    assert _sensor(hass).state == "Guest (via Home Assistant)"
    assert _event(hass).attributes["credential_name"] == "Guest (via Home Assistant)"
    assert _sensor(hass).attributes["credential_type"] == "app"
    assert _event(hass).attributes["credential_type"] == "app"
    issued = setup_integration.runtime_data.command_journal.find_record(
        mac, TtlockBleLockCommand.UNLOCK, 1234, 100, 1
    )
    assert issued.passcode_key == passcode_key(mac, PIN)
    diagnostics = await async_get_config_entry_diagnostics(hass, setup_integration)
    store = await async_get_credential_store(hass)
    assert PIN not in repr(issued)
    assert PIN not in repr(store._locks)
    assert PIN not in repr(diagnostics)
    assert PIN not in repr([state.as_dict() for state in hass.states.async_all()])
    assert all(
        PIN not in record.getMessage()
        for record in caplog.records
        if record.name.startswith("custom_components.ttlock_ble")
    )


@pytest.mark.parametrize("code", [None, "", "99988877"])
async def test_missing_or_unmatched_code_uses_generic_ha(
    hass, setup_integration, sample_virtual_key, mock_ttlock_connection, code
) -> None:
    await _name_passcode(hass, sample_virtual_key.lockMac)
    await _unlock(hass, mock_ttlock_connection, code=code)
    await _record(hass, sample_virtual_key.lockMac)
    assert _sensor(hass).state == "Home Assistant"
    assert _event(hass).attributes["credential_name"] == "Home Assistant"


async def test_unnamed_code_does_not_become_a_person(
    hass, setup_integration, sample_virtual_key, mock_ttlock_connection
) -> None:
    await _name_passcode(hass, sample_virtual_key.lockMac, name="")
    await _unlock(hass, mock_ttlock_connection)
    await _record(hass, sample_virtual_key.lockMac)
    assert _sensor(hass).state == "Home Assistant"


async def test_known_ha_user_remains_the_fallback_for_a_code_without_a_name(
    hass, setup_integration, sample_virtual_key, mock_ttlock_connection, hass_admin_user
) -> None:
    hass_admin_user.name = "Alice"
    await _unlock(
        hass,
        mock_ttlock_connection,
        code=None,
        context=Context(user_id=hass_admin_user.id),
    )
    await _record(hass, sample_virtual_key.lockMac)
    assert _sensor(hass).state == "Alice (via Home Assistant)"


async def test_nearby_app_and_keypad_records_keep_their_own_identity(
    hass, setup_integration, sample_virtual_key, mock_ttlock_connection
) -> None:
    mac = sample_virtual_key.lockMac
    await _name_passcode(hass, mac)
    await _unlock(hass, mock_ttlock_connection)
    await _record(hass, mac)
    await _record(hass, mac, record_number=2, record_id=101)
    assert _sensor(hass).state == "unknown"
    assert "credential_name" not in _event(hass).attributes
    await _record(
        hass,
        mac,
        record_number=3,
        record_id=None,
        record_type=LogOperate.KEYBOARD_PASSWORD_UNLOCK,
        password=PIN,
    )
    assert _sensor(hass).state == "Guest (via Keypad)"
    assert _event(hass).attributes["credential_name"] == "Guest (via Keypad)"
    assert _event(hass).attributes["credential_type"] == "passcode"
    assert PIN not in repr(_event(hass).as_dict())


@pytest.mark.parametrize("identity", ["missing", "ambiguous", "reused"])
async def test_unproven_identity_does_not_guess_a_person(
    hass, setup_integration, sample_virtual_key, mock_ttlock_connection, identity
) -> None:
    mac = sample_virtual_key.lockMac
    await _name_passcode(hass, mac)
    await _unlock(hass, mock_ttlock_connection, identity=identity != "missing")
    journal = setup_integration.runtime_data.command_journal
    if identity == "ambiguous":
        issued = journal.find_record(mac, TtlockBleLockCommand.UNLOCK, 1234, 100)
        journal.note(mac, replace(issued, user_name="Someone else"))
    if identity == "reused":
        await _record(hass, mac, record_number=2)
    await _record(hass, mac)
    assert _sensor(hass).state == "unknown"
    assert "credential_name" not in _event(hass).attributes


async def test_failed_unlock_does_not_store_or_log_the_supplied_pin(
    hass, setup_integration, sample_virtual_key, mock_ttlock_connection, caplog
) -> None:
    mock_ttlock_connection.async_unlock.side_effect = TTLockError("not reachable")
    with pytest.raises(HomeAssistantError, match="not reachable"):
        await _unlock(hass, mock_ttlock_connection)
    assert not setup_integration.runtime_data.command_journal._commands
    assert all(
        PIN not in record.getMessage()
        for record in caplog.records
        if record.name.startswith("custom_components.ttlock_ble")
    )


def test_digest_derivation_does_not_keep_the_raw_pin_alive() -> None:
    import gc
    import weakref

    class EphemeralPin(str):
        """A weak-referenceable PIN used to detect retention in a cache."""

        __slots__ = ("__weakref__",)

    pin = EphemeralPin("86753091")
    reference = weakref.ref(pin)
    passcode_key("AA:BB:CC:DD:EE:FF", pin)
    del pin
    gc.collect()
    assert reference() is None


@pytest.mark.parametrize(
    ("source", "label"),
    [
        ("Google", "Google"),
        ("Hallway bridge", "Hallway bridge"),
        ("Custom Vendor 42", "Custom Vendor 42"),
        ("  Controller Δ  ", "Controller Δ"),
        ("x" * 64, "x" * 64),
    ],
)
async def test_explicit_controller_source_names_the_acknowledged_record(
    hass, setup_integration, sample_virtual_key, mock_ttlock_connection, source, label
) -> None:
    await _name_passcode(hass, sample_virtual_key.lockMac)
    await _unlock(hass, mock_ttlock_connection, source=source)
    mock_ttlock_connection.async_unlock.assert_awaited_once()
    await _record(hass, sample_virtual_key.lockMac)
    assert _sensor(hass).state == f"Guest (via {label})"
    assert _event(hass).attributes["credential_name"] == f"Guest (via {label})"
    assert _event(hass).attributes["credential_type"] == "app"
    assert PIN not in repr(_event(hass).as_dict())


async def test_google_source_does_not_inherit_the_bridge_accounts_person_name(
    hass, setup_integration, sample_virtual_key, mock_ttlock_connection, hass_admin_user
) -> None:
    hass_admin_user.name = "Bridge account owner"
    await _unlock(
        hass,
        mock_ttlock_connection,
        code=None,
        source="Google",
        context=Context(user_id=hass_admin_user.id),
    )
    await _record(hass, sample_virtual_key.lockMac)
    assert _sensor(hass).state == "Google"
    assert _event(hass).attributes["credential_name"] == "Google"


async def test_google_source_cannot_name_an_unmatched_or_reused_record(
    hass, setup_integration, sample_virtual_key, mock_ttlock_connection
) -> None:
    mac = sample_virtual_key.lockMac
    await _name_passcode(hass, mac)
    await _unlock(hass, mock_ttlock_connection, source="Google")
    await _record(hass, mac)
    assert _sensor(hass).state == "Guest (via Google)"
    await _record(hass, mac, record_number=2, record_id=101)
    assert _sensor(hass).state == "unknown"
    assert "credential_name" not in _event(hass).attributes
    await _record(hass, mac, record_number=3)
    assert _sensor(hass).state == "unknown"


async def test_standard_ha_unlock_does_not_reuse_an_earlier_google_source(
    hass, setup_integration, sample_virtual_key, mock_ttlock_connection
) -> None:
    mac = sample_virtual_key.lockMac
    await _name_passcode(hass, mac)
    await _unlock(hass, mock_ttlock_connection, source="Google")
    await _record(hass, mac)
    await _unlock(hass, mock_ttlock_connection, record_id=101)
    await _record(hass, mac, record_number=2, record_id=101)
    assert _sensor(hass).state == "Guest (via Home Assistant)"
    assert _event(hass).attributes["credential_name"] == "Guest (via Home Assistant)"


async def test_google_source_without_acknowledgement_does_not_assign_a_person(
    hass, setup_integration, sample_virtual_key, mock_ttlock_connection
) -> None:
    await _name_passcode(hass, sample_virtual_key.lockMac)
    await _unlock(hass, mock_ttlock_connection, source="Google", identity=False)
    await _record(hass, sample_virtual_key.lockMac)
    assert _sensor(hass).state == "unknown"
    assert "credential_name" not in _event(hass).attributes


async def test_arbitrary_controller_does_not_label_keypad_or_later_app_operations(
    hass, setup_integration, sample_virtual_key, mock_ttlock_connection
) -> None:
    mac = sample_virtual_key.lockMac
    await _name_passcode(hass, mac)
    await _unlock(hass, mock_ttlock_connection, source="Automation Bridge Δ")
    await _record(hass, mac)
    assert _sensor(hass).state == "Guest (via Automation Bridge Δ)"
    assert (
        _event(hass).attributes["credential_name"] == "Guest (via Automation Bridge Δ)"
    )
    await _record(hass, mac, record_number=2, record_id=101)
    assert _sensor(hass).state == "unknown"
    await _record(
        hass,
        mac,
        record_number=3,
        record_id=None,
        record_type=LogOperate.KEYBOARD_PASSWORD_UNLOCK,
        password=PIN,
    )
    assert _sensor(hass).state == "Guest (via Keypad)"
    assert _event(hass).attributes["credential_name"] == "Guest (via Keypad)"


async def test_source_aware_unlock_failure_does_not_leave_attribution_metadata(
    hass, setup_integration, mock_ttlock_connection, caplog
) -> None:
    mock_ttlock_connection.async_unlock.side_effect = TTLockError("not reachable")
    with pytest.raises(HomeAssistantError, match="not reachable"):
        await _unlock(hass, mock_ttlock_connection, source="Automation Bridge Δ")
    assert not setup_integration.runtime_data.command_journal._commands
    assert all(
        PIN not in record.getMessage()
        for record in caplog.records
        if record.name.startswith("custom_components.ttlock_ble")
    )


async def test_each_pending_command_keeps_its_own_arbitrary_source(
    hass, setup_integration, sample_virtual_key, mock_ttlock_connection
) -> None:
    mac = sample_virtual_key.lockMac
    await _name_passcode(hass, mac)
    await _unlock(
        hass, mock_ttlock_connection, source="First controller", record_id=100
    )
    await _unlock(hass, mock_ttlock_connection, source="Second bridge Δ", record_id=101)
    await _record(hass, mac, record_number=1, record_id=100)
    assert _sensor(hass).state == "Guest (via First controller)"
    assert _event(hass).attributes["credential_name"] == "Guest (via First controller)"
    await _record(hass, mac, record_number=2, record_id=101)
    assert _sensor(hass).state == "Guest (via Second bridge Δ)"
    assert _event(hass).attributes["credential_name"] == "Guest (via Second bridge Δ)"
    await _record(hass, mac, record_number=3, record_id=102)
    assert _sensor(hass).state == "unknown"


@pytest.fixture
async def context_activity(recorder_mock, hass, hass_client):
    """Read attribution from native Activity, not just the sensor text."""
    from unittest.mock import patch

    from homeassistant.setup import async_setup_component
    from homeassistant.util import dt as dt_util

    start = dt_util.utcnow() - dt.timedelta(seconds=1)
    hass.config.components.add("frontend")
    with patch("homeassistant.components.frontend.async_register_built_in_panel"):
        assert await async_setup_component(hass, "logbook", {})
    client = await hass_client()

    async def entries(entity_id):
        await recorder_mock.async_block_till_done()
        response = await client.get(
            "/api/logbook/" + start.isoformat(),
            params={"entity": entity_id, "end_time": dt_util.utcnow().isoformat()},
        )
        assert response.status == 200
        return await response.json()

    return entries


@pytest.mark.parametrize(
    ("source", "code", "label"),
    [
        (None, None, "Alice (via Home Assistant)"),
        (None, PIN, "Guest (via Home Assistant)"),
        ("Google", PIN, "Guest (via Google)"),
        ("Custom Controller Δ", PIN, "Guest (via Custom Controller Δ)"),
    ],
)
async def test_exact_command_keeps_account_context_in_native_activity(
    context_activity,
    hass,
    setup_integration,
    sample_virtual_key,
    mock_ttlock_connection,
    hass_admin_user,
    source,
    code,
    label,
):
    hass_admin_user.name = "Alice"
    original = Context(user_id=hass_admin_user.id, parent_id=Context().id)
    await _name_passcode(hass, sample_virtual_key.lockMac)
    await _unlock(
        hass, mock_ttlock_connection, source=source, code=code, context=original
    )
    await _record(hass, sample_virtual_key.lockMac)
    assert _sensor(hass).state == label
    assert _event(hass).attributes["credential_name"] == label
    for state in (_sensor(hass), _event(hass)):
        assert state.context.id == original.id
        assert state.context.user_id == hass_admin_user.id
        assert state.context.parent_id == original.parent_id
        rows = await context_activity(state.entity_id)
        matching = [row for row in rows if row.get("state") == state.state]
        assert len(matching) == 1
        assert matching[0]["context_user_id"] == hass_admin_user.id
        assert PIN not in repr(rows)


@pytest.mark.parametrize(
    ("fields", "label"),
    [
        (
            {
                "record_type": LogOperate.KEYBOARD_PASSWORD_UNLOCK,
                "password": PIN,
            },
            "Guest (via Keypad)",
        ),
        ({"record_id": 101}, "unknown"),
        ({"record_id": 101, "uid": 0}, "Home Assistant"),
        ({"uid": 9999}, "unknown"),
        ({}, "unknown"),
        ({"record_id": None}, "unknown"),
    ],
    ids=[
        "keypad",
        "official-app",
        "uid-zero",
        "wrong-uid",
        "reused-identity",
        "missing-id",
    ],
)
async def test_unrelated_operations_clear_previous_account_context(
    context_activity,
    hass,
    setup_integration,
    sample_virtual_key,
    mock_ttlock_connection,
    hass_admin_user,
    fields,
    label,
):
    original = Context(user_id=hass_admin_user.id, parent_id=Context().id)
    await _name_passcode(hass, sample_virtual_key.lockMac)
    await _unlock(hass, mock_ttlock_connection, context=original, source="Google")
    await _record(hass, sample_virtual_key.lockMac)
    assert _sensor(hass).context.user_id == hass_admin_user.id
    assert _event(hass).context.user_id == hass_admin_user.id

    # Even the keypad case carries the old command's UID and record ID:
    # a physical record type must never claim its HA account.
    await _record(hass, sample_virtual_key.lockMac, record_number=2, **fields)
    assert _sensor(hass).state == label
    for state in (_sensor(hass), _event(hass)):
        assert state.context.user_id is None
        assert state.context.parent_id is None
        assert state.context.id != original.id
    current = _event(hass)
    rows = await context_activity(current.entity_id)
    latest = [row for row in rows if row.get("state") == current.state]
    assert len(latest) == 1
    assert "context_user_id" not in latest[0]
    if label != "unknown":
        assert current.attributes["credential_name"] == label


async def test_pending_commands_keep_their_own_account_context(
    hass, setup_integration, sample_virtual_key, mock_ttlock_connection, hass_admin_user
):
    from homeassistant.auth.const import GROUP_ID_ADMIN

    hass_admin_user.name = "Alice"
    other = await hass.auth.async_create_user("Bob", group_ids=[GROUP_ID_ADMIN])
    first = Context(user_id=hass_admin_user.id)
    second = Context(user_id=other.id)
    await _unlock(hass, mock_ttlock_connection, code=None, context=first, record_id=100)
    await _unlock(
        hass, mock_ttlock_connection, code=None, context=second, record_id=101
    )
    # The entity's most recent caller is Bob, but Alice's acknowledged record
    # still belongs to Alice. Equal timestamps must not change this decision.
    await _record(hass, sample_virtual_key.lockMac)
    assert _sensor(hass).state == "Alice (via Home Assistant)"
    assert _sensor(hass).context.id == first.id
    assert _event(hass).context.id == first.id
    await _record(hass, sample_virtual_key.lockMac, record_number=2, record_id=101)
    assert _sensor(hass).state == "Bob (via Home Assistant)"
    assert _sensor(hass).context.id == second.id
    assert _event(hass).context.id == second.id


async def test_command_snapshots_context_before_user_lookup_awaits(
    hass, setup_integration, sample_virtual_key, mock_ttlock_connection, hass_admin_user
):
    from unittest.mock import patch

    from custom_components.ttlock_ble.lock import TtlockBleLock

    hass_admin_user.name = "Alice"
    original = Context(user_id=hass_admin_user.id)
    replacement = Context()
    component = hass.data["entity_components"]["lock"]
    entity = next(
        item for item in component.entities if isinstance(item, TtlockBleLock)
    )
    get_user = hass.auth.async_get_user

    async def lookup(user_id):
        user = await get_user(user_id)
        entity.async_set_context(replacement)
        return user

    with patch.object(hass.auth, "async_get_user", side_effect=lookup):
        await _unlock(hass, mock_ttlock_connection, code=None, context=original)
    await _record(hass, sample_virtual_key.lockMac)
    assert _sensor(hass).state == "Alice (via Home Assistant)"
    assert _sensor(hass).context.id == original.id
    assert _event(hass).context.id == original.id


async def test_exact_lock_record_keeps_account_context_and_app_lock_does_not(
    context_activity,
    hass,
    setup_integration,
    sample_virtual_key,
    mock_ttlock_connection,
    hass_admin_user,
):
    hass_admin_user.name = "Alice"
    original = Context(user_id=hass_admin_user.id)
    mock_ttlock_connection.async_lock.return_value = MOMENT
    mock_ttlock_connection.last_command_result = LockCommandResult(
        uid=1234, record_id=200, lock_time=MOMENT
    )
    await hass.services.async_call(
        "lock",
        "lock",
        {"entity_id": hass.states.async_all("lock")[0].entity_id},
        blocking=True,
        context=original,
    )
    await hass.async_block_till_done()
    await _record(
        hass,
        sample_virtual_key.lockMac,
        record_number=7,
        record_id=200,
        record_type=LogOperate.OPERATE_BLE_LOCK,
    )
    assert _event(hass).attributes["event_type"] == "lock"
    assert _event(hass).attributes["credential_name"] == "Alice (via Home Assistant)"
    assert _event(hass).context.id == original.id
    rows = await context_activity(_event(hass).entity_id)
    assert rows[-1]["context_user_id"] == hass_admin_user.id
    assert _sensor(hass).state == "unknown"

    await _record(
        hass,
        sample_virtual_key.lockMac,
        record_number=8,
        record_id=201,
        record_type=LogOperate.OPERATE_BLE_LOCK,
    )
    assert _event(hass).context.user_id is None
    assert _event(hass).context.parent_id is None
    rows = await context_activity(_event(hass).entity_id)
    assert "context_user_id" not in rows[-1]


async def test_ambiguous_identity_does_not_inherit_account_context(
    context_activity,
    hass,
    setup_integration,
    sample_virtual_key,
    mock_ttlock_connection,
    hass_admin_user,
):
    original = Context(user_id=hass_admin_user.id)
    await _unlock(hass, mock_ttlock_connection, code=None, context=original)
    await _record(hass, sample_virtual_key.lockMac)
    assert _event(hass).context.user_id == hass_admin_user.id
    for _ in range(2):
        await _unlock(
            hass,
            mock_ttlock_connection,
            code=None,
            context=Context(user_id=hass_admin_user.id),
            record_id=200,
        )
    await _record(hass, sample_virtual_key.lockMac, record_number=2, record_id=200)
    for state in (_sensor(hass), _event(hass)):
        assert state.context.user_id is None
        assert state.context.parent_id is None
    current = _event(hass)
    rows = await context_activity(current.entity_id)
    latest = [row for row in rows if row.get("state") == current.state]
    assert len(latest) == 1
    assert "context_user_id" not in latest[0]


@pytest.mark.parametrize("source", ["Google", "unknown"])
async def test_source_display_cannot_keep_previous_account_context(
    hass,
    setup_integration,
    sample_virtual_key,
    mock_ttlock_connection,
    hass_admin_user,
    source,
):
    original = Context(user_id=hass_admin_user.id)
    await _unlock(
        hass,
        mock_ttlock_connection,
        code=None,
        source=source,
        context=original,
    )
    await _record(hass, sample_virtual_key.lockMac)
    assert _sensor(hass).state == source
    assert _sensor(hass).context.user_id == hass_admin_user.id
    # Even a controller named "unknown" cannot make an unrelated record with
    # the same label/RTC inherit the preceding service caller's account.
    await _record(
        hass, sample_virtual_key.lockMac, record_number=2, record_id=101, uid=1234
    )
    assert _sensor(hass).state == "unknown"
    assert _sensor(hass).context.user_id is None
    assert _sensor(hass).context.parent_id is None
    assert _event(hass).context.user_id is None


async def test_identical_display_names_keep_distinct_account_contexts(
    hass, setup_integration, sample_virtual_key, mock_ttlock_connection, hass_admin_user
):
    from homeassistant.auth.const import GROUP_ID_ADMIN

    hass_admin_user.name = "Alice"
    other = await hass.auth.async_create_user("Alice", group_ids=[GROUP_ID_ADMIN])
    first = Context(user_id=hass_admin_user.id)
    second = Context(user_id=other.id)
    await _unlock(hass, mock_ttlock_connection, code=None, context=first, record_id=100)
    await _record(hass, sample_virtual_key.lockMac)
    assert _sensor(hass).context.user_id == hass_admin_user.id
    await _unlock(
        hass, mock_ttlock_connection, code=None, context=second, record_id=101
    )
    await _record(hass, sample_virtual_key.lockMac, record_number=2, record_id=101)
    assert _sensor(hass).state == "Alice (via Home Assistant)"
    assert _sensor(hass).context.user_id == other.id
    assert _event(hass).context.user_id == other.id
