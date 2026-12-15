"""Validation of public source labels supplied by an authenticated caller."""

from __future__ import annotations

from homeassistant.exceptions import ServiceValidationError

from .const import DOMAIN

MAX_SOURCE_LABEL_LENGTH = 64


def validate_source_label(value: str) -> str:
    """Accept a bounded printable label without markup or hidden controls."""
    if (
        not value
        or len(value) > MAX_SOURCE_LABEL_LENGTH
        or not value.isprintable()
        or "<" in value
        or ">" in value
        or not (label := value.strip())
    ):
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="source_invalid"
        )
    return label
