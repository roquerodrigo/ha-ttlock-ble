"""
Persistent BLE connection wrapper for ttlock_ble.

Each `TtlockBleConnection` owns a long-lived `TTLockClient` for a single
`VirtualKey`, runs a background reconnect loop, and serializes state
queries and lock commands through a single `asyncio.Lock`. Push events
arriving on that connection are dispatched live via HA's dispatcher
under the signal `ttlock_ble_event_<mac>`.

The reconnect loop waits on an `asyncio.Event` that the SDK's
`disconnected_callback` toggles, so the watchdog wakes up the instant
the BLE link drops instead of poll-sleeping.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import TYPE_CHECKING

from homeassistant.components.bluetooth import async_ble_device_from_address
from homeassistant.helpers.dispatcher import async_dispatcher_send

from ttlock_ble import TTLockClient, TTLockError

from .connection_quality import TtlockBleConnectionQuality
from .const import DOMAIN, LOGGER
from .data import TtlockBleLogCursor

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime

    from bleak import BleakClient
    from homeassistant.core import HomeAssistant

    from ttlock_ble import (
        CardEntry,
        DeviceInfo,
        FingerprintEntry,
        LockEvent,
        LockSound,
        LockState,
        LogEntry,
        PasscodeEntry,
        VirtualKey,
    )


RECONNECT_INITIAL_BACKOFF = 1.0
RECONNECT_MAX_BACKOFF = 300.0

# Shorter than the idle disconnect observed on locks such as the Zafe T-lock.
PERMANENT_STATE_REFRESH_SECONDS = 2.0

# The lock answers the operation log one record per BLE frame, each with
# its own timeout, and the SDK holds its command lock for the whole
# pagination. Unbounded, a lock with a long unsynced history makes the
# first fetch of a session sit in front of a user pressing Unlock for
# tens of seconds. Anything older than this batch is picked up by the
# next poll.
MAX_LOG_ENTRIES_PER_FETCH = 25


def event_signal(mac: str) -> str:
    """Dispatcher signal that carries `LockEvent`s for `mac`."""
    return f"{DOMAIN}_event_{mac.lower()}"


def state_signal(mac: str) -> str:
    """Dispatcher signal for queried state, distinct from a completion push."""
    return f"{DOMAIN}_state_read_{mac.lower()}"


def log_signal(mac: str) -> str:
    """Dispatcher signal that carries `LogEntry` records for `mac`."""
    return f"{DOMAIN}_log_{mac.lower()}"


def connection_signal(mac: str) -> str:
    """Dispatcher signal that carries BLE up/down transitions for `mac`."""
    return f"{DOMAIN}_connection_{mac.lower()}"


def quality_signal(mac: str) -> str:
    """Dispatcher signal fired after every BLE session attempt for `mac`."""
    return f"{DOMAIN}_quality_{mac.lower()}"


class TtlockBleConnection:
    """Maintain a long-lived BLE session with one TTLock lock."""

    def __init__(
        self,
        hass: HomeAssistant,
        key: VirtualKey,
        log_cursor: TtlockBleLogCursor | None = None,
        work_allowed: Callable[[], bool] | None = None,
    ) -> None:
        """
        Bind to the HA instance and the credentials for a single lock.

        Nothing connects until someone asks. `async_start` is what opens
        a session and keeps reopening it, and it is only called for an
        entry that turned the permanent connection on.

        `log_cursor` restores where the operation log was last read, so
        the backlog pass below is not repeated after a restart and new
        records are dispatched straight away.
        """
        self._hass = hass
        self._key = key
        self._client: TTLockClient | None = None
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._closing = False
        self._work_allowed = work_allowed
        self._disconnected = asyncio.Event()
        self._operation_log_requested = False
        cursor = log_cursor or TtlockBleLogCursor()
        self._seen_records: set[int] = set(cursor.records)
        self._log_seeded = cursor.seeded
        self._on_records_seen = cursor.on_move
        self._broadcast_connected = False
        self._quality = TtlockBleConnectionQuality()

    @property
    def key(self) -> VirtualKey:
        """Return the `VirtualKey` this connection wraps."""
        return self._key

    @property
    def quality(self) -> TtlockBleConnectionQuality:
        """Return how the recent session attempts with this lock went."""
        return self._quality

    @property
    def is_connected(self) -> bool:
        """True iff the underlying `TTLockClient` is currently connected."""
        return self._client is not None and self._client.is_connected

    async def async_start(self) -> None:
        """
        Hold a BLE session open, reopening it whenever it drops.

        Only started for an entry with the permanent connection on. It
        reads state every two seconds to keep idle firmware responsive
        and recover missing notifications. This adds lock battery work;
        actual consumption depends on the firmware.
        """
        if self._task is not None or not self._can_work():
            return
        self._task = self._hass.async_create_background_task(
            self._async_maintain(),
            name=f"ttlock_ble.connection.{self._key.lockMac}",
        )

    def async_inhibit(self) -> None:
        """Reject queued work before asynchronous teardown can run."""
        self._closing = True
        self._disconnected.set()
        if self._task is not None and not self._task.cancelling():
            self._task.cancel()

    async def async_stop(self) -> None:
        """Cancel the background loop and release the BLE connection."""
        self.async_inhibit()
        if self._task is not None:
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        async with self._lock:
            await self._async_disconnect_locked()

    async def async_query_state(self) -> tuple[LockState | None, int | None] | None:
        """
        Return `(lock_state, battery)` through the live connection.

        Returns `None` when the lock is out of range or the query failed.
        Callers pace their own reads, including the permanent connection
        loop and the lock entity's post-command reconciliation,
        so the reconnect cooldown the maintain loop keeps is deliberately
        not consulted here: it paces the background loop, not the reads.
        """
        async with self._lock:
            client = await self._async_ensure_connected_locked()
            if client is None:
                return None
            try:
                return await client.query_state()
            except TTLockError as exc:
                LOGGER.warning(
                    "query_state failed for %s: %s",
                    self._key.lockMac,
                    exc,
                )
                await self._async_disconnect_locked()
                return None

    async def async_get_device_info(self) -> DeviceInfo | None:
        """
        Read the lock's Device Information Service through the connection.

        Returns `None` when the lock is out of range or the read failed.
        These are plain Bluetooth SIG characteristics rather than the
        lock's own protocol, so nothing here is encrypted and no
        handshake is involved - but they still need a session, and the
        lock only grants one while it is awake.
        """
        async with self._lock:
            client = await self._async_ensure_connected_locked()
            if client is None:
                return None
            try:
                return await client.get_device_info()
            except Exception as exc:  # noqa: BLE001
                # The SDK reports an unreadable characteristic as `None`
                # rather than raising, so anything arriving here broke
                # the link itself. Hardware strings are not worth losing
                # a poll over: the caller keeps whatever it knew.
                LOGGER.debug(
                    "get_device_info failed for %s: %s",
                    self._key.lockMac,
                    exc,
                )
                return None

    async def async_get_lock_time(self) -> datetime | None:
        """
        Read the lock's own clock through the connection.

        Returns `None` when the lock is out of range or the read failed.
        The value is naive and carries no offset: it is whatever wall
        clock was last written to the lock, which for a lock set up by
        the official app is local time.

        No admin handshake is involved - the firmware answers this one
        unauthenticated, unlike `async_calibrate_time`.
        """
        async with self._lock:
            client = await self._async_ensure_connected_locked()
            if client is None:
                return None
            try:
                return await client.get_lock_time()
            except Exception as exc:  # noqa: BLE001
                # A clock reading is not worth losing a poll over: the
                # caller keeps whatever it knew and tries again later.
                LOGGER.debug(
                    "get_lock_time failed for %s: %s",
                    self._key.lockMac,
                    exc,
                )
                return None

    async def async_get_lock_sound(self) -> LockSound | None:
        """
        Read the lock's beep setting through the connection.

        Returns `None` when the lock is out of range or the read failed.
        Admin-gated by the firmware like the write is, so a key carrying
        no admin password can only ever fail here; callers check that
        before asking.
        """
        async with self._lock:
            client = await self._async_ensure_connected_locked()
            if client is None:
                return None
            try:
                return await client.get_lock_sound()
            except Exception as exc:  # noqa: BLE001
                # A settings read is not worth losing the poll that
                # carried it: the caller keeps whatever it knew.
                LOGGER.debug(
                    "get_lock_sound failed for %s: %s",
                    self._key.lockMac,
                    exc,
                )
                return None

    async def async_get_fingerprints(self) -> list[FingerprintEntry] | None:
        """
        Read the enrolled fingerprint list through the connection.

        Returns `None` when the lock is out of range or the read failed.
        Callers require an admin password before requesting this list.
        """
        async with self._lock:
            client = await self._async_ensure_connected_locked()
            if client is None:
                return None
            try:
                return await client.get_fingerprints()
            except Exception as exc:  # noqa: BLE001
                LOGGER.debug(
                    "get_fingerprints failed for %s: %s",
                    self._key.lockMac,
                    exc,
                )
                return None

    async def async_get_cards(self) -> list[CardEntry] | None:
        """
        Read the enrolled card list through the connection.

        Returns `None` when the lock is out of range or the read failed.
        Callers require an admin password before requesting this list.
        """
        async with self._lock:
            client = await self._async_ensure_connected_locked()
            if client is None:
                return None
            try:
                return await client.get_cards()
            except Exception as exc:  # noqa: BLE001
                LOGGER.debug(
                    "get_cards failed for %s: %s",
                    self._key.lockMac,
                    exc,
                )
                return None

    async def async_get_passcodes(self) -> list[PasscodeEntry] | None:
        """
        Read the passcodes the lock lists through the connection.

        Returns `None` when the lock is out of range or the read failed.
        Callers require an admin password before requesting this list.
        """
        async with self._lock:
            client = await self._async_ensure_connected_locked()
            if client is None:
                return None
            try:
                return await client.get_passcodes()
            except Exception as exc:  # noqa: BLE001
                LOGGER.debug(
                    "get_passcodes failed for %s: %s",
                    self._key.lockMac,
                    exc,
                )
                return None

    async def async_calibrate_time(self, local_time: datetime) -> bool:
        """
        Write `local_time` to the lock's clock. Reports whether it landed.

        `local_time` is stored verbatim, with no offset attached, and is
        what the lock reports back in every operation-log record - so it
        has to be the wall clock the records are meant to read in, not
        UTC.

        The current Python SDK authenticates this write with CHECK_ADMIN,
        so callers require an admin password. This is a limitation of that
        SDK path; the Android SDK also authenticates clock writes with an eKey.
        """
        async with self._lock:
            client = await self._async_ensure_connected_locked()
            if client is None:
                return False
            try:
                await client.calibrate_time(local_time)
            except Exception as exc:  # noqa: BLE001
                LOGGER.debug(
                    "calibrate_time failed for %s: %s",
                    self._key.lockMac,
                    exc,
                )
                return False
            return True

    async def async_lock(self) -> datetime | None:
        """
        Send a LOCK command on the live connection (raises on failure).

        Returns the lock's clock read right after it, or `None` when that
        read failed: the command itself still succeeded.
        """
        return await self._async_run_command("lock")

    async def async_unlock(self) -> datetime | None:
        """
        Send an UNLOCK command on the live connection (raises on failure).

        Returns the lock's clock read right after it, or `None` when that
        read failed: the command itself still succeeded.
        """
        return await self._async_run_command("unlock")

    async def async_set_lock_sound(self, *, enabled: bool) -> None:
        """Turn the lock's beep on or off (raises on failure)."""
        await self._async_run_command("sound_on" if enabled else "sound_off")

    async def async_get_operation_log(self) -> list[LogEntry]:
        """
        Fetch operation records from the lock and dispatch the new ones.

        On a lock with no restored cursor, the first fetch that actually
        reaches it only seeds `_seen_records` and returns nothing. The
        lock hands back everything unsynced since its last cursor sync,
        and that set is history — replaying it through the event entity
        would fire automations for unlocks that happened days ago.

        That pass runs once per lock, not once per Home Assistant start:
        the cursor is persisted, so a restart resumes where the previous
        run stopped. Tying it to the start instead is what used to make
        a restart swallow whatever happened at the door just after it,
        which is neither history nor something to replay.

        Seeding is tied to a successful fetch, not to an attempt: a lock
        out of range on first setup gets its seeding pass whenever it
        first answers.
        """
        async with self._lock:
            client = await self._async_ensure_connected_locked()
            if client is None:
                LOGGER.warning("get_operation_log: no client for %s", self._key.lockMac)
                return []
            try:
                entries = await client.get_operation_log(
                    max_entries=MAX_LOG_ENTRIES_PER_FETCH,
                )
            except Exception as exc:  # noqa: BLE001
                # `TTLockError` alone is not enough: the SDK's log path
                # reaches `aes_decrypt` unwrapped and raises `ValueError`
                # on a garbled frame, and `bleak` raises `BleakError` when
                # the link drops mid-fetch. Letting those out would fail
                # the whole poll and discard the state read that already
                # succeeded, leaving the lock entity reporting a stale
                # value instead of merely losing its history.
                LOGGER.warning(
                    "get_operation_log failed for %s: %s",
                    self._key.lockMac,
                    exc,
                )
                return []
        LOGGER.debug(
            "get_operation_log for %s: %d entries, seen=%d",
            self._key.lockMac,
            len(entries),
            len(self._seen_records),
        )
        new_entries: list[LogEntry] = []
        for entry in entries:
            if entry.record_number not in self._seen_records:
                self._seen_records.add(entry.record_number)
                new_entries.append(entry)
        seeding = not self._log_seeded
        self._log_seeded = True
        if (new_entries or seeding) and self._on_records_seen is not None:
            self._on_records_seen(self._seen_records)
        if seeding:
            LOGGER.debug(
                "Lock %s: seeded %d existing log records, none dispatched",
                self._key.lockMac,
                len(new_entries),
            )
            return []
        if new_entries:
            LOGGER.debug(
                "Lock %s: dispatching %d new log entries",
                self._key.lockMac,
                len(new_entries),
            )
            for entry in new_entries:
                async_dispatcher_send(
                    self._hass,
                    log_signal(self._key.lockMac),
                    entry,
                )
        return new_entries

    async def _async_run_command(self, action: str) -> datetime | None:
        """
        Acquire the lock, ensure connected, then run one command on it.

        Everything that is not already a `TTLockError` is converted into
        one so callers only ever see the integration's own exception
        hierarchy. That is not belt-and-suspenders: the SDK's command
        path reaches `bleak.write_gatt_char` unwrapped (`BleakError`
        when the link drops mid-command), raises a bare `RuntimeError`
        when the lock rejects `checkUserTime`, and lets `ValueError` out
        of `aes_decrypt` on a garbled frame. `TTLockError` subclasses
        `RuntimeError`, so it has to be caught first.
        """
        async with self._lock:
            client = await self._async_ensure_connected_locked()
            if client is None:
                msg = f"Lock {self._key.lockMac} not reachable via Bluetooth"
                raise TTLockError(msg)
            try:
                if action == "lock":
                    await client.lock()
                elif action == "unlock":
                    await client.unlock()
                else:
                    await client.set_lock_sound(enabled=action == "sound_on")
                if action in ("lock", "unlock"):
                    try:
                        return await client.get_lock_time()
                    except Exception as exc:  # noqa: BLE001
                        LOGGER.debug(
                            "get_lock_time after %s failed for %s: %s",
                            action,
                            self._key.lockMac,
                            exc,
                        )
            except TTLockError:
                await self._async_disconnect_locked()
                raise
            except TimeoutError as exc:
                await self._async_disconnect_locked()
                msg = f"Lock {self._key.lockMac} timed out responding to {action}"
                raise TTLockError(msg) from exc
            except Exception as exc:
                await self._async_disconnect_locked()
                msg = f"Lock {self._key.lockMac} failed to {action}: {exc}"
                raise TTLockError(msg) from exc
            return None

    async def _async_ensure_connected_locked(self) -> TTLockClient | None:
        """
        Return a live client, opening a new BLE session if needed.

        Caller must hold `self._lock`. Returns `None` on failure (lock
        not discoverable or BLE connect raised), and once `async_stop`
        has run: a late caller that opened a session then would take the
        lock's single central slot with nobody left to close it, and
        block the connection the reloaded entry is trying to make.
        """
        if not self._can_work():
            return None
        if self._client is not None and self._client.is_connected:
            return self._client
        await self._async_disconnect_locked()
        device = (
            async_ble_device_from_address(
                self._hass,
                self._key.lockMac,
                connectable=True,
            )
            if self._can_work()
            else None
        )
        if device is None:
            return None
        client = TTLockClient.from_ble_device(
            device,
            self._key,
            disconnected_callback=self._on_disconnected,
        )
        # Notifications can arrive before connect() returns.
        client.add_event_listener(self._on_event)
        started_at = time.monotonic()
        try:
            await client.connect()
        except (Exception, asyncio.CancelledError) as exc:
            # `TTLockError` alone is not enough: the SDK's connect path
            # leaves `start_notify` unwrapped, so bleak raises a plain
            # `BleakError` when the link drops between the connect and
            # the subscription. Letting that out bypasses the wrapper
            # every command path relies on, and the user gets an unknown
            # error with a traceback instead of a failure that names the
            # lock. The half-open session is closed here rather than
            # left to the firmware's idle timeout.
            client.remove_event_listener(self._on_event)
            LOGGER.debug("BLE connect failed for %s: %s", self._key.lockMac, exc)
            with contextlib.suppress(Exception):
                await client.disconnect()
            if isinstance(exc, asyncio.CancelledError):
                raise
            self._quality.record_failure()
            self._broadcast_quality()
            return None
        if not self._can_work():
            client.remove_event_listener(self._on_event)
            with contextlib.suppress(Exception):
                await client.disconnect()
            return None
        self._quality.record_success(time.monotonic() - started_at)
        self._broadcast_quality()
        self._client = client
        self._disconnected.clear()
        self._broadcast_connection_state(connected=True)
        return client

    async def _async_disconnect_locked(self) -> None:
        """Tear down the BLE session if up. Caller must hold `self._lock`."""
        if self._client is None:
            return
        client = self._client
        self._client = None
        self._broadcast_connection_state(connected=False)
        client.remove_event_listener(self._on_event)
        with contextlib.suppress(Exception):
            await client.disconnect()

    def _broadcast_connection_state(self, *, connected: bool) -> None:
        """
        Notify subscribers that the BLE link to this lock just changed.

        Repeats are dropped: the down edge is announced the moment bleak
        reports the drop, and the teardown that eventually follows must
        not announce it a second time.
        """
        if connected == self._broadcast_connected:
            return
        self._broadcast_connected = connected
        async_dispatcher_send(
            self._hass,
            connection_signal(self._key.lockMac),
            connected,
        )

    def _broadcast_quality(self) -> None:
        """Notify subscribers that another session attempt was recorded."""
        async_dispatcher_send(self._hass, quality_signal(self._key.lockMac))

    def _on_event(self, event: LockEvent) -> None:
        """
        Forward a push event onto HA's dispatcher (called by the BLE layer).

        A held session silences the lock's advertisements, and with them
        the unsynced-records flag the coordinator reads the log on, so the
        permanent loop reads it itself after every push.
        """
        if not self._can_work():
            return
        if self._task is not None:
            self._operation_log_requested = True
        async_dispatcher_send(
            self._hass,
            event_signal(self._key.lockMac),
            event,
        )

    def _on_disconnected(self, _client: BleakClient) -> None:
        """
        Wake the maintain loop the moment bleak signals a drop.

        The drop is also announced here rather than from
        `_async_disconnect_locked`: that runs after the reconnect
        cooldown, so the connectivity sensor claimed a live link for
        most of every cooldown cycle.
        """
        self._disconnected.set()
        self._broadcast_connection_state(connected=False)

    async def _async_maintain(self) -> None:
        """
        Keep a permanent session active and reconcile actual lock state.

        State reads keep idle firmware responsive and recover missed
        notifications. They share the command lock and never move the bolt.
        A disconnect interrupts the wait so reconnection is immediate.

        The operation log is read after each (re)connect and after each
        push: while the session is held the lock does not advertise, so
        the coordinator never sees the flag that would make it read the
        log, and the records of operations at the door would wait for the
        next command.
        """
        backoff = RECONNECT_INITIAL_BACKOFF
        while self._can_work():
            try:
                reconnecting = not self.is_connected
                # Stamped before the read, so a push dispatched while it is
                # in flight is newer than the answer and is not overwritten.
                observed_at = time.monotonic()
                result = await self.async_query_state()
                if result is None:
                    await asyncio.sleep(backoff)
                    backoff = min(backoff * 2, RECONNECT_MAX_BACKOFF)
                    continue
                raw_state, battery = result
                LOGGER.debug(
                    "Permanent state read for %s (lock_state=%s battery=%s)",
                    self._key.lockMac,
                    raw_state,
                    battery,
                )
                if raw_state is not None:
                    async_dispatcher_send(
                        self._hass,
                        state_signal(self._key.lockMac),
                        raw_state,
                        observed_at,
                    )
                if reconnecting or self._operation_log_requested:
                    self._operation_log_requested = False
                    await self.async_get_operation_log()
                backoff = RECONNECT_INITIAL_BACKOFF
                # A disconnect wakes this immediately; an idle live session
                # gets another real read after the interval expires.
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(
                        self._disconnected.wait(),
                        timeout=PERMANENT_STATE_REFRESH_SECONDS,
                    )
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                LOGGER.exception(
                    "Connection maintenance error for %s",
                    self._key.lockMac,
                )
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, RECONNECT_MAX_BACKOFF)

    def _can_work(self) -> bool:
        """Check both the terminal stop flag and the current registry flag."""
        return not self._closing and (
            self._work_allowed is None or self._work_allowed()
        )
