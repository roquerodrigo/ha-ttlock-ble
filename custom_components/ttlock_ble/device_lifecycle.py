"""Gate each lock's work on its device registry lifecycle."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_device_registry_updated_event

from .const import DOMAIN

if TYPE_CHECKING:
    from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant
    from homeassistant.helpers.device_registry import EventDeviceRegistryUpdatedData

    from .connection import TtlockBleConnection
    from .coordinator import TtlockBleDataUpdateCoordinator
    from .data import TtlockBleConfigEntry


def device_enabled(hass: HomeAssistant, mac: str, entry_id: str) -> bool:
    """Read the current device flag, including before its event is delivered."""
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, dr.format_mac(mac)), entry_id
    )
    return device is None or device.disabled_by is None


class TtlockBleDeviceLifecycle:
    """Stop only the disabled lock and prevent work after entry teardown."""

    def __init__(self, hass: HomeAssistant, entry: TtlockBleConfigEntry) -> None:
        """Bind the device lifecycle to its config entry."""
        self._hass = hass
        self._entry = entry
        self._active = True
        self._connections: dict[str, TtlockBleConnection] = {}
        self._coordinator: TtlockBleDataUpdateCoordinator | None = None
        self._unsubs: list[CALLBACK_TYPE] = []
        self._registry_unsub: CALLBACK_TYPE | None = None
        self._stop_tasks: set[asyncio.Task[None]] = set()
        self._reload_scheduled = False
        self._stopping_devices: set[str] = set()
        self._cleanup_task: asyncio.Task[None] | None = None

    @callback
    def async_enabled(self, mac: str) -> bool:
        """Return whether this runtime may start work for a lock."""
        return self._active and device_enabled(self._hass, mac, self._entry.entry_id)

    @callback
    def async_bind(
        self,
        connections: dict[str, TtlockBleConnection],
        coordinator: TtlockBleDataUpdateCoordinator,
        unsubs: list[CALLBACK_TYPE],
    ) -> None:
        """Register resources before starting any background work."""
        self._connections = connections
        self._coordinator = coordinator
        self._unsubs = unsubs
        self.async_track_devices()

    @callback
    def async_track_devices(self) -> None:
        """Include devices created while the platforms were being set up."""
        if self._registry_unsub is not None:
            self._registry_unsub()
        devices = dr.async_entries_for_config_entry(
            dr.async_get(self._hass), self._entry.entry_id
        )
        self._registry_unsub = async_track_device_registry_updated_event(
            self._hass, [device.id for device in devices], self._async_device_updated
        )
        for mac in self._connections:
            if not self.async_enabled(mac):
                self._async_stop_device(mac)

    @callback
    def _async_device_updated(
        self, event: Event[EventDeviceRegistryUpdatedData]
    ) -> None:
        if not self._active or event.data["action"] != "update":
            return
        if "disabled_by" not in event.data["changes"]:
            return
        device = dr.async_get(self._hass).async_get(event.data["device_id"])
        if device is None:
            return
        if device.disabled_by is not None:
            for mac in self._connections:
                if (DOMAIN, dr.format_mac(mac)) in device.identifiers:
                    self._async_stop_device(mac)
            return
        # HA already schedules a reload when enabled entities belong to this device.
        entities = er.async_entries_for_device(er.async_get(self._hass), device.id)
        if not self._reload_scheduled and not any(
            entity.config_entry_id == self._entry.entry_id
            and entity.disabled_by in (None, er.RegistryEntryDisabler.DEVICE)
            for entity in entities
        ):
            self._reload_scheduled = True
            self._hass.config_entries.async_schedule_reload(self._entry.entry_id)

    @callback
    def _async_stop_device(self, mac: str) -> None:
        if mac in self._stopping_devices:
            return
        self._stopping_devices.add(mac)
        connection = self._connections[mac]
        connection.async_inhibit()
        if self._coordinator is not None:
            self._coordinator.async_disable_device(mac)
        task = self._hass.async_create_task(connection.async_stop())
        self._stop_tasks.add(task)
        task.add_done_callback(self._stop_tasks.discard)

    @callback
    def async_unload(self) -> None:
        """Close all gates synchronously, then release resources together."""
        if not self._active:
            return
        self._active = False
        if self._registry_unsub is not None:
            self._registry_unsub()
            self._registry_unsub = None
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        for mac in self._connections:
            self._async_stop_device(mac)
        self._cleanup_task = self._hass.async_create_task(self._async_cleanup())

    async def async_wait_closed(self) -> None:
        """Wait until transports and coordinator tasks have finished stopping."""
        if self._cleanup_task is not None:
            await self._cleanup_task

    async def _async_cleanup(self) -> None:
        """Finish teardown after every producer has been synchronously gated."""
        if self._coordinator is not None:
            await self._coordinator.async_shutdown()
        if self._stop_tasks:
            await asyncio.gather(*self._stop_tasks, return_exceptions=True)
