"""How one credential is written to storage."""

from __future__ import annotations

from typing import NotRequired, TypedDict


class TtlockBleStoredCredential(TypedDict):
    """The label a credential is shown with, and the name the user gave it."""

    label: str
    name: str
    user_id: NotRequired[str]
