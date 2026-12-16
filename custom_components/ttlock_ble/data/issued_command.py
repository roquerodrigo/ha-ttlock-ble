"""A bolt command Home Assistant sent to a lock."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime

    from homeassistant.core import Context

    from ..lock_command import TtlockBleLockCommand


@dataclass
class TtlockBleIssuedCommand:
    """
    One command the lock confirmed, and who asked Home Assistant for it.

    `uid` and `record_id` come from the successful command acknowledgement.
    Missing identity never matches by timestamp alone. `lock_time` is the
    acknowledged local clock, or a later clock read for short replies.
    `user_name` is `None` when no person was behind the call, as for an
    automation. `passcode_key` is a digest of a supplied unlock code, so a
    controller's named passcode can be resolved without retaining its code.
    The original HA context is kept only in this in-memory journal.
    `badge_context` optionally supplies a child entry context for one exact
    credential-owner account match; it never replaces command authorization.
    `source` is an optional validated public label supplied by the caller;
    `None` means the normal Home Assistant action, not a remote identity.
    """

    command: TtlockBleLockCommand
    lock_time: datetime | None
    user_name: str | None
    passcode_key: str | None = None

    uid: int | None = None
    record_id: int | None = None

    source: str | None = None
    context: Context | None = None
    person_name: str | None = None
    badge_context: Context | None = None
    acknowledged_at: float = field(default=0.0, compare=False)
