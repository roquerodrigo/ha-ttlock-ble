"""Attributes published with a decoded operation-log event."""

from __future__ import annotations

from typing import NotRequired, TypedDict


class TtlockBleLogEventAttributes(TypedDict):
    """
    Attributes published with a decoded operation-log event.

    `credential` is the SDK's `password` field, which is only carried
    for record types where it identifies something (a card number, a
    fingerprint id, an accessory MAC). Record types where it is a
    working door code never populate it — see `PASSCODE_RECORD_TYPES`.
    `credential_type` says what kind of credential it was, and
    `credential_name` whose, when that is known.
    """

    record_type: str
    battery: int
    timestamp: NotRequired[str]
    uid: NotRequired[int]
    record_id: NotRequired[int]
    command_context_id: NotRequired[str]
    command_user_id: NotRequired[str]
    credential_type: NotRequired[str]
    credential: NotRequired[str]
    credential_name: NotRequired[str]
    key_id: NotRequired[int]
    accessory_battery: NotRequired[int]
