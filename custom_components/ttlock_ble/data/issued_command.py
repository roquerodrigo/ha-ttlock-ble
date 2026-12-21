"""A bolt command acknowledged by the lock."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..lock_command import TtlockBleLockCommand


@dataclass(frozen=True)
class TtlockBleIssuedCommand:
    """An exact acknowledgement identity and the existing HA caller name."""

    command: TtlockBleLockCommand
    uid: int
    record_id: int
    user_name: str | None
    context_id: str | None = None
    user_id: str | None = None
