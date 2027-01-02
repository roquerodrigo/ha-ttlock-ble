from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import HomeAssistantError
from ttlock_ble import LockState, TTLockError


async def test_periodic_read_updates_bolt_without_notification(
    hass,
    setup_integration,
    sample_virtual_key,
) -> None:
    from homeassistant.helpers.dispatcher import async_dispatcher_send

    from custom_components.ttlock_ble.connection import state_signal

    state = hass.states.async_all("lock")[0]
    for raw_state, expected in [
        (LockState.UNLOCKED, "unlocked"),
        (LockState.LOCKED, "locked"),
    ]:
        async_dispatcher_send(
            hass,
            state_signal(sample_virtual_key.lockMac),
            raw_state,
            time.monotonic(),
        )
        await hass.async_block_till_done()
        assert hass.states.get(state.entity_id).state == expected


async def test_periodic_read_rejects_older_observation(
    hass,
    setup_integration,
    sample_virtual_key,
) -> None:
    from homeassistant.helpers.dispatcher import async_dispatcher_send

    from custom_components.ttlock_ble.connection import state_signal

    state = hass.states.async_all("lock")[0]
    observed_at = time.monotonic()
    async_dispatcher_send(
        hass,
        state_signal(sample_virtual_key.lockMac),
        LockState.UNLOCKED,
        observed_at,
    )
    await hass.async_block_till_done()
    async_dispatcher_send(
        hass,
        state_signal(sample_virtual_key.lockMac),
        LockState.LOCKED,
        observed_at - 1,
    )
    await hass.async_block_till_done()
    assert hass.states.get(state.entity_id).state == "unlocked"


async def test_periodic_read_does_not_complete_pending_command(
    hass,
    setup_integration,
    sample_virtual_key,
    mock_ttlock_connection,
    real_settle_window,
) -> None:
    from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
    from homeassistant.components.lock import SERVICE_UNLOCK
    from homeassistant.helpers.dispatcher import async_dispatcher_send

    from custom_components.ttlock_ble.connection import state_signal

    mock_ttlock_connection.async_query_state.return_value = None
    state = hass.states.async_all("lock")[0]
    await hass.services.async_call(
        LOCK_DOMAIN,
        SERVICE_UNLOCK,
        {"entity_id": state.entity_id},
        blocking=True,
    )
    for raw_state in [LockState.LOCKED, LockState.UNLOCKED, LockState.LOCKED]:
        async_dispatcher_send(
            hass,
            state_signal(sample_virtual_key.lockMac),
            raw_state,
            time.monotonic(),
        )
        await hass.async_block_till_done()
        assert hass.states.get(state.entity_id).state == "unlocking"


async def test_lock_entity_created_for_each_key(hass, setup_integration) -> None:
    assert len(hass.states.async_all("lock")) == 1


async def test_lock_state_locked(hass, setup_integration) -> None:
    # default mock_ttlock_connection returns (0, 80) -> locked
    states = hass.states.async_all("lock")
    assert states[0].state == "locked"


async def test_lock_state_unlocked(
    hass,
    sample_virtual_key,
    sample_stored_key,
    enable_bluetooth,
    mock_cloud,
    mock_ttlock_connection,
) -> None:
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.ttlock_ble.const import DOMAIN

    from .conftest import lock_advertisement

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            "username": "u",
            "password": "p",
            "keys": [sample_stored_key],
        },
        unique_id="u",
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entry.runtime_data.coordinator.async_apply_advertisement(
        sample_stored_key["lockMac"],
        lock_advertisement(locked=False, battery=80),
    )
    await hass.async_block_till_done()
    states = hass.states.async_all("lock")
    assert states[0].state == "unlocked"


async def test_async_lock_calls_connection(
    hass,
    setup_integration,
    mock_ttlock_connection,
) -> None:
    from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
    from homeassistant.components.lock import SERVICE_LOCK

    state = hass.states.async_all("lock")[0]
    await hass.services.async_call(
        LOCK_DOMAIN,
        SERVICE_LOCK,
        {"entity_id": state.entity_id},
        blocking=True,
    )
    mock_ttlock_connection.async_lock.assert_awaited_once()


async def test_async_unlock_calls_connection(
    hass,
    setup_integration,
    mock_ttlock_connection,
) -> None:
    from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
    from homeassistant.components.lock import SERVICE_UNLOCK

    state = hass.states.async_all("lock")[0]
    await hass.services.async_call(
        LOCK_DOMAIN,
        SERVICE_UNLOCK,
        {"entity_id": state.entity_id},
        blocking=True,
    )
    mock_ttlock_connection.async_unlock.assert_awaited_once()


async def test_update_entity_forces_a_bolt_re_read(
    hass,
    setup_integration,
    mock_ttlock_connection,
) -> None:
    """`homeassistant.update_entity` re-reads the bolt over BLE.

    A dormant lock's advertisements carry no bolt position, so without
    this the entity can sit on a stale reading with no recheck lever.
    """
    from homeassistant.setup import async_setup_component

    assert await async_setup_component(hass, "homeassistant", {})
    state = hass.states.async_all("lock")[0]
    mock_ttlock_connection.async_query_state.reset_mock()
    await hass.services.async_call(
        "homeassistant",
        "update_entity",
        {"entity_id": state.entity_id},
        blocking=True,
    )
    mock_ttlock_connection.async_query_state.assert_awaited()


async def test_command_returns_before_the_refresh_that_follows_it(
    hass,
    setup_integration,
    mock_ttlock_connection,
) -> None:
    """The service call ends once the lock confirms, not once it was re-read."""
    from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
    from homeassistant.components.lock import SERVICE_UNLOCK

    refresh_started = asyncio.Event()
    refresh_released = asyncio.Event()

    async def blocking_query() -> None:
        refresh_started.set()
        await refresh_released.wait()

    mock_ttlock_connection.async_query_state = AsyncMock(side_effect=blocking_query)
    state = hass.states.async_all("lock")[0]
    # Released in `finally`: a refresh left blocked would hang the teardown
    # behind whatever failed here.
    try:
        async with asyncio.timeout(5):
            await hass.services.async_call(
                LOCK_DOMAIN,
                SERVICE_UNLOCK,
                {"entity_id": state.entity_id},
                blocking=True,
            )
            await refresh_started.wait()
        mock_ttlock_connection.async_unlock.assert_awaited_once()
    finally:
        refresh_released.set()
        await hass.async_block_till_done()


async def test_async_lock_wraps_ttlock_error(
    hass,
    setup_integration,
    mock_ttlock_connection,
) -> None:
    from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
    from homeassistant.components.lock import SERVICE_LOCK

    mock_ttlock_connection.async_lock = AsyncMock(side_effect=TTLockError("offline"))
    state = hass.states.async_all("lock")[0]
    with pytest.raises(HomeAssistantError, match="Failed to lock"):
        await hass.services.async_call(
            LOCK_DOMAIN,
            SERVICE_LOCK,
            {"entity_id": state.entity_id},
            blocking=True,
        )


async def test_async_unlock_wraps_ttlock_error(
    hass,
    setup_integration,
    mock_ttlock_connection,
) -> None:
    from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
    from homeassistant.components.lock import SERVICE_UNLOCK

    mock_ttlock_connection.async_unlock = AsyncMock(
        side_effect=TTLockError("ble timeout")
    )
    state = hass.states.async_all("lock")[0]
    with pytest.raises(HomeAssistantError, match="Failed to unlock"):
        await hass.services.async_call(
            LOCK_DOMAIN,
            SERVICE_UNLOCK,
            {"entity_id": state.entity_id},
            blocking=True,
        )


async def test_async_unlock_sets_optimistic_state(
    hass,
    setup_integration,
    mock_ttlock_connection,
) -> None:
    """After a successful unlock, the UI flips to `unlocked` without a refresh."""
    from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
    from homeassistant.components.lock import SERVICE_UNLOCK

    initial = hass.states.async_all("lock")[0]
    assert initial.state == "locked"
    # The post-command refresh finds the lock out of range.
    mock_ttlock_connection.async_query_state = AsyncMock(return_value=None)
    await hass.services.async_call(
        LOCK_DOMAIN,
        SERVICE_UNLOCK,
        {"entity_id": initial.entity_id},
        blocking=True,
    )
    await hass.async_block_till_done()
    after = hass.states.get(initial.entity_id)
    assert after is not None
    assert after.state == "unlocked"


async def test_async_lock_sets_optimistic_state(
    hass,
    sample_virtual_key,
    sample_stored_key,
    enable_bluetooth,
    mock_cloud,
    mock_ttlock_connection,
) -> None:
    """After a successful lock command the entity reports `locked`."""
    from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
    from homeassistant.components.lock import SERVICE_LOCK
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.ttlock_ble.const import DOMAIN

    from .conftest import lock_advertisement

    # Start from an advertisement reporting "unlocked", then issue lock and check.
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"username": "u", "password": "p", "keys": [sample_stored_key]},
        unique_id="u",
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entry.runtime_data.coordinator.async_apply_advertisement(
        sample_stored_key["lockMac"],
        lock_advertisement(locked=False, battery=80),
    )
    await hass.async_block_till_done()
    state = hass.states.async_all("lock")[0]
    assert state.state == "unlocked"
    # The post-command refresh finds the lock out of range.
    mock_ttlock_connection.async_query_state = AsyncMock(return_value=None)
    await hass.services.async_call(
        LOCK_DOMAIN,
        SERVICE_LOCK,
        {"entity_id": state.entity_id},
        blocking=True,
    )
    await hass.async_block_till_done()
    after = hass.states.get(state.entity_id)
    assert after is not None
    assert after.state == "locked"


async def test_settle_window_suppresses_blink(
    hass,
    setup_integration,
    mock_ttlock_connection,
    real_settle_window,
    sample_virtual_key,
) -> None:
    """Queries fired by the bolt's motion pushes cannot flip the UI mid-travel.

    The lock answers `query_state` with the old position until the bolt
    stops, and sends several motion pushes (no decoded state) meanwhile.
    """
    from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
    from homeassistant.components.lock import SERVICE_UNLOCK
    from homeassistant.helpers.dispatcher import async_dispatcher_send
    from ttlock_ble import LockEvent

    from custom_components.ttlock_ble.connection import event_signal

    mock_ttlock_connection.async_query_state = AsyncMock(return_value=(0, 80))
    state = hass.states.async_all("lock")[0]
    assert state.state == "locked"
    await hass.services.async_call(
        LOCK_DOMAIN,
        SERVICE_UNLOCK,
        {"entity_id": state.entity_id},
        blocking=True,
    )
    for _ in range(3):
        async_dispatcher_send(
            hass,
            event_signal(sample_virtual_key.lockMac),
            LockEvent(cmd_echo=0x8A, status=1, data=b""),
        )
        await hass.async_block_till_done()
        # Still travelling: neither the stale "locked" nor a settled state.
        assert hass.states.get(state.entity_id).state == "unlocking"
    mock_ttlock_connection.async_query_state.assert_awaited()
    # The lock reports the bolt has stopped.
    async_dispatcher_send(
        hass,
        event_signal(sample_virtual_key.lockMac),
        LockEvent.from_payload(0x14, 1, bytes([0x2C, 0x01, 0x02])),
    )
    await hass.async_block_till_done()
    assert hass.states.get(state.entity_id).state == "unlocked"


async def test_lock_event_triggers_state_refresh(
    hass,
    setup_integration,
    mock_ttlock_connection,
    sample_virtual_key,
) -> None:
    """A push event on the dispatcher signal forces a state re-query."""
    from homeassistant.helpers.dispatcher import async_dispatcher_send
    from ttlock_ble import LockEvent

    from custom_components.ttlock_ble.connection import event_signal

    state = hass.states.async_all("lock")[0]
    assert state.state == "locked"
    # Pretend the lock just got unlocked by a keypad press.
    mock_ttlock_connection.async_query_state = AsyncMock(return_value=(1, 80))
    async_dispatcher_send(
        hass,
        event_signal(sample_virtual_key.lockMac),
        LockEvent(cmd_echo=0x47, status=1, data=b""),
    )
    await hass.async_block_till_done()
    assert hass.states.get(state.entity_id).state == "unlocked"
    mock_ttlock_connection.async_query_state.assert_awaited()


async def test_lock_event_with_decoded_state_skips_query(
    hass,
    setup_integration,
    mock_ttlock_connection,
    sample_virtual_key,
) -> None:
    """A push event carrying `lock_state` updates the UI without re-querying."""
    from homeassistant.helpers.dispatcher import async_dispatcher_send
    from ttlock_ble import LockEvent

    from custom_components.ttlock_ble.connection import event_signal

    state = hass.states.async_all("lock")[0]
    assert state.state == "locked"
    mock_ttlock_connection.async_query_state = AsyncMock(
        side_effect=AssertionError("must not be called when lock_state is decoded")
    )
    async_dispatcher_send(
        hass,
        event_signal(sample_virtual_key.lockMac),
        LockEvent.from_payload(0x14, 1, bytes([0x2C, 0x01, 0x02])),
    )
    await hass.async_block_till_done()
    assert hass.states.get(state.entity_id).state == "unlocked"
    mock_ttlock_connection.async_query_state.assert_not_awaited()


async def test_completion_push_ends_the_settle_window_whatever_it_says(
    hass,
    setup_integration,
    mock_ttlock_connection,
    real_settle_window,
    sample_virtual_key,
) -> None:
    """The lock's own state push is authoritative, so a jammed bolt shows up."""
    from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
    from homeassistant.components.lock import SERVICE_UNLOCK
    from homeassistant.helpers.dispatcher import async_dispatcher_send
    from ttlock_ble import LockEvent

    from custom_components.ttlock_ble.connection import event_signal

    mock_ttlock_connection.async_query_state = AsyncMock(return_value=None)
    state = hass.states.async_all("lock")[0]
    assert state.state == "locked"
    await hass.services.async_call(
        LOCK_DOMAIN,
        SERVICE_UNLOCK,
        {"entity_id": state.entity_id},
        blocking=True,
    )
    assert hass.states.get(state.entity_id).state == "unlocking"
    # The bolt stopped without reaching the commanded position.
    async_dispatcher_send(
        hass,
        event_signal(sample_virtual_key.lockMac),
        LockEvent.from_payload(0x14, 1, bytes([0x2C, 0x00, 0x02])),
    )
    await hass.async_block_till_done()
    assert hass.states.get(state.entity_id).state == "locked"


async def test_settle_timeout_resyncs_when_no_completion_push_arrives(
    hass,
    setup_integration,
    mock_ttlock_connection,
    real_settle_window,
) -> None:
    """Without the push the entity waits `COMMAND_SETTLE_SECONDS`, then re-reads."""
    from datetime import timedelta

    from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
    from homeassistant.components.lock import SERVICE_UNLOCK
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant.common import async_fire_time_changed

    mock_ttlock_connection.async_query_state = AsyncMock(return_value=None)
    state = hass.states.async_all("lock")[0]
    await hass.services.async_call(
        LOCK_DOMAIN,
        SERVICE_UNLOCK,
        {"entity_id": state.entity_id},
        blocking=True,
    )
    # Let the post-command refresh finish before the resync is counted.
    await hass.async_block_till_done()
    assert hass.states.get(state.entity_id).state == "unlocking"
    # The bolt did not move: the resync reads the real position.
    mock_ttlock_connection.async_query_state = AsyncMock(return_value=(0, 80))
    async_fire_time_changed(
        hass, dt_util.utcnow() + timedelta(seconds=real_settle_window + 1)
    )
    await hass.async_block_till_done()
    mock_ttlock_connection.async_query_state.assert_awaited_once()
    assert hass.states.get(state.entity_id).state == "locked"


async def test_settle_timeout_keeps_the_commanded_state_when_the_resync_fails(
    hass,
    setup_integration,
    mock_ttlock_connection,
    real_settle_window,
) -> None:
    from datetime import timedelta

    from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
    from homeassistant.components.lock import SERVICE_UNLOCK
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant.common import async_fire_time_changed

    mock_ttlock_connection.async_query_state = AsyncMock(return_value=None)
    state = hass.states.async_all("lock")[0]
    await hass.services.async_call(
        LOCK_DOMAIN,
        SERVICE_UNLOCK,
        {"entity_id": state.entity_id},
        blocking=True,
    )
    async_fire_time_changed(
        hass, dt_util.utcnow() + timedelta(seconds=real_settle_window + 1)
    )
    await hass.async_block_till_done()
    assert hass.states.get(state.entity_id).state == "unlocked"


async def test_a_new_command_replaces_the_pending_settle_timer(
    hass,
    setup_integration,
    mock_ttlock_connection,
    real_settle_window,
    sample_virtual_key,
) -> None:
    """Two commands in a row leave one window, and the second one's state wins."""
    from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
    from homeassistant.components.lock import SERVICE_LOCK, SERVICE_UNLOCK
    from homeassistant.helpers.dispatcher import async_dispatcher_send
    from ttlock_ble import LockEvent

    from custom_components.ttlock_ble.connection import event_signal

    mock_ttlock_connection.async_query_state = AsyncMock(return_value=None)
    state = hass.states.async_all("lock")[0]
    for service in (SERVICE_UNLOCK, SERVICE_LOCK):
        await hass.services.async_call(
            LOCK_DOMAIN,
            service,
            {"entity_id": state.entity_id},
            blocking=True,
        )
    assert hass.states.get(state.entity_id).state == "locking"
    async_dispatcher_send(
        hass,
        event_signal(sample_virtual_key.lockMac),
        LockEvent.from_payload(0x14, 1, bytes([0x2C, 0x00, 0x02])),
    )
    await hass.async_block_till_done()
    assert hass.states.get(state.entity_id).state == "locked"


async def test_stale_reading_is_ignored_after_the_window_closes(
    hass,
    setup_integration,
    mock_ttlock_connection,
    sample_virtual_key,
) -> None:
    """A reading taken before the command returned never beats the command."""
    from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
    from homeassistant.components.lock import SERVICE_UNLOCK
    from homeassistant.helpers.dispatcher import async_dispatcher_send
    from ttlock_ble import LockEvent

    from custom_components.ttlock_ble.connection import event_signal

    mock_ttlock_connection.async_query_state = AsyncMock(return_value=None)
    state = hass.states.async_all("lock")[0]
    coordinator = hass.config_entries.async_entries("ttlock_ble")[
        0
    ].runtime_data.coordinator
    mac = sample_virtual_key.lockMac
    await hass.services.async_call(
        LOCK_DOMAIN,
        SERVICE_UNLOCK,
        {"entity_id": state.entity_id},
        blocking=True,
    )
    async_dispatcher_send(
        hass,
        event_signal(mac),
        LockEvent.from_payload(0x14, 1, bytes([0x2C, 0x01, 0x02])),
    )
    await hass.async_block_till_done()
    await asyncio.sleep(0.01)  # the window (patched to 1 ms) is long closed
    assert hass.states.get(state.entity_id).state == "unlocked"
    # A slow poll finally publishes what it read before the bolt moved.
    coordinator.async_set_updated_data(
        {mac: {"locked": True, "battery_level": 80, "observed_at": 0.0}}
    )
    await hass.async_block_till_done()
    assert hass.states.get(state.entity_id).state == "unlocked"


async def test_a_reading_is_adopted_once(
    hass,
    setup_integration,
    mock_ttlock_connection,
    sample_virtual_key,
) -> None:
    """Redelivering an old snapshot must not undo a newer state."""
    import time

    from homeassistant.helpers.dispatcher import async_dispatcher_send
    from ttlock_ble import LockEvent

    from custom_components.ttlock_ble.connection import event_signal

    state = hass.states.async_all("lock")[0]
    coordinator = hass.config_entries.async_entries("ttlock_ble")[
        0
    ].runtime_data.coordinator
    mac = sample_virtual_key.lockMac
    coordinator.async_set_updated_data(
        {mac: {"locked": True, "battery_level": 80, "observed_at": time.monotonic()}}
    )
    await hass.async_block_till_done()
    assert hass.states.get(state.entity_id).state == "locked"
    # The thumb-turn is operated; the lock pushes its new state.
    async_dispatcher_send(
        hass,
        event_signal(mac),
        LockEvent.from_payload(0x14, 1, bytes([0x2C, 0x01, 0x02])),
    )
    await hass.async_block_till_done()
    assert hass.states.get(state.entity_id).state == "unlocked"
    # Something unrelated to the bolt notifies the coordinator's listeners.
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    assert hass.states.get(state.entity_id).state == "unlocked"


async def test_a_fresh_reading_after_the_command_is_adopted(
    hass,
    setup_integration,
    mock_ttlock_connection,
    real_settle_window,
    sample_virtual_key,
) -> None:
    """The guard against stale readings must not hide a real manual turn."""
    import time

    from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
    from homeassistant.components.lock import SERVICE_UNLOCK
    from homeassistant.helpers.dispatcher import async_dispatcher_send
    from ttlock_ble import LockEvent

    from custom_components.ttlock_ble.connection import event_signal

    mock_ttlock_connection.async_query_state = AsyncMock(return_value=None)
    state = hass.states.async_all("lock")[0]
    coordinator = hass.config_entries.async_entries("ttlock_ble")[
        0
    ].runtime_data.coordinator
    mac = sample_virtual_key.lockMac
    await hass.services.async_call(
        LOCK_DOMAIN,
        SERVICE_UNLOCK,
        {"entity_id": state.entity_id},
        blocking=True,
    )
    async_dispatcher_send(
        hass,
        event_signal(mac),
        LockEvent.from_payload(0x14, 1, bytes([0x2C, 0x01, 0x02])),
    )
    await hass.async_block_till_done()
    # Someone turns the thumb-turn later; the advertisement says locked.
    coordinator.async_set_updated_data(
        {
            mac: {
                "locked": True,
                "battery_level": 80,
                "observed_at": time.monotonic() + 1,
            }
        }
    )
    await hass.async_block_till_done()
    assert hass.states.get(state.entity_id).state == "locked"


async def test_unlock_reports_unlocking_while_in_flight(
    hass,
    setup_integration,
    mock_ttlock_connection,
) -> None:
    """The entity sits on `unlocking` for as long as the BLE command runs."""
    import asyncio

    from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
    from homeassistant.components.lock import SERVICE_UNLOCK

    started = asyncio.Event()
    released = asyncio.Event()

    async def blocking_unlock() -> None:
        started.set()
        await released.wait()

    mock_ttlock_connection.async_unlock = AsyncMock(side_effect=blocking_unlock)
    state = hass.states.async_all("lock")[0]
    assert state.state == "locked"
    # The post-command refresh finds the lock out of range.
    mock_ttlock_connection.async_query_state = AsyncMock(return_value=None)
    call = hass.async_create_task(
        hass.services.async_call(
            LOCK_DOMAIN,
            SERVICE_UNLOCK,
            {"entity_id": state.entity_id},
            blocking=True,
        )
    )
    async with asyncio.timeout(5):
        await started.wait()
    assert hass.states.get(state.entity_id).state == "unlocking"
    released.set()
    await call
    await hass.async_block_till_done()
    assert hass.states.get(state.entity_id).state == "unlocked"


async def test_lock_reports_locking_while_in_flight(
    hass,
    setup_integration,
    mock_ttlock_connection,
) -> None:
    """The entity sits on `locking` for as long as the BLE command runs."""
    import asyncio

    from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
    from homeassistant.components.lock import SERVICE_LOCK

    started = asyncio.Event()
    released = asyncio.Event()

    async def blocking_lock() -> None:
        started.set()
        await released.wait()

    mock_ttlock_connection.async_lock = AsyncMock(side_effect=blocking_lock)
    # The post-command refresh finds the lock out of range.
    mock_ttlock_connection.async_query_state = AsyncMock(return_value=None)
    state = hass.states.async_all("lock")[0]
    call = hass.async_create_task(
        hass.services.async_call(
            LOCK_DOMAIN,
            SERVICE_LOCK,
            {"entity_id": state.entity_id},
            blocking=True,
        )
    )
    async with asyncio.timeout(5):
        await started.wait()
    assert hass.states.get(state.entity_id).state == "locking"
    released.set()
    await call
    await hass.async_block_till_done()
    assert hass.states.get(state.entity_id).state == "locked"


async def test_failed_command_clears_transitional_state(
    hass,
    setup_integration,
    mock_ttlock_connection,
) -> None:
    """A rejected command drops `unlocking` instead of stranding the UI on it."""
    from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
    from homeassistant.components.lock import SERVICE_UNLOCK

    mock_ttlock_connection.async_unlock = AsyncMock(side_effect=TTLockError("offline"))
    state = hass.states.async_all("lock")[0]
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            LOCK_DOMAIN,
            SERVICE_UNLOCK,
            {"entity_id": state.entity_id},
            blocking=True,
        )
    await hass.async_block_till_done()
    assert hass.states.get(state.entity_id).state == "locked"


async def test_successful_command_reads_the_operation_log(
    hass,
    setup_integration,
    mock_ttlock_connection,
) -> None:
    """The record the lock writes for our own command has to be picked up."""
    from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
    from homeassistant.components.lock import SERVICE_UNLOCK

    # The coordinator's own poll reads the log too, so silence that leg —
    # otherwise this passes even with the post-command fetch deleted.
    mock_ttlock_connection.async_query_state = AsyncMock(return_value=None)
    mock_ttlock_connection.async_get_operation_log.reset_mock()
    state = hass.states.async_all("lock")[0]
    await hass.services.async_call(
        LOCK_DOMAIN, SERVICE_UNLOCK, {"entity_id": state.entity_id}, blocking=True
    )
    await hass.async_block_till_done()
    mock_ttlock_connection.async_get_operation_log.assert_awaited()


async def test_failed_command_does_not_read_the_operation_log(
    hass,
    setup_integration,
    mock_ttlock_connection,
) -> None:
    """Nothing was executed, so there is no new record to go looking for."""
    from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
    from homeassistant.components.lock import SERVICE_UNLOCK

    mock_ttlock_connection.async_unlock = AsyncMock(side_effect=TTLockError("offline"))
    mock_ttlock_connection.async_query_state = AsyncMock(return_value=None)
    mock_ttlock_connection.async_get_operation_log.reset_mock()
    state = hass.states.async_all("lock")[0]
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            LOCK_DOMAIN, SERVICE_UNLOCK, {"entity_id": state.entity_id}, blocking=True
        )
    await hass.async_block_till_done()
    mock_ttlock_connection.async_get_operation_log.assert_not_awaited()


async def test_concurrent_commands_do_not_erase_each_others_state(
    hass,
    setup_integration,
    mock_ttlock_connection,
) -> None:
    """A second command cannot publish a settled state while the first still runs."""
    import asyncio

    from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
    from homeassistant.components.lock import SERVICE_LOCK, SERVICE_UNLOCK

    unlock_started = asyncio.Event()
    release_unlock = asyncio.Event()

    async def blocking_unlock() -> None:
        unlock_started.set()
        await release_unlock.wait()

    mock_ttlock_connection.async_unlock = AsyncMock(side_effect=blocking_unlock)
    mock_ttlock_connection.async_query_state = AsyncMock(return_value=None)
    state = hass.states.async_all("lock")[0]
    unlock_call = hass.async_create_task(
        hass.services.async_call(
            LOCK_DOMAIN, SERVICE_UNLOCK, {"entity_id": state.entity_id}, blocking=True
        )
    )
    async with asyncio.timeout(5):
        await unlock_started.wait()
    lock_call = hass.async_create_task(
        hass.services.async_call(
            LOCK_DOMAIN, SERVICE_LOCK, {"entity_id": state.entity_id}, blocking=True
        )
    )
    await asyncio.sleep(0)
    # The lock command must be queued behind the running unlock, not resolve
    # ahead of it and publish "locked" while the bolt is still moving.
    assert hass.states.get(state.entity_id).state == "unlocking"
    release_unlock.set()
    await unlock_call
    await lock_call
    await hass.async_block_till_done()
    assert hass.states.get(state.entity_id).state == "locked"
    mock_ttlock_connection.async_lock.assert_awaited_once()


async def test_cancelled_command_clears_transitional_state(
    hass,
    setup_integration,
    mock_ttlock_connection,
) -> None:
    """A cancelled command must not strand the entity on `unlocking`."""
    import asyncio

    from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
    from homeassistant.components.lock import SERVICE_UNLOCK

    started = asyncio.Event()

    async def never_returns() -> None:
        started.set()
        await asyncio.Event().wait()

    mock_ttlock_connection.async_unlock = AsyncMock(side_effect=never_returns)
    state = hass.states.async_all("lock")[0]
    call = hass.async_create_task(
        hass.services.async_call(
            LOCK_DOMAIN,
            SERVICE_UNLOCK,
            {"entity_id": state.entity_id},
            blocking=True,
        )
    )
    async with asyncio.timeout(5):
        await started.wait()
    assert hass.states.get(state.entity_id).state == "unlocking"
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    await hass.async_block_till_done()
    assert hass.states.get(state.entity_id).state == "locked"


async def test_non_ttlock_error_clears_transitional_state(
    hass,
    setup_integration,
    mock_ttlock_connection,
) -> None:
    """A BleakError-style escape is wrapped and does not strand the entity."""
    from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
    from homeassistant.components.lock import SERVICE_UNLOCK

    mock_ttlock_connection.async_unlock = AsyncMock(
        side_effect=RuntimeError("checkUserTime FAILED: status=0x0")
    )
    state = hass.states.async_all("lock")[0]
    with pytest.raises(RuntimeError):
        await hass.services.async_call(
            LOCK_DOMAIN,
            SERVICE_UNLOCK,
            {"entity_id": state.entity_id},
            blocking=True,
        )
    await hass.async_block_till_done()
    assert hass.states.get(state.entity_id).state == "locked"


async def test_lock_never_reports_jammed_or_open(hass, setup_integration) -> None:
    """The firmware has no jam or latch signal, so those stay unreported."""
    from homeassistant.components.lock import DATA_COMPONENT

    state = hass.states.async_all("lock")[0]
    entity = hass.data[DATA_COMPONENT].get_entity(state.entity_id)
    assert entity is not None
    assert entity.is_jammed is None
    assert entity.is_open is None
    assert entity.is_opening is None


async def test_lock_has_unique_id(hass, setup_integration, sample_virtual_key) -> None:
    from homeassistant.helpers import entity_registry as er

    state = hass.states.async_all("lock")[0]
    registry = er.async_get(hass)
    entry = registry.async_get(state.entity_id)
    assert entry is not None
    assert entry.unique_id == f"{sample_virtual_key.lockMac}_lock"


async def test_push_with_an_undecodable_state_byte_falls_back_to_a_query(
    hass,
    setup_integration,
    mock_ttlock_connection,
    sample_virtual_key,
) -> None:
    """Build the event through the SDK, so the shape asserted is one it emits."""
    from homeassistant.helpers.dispatcher import async_dispatcher_send
    from ttlock_ble import LockEvent

    from custom_components.ttlock_ble.connection import event_signal

    # A state byte outside the two the firmware defines decodes to None,
    # which is the only "unknown" the entity can ever be handed.
    event = LockEvent.from_payload(0x14, 1, bytes([0x2C, 0x02, 0x00]))
    assert event.lock_state is None

    state = hass.states.async_all("lock")[0]
    assert state.state == "locked"
    mock_ttlock_connection.async_query_state = AsyncMock(return_value=(1, 80))
    async_dispatcher_send(hass, event_signal(sample_virtual_key.lockMac), event)
    await hass.async_block_till_done()
    mock_ttlock_connection.async_query_state.assert_awaited()
    assert hass.states.get(state.entity_id).state == "unlocked"


async def test_lock_event_forced_query_returns_none_keeps_state(
    hass,
    setup_integration,
    mock_ttlock_connection,
    sample_virtual_key,
) -> None:
    """When the forced re-query yields no state, the UI keeps its last value."""
    from homeassistant.helpers.dispatcher import async_dispatcher_send
    from ttlock_ble import LockEvent

    from custom_components.ttlock_ble.connection import event_signal

    state = hass.states.async_all("lock")[0]
    assert state.state == "locked"
    mock_ttlock_connection.async_query_state = AsyncMock(return_value=None)
    async_dispatcher_send(
        hass,
        event_signal(sample_virtual_key.lockMac),
        LockEvent(cmd_echo=0x47, status=1, data=b""),
    )
    await hass.async_block_till_done()
    mock_ttlock_connection.async_query_state.assert_awaited()
    assert hass.states.get(state.entity_id).state == "locked"


def test_lock_sync_from_coordinator_no_snapshot_keeps_state(
    hass,
    sample_virtual_key,
) -> None:
    """An empty coordinator snapshot leaves `_attr_is_locked` untouched."""
    from unittest.mock import MagicMock

    from custom_components.ttlock_ble.clock_sync_store import TtlockBleClockSyncStore
    from custom_components.ttlock_ble.command_journal import TtlockBleCommandJournal
    from custom_components.ttlock_ble.coordinator import TtlockBleDataUpdateCoordinator
    from custom_components.ttlock_ble.credential_store import TtlockBleCredentialStore
    from custom_components.ttlock_ble.device_description_store import (
        TtlockBleDeviceDescriptionStore,
    )
    from custom_components.ttlock_ble.lock import TtlockBleLock

    coordinator = TtlockBleDataUpdateCoordinator(
        hass,
        {},
        TtlockBleDeviceDescriptionStore(hass),
        TtlockBleClockSyncStore(hass),
        TtlockBleCredentialStore(hass),
    )
    coordinator.data = {}
    entity = TtlockBleLock(
        coordinator, sample_virtual_key, MagicMock(), TtlockBleCommandJournal()
    )
    assert entity.is_locked is None
    entity._attr_is_locked = True
    entity._sync_from_coordinator()
    assert entity.is_locked is True


async def _unlock_as(hass, context) -> None:
    from homeassistant.components.lock import DOMAIN as LOCK_DOMAIN
    from homeassistant.components.lock import SERVICE_UNLOCK

    await hass.services.async_call(
        LOCK_DOMAIN,
        SERVICE_UNLOCK,
        {"entity_id": hass.states.async_all("lock")[0].entity_id},
        blocking=True,
        context=context,
    )


def _journal(hass):
    from custom_components.ttlock_ble.const import DOMAIN

    return hass.config_entries.async_entries(DOMAIN)[0].runtime_data.command_journal


async def test_a_confirmed_command_is_noted_with_the_user_who_asked(
    hass,
    setup_integration,
    sample_virtual_key,
    hass_admin_user,
    mock_ttlock_connection,
) -> None:
    from homeassistant.core import Context
    from homeassistant.util import dt as dt_util

    from custom_components.ttlock_ble.lock_command import TtlockBleLockCommand

    lock_time = dt_util.now().replace(tzinfo=None)
    mock_ttlock_connection.async_unlock.return_value = lock_time
    hass_admin_user.name = "Alice"
    await _unlock_as(hass, Context(user_id=hass_admin_user.id))

    now = dt_util.now().replace(tzinfo=None)
    issued = _journal(hass).find(
        sample_virtual_key.lockMac, TtlockBleLockCommand.UNLOCK, lock_time
    )
    assert issued is not None
    assert issued.user_name == "Alice"
    assert issued.lock_time == lock_time
    assert (
        _journal(hass).find(sample_virtual_key.lockMac, TtlockBleLockCommand.LOCK, now)
        is None
    )


async def test_a_command_with_no_user_is_noted_without_a_name(
    hass,
    setup_integration,
    sample_virtual_key,
    mock_ttlock_connection,
) -> None:
    from homeassistant.core import Context
    from homeassistant.util import dt as dt_util

    from custom_components.ttlock_ble.lock_command import TtlockBleLockCommand

    lock_time = dt_util.now().replace(tzinfo=None)
    mock_ttlock_connection.async_unlock.return_value = lock_time
    await _unlock_as(hass, Context())

    issued = _journal(hass).find(
        sample_virtual_key.lockMac,
        TtlockBleLockCommand.UNLOCK,
        lock_time,
    )
    assert issued is not None
    assert issued.user_name is None


async def test_a_command_with_no_lock_clock_is_not_noted(
    hass,
    setup_integration,
    sample_virtual_key,
) -> None:
    """Home Assistant's own time is too far off the lock's to name a record."""
    from homeassistant.core import Context
    from homeassistant.util import dt as dt_util

    from custom_components.ttlock_ble.lock_command import TtlockBleLockCommand

    await _unlock_as(hass, Context())

    assert (
        _journal(hass).find(
            sample_virtual_key.lockMac,
            TtlockBleLockCommand.UNLOCK,
            dt_util.now().replace(tzinfo=None),
        )
        is None
    )


async def test_a_refused_command_is_not_noted(
    hass,
    setup_integration,
    sample_virtual_key,
    mock_ttlock_connection,
) -> None:
    from homeassistant.core import Context
    from homeassistant.util import dt as dt_util

    from custom_components.ttlock_ble.lock_command import TtlockBleLockCommand

    mock_ttlock_connection.async_unlock = AsyncMock(side_effect=TTLockError("boom"))
    with pytest.raises(HomeAssistantError):
        await _unlock_as(hass, Context())

    assert (
        _journal(hass).find(
            sample_virtual_key.lockMac,
            TtlockBleLockCommand.UNLOCK,
            dt_util.now().replace(tzinfo=None),
        )
        is None
    )
