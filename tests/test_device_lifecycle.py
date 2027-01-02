"""Synthetic regressions for device-registry disable and unload boundaries."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.helpers import device_registry, entity_registry
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.ttlock_ble.connection import TtlockBleConnection
from custom_components.ttlock_ble.connection_quality import TtlockBleConnectionQuality
from custom_components.ttlock_ble.const import CONF_PERMANENT_CONNECTION, DOMAIN
from custom_components.ttlock_ble.coordinator import (
    LOG_RETRY_COOLDOWN_SECONDS,
    STATE_PROBE_COOLDOWN_SECONDS,
)

from .conftest import lock_advertisement

MAC = "AA:BB:CC:DD:EE:FF"
SIBLING_MAC = "11:22:33:44:55:66"


def _connection(key):
    connection = MagicMock()
    connection.key = key
    connection.quality = TtlockBleConnectionQuality()
    connection.is_connected = True
    for method, result in {
        "async_start": None,
        "async_stop": None,
        "async_query_state": None,
        "async_get_operation_log": [],
        "async_get_device_info": None,
        "async_get_lock_time": None,
        "async_get_lock_sound": None,
        "async_get_fingerprints": None,
        "async_get_cards": None,
        "async_get_passcodes": None,
        "async_calibrate_time": True,
    }.items():
        setattr(connection, method, AsyncMock(return_value=result))
    return connection


@pytest.fixture
def lifecycle_setup(hass, enable_bluetooth, mock_cloud, sample_virtual_key):
    connections = {}
    callbacks = {}
    unsubs = {}

    def construct(_hass, key, **_kwargs):
        connection = _connection(key)
        connections.setdefault(key.lockMac, []).append(connection)
        return connection

    def register(_hass, callback, matcher, _mode):
        callbacks.setdefault(matcher["address"], []).append(callback)
        unsub = MagicMock()
        unsubs.setdefault(matcher["address"], []).append(unsub)
        return unsub

    async def setup(*, disabled=False, permanent=False, sibling=False):
        keys = [sample_virtual_key]
        if sibling:
            keys.append(
                replace(sample_virtual_key, keyId=2, lockId=43, lockMac=SIBLING_MAC)
            )
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                "username": "synthetic",
                "password": "pass",
                "keys": [key.to_dict() for key in keys],
            },
            options={CONF_PERMANENT_CONNECTION: permanent},
            unique_id="synthetic-lifecycle",
        )
        entry.add_to_hass(hass)
        registry = device_registry.async_get(hass)
        device = registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, MAC.lower())},
            disabled_by=device_registry.DeviceEntryDisabler.USER if disabled else None,
        )
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        return entry, registry, device

    with (
        patch(
            "custom_components.ttlock_ble.TtlockBleConnection", side_effect=construct
        ),
        patch(
            "custom_components.ttlock_ble.advertisement.async_register_callback",
            side_effect=register,
        ),
    ):
        yield setup, connections, callbacks, unsubs


@pytest.mark.parametrize("permanent", [False, True])
async def test_initially_disabled_lock_constructs_no_connection(
    hass, lifecycle_setup, *, permanent
) -> None:
    setup, connections, callbacks, _unsubs = lifecycle_setup
    entry, _registry, _device = await setup(
        disabled=True, permanent=permanent, sibling=True
    )

    assert MAC not in connections
    assert MAC not in entry.runtime_data.connections
    assert SIBLING_MAC in entry.runtime_data.connections
    sibling = connections[SIBLING_MAC][-1]
    assert sibling.async_start.await_count == int(permanent)
    sibling.async_query_state.assert_not_awaited()
    sibling.async_get_operation_log.assert_not_awaited()
    for callback in callbacks.get(MAC, []):
        callback(MagicMock(manufacturer_data={}), MagicMock())
    entry.runtime_data.coordinator.async_apply_advertisement(
        MAC, replace(lock_advertisement(locked=True, battery=80), has_new_records=True)
    )
    await hass.async_block_till_done()
    assert MAC not in connections
    sibling.async_query_state.assert_not_awaited()
    sibling.async_get_operation_log.assert_not_awaited()


async def test_enabled_advertisement_still_publishes_without_io(
    hass, lifecycle_setup
) -> None:
    setup, connections, _callbacks, _unsubs = lifecycle_setup
    entry, _registry, _device = await setup()
    coordinator = entry.runtime_data.coordinator
    coordinator.async_apply_advertisement(
        MAC, lock_advertisement(locked=False, battery=73)
    )
    await hass.async_block_till_done()

    assert coordinator.data[MAC]["locked"] is False
    assert coordinator.data[MAC]["battery_level"] == 73
    connections[MAC][-1].async_query_state.assert_not_awaited()
    connections[MAC][-1].async_get_operation_log.assert_not_awaited()


async def test_disable_cancels_pending_retries_and_preserves_sibling(
    hass, lifecycle_setup
) -> None:
    setup, connections, _callbacks, _unsubs = lifecycle_setup
    entry, registry, device = await setup(sibling=True)
    coordinator = entry.runtime_data.coordinator
    connection = connections[MAC][-1]
    sibling = connections[SIBLING_MAC][-1]
    with patch.object(coordinator, "_async_probe_device", new=AsyncMock()) as refresh:
        coordinator.async_apply_advertisement(
            MAC,
            replace(
                lock_advertisement(locked=True, battery=80, dormant=True),
                has_new_records=True,
            ),
        )
        await hass.async_block_till_done()
        assert MAC in coordinator._log_retries
        assert MAC in coordinator._state_probes

        registry.async_update_device(
            device.id, disabled_by=device_registry.DeviceEntryDisabler.USER
        )
        await hass.async_block_till_done()
        connection.async_stop.assert_awaited()
        assert MAC not in coordinator._log_retries
        assert MAC not in coordinator._state_probes
        connection.reset_mock()
        refresh.reset_mock()
        async_fire_time_changed(
            hass,
            dt_util.utcnow()
            + timedelta(
                seconds=max(LOG_RETRY_COOLDOWN_SECONDS, STATE_PROBE_COOLDOWN_SECONDS)
                + 1
            ),
        )
        await hass.async_block_till_done()
        connection.async_query_state.assert_not_awaited()
        connection.async_get_operation_log.assert_not_awaited()
        refresh.assert_not_awaited()

    sibling.async_stop.assert_not_awaited()
    assert entry.runtime_data.connections[SIBLING_MAC] is sibling
    entry.runtime_data.coordinator.async_apply_advertisement(
        SIBLING_MAC, lock_advertisement(locked=False, battery=65)
    )
    assert entry.runtime_data.coordinator.data[SIBLING_MAC]["locked"] is False


async def test_unload_ignores_late_advertisements(hass, lifecycle_setup) -> None:
    setup, connections, callbacks, unsubs = lifecycle_setup
    entry, _registry, _device = await setup()
    coordinator = entry.runtime_data.coordinator
    callback = callbacks[MAC][-1]
    connection = connections[MAC][-1]
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    connection.async_stop.assert_awaited()
    unsubs[MAC][-1].assert_called_once()
    connection.reset_mock()

    callback(MagicMock(manufacturer_data={}), MagicMock())
    coordinator.async_apply_advertisement(
        MAC,
        replace(
            lock_advertisement(locked=True, battery=80, dormant=True),
            has_new_records=True,
        ),
    )
    await hass.async_block_till_done()

    connection.async_query_state.assert_not_awaited()
    connection.async_get_operation_log.assert_not_awaited()
    assert not coordinator._log_retries
    assert not coordinator._state_probes


@pytest.mark.parametrize("unload", [False, True])
async def test_disable_or_unload_cancels_active_log_without_rearming(
    hass, lifecycle_setup, *, unload
) -> None:
    setup, connections, _callbacks, _unsubs = lifecycle_setup
    entry, registry, device = await setup()
    coordinator = entry.runtime_data.coordinator
    connection = connections[MAC][-1]
    reading = asyncio.Event()
    cancelled = asyncio.Event()
    release = asyncio.Event()

    async def read_log():
        reading.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return []

    connection.async_get_operation_log.side_effect = read_log
    coordinator.async_apply_advertisement(
        MAC,
        replace(lock_advertisement(locked=True, battery=80), has_new_records=True),
    )
    async with asyncio.timeout(5):
        await reading.wait()
    try:
        if unload:
            assert await hass.config_entries.async_unload(entry.entry_id)
        else:
            registry.async_update_device(
                device.id, disabled_by=device_registry.DeviceEntryDisabler.USER
            )
        async with asyncio.timeout(5):
            await cancelled.wait()
    finally:
        release.set()
        await hass.async_block_till_done()

    connection.async_stop.assert_awaited()
    assert not coordinator._log_retries
    assert not coordinator._state_probes
    connection.async_get_lock_time.assert_not_awaited()
    connection.async_get_fingerprints.assert_not_awaited()


async def test_rapid_disable_enable_resumes_after_automatic_reload(
    hass, lifecycle_setup, freezer
) -> None:
    setup, connections, _callbacks, _unsubs = lifecycle_setup
    entry, registry, device = await setup(permanent=True)
    old_connection = connections[MAC][-1]

    registry.async_update_device(
        device.id, disabled_by=device_registry.DeviceEntryDisabler.USER
    )
    await hass.async_block_till_done()
    old_connection.async_stop.assert_awaited()
    registry.async_update_device(device.id, disabled_by=None)
    await hass.async_block_till_done()
    assert connections[MAC] == [old_connection]
    freezer.tick(timedelta(seconds=29))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert connections[MAC] == [old_connection]
    freezer.tick(timedelta(seconds=2))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()

    assert registry.async_get(device.id).disabled_by is None
    assert MAC in entry.runtime_data.connections
    new_connection = connections[MAC][-1]
    assert new_connection is not old_connection
    old_connection.async_stop.assert_awaited()
    new_connection.async_start.assert_awaited()
    entry.runtime_data.coordinator.async_apply_advertisement(
        MAC, lock_advertisement(locked=False, battery=62)
    )
    assert entry.runtime_data.coordinator.data[MAC]["locked"] is False


async def test_initially_disabled_device_reenables_without_registered_entities(
    hass, lifecycle_setup
) -> None:
    setup, connections, _callbacks, _unsubs = lifecycle_setup
    entry, registry, device = await setup(disabled=True, sibling=True)
    entities = entity_registry.async_entries_for_device(
        entity_registry.async_get(hass), device.id
    )
    assert not entities
    assert MAC not in connections

    registry.async_update_device(device.id, disabled_by=None)
    await hass.async_block_till_done()

    assert len(connections[MAC]) == 1
    assert MAC in entry.runtime_data.connections
    assert SIBLING_MAC in entry.runtime_data.connections
    entry.runtime_data.coordinator.async_apply_advertisement(
        MAC, lock_advertisement(locked=False, battery=62)
    )
    assert entry.runtime_data.coordinator.data[MAC]["locked"] is False


@pytest.mark.parametrize("unload", [False, True])
async def test_disable_or_unload_cancels_active_state_probe(
    hass, lifecycle_setup, *, unload
) -> None:
    setup, connections, _callbacks, _unsubs = lifecycle_setup
    entry, registry, device = await setup(sibling=True)
    coordinator = entry.runtime_data.coordinator
    connection = connections[MAC][-1]
    sibling = connections[SIBLING_MAC][-1]
    reading = asyncio.Event()
    cancelled = asyncio.Event()
    release = asyncio.Event()

    async def query_state():
        reading.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    connection.async_query_state.side_effect = query_state
    coordinator.async_apply_advertisement(
        MAC, lock_advertisement(locked=True, battery=80, dormant=True)
    )
    async with asyncio.timeout(5):
        await reading.wait()
    try:
        sibling.async_query_state.assert_not_awaited()
        if unload:
            assert await hass.config_entries.async_unload(entry.entry_id)
        else:
            registry.async_update_device(
                device.id, disabled_by=device_registry.DeviceEntryDisabler.USER
            )
        async with asyncio.timeout(5):
            await cancelled.wait()
    finally:
        release.set()
        await hass.async_block_till_done()

    connection.async_stop.assert_awaited()
    assert not coordinator._state_probes
    assert not coordinator._log_retries
    connection.async_get_device_info.assert_not_awaited()
    if not unload:
        sibling.async_stop.assert_not_awaited()
        coordinator.async_apply_advertisement(
            SIBLING_MAC, lock_advertisement(locked=False, battery=65)
        )
        assert coordinator.data[SIBLING_MAC]["locked"] is False


@pytest.mark.parametrize("connected", [False, True])
async def test_work_allowed_blocks_real_transport_before_lifecycle_event(
    hass, sample_virtual_key, mock_ble_resolver, mock_ttlock_client, *, connected
) -> None:
    allowed = MagicMock(return_value=True)
    connection = TtlockBleConnection(hass, sample_virtual_key, work_allowed=allowed)
    if connected:
        connection._client = mock_ttlock_client
    await connection._lock.acquire()
    query = hass.async_create_task(connection.async_query_state())
    try:
        await asyncio.sleep(0)
        allowed.return_value = False
    finally:
        connection._lock.release()
    assert await query is None
    assert await connection.async_get_operation_log() == []
    assert await connection.async_get_device_info() is None
    await connection.async_start()

    assert connection._task is None
    mock_ble_resolver.assert_not_called()
    mock_ttlock_client.connect.assert_not_awaited()
    mock_ttlock_client.query_state.assert_not_awaited()
    mock_ttlock_client.get_operation_log.assert_not_awaited()
    mock_ttlock_client.get_device_info.assert_not_awaited()
    await connection.async_stop()


async def test_stop_blocks_transport_already_queued_on_connection_lock(
    hass, sample_virtual_key, mock_ble_resolver, mock_ttlock_client
) -> None:
    connection = TtlockBleConnection(hass, sample_virtual_key)
    await connection._lock.acquire()
    query = hass.async_create_task(connection.async_query_state())
    stop = None
    try:
        await asyncio.sleep(0)
        stop = hass.async_create_task(connection.async_stop())
        await asyncio.sleep(0)
    finally:
        connection._lock.release()
        if stop is not None:
            await stop
    assert await query is None
    mock_ble_resolver.assert_not_called()
    mock_ttlock_client.connect.assert_not_awaited()
    mock_ttlock_client.query_state.assert_not_awaited()


async def test_enable_during_store_load_is_included_in_setup(
    hass, lifecycle_setup
) -> None:
    from custom_components.ttlock_ble import async_get_record_store

    setup, connections, _callbacks, _unsubs = lifecycle_setup

    async def load_store(hass_arg):
        registry = device_registry.async_get(hass_arg)
        entry = hass.config_entries.async_entries(DOMAIN)[0]
        device = registry.async_get_device_by_identifier(
            (DOMAIN, MAC.lower()), entry.entry_id
        )
        assert device is not None
        registry.async_update_device(device.id, disabled_by=None)
        return await async_get_record_store(hass_arg)

    with patch(
        "custom_components.ttlock_ble.async_get_record_store", side_effect=load_store
    ):
        entry, _registry, _device = await setup(disabled=True)

    assert len(connections[MAC]) == 1
    assert MAC in entry.runtime_data.connections


async def test_repeated_shutdown_preserves_cancelled_connect_cleanup(
    hass, sample_virtual_key, mock_ble_resolver, mock_ttlock_client
) -> None:
    connecting = asyncio.Event()
    disconnecting = asyncio.Event()
    release = asyncio.Event()

    async def connect():
        connecting.set()
        await asyncio.Event().wait()

    async def disconnect():
        disconnecting.set()
        await release.wait()

    mock_ttlock_client.connect.side_effect = connect
    mock_ttlock_client.disconnect.side_effect = disconnect
    connection = TtlockBleConnection(hass, sample_virtual_key)
    await connection.async_start()
    async with asyncio.timeout(5):
        await connecting.wait()
    connection.async_inhibit()
    async with asyncio.timeout(5):
        await disconnecting.wait()
    connection.async_inhibit()
    stop = hass.async_create_task(connection.async_stop())
    try:
        await asyncio.sleep(0)
        assert not stop.done()
        assert connection._task.cancelling() == 1
    finally:
        release.set()
        await stop
    mock_ttlock_client.disconnect.assert_awaited_once()
