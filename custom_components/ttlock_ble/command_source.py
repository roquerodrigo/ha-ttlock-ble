"""Validation of public, caller-supplied controller labels."""

from __future__ import annotations

import unicodedata

MAX_SOURCE_LABEL_LENGTH = 128


def validate_source_label(value: str) -> str:
    """Trim a bounded label and reject control or invisible format characters."""
    label = value.strip()
    if (
        not label
        or len(label) > MAX_SOURCE_LABEL_LENGTH
        or any(unicodedata.category(char) in {"Cc", "Cf", "Cs"} for char in value)
    ):
        msg = "Invalid lock attribution source label"
        raise ValueError(msg)
    return label
