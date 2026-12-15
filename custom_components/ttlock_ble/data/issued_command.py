"""A bolt command Home Assistant sent to a lock."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime

    from ..lock_command import TtlockBleLockCommand


@dataclass(frozen=True)
class TtlockBleIssuedCommand:
    """
    One command the lock confirmed, and who asked Home Assistant for it.

    `lock_time` is the lock's own clock, read on the same session right
    after the command: naive, like the stamps of its records, and
    comparable to them whatever the clock's drift from Home Assistant's.
    `user_name` is `None` when no person was behind the call, as for an
    automation. `passcode_key` is a digest of a supplied unlock code, so a
    controller's named passcode can be resolved without retaining its code.
    """

    command: TtlockBleLockCommand
    lock_time: datetime
    user_name: str | None
    passcode_key: str | None = None
