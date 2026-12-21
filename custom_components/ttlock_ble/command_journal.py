"""Match Home Assistant commands to their acknowledged operation records."""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .data import TtlockBleIssuedCommand
    from .lock_command import TtlockBleLockCommand

COMMAND_JOURNAL_WINDOW = 16


class TtlockBleCommandJournal:
    """Retain bounded command identities, without estimating from record times."""

    def __init__(self, window: int = COMMAND_JOURNAL_WINDOW) -> None:
        """Start with no acknowledged commands or bound records."""
        self._window = window
        self._commands: dict[str, deque[TtlockBleIssuedCommand]] = {}
        self._record_matches: dict[str, dict[int, TtlockBleIssuedCommand]] = {}

    def note(self, mac: str, command: TtlockBleIssuedCommand) -> None:
        """Remember an acknowledged command and discard expired record bindings."""
        commands = self._commands.setdefault(mac, deque(maxlen=self._window))
        commands.append(command)
        self._record_matches[mac] = {
            number: issued
            for number, issued in self._record_matches.get(mac, {}).items()
            if any(issued is current for current in commands)
        }

    def find(
        self,
        mac: str,
        command: TtlockBleLockCommand,
        uid: int | None,
        record_id: int | None,
        record_number: int,
    ) -> TtlockBleIssuedCommand | None:
        """Match one exact acknowledgement, shared by listeners of the same record."""
        if uid is None or record_id is None:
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
        matches = self._record_matches.setdefault(mac, {})
        previous = matches.get(record_number)
        if previous is not None and previous is not issued:
            return None
        if any(
            number != record_number and match is issued
            for number, match in matches.items()
        ):
            return None
        matches[record_number] = issued
        return issued
