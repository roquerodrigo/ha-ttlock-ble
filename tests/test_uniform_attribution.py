"""Uniform method display uses record evidence and localized labels."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from ttlock_ble import LogEntry, LogOperate

from custom_components.ttlock_ble.command_journal import TtlockBleCommandJournal
from custom_components.ttlock_ble.credential_resolver import TtlockBleCredentialResolver


@pytest.mark.parametrize(
    ("record_type", "identifier", "expected"),
    [
        (LogOperate.KEYBOARD_PASSWORD_UNLOCK, "86753091", "Alice (via Keypad)"),
        (LogOperate.PASSCODE_LOCK, "86753091", "Alice (via Keypad)"),
        (LogOperate.ADMIN_CODE_UNLOCK, "86753091", "Alice (via Keypad)"),
        (LogOperate.FR_UNLOCK_SUCCEED, "2752513", "Alice (via Fingerprint)"),
        (LogOperate.FR_LOCK, "2752513", "Alice (via Fingerprint)"),
        (LogOperate.IC_UNLOCK_SUCCEED, "3819472054", "Alice (via Card)"),
        (LogOperate.IC_LOCK, "3819472054", "Alice (via Card)"),
        (LogOperate.KEYBOARD_MODIFY_PASSWORD, "86753091", "Alice"),
        (LogOperate.ADD_IC, "3819472054", "Alice"),
    ],
)
async def test_record_method_is_used_only_when_the_record_proves_it(
    hass, setup_integration, record_type, identifier, expected
) -> None:
    credentials = MagicMock()
    credentials.name_of.return_value = "Alice"
    resolver = await TtlockBleCredentialResolver.async_create(
        hass, credentials, TtlockBleCommandJournal()
    )
    record = LogEntry(
        record_number=1,
        record_type=record_type,
        operate_date=None,
        lock_battery=80,
        password=identifier,
    )
    assert resolver.resolve("AA:BB:CC:DD:EE:FF", record).name == expected


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        ("en", "Alice (via Keypad)"),
        ("pt-BR", "Alice (via Teclado)"),
        ("he", "Alice (דרך לוח מקשים)"),
    ],
)
async def test_attribution_format_and_method_are_localized(
    hass, setup_integration, language, expected
) -> None:
    hass.config.language = language
    credentials = MagicMock()
    credentials.name_of.return_value = "Alice"
    resolver = await TtlockBleCredentialResolver.async_create(
        hass, credentials, TtlockBleCommandJournal()
    )
    record = LogEntry(
        record_number=1,
        record_type=LogOperate.KEYBOARD_PASSWORD_UNLOCK,
        operate_date=None,
        lock_battery=80,
        password="86753091",
    )
    assert resolver.resolve("AA:BB:CC:DD:EE:FF", record).name == expected
