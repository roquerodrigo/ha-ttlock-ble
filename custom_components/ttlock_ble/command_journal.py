"""TtlockBleCommandJournal — the commands Home Assistant sent to each lock."""

from __future__ import annotations

import time
from collections import deque
from datetime import timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime

    from .data import TtlockBleIssuedCommand
    from .lock_command import TtlockBleLockCommand

# Enough for every command whose record may still be unread.
COMMAND_JOURNAL_WINDOW = 16
REPORT_WINDOW_SECONDS = 120
MAX_REPORT_RECORDS = 256

# How far a record's stamp may fall from the clock reading taken after its
# command. Both come from the lock's own clock, so this only covers the
# command's execution and the clock read that follows it.
COMMAND_MATCH_TOLERANCE = timedelta(seconds=5)


class TtlockBleCommandJournal:
    """
    Recent commands sent to each lock, to tell their records from an app's.

    Acknowledged UID and record ID identify a command's log record.
    Record listeners use `find_record`; nearby clock stamps alone do not
    establish a caller. The journal lasts only for this HA process.
    """

    def __init__(self, window: int = COMMAND_JOURNAL_WINDOW) -> None:
        """Start with no commands noted."""
        self._window = window
        self._commands: dict[str, deque[TtlockBleIssuedCommand]] = {}
        self._reports: deque[tuple[str, TtlockBleIssuedCommand]] = deque(
            maxlen=MAX_REPORT_RECORDS
        )
        self._record_matches: dict[str, dict[int, TtlockBleIssuedCommand]] = {}

    def note(self, mac: str, command: TtlockBleIssuedCommand) -> None:
        """Remember a command the lock `mac` confirmed."""
        command.acknowledged_at = time.monotonic()
        self._reports.append((mac, command))
        self._commands.setdefault(mac, deque(maxlen=self._window)).append(command)

    def find(
        self,
        mac: str,
        command: TtlockBleLockCommand,
        stamped_at: datetime | None,
        record_number: int | None = None,
    ) -> TtlockBleIssuedCommand | None:
        """Return the `command` sent to `mac` that a record stamped then is of."""
        if record_number is not None:
            previous = self._record_matches.get(mac, {}).get(record_number)
            if previous is not None:
                return previous
        if stamped_at is None:
            return None
        candidates = [
            issued
            for issued in self._commands.get(mac, ())
            if issued.command is command
            and issued.lock_time is not None
            and abs(issued.lock_time - stamped_at) <= COMMAND_MATCH_TOLERANCE
        ]
        # A nearest timestamp cannot resolve two plausible commands.
        if len(candidates) != 1:
            return None
        issued = candidates[0]
        if record_number is None:
            return issued
        matches = self._record_matches.setdefault(mac, {})
        if any(previous is issued for previous in matches.values()):
            return None
        # Event and sensor listeners resolve the same record independently.
        # Keep its result stable, while preventing reuse by another record.
        matches[record_number] = issued
        while len(matches) > self._window:
            matches.pop(next(iter(matches)))
        return issued

    def find_record(
        self,
        mac: str,
        command: TtlockBleLockCommand,
        uid: int | None,
        record_id: int | None,
        record_number: int | None = None,
    ) -> TtlockBleIssuedCommand | None:
        """Match acknowledgement identity, without comparing nearby timestamps."""
        if record_id is None or uid is None:
            return None
        candidates = [
            issued
            for issued in self._commands.get(mac, ())
            if issued.command is command
            and issued.uid == uid
            and issued.record_id == record_id
        ]
        if len(candidates) != 1:
            return None
        issued = candidates[0]
        if record_number is not None:
            matches = self._record_matches.setdefault(mac, {})
            previous = matches.get(record_number)
            if previous is issued:
                return issued
            if any(match is issued for match in matches.values()):
                return None
            matches[record_number] = issued
            while len(matches) > self._window:
                matches.pop(next(iter(matches)))
        return issued

    def forget(self, mac: str) -> None:
        """Discard pending metadata when the receiver is unloaded."""
        self._commands.pop(mac, None)
        self._record_matches.pop(mac, None)
        self._reports = deque(
            ((address, issued) for address, issued in self._reports if address != mac),
            maxlen=MAX_REPORT_RECORDS,
        )

    def report(
        self, mac: str, user_id: str, action: str, context_id: str, source: str
    ) -> bool:
        """Match the authenticated caller and exact acknowledged operation."""
        now = time.monotonic()
        while (
            self._reports
            and now - self._reports[0][1].acknowledged_at >= REPORT_WINDOW_SECONDS
        ):
            self._reports.popleft()
        candidates = [
            issued
            for address, issued in self._reports
            if address == mac
            and issued.context is not None
            and issued.context.id == context_id
            and issued.context.user_id == user_id
            and action == "lock." + issued.command.value
        ]
        if len(candidates) != 1:
            return False
        issued = candidates[0]
        if (
            issued.uid is None
            or issued.record_id is None
            or not any(candidate is issued for candidate in self._commands.get(mac, ()))
        ):
            return False
        identities = [
            candidate
            for candidate in self._commands.get(mac, ())
            if candidate.uid == issued.uid
            and candidate.record_id == issued.record_id
            and candidate.command == issued.command
        ]
        if len(identities) != 1 or (
            issued.source is not None and issued.source != source
        ):
            return False
        issued.source = source
        return True
