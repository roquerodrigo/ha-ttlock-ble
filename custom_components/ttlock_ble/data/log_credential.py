"""The credential behind one operation-log record."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from homeassistant.core import Context

    from ..credential_type import TtlockBleCredentialType


@dataclass(frozen=True)
class TtlockBleLogCredential:
    """
    What a record says about the credential it was made with.

    Each part is `None` when the record does not carry it: `identifier`
    is withheld for passcodes, since the value would be the door code
    itself. `name` is the display label: a resolved person's name and method,
    or the verified controller source when no person is known.
    Context can be the original matched command context or a separately resolved
    credential-owner display context. Name-based display contexts do not change
    the authenticated caller retained by the command journal.
    """

    credential_type: TtlockBleCredentialType | None
    identifier: str | None
    name: str | None
    context: Context | None = None
    source: str | None = None
    person_name: str | None = None
