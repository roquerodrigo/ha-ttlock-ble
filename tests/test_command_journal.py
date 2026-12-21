from __future__ import annotations

import pytest

from custom_components.ttlock_ble.command_journal import TtlockBleCommandJournal
from custom_components.ttlock_ble.data import TtlockBleIssuedCommand
from custom_components.ttlock_ble.lock_command import TtlockBleLockCommand

MAC = "AA:BB:CC:DD:EE:FF"
UNLOCK = TtlockBleLockCommand.UNLOCK
LOCK = TtlockBleLockCommand.LOCK


def _issued(name="Alice", *, command=UNLOCK, uid=42, record_id=7):
    return TtlockBleIssuedCommand(
        command=command, uid=uid, record_id=record_id, user_name=name
    )


def test_exact_identity_can_be_shared_by_event_and_sensor():
    journal = TtlockBleCommandJournal()
    issued = _issued()
    journal.note(MAC, issued)
    assert journal.find(MAC, UNLOCK, 42, 7, 100) is issued
    assert journal.find(MAC, UNLOCK, 42, 7, 100) is issued


@pytest.mark.parametrize(
    ("uid", "record_id"), [(None, 7), (42, None), (None, None), (43, 7), (42, 8)]
)
def test_missing_or_different_identity_cannot_borrow_a_name(uid, record_id):
    journal = TtlockBleCommandJournal()
    journal.note(MAC, _issued())
    assert journal.find(MAC, UNLOCK, uid, record_id, 100) is None


def test_zero_identity_fields_are_not_treated_as_missing():
    journal = TtlockBleCommandJournal()
    issued = _issued(uid=0, record_id=0)
    journal.note(MAC, issued)
    assert journal.find(MAC, UNLOCK, 0, 0, 100) is issued


def test_another_lock_or_action_cannot_match():
    journal = TtlockBleCommandJournal()
    journal.note(MAC, _issued())
    assert journal.find("11:22:33:44:55:66", UNLOCK, 42, 7, 100) is None
    assert journal.find(MAC, LOCK, 42, 7, 100) is None


def test_two_commands_with_the_same_identity_are_ambiguous():
    journal = TtlockBleCommandJournal()
    journal.note(MAC, _issued("Alice"))
    journal.note(MAC, _issued("Bob"))
    assert journal.find(MAC, UNLOCK, 42, 7, 100) is None


def test_distinct_commands_are_matched_by_identity_not_order():
    journal = TtlockBleCommandJournal()
    alice = _issued("Alice")
    bob = _issued("Bob", record_id=8)
    journal.note(MAC, alice)
    journal.note(MAC, bob)
    assert journal.find(MAC, UNLOCK, 42, 8, 101) is bob
    assert journal.find(MAC, UNLOCK, 42, 7, 100) is alice


def test_one_acknowledgement_cannot_name_a_different_record():
    journal = TtlockBleCommandJournal()
    journal.note(MAC, _issued())
    assert journal.find(MAC, UNLOCK, 42, 7, 100) is not None
    assert journal.find(MAC, UNLOCK, 42, 7, 101) is None


def test_one_record_cannot_be_reassigned_to_a_different_command():
    journal = TtlockBleCommandJournal()
    journal.note(MAC, _issued())
    assert journal.find(MAC, UNLOCK, 42, 7, 100) is not None
    journal.note(MAC, _issued("Bob", record_id=8))
    assert journal.find(MAC, UNLOCK, 42, 8, 100) is None


def test_journal_eviction_discards_commands_and_their_record_bindings():
    journal = TtlockBleCommandJournal(window=1)
    journal.note(MAC, _issued())
    assert journal.find(MAC, UNLOCK, 42, 7, 100) is not None
    bob = _issued("Bob", record_id=8)
    journal.note(MAC, bob)
    assert journal.find(MAC, UNLOCK, 42, 7, 100) is None
    assert not journal._record_matches[MAC]
    assert journal.find(MAC, UNLOCK, 42, 8, 101) is bob
