"""Regression coverage for acknowledged records through the HA service path."""

from __future__ import annotations

import datetime as dt

import pytest
from homeassistant.core import Context
from homeassistant.helpers.dispatcher import async_dispatcher_send
from ttlock_ble import LockCommandResult, LogEntry, LogOperate

from custom_components.ttlock_ble.connection import log_signal

STAMP = dt.datetime(2026, 10, 28, 10, 0)  # noqa: DTZ001 — lock RTC is naive


async def _command(hass, user, connection, action, result):
    user.name = "Alice"
    getattr(connection, f"async_{action}").return_value = result
    entity_id = hass.states.async_all("lock")[0].entity_id
    await hass.services.async_call(
        "lock",
        action,
        {"entity_id": entity_id},
        blocking=True,
        context=Context(user_id=user.id),
    )


async def _record(
    hass, mac, action, *, uid=42, record_id=7, stamped_at=STAMP, record_number=100
):
    async_dispatcher_send(
        hass,
        log_signal(mac),
        LogEntry(
            record_number=record_number,
            record_type=LogOperate.MOBILE_UNLOCK
            if action == "unlock"
            else LogOperate.OPERATE_BLE_LOCK,
            operate_date=stamped_at,
            lock_battery=80,
            uid=uid,
            record_id=record_id,
        ),
    )
    await hass.async_block_till_done()
    return hass.states.async_all("event")[0].attributes


@pytest.mark.parametrize("action", ["lock", "unlock"])
@pytest.mark.parametrize(
    "stamped_at", [None, STAMP - dt.timedelta(days=30), STAMP + dt.timedelta(days=30)]
)
async def test_acknowledged_identity_names_events_and_sensor_without_time_matching(
    hass,
    setup_integration,
    sample_virtual_key,
    hass_admin_user,
    mock_ttlock_connection,
    action,
    stamped_at,
):
    await _command(
        hass,
        hass_admin_user,
        mock_ttlock_connection,
        action,
        LockCommandResult(uid=42, record_id=7, lock_time=STAMP),
    )
    attributes = await _record(
        hass, sample_virtual_key.lockMac, action, stamped_at=stamped_at
    )
    assert attributes["credential_name"] == "Alice (via Home Assistant)"
    if action == "unlock":
        assert (
            hass.states.get("sensor.front_door_last_unlocked_by").state
            == "Alice (via Home Assistant)"
        )
    getattr(mock_ttlock_connection, f"async_{action}").assert_awaited_once()


@pytest.mark.parametrize(
    ("uid", "record_id"), [(42, 8), (43, 7), (None, 7), (42, None)]
)
async def test_another_app_record_at_the_exact_same_time_is_not_named_after_ha(
    hass,
    setup_integration,
    sample_virtual_key,
    hass_admin_user,
    mock_ttlock_connection,
    uid,
    record_id,
):
    await _command(
        hass,
        hass_admin_user,
        mock_ttlock_connection,
        "unlock",
        LockCommandResult(uid=42, record_id=7, lock_time=STAMP),
    )
    attributes = await _record(
        hass, sample_virtual_key.lockMac, "unlock", uid=uid, record_id=record_id
    )
    assert "credential_name" not in attributes
    assert hass.states.get("sensor.front_door_last_unlocked_by").state == "unknown"


async def test_failed_command_does_not_name_a_later_app_record(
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
        await _command(
            hass,
            hass_admin_user,
            mock_ttlock_connection,
            "unlock",
            LockCommandResult(uid=42, record_id=7),
        )
    attributes = await _record(hass, sample_virtual_key.lockMac, "unlock")
    assert "credential_name" not in attributes
    assert hass.states.get("sensor.front_door_last_unlocked_by").state == "unknown"
