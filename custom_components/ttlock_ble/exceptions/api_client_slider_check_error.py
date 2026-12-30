"""Raised when the TTLock cloud wants its slider puzzle solved (errcode -3018)."""

from __future__ import annotations

from .api_client_error import TtlockBleApiClientError


class TtlockBleApiClientSliderCheckError(TtlockBleApiClientError):
    """
    Raised when the cloud refuses a request over its slider puzzle.

    The puzzle is unsolved or was solved wrongly; a person has to solve a
    fresh one and the request has to be sent again with their answer.
    """
