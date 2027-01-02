"""Form payload of the slider puzzle step."""

from __future__ import annotations

from typing import NotRequired, TypedDict


class TtlockBleSliderInput(TypedDict):
    """What the user submits on the puzzle step; empty when no puzzle could be shown."""

    slider_position: NotRequired[float]
