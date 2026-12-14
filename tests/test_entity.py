from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, format_mac
from homeassistant.helpers.typing import Undefined

from custom_components.ttlock_ble.clock_sync_store import TtlockBleClockSyncStore
from custom_components.ttlock_ble.const import DOMAIN, MANUFACTURER
from custom_components.ttlock_ble.coordinator import TtlockBleDataUpdateCoordinator
from custom_components.ttlock_ble.credential_store import TtlockBleCredentialStore
from custom_components.ttlock_ble.device_description_store import (
    TtlockBleDeviceDescriptionStore,
)
from custom_components.ttlock_ble.entity import TtlockBleEntity


def _entity(hass, key, description=None) -> TtlockBleEntity:
    descriptions = TtlockBleDeviceDescriptionStore(hass)
    if description is not None:
        descriptions.async_remember(key.lockMac, description)
    coordinator = TtlockBleDataUpdateCoordinator(
        hass=hass,
        connections={},
        descriptions=descriptions,
        clock_syncs=TtlockBleClockSyncStore(hass),
        credentials=TtlockBleCredentialStore(hass),
    )
    return TtlockBleEntity(coordinator, key)


async def test_entity_device_info_identifiers_keyed_by_mac(
    hass, sample_virtual_key
) -> None:
    info = _entity(hass, sample_virtual_key).device_info
    mac = format_mac(sample_virtual_key.lockMac)
    assert info.identifiers == {(DOMAIN, mac)}
    assert info.connections == {(CONNECTION_BLUETOOTH, mac)}


async def test_entity_device_info_name_prefers_alias(hass, sample_virtual_key) -> None:
    info = _entity(hass, sample_virtual_key).device_info
    assert info.name == sample_virtual_key.lockAlias


async def test_entity_device_info_manufacturer(hass, sample_virtual_key) -> None:
    info = _entity(hass, sample_virtual_key).device_info
    assert info.manufacturer == MANUFACTURER


async def test_entity_device_info_model_carries_protocol(
    hass, sample_virtual_key
) -> None:
    """Until a lock is read, its protocol version is all that is known."""
    info = _entity(hass, sample_virtual_key).device_info
    assert info.model == "Protocol 5.3"
    # Spelled out, an unknown version would blank whatever a poll had
    # already stamped on the registry device; left out, it is kept.
    assert info.hw_version is Undefined
    assert info.sw_version is Undefined


async def test_entity_device_info_prefers_what_the_lock_reported(
    hass, sample_virtual_key
) -> None:
    info = _entity(
        hass,
        sample_virtual_key,
        description={
            "model": "SN534-4P-T78-BELL",
            "hardware_version": "1.7",
            "firmware_version": "6.5.20.24121101",
        },
    ).device_info
    assert info.model == "SN534-4P-T78-BELL"
    assert info.hw_version == "1.7"
    assert info.sw_version == "6.5.20.24121101"


async def test_entity_device_info_keeps_the_protocol_when_no_model_was_read(
    hass, sample_virtual_key
) -> None:
    """A lock that answers the firmware but not the model keeps both truths."""
    info = _entity(
        hass,
        sample_virtual_key,
        description={
            "model": None,
            "hardware_version": None,
            "firmware_version": "6.5.20.24121101",
        },
    ).device_info
    assert info.model == "Protocol 5.3"
    assert info.hw_version is Undefined
    assert info.sw_version == "6.5.20.24121101"


async def test_entity_falls_back_to_lock_name_when_alias_missing(
    hass, sample_virtual_key
) -> None:
    sample_virtual_key.lockAlias = ""
    info = _entity(hass, sample_virtual_key).device_info
    assert info.name == sample_virtual_key.lockName


async def test_entity_falls_back_to_mac_when_both_missing(
    hass, sample_virtual_key
) -> None:
    sample_virtual_key.lockAlias = ""
    sample_virtual_key.lockName = ""
    info = _entity(hass, sample_virtual_key).device_info
    assert info.name == sample_virtual_key.lockMac


async def test_entity_lock_state_returns_none_when_no_coordinator_data(
    hass, sample_virtual_key
) -> None:
    """Before any successful poll the per-lock state is None."""
    entity = _entity(hass, sample_virtual_key)
    assert entity._lock_state is None


async def test_entity_lock_state_returns_none_when_mac_missing(
    hass, sample_virtual_key
) -> None:
    entity = _entity(hass, sample_virtual_key)
    entity.coordinator.data = {}
    assert entity._lock_state is None


async def test_entity_lock_state_reads_from_coordinator(
    hass, sample_virtual_key
) -> None:
    entity = _entity(hass, sample_virtual_key)
    entity.coordinator.data = {
        sample_virtual_key.lockMac: {
            "locked": True,
            "battery_level": 80,
        },
    }
    assert entity._lock_state is not None
    assert entity._lock_state["locked"] is True


async def test_a_known_description_reaches_the_registry_device_at_setup(
    hass,
    enable_bluetooth,
    sample_stored_key,
    mock_cloud,
    mock_ttlock_connection,
) -> None:
    """Versions a lock reported in an earlier run are on its device from the start."""
    from homeassistant.helpers import device_registry
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.ttlock_ble.device_description_store import (
        async_get_device_description_store,
    )

    descriptions = await async_get_device_description_store(hass)
    descriptions.async_remember(
        sample_stored_key["lockMac"],
        {
            "model": "SN534-4P-T78-BELL",
            "hardware_version": "1.7",
            "firmware_version": "6.5.20.24121101",
        },
    )
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"username": "user@example.com", "keys": [sample_stored_key]},
        unique_id="user_example_com",
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    device = device_registry.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, format_mac(sample_stored_key["lockMac"])), entry.entry_id
    )
    assert device is not None
    assert device.model == "SN534-4P-T78-BELL"
    assert device.hw_version == "1.7"
    assert device.sw_version == "6.5.20.24121101"
