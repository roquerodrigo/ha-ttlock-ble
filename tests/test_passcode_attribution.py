"""The HA service, journal, event, sensor and diagnostics attribution contract."""

from __future__ import annotations

import datetime as dt
import logging
from dataclasses import replace

import probatio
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
    if source is not None:
        data["source"] = source
    await hass.services.async_call(
        "ttlock_ble" if source is not None else "lock",
        "unlock_with_source" if source is not None else "unlock",
        data,
        blocking=True,
        context=context or Context(),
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


@pytest.mark.parametrize(
    "source",
    [
        "",
        "   ",
        "x" * 65,
        "Bridge\nNext",
        "Bridge\tTab",
        "Hidden\u202eOrigin",
        "Line\u2028Break",
        "<b>Origin</b>",
    ],
)
async def test_invalid_source_is_rejected_before_bluetooth(
    hass, setup_integration, mock_ttlock_connection, source
) -> None:
    with pytest.raises(HomeAssistantError):
        await _unlock(hass, mock_ttlock_connection, source=source)
    mock_ttlock_connection.async_unlock.assert_not_awaited()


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


async def test_source_action_without_source_uses_the_normal_ha_attribution(
    hass, setup_integration, sample_virtual_key, mock_ttlock_connection
) -> None:
    mac = sample_virtual_key.lockMac
    await _name_passcode(hass, mac)
    mock_ttlock_connection.async_unlock.return_value = MOMENT
    mock_ttlock_connection.last_command_result = LockCommandResult(
        uid=1234, record_id=100, lock_time=MOMENT
    )
    await hass.services.async_call(
        "ttlock_ble",
        "unlock_with_source",
        {"entity_id": hass.states.async_all("lock")[0].entity_id, "code": PIN},
        blocking=True,
    )
    await _record(hass, mac)
    assert _sensor(hass).state == "Guest (via Home Assistant)"


@pytest.mark.parametrize("source", ["86753091", "Controller 86753091"])
async def test_pin_cannot_be_smuggled_into_public_source_metadata(
    hass, setup_integration, mock_ttlock_connection, source
) -> None:
    with pytest.raises(HomeAssistantError, match="source label must not contain"):
        await _unlock(hass, mock_ttlock_connection, source=source)
    mock_ttlock_connection.async_unlock.assert_not_awaited()
    assert not setup_integration.runtime_data.command_journal._commands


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


@pytest.mark.parametrize("source", [42, 3.14, True, [], {"label": "Controller"}])
async def test_source_label_is_a_string_not_a_coerced_object(
    hass, setup_integration, mock_ttlock_connection, source
) -> None:
    with pytest.raises(probatio.Invalid):
        await _unlock(hass, mock_ttlock_connection, source=source)
    mock_ttlock_connection.async_unlock.assert_not_awaited()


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


async def test_action_description_advertises_a_free_text_source_label(
    hass, setup_integration
) -> None:
    from homeassistant.helpers.service import async_get_all_descriptions

    descriptions = await async_get_all_descriptions(hass)
    source = descriptions["ttlock_ble"]["unlock_with_source"]["fields"]["source"]
    assert set(source["selector"]) == {"text"}
    assert source["selector"]["text"]["multiple"] is False
    assert source["required"] is False
