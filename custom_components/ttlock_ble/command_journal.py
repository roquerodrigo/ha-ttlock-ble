"""TtlockBleCommandJournal — the commands Home Assistant sent to each lock."""

from __future__ import annotations

from collections import deque
from datetime import timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime

    from .data import TtlockBleIssuedCommand
    from .lock_command import TtlockBleLockCommand

# Enough for every command whose record may still be unread.
COMMAND_JOURNAL_WINDOW = 16

# How far a record's stamp may fall from the clock reading taken after its
# command. Both come from the lock's own clock, so this only covers the
# command's execution and the clock read that follows it.
COMMAND_MATCH_TOLERANCE = timedelta(seconds=5)


class TtlockBleCommandJournal:
    """
    Recent commands sent to each lock, to tell their records from an app's.

    The lock files a command from this integration under the same record
    type and user id as one from the official app signed in to the same
    account, so the record alone cannot say which of the two it was. What
    can is that a command was sent at the moment the record is stamped.

    Kept in memory only: a record is read seconds after its command.
    """

    def __init__(self, window: int = COMMAND_JOURNAL_WINDOW) -> None:
        """Start with no commands noted."""
        self._window = window
        self._commands: dict[str, deque[TtlockBleIssuedCommand]] = {}
        self._record_matches: dict[str, dict[int, TtlockBleIssuedCommand]] = {}

    def note(self, mac: str, command: TtlockBleIssuedCommand) -> None:
        """Remember a command the lock `mac` confirmed."""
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
            and abs(issued.lock_time - stamped_at) <= COMMAND_MATCH_TOLERANCE
        ]
        # A nearest timestamp cannot resolve two plausible commands.
        if len(candidates) != 1:
            return None
        issued = candidates[0]
        if record_number is None:
            return issued
        matches = self._record_matches.setdefault(mac, {})
        if record_number in matches:
            return matches[record_number]
        if any(previous is issued for previous in matches.values()):
            return None
        # Event and sensor listeners resolve the same record independently.
        # Keep its result stable, while preventing reuse by another record.
        matches[record_number] = issued
        while len(matches) > self._window:
            matches.pop(next(iter(matches)))
        return issued
