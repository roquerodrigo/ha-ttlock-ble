"""What the last comparison of a lock's clock against Home Assistant's found."""

from __future__ import annotations

from typing import NotRequired, TypedDict


class TtlockBleClockSync(TypedDict):
    """
    Outcome of the last comparison between a lock's RTC and local time.

    `drift_seconds` is what the lock was off by before any correction,
    positive when it ran ahead. Keeping the measured value shows whether
    the clock repeatedly wanders and its log timestamps deserve doubt.

    `checked_at` is when the comparison ran, even if no write was needed.
    `retry_pending` means a write failed or its readback could not verify
    the correction; the next available session retries after five minutes.
    """

    checked_at: str
    drift_seconds: float
    retry_pending: NotRequired[bool]
