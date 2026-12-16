from __future__ import annotations

import datetime as dt

from custom_components.ttlock_ble.command_journal import (
    COMMAND_MATCH_TOLERANCE,
    TtlockBleCommandJournal,
)
from custom_components.ttlock_ble.data import TtlockBleIssuedCommand
from custom_components.ttlock_ble.lock_command import TtlockBleLockCommand

MAC = "AA:BB:CC:DD:EE:FF"
STARTED_AT = dt.datetime(2026, 10, 28, 10, 0, 0)  # noqa: DTZ001 — lock RTC is naive
CONFIRMED_AT = STARTED_AT + dt.timedelta(seconds=4)


def _issued(
    user_name: str | None = "Alice",
    *,
    command: TtlockBleLockCommand = TtlockBleLockCommand.UNLOCK,
    offset: dt.timedelta = dt.timedelta(),
) -> TtlockBleIssuedCommand:
    return TtlockBleIssuedCommand(
        command=command,
        lock_time=CONFIRMED_AT + offset,
        user_name=user_name,
    )


def test_a_record_stamped_during_the_round_trip_is_of_that_command() -> None:
    journal = TtlockBleCommandJournal()
    journal.note(MAC, _issued())

    found = journal.find(
        MAC, TtlockBleLockCommand.UNLOCK, STARTED_AT + dt.timedelta(seconds=2)
    )

    assert found == _issued()


def test_a_drifted_clock_matches_its_own_timestamp() -> None:
    journal = TtlockBleCommandJournal()
    issued = _issued()
    journal.note(MAC, issued)

    assert journal.find(
        MAC, TtlockBleLockCommand.UNLOCK, issued.lock_time - COMMAND_MATCH_TOLERANCE
    )
    assert journal.find(
        MAC, TtlockBleLockCommand.UNLOCK, issued.lock_time + COMMAND_MATCH_TOLERANCE
    )


def test_an_official_app_unlock_near_ha_time_is_not_attributed() -> None:
    journal = TtlockBleCommandJournal()
    journal.note(MAC, _issued())

    assert (
        journal.find(
            MAC, TtlockBleLockCommand.UNLOCK, CONFIRMED_AT + dt.timedelta(seconds=20)
        )
        is None
    )


def test_a_stamp_outside_the_tolerance_matches_nothing() -> None:
    journal = TtlockBleCommandJournal()
    journal.note(MAC, _issued())
    second = dt.timedelta(seconds=1)

    assert (
        journal.find(
            MAC,
            TtlockBleLockCommand.UNLOCK,
            STARTED_AT - COMMAND_MATCH_TOLERANCE - second,
        )
        is None
    )
    assert (
        journal.find(
            MAC,
            TtlockBleLockCommand.UNLOCK,
            CONFIRMED_AT + COMMAND_MATCH_TOLERANCE + second,
        )
        is None
    )


def test_an_undated_record_matches_nothing() -> None:
    journal = TtlockBleCommandJournal()
    journal.note(MAC, _issued())

    assert journal.find(MAC, TtlockBleLockCommand.UNLOCK, None) is None


def test_the_other_command_and_another_lock_match_nothing() -> None:
    journal = TtlockBleCommandJournal()
    journal.note(MAC, _issued())

    assert journal.find(MAC, TtlockBleLockCommand.LOCK, CONFIRMED_AT) is None
    assert (
        journal.find("11:22:33:44:55:66", TtlockBleLockCommand.UNLOCK, CONFIRMED_AT)
        is None
    )


def test_the_closest_of_two_commands_wins() -> None:
    journal = TtlockBleCommandJournal()
    journal.note(MAC, _issued("Alice"))
    journal.note(MAC, _issued("Bob", offset=dt.timedelta(seconds=40)))

    early = journal.find(MAC, TtlockBleLockCommand.UNLOCK, CONFIRMED_AT)
    late = journal.find(
        MAC, TtlockBleLockCommand.UNLOCK, CONFIRMED_AT + dt.timedelta(seconds=38)
    )

    assert early is not None
    assert early.user_name == "Alice"
    assert late is not None
    assert late.user_name == "Bob"


def test_the_oldest_command_leaves_a_full_journal() -> None:
    journal = TtlockBleCommandJournal(window=1)
    journal.note(MAC, _issued("Alice"))
    journal.note(MAC, _issued("Bob", offset=dt.timedelta(hours=1)))

    assert journal.find(MAC, TtlockBleLockCommand.UNLOCK, CONFIRMED_AT) is None


def test_overlapping_commands_are_not_guessed() -> None:
    journal = TtlockBleCommandJournal()
    journal.note(MAC, _issued("Alice"))
    journal.note(MAC, _issued("Bob", offset=dt.timedelta(seconds=1)))
    assert journal.find(MAC, TtlockBleLockCommand.UNLOCK, CONFIRMED_AT, 1) is None


def test_one_command_cannot_name_two_records() -> None:
    journal = TtlockBleCommandJournal()
    issued = _issued()
    journal.note(MAC, issued)
    assert journal.find(MAC, TtlockBleLockCommand.UNLOCK, CONFIRMED_AT, 1) is issued
    assert journal.find(MAC, TtlockBleLockCommand.UNLOCK, CONFIRMED_AT, 1) is issued
    assert journal.find(MAC, TtlockBleLockCommand.UNLOCK, CONFIRMED_AT, 2) is None


def test_named_code_is_resolved_only_for_its_matched_record() -> None:
    from dataclasses import replace
    from unittest.mock import MagicMock

    from ttlock_ble import LogEntry, LogOperate

    from custom_components.ttlock_ble.credential_resolver import (
        TtlockBleCredentialResolver,
    )
    from custom_components.ttlock_ble.data.known_credential import passcode_key

    credentials = MagicMock()
    credentials.name_of.return_value = "Guest"
    journal = TtlockBleCommandJournal()
    journal.note(
        MAC,
        TtlockBleIssuedCommand(
            command=TtlockBleLockCommand.UNLOCK,
            lock_time=CONFIRMED_AT,
            user_name="Bridge",
            person_name="Guest",
            uid=1234,
            record_id=1,
            passcode_key=passcode_key(MAC, "123456"),
        ),
    )
    resolver = TtlockBleCredentialResolver(
        credentials,
        journal,
        method_labels={"home_assistant": "Home Assistant"},
        name_format="{name} (via {method})",
    )
    record = LogEntry(
        record_number=1,
        record_id=1,
        record_type=LogOperate.MOBILE_UNLOCK,
        operate_date=CONFIRMED_AT,
        lock_battery=80,
        uid=1234,
    )
    assert resolver.resolve(MAC, record).name == "Guest (via Home Assistant)"
    assert resolver.resolve(MAC, record).name == "Guest (via Home Assistant)"
    another = LogEntry(
        record_number=2,
        record_id=2,
        record_type=LogOperate.MOBILE_UNLOCK,
        operate_date=CONFIRMED_AT,
        lock_battery=80,
        uid=1234,
    )
    assert resolver.resolve(MAC, another).name is None
    # Even a reused acknowledgement ID cannot name a second log row.
    another = replace(another, record_id=1)
    assert resolver.resolve(MAC, another).name is None


def test_exact_record_identity_rejects_nearby_app_operations() -> None:
    journal = TtlockBleCommandJournal()
    issued = TtlockBleIssuedCommand(
        command=TtlockBleLockCommand.UNLOCK,
        lock_time=CONFIRMED_AT,
        user_name="Alice",
        uid=1234,
        record_id=5678,
    )
    journal.note(MAC, issued)
    assert journal.find_record(MAC, TtlockBleLockCommand.UNLOCK, 1234, 5678) is issued
    assert journal.find_record(MAC, TtlockBleLockCommand.UNLOCK, 1234, 5679) is None
    assert journal.find_record(MAC, TtlockBleLockCommand.UNLOCK, 4321, 5678) is None
    assert journal.find_record(MAC, TtlockBleLockCommand.LOCK, 1234, 5678) is None
    assert journal.find_record(MAC, TtlockBleLockCommand.UNLOCK, 1234, None) is None


def test_ambiguous_acknowledgement_identity_names_nobody() -> None:
    journal = TtlockBleCommandJournal()
    for user in ("Alice", "Bob"):
        journal.note(
            MAC,
            TtlockBleIssuedCommand(
                command=TtlockBleLockCommand.UNLOCK,
                lock_time=CONFIRMED_AT,
                user_name=user,
                uid=1234,
                record_id=5678,
            ),
        )
    assert journal.find_record(MAC, TtlockBleLockCommand.UNLOCK, 1234, 5678) is None
