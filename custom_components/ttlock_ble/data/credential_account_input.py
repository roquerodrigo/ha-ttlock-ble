"""Input for explicitly choosing a credential or its Home Assistant account."""

from __future__ import annotations

from typing import TypedDict


class TtlockBleCredentialAccountInput(TypedDict, total=False):
    """One options-flow selection; an omitted account clears its mapping."""

    credential: str
    account: str
