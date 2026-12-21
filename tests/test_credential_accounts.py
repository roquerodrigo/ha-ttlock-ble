"""Explicit credential account associations never infer identity from names."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from homeassistant.core import Context
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.dispatcher import async_dispatcher_send
from ttlock_ble import LogEntry, LogOperate

from custom_components.ttlock_ble.connection import log_signal
from custom_components.ttlock_ble.credential_store import (
    TtlockBleCredentialStore,
    async_get_credential_store,
)
from custom_components.ttlock_ble.credential_type import TtlockBleCredentialType
from custom_components.ttlock_ble.data import TtlockBleKnownCredential


async def _seed(hass, key, kind=TtlockBleCredentialType.CARD):
    store = await async_get_credential_store(hass)
    credential = TtlockBleKnownCredential(kind, "42", "42")
    store.async_add(key.lockMac, credential)
    store.async_set_name(key.lockMac, kind, "42", "Alice")
    return store


def _event(hass):
    return next(
        state for state in hass.states.async_all("event") if "log" in state.entity_id
    )


async def _record(hass, key, record_type=LogOperate.IC_UNLOCK_SUCCEED, number=10):
    async_dispatcher_send(
        hass,
        log_signal(key.lockMac),
        LogEntry(
            record_number=number,
            record_type=record_type,
            operate_date=None,
            lock_battery=80,
            password="42",
        ),
    )
    await hass.async_block_till_done()
    return _event(hass)


async def test_matching_name_does_not_assign_an_account(
    hass, setup_integration, sample_virtual_key
):
    user = await hass.auth.async_create_user("Alice")
    await _seed(hass, sample_virtual_key)
    state = await _record(hass, sample_virtual_key)
    assert state.context.user_id is None
    assert state.attributes["credential_name"] == user.name


async def test_explicit_account_does_not_require_matching_name(
    hass, setup_integration, sample_virtual_key
):
    user = await hass.auth.async_create_user("Different name")
    store = await _seed(hass, sample_virtual_key)
    store.async_set_user_id(
        sample_virtual_key.lockMac, TtlockBleCredentialType.CARD, "42", user.id
    )
    state = await _record(hass, sample_virtual_key)
    assert state.context.user_id == user.id
    assert state.attributes["credential_name"] == "Alice"
    assert state.attributes["event_type"] == "unlock"
    # A subsequent unknown credential must not inherit that account.
    store.async_remove(
        sample_virtual_key.lockMac,
        TtlockBleKnownCredential(TtlockBleCredentialType.CARD, "42", "42"),
    )
    state = await _record(hass, sample_virtual_key, number=11)
    assert state.context.user_id is None


@pytest.mark.parametrize(
    "record_type",
    [
        LogOperate.IC_UNLOCK_FAILED,
        LogOperate.ADD_IC,
        LogOperate.DOUBLE_CHECK_CARD_UNLOCK,
    ],
)
async def test_unsuccessful_or_non_operation_record_is_not_mapped(
    hass, setup_integration, sample_virtual_key, record_type
):
    user = await hass.auth.async_create_user("Alice")
    store = await _seed(hass, sample_virtual_key)
    store.async_set_user_id(
        sample_virtual_key.lockMac, TtlockBleCredentialType.CARD, "42", user.id
    )
    state = await _record(hass, sample_virtual_key, record_type)
    assert state.context.user_id is None


@pytest.mark.parametrize("account_status", ["inactive", "system", "removed"])
async def test_invalid_account_is_not_published(
    hass, setup_integration, sample_virtual_key, account_status
):
    user = await hass.auth.async_create_user("Alice")
    store = await _seed(hass, sample_virtual_key)
    store.async_set_user_id(
        sample_virtual_key.lockMac, TtlockBleCredentialType.CARD, "42", user.id
    )
    if account_status == "removed":
        user.is_owner = False
        await hass.auth.async_remove_user(user)
    elif account_status == "system":
        user.system_generated = True
    else:
        user.is_active = False
    state = await _record(hass, sample_virtual_key)
    assert state.context.user_id is None


async def test_mapping_lifecycle_and_persistence(hass):
    store = TtlockBleCredentialStore(hass)
    mac = "AA:BB:CC:DD:EE:FF"
    kind = TtlockBleCredentialType.CARD
    card = TtlockBleKnownCredential(kind, "42", "42")
    store.async_set_user_id(mac, kind, "42", "not-known")
    assert store.user_id_of(mac, kind, "42") is None
    store.async_add(mac, card)
    store.async_set_user_id(mac, kind, "42", "user-id")
    store.async_replace(mac, kind, [card])
    snapshot = store._snapshot()
    other = TtlockBleCredentialStore(hass)
    with patch.object(other._store, "async_load", return_value=snapshot):
        await other.async_load()
    assert other.user_id_of(mac, kind, "42") == "user-id"
    other.async_set_name(mac, kind, "42", "Renamed")
    assert other.user_id_of(mac, kind, "42") == "user-id"
    other.async_set_user_id(mac, kind, "42", None)
    assert other.user_id_of(mac, kind, "42") is None
    store.async_replace(mac, kind, [])
    store.async_add(mac, card)
    assert store.user_id_of(mac, kind, "42") is None


async def test_options_explicit_selection_and_clear(
    hass, setup_integration, sample_virtual_key
):
    user = await hass.auth.async_create_user("Alice")
    store = await _seed(hass, sample_virtual_key)
    for account in (user.id, None):
        result = await hass.config_entries.options.async_init(
            setup_integration.entry_id
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], user_input={"manage_accounts": True}
        )
        assert result["step_id"] == "credential"
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], user_input={"credential": "0"}
        )
        assert result["step_id"] == "account"
        with patch.object(hass.config_entries, "async_schedule_reload"):
            result = await hass.config_entries.options.async_configure(
                result["flow_id"], user_input={"account": account} if account else {}
            )
        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert (
            store.user_id_of(
                sample_virtual_key.lockMac, TtlockBleCredentialType.CARD, "42"
            )
            == account
        )


async def test_unmapped_event_keeps_existing_context(
    hass, setup_integration, sample_virtual_key
):
    await _seed(hass, sample_virtual_key)
    from homeassistant.components.event import DATA_COMPONENT

    from custom_components.ttlock_ble.event import TtlockBleLogEvent

    component = hass.data[DATA_COMPONENT]
    entity = next(e for e in component.entities if isinstance(e, TtlockBleLogEvent))
    context = Context(user_id="original-user")
    entity.async_set_context(context)
    state = await _record(hass, sample_virtual_key)
    assert state.context is context


@pytest.mark.parametrize(
    ("kind", "record_type", "password"),
    [
        (TtlockBleCredentialType.CARD, LogOperate.IC_LOCK, "42"),
        (TtlockBleCredentialType.FINGERPRINT, LogOperate.FR_UNLOCK_SUCCEED, "1000"),
        (TtlockBleCredentialType.FINGERPRINT, LogOperate.FR_LOCK, "1000"),
        (
            TtlockBleCredentialType.PASSCODE,
            LogOperate.KEYBOARD_PASSWORD_UNLOCK,
            "123456",
        ),
        (TtlockBleCredentialType.PASSCODE, LogOperate.PASSCODE_LOCK, "123456"),
    ],
)
async def test_mapping_uses_exact_credential_across_methods(
    hass, setup_integration, sample_virtual_key, kind, record_type, password
):
    from custom_components.ttlock_ble.credential_resolver import (
        TtlockBleCredentialResolver,
    )

    store = await async_get_credential_store(hass)
    key = TtlockBleCredentialResolver._key_of(
        sample_virtual_key.lockMac, kind, password
    )
    assert key is not None
    credential = TtlockBleKnownCredential(kind, key, "label")
    store.async_add(sample_virtual_key.lockMac, credential)
    user = await hass.auth.async_create_user("Chosen account")
    store.async_set_user_id(sample_virtual_key.lockMac, kind, key, user.id)
    async_dispatcher_send(
        hass,
        log_signal(sample_virtual_key.lockMac),
        LogEntry(
            record_number=90,
            record_type=record_type,
            operate_date=None,
            lock_battery=80,
            password=password,
        ),
    )
    await hass.async_block_till_done()
    assert _event(hass).context.user_id == user.id
    assert "123456" not in str(_event(hass).as_dict())


async def test_options_empty_credentials_abort(hass, setup_integration):
    result = await hass.config_entries.options.async_init(setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={"manage_accounts": True}
    )
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "no_credentials"


async def test_removed_credential_cannot_be_assigned(
    hass, setup_integration, sample_virtual_key
):
    store = await _seed(hass, sample_virtual_key)
    result = await hass.config_entries.options.async_init(setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={"manage_accounts": True}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={"credential": "0"}
    )
    store.async_clear(sample_virtual_key.lockMac, TtlockBleCredentialType.CARD)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={}
    )
    assert result["errors"] == {"base": "invalid_credential"}


async def test_account_deactivated_during_options_flow_is_rejected(
    hass, setup_integration, sample_virtual_key
):
    user = await hass.auth.async_create_user("Chosen")
    await _seed(hass, sample_virtual_key)
    result = await hass.config_entries.options.async_init(setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={"manage_accounts": True}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={"credential": "0"}
    )
    user.is_active = False
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={"account": user.id}
    )
    assert result["errors"] == {"base": "invalid_account"}


async def test_rekey_preserves_explicit_assignment(hass):
    store = TtlockBleCredentialStore(hass)
    mac = "AA:BB:CC:DD:EE:FF"
    before = TtlockBleKnownCredential.from_passcode(mac, "123456")
    after = TtlockBleKnownCredential.from_passcode(mac, "654321")
    store.async_add(mac, before)
    store.async_set_user_id(mac, before.credential_type, before.key, "chosen")
    store.async_rekey(mac, before, after)
    assert store.user_id_of(mac, after.credential_type, after.key) == "chosen"
    assert store.user_id_of(mac, before.credential_type, before.key) is None


async def test_rekey_does_not_overwrite_another_explicit_account(hass):
    store = TtlockBleCredentialStore(hass)
    mac = "AA:BB:CC:DD:EE:FF"
    before = TtlockBleKnownCredential.from_passcode(mac, "123456")
    after = TtlockBleKnownCredential.from_passcode(mac, "654321")
    store.async_add(mac, before)
    store.async_add(mac, after)
    store.async_set_user_id(mac, before.credential_type, before.key, "first-account")
    store.async_set_user_id(mac, after.credential_type, after.key, "second-account")
    store.async_rekey(mac, before, after)
    assert store.user_id_of(mac, after.credential_type, after.key) == "second-account"


async def test_mapping_is_scoped_to_exact_lock_and_type(hass):
    store = TtlockBleCredentialStore(hass)
    mac = "AA:BB:CC:DD:EE:FF"
    card = TtlockBleKnownCredential(TtlockBleCredentialType.CARD, "42", "42")
    store.async_add(mac, card)
    store.async_set_user_id(mac, card.credential_type, card.key, "chosen")
    assert store.user_id_of("00:11:22:33:44:55", card.credential_type, card.key) is None
    assert store.user_id_of(mac, TtlockBleCredentialType.FINGERPRINT, card.key) is None


async def test_mapped_context_is_scoped_to_one_event(
    hass, setup_integration, sample_virtual_key
):
    from homeassistant.components.event import DATA_COMPONENT

    from custom_components.ttlock_ble.event import TtlockBleLogEvent

    user = await hass.auth.async_create_user("Chosen account")
    store = await _seed(hass, sample_virtual_key)
    component = hass.data[DATA_COMPONENT]
    entity = next(e for e in component.entities if isinstance(e, TtlockBleLogEvent))
    original = Context(user_id="original-caller")
    entity.async_set_context(original)
    store.async_set_user_id(
        sample_virtual_key.lockMac, TtlockBleCredentialType.CARD, "42", user.id
    )
    state = await _record(hass, sample_virtual_key)
    assert state.context.user_id == user.id
    assert state.context.parent_id == original.id
    assert state.context.id != original.id
    assert entity._context is original
    store.async_set_user_id(
        sample_virtual_key.lockMac, TtlockBleCredentialType.CARD, "42", None
    )
    state = await _record(hass, sample_virtual_key, number=11)
    assert state.context is original


@pytest.mark.parametrize(
    "kind", [TtlockBleCredentialType.PASSCODE, TtlockBleCredentialType.FINGERPRINT]
)
async def test_equal_pin_or_fingerprint_name_never_maps_implicitly(
    hass, setup_integration, sample_virtual_key, kind
):
    from custom_components.ttlock_ble.credential_resolver import (
        TtlockBleCredentialResolver,
    )

    await hass.auth.async_create_user("Alice")
    await hass.auth.async_create_user("Alice")
    password = "123456" if kind is TtlockBleCredentialType.PASSCODE else "1000"
    key = TtlockBleCredentialResolver._key_of(
        sample_virtual_key.lockMac, kind, password
    )
    assert key is not None
    store = await async_get_credential_store(hass)
    store.async_add(
        sample_virtual_key.lockMac, TtlockBleKnownCredential(kind, key, "label")
    )
    store.async_set_name(sample_virtual_key.lockMac, kind, key, "Alice")
    record_type = (
        LogOperate.KEYBOARD_PASSWORD_UNLOCK
        if kind is TtlockBleCredentialType.PASSCODE
        else LogOperate.FR_UNLOCK_SUCCEED
    )
    async_dispatcher_send(
        hass,
        log_signal(sample_virtual_key.lockMac),
        LogEntry(
            record_number=91,
            record_type=record_type,
            operate_date=None,
            lock_battery=80,
            password=password,
        ),
    )
    await hass.async_block_till_done()
    assert _event(hass).context.user_id is None
    assert _event(hass).attributes["credential_name"] == "Alice"


async def test_changed_credential_list_does_not_retarget_selection(
    hass, setup_integration, sample_virtual_key
):
    user = await hass.auth.async_create_user("Chosen account")
    store = await _seed(hass, sample_virtual_key)
    result = await hass.config_entries.options.async_init(setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={"manage_accounts": True}
    )
    # This sorts ahead of card 42, but the submitted choice must still mean 42.
    store.async_add(
        sample_virtual_key.lockMac,
        TtlockBleKnownCredential(TtlockBleCredentialType.CARD, "7", "7"),
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={"credential": "0"}
    )
    with patch.object(hass.config_entries, "async_schedule_reload"):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], user_input={"account": user.id}
        )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert (
        store.user_id_of(sample_virtual_key.lockMac, TtlockBleCredentialType.CARD, "42")
        == user.id
    )
    assert (
        store.user_id_of(sample_virtual_key.lockMac, TtlockBleCredentialType.CARD, "7")
        is None
    )


async def test_deleted_credential_selection_cannot_target_its_replacement(
    hass, setup_integration, sample_virtual_key
):
    store = await _seed(hass, sample_virtual_key)
    result = await hass.config_entries.options.async_init(setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={"manage_accounts": True}
    )
    store.async_clear(sample_virtual_key.lockMac, TtlockBleCredentialType.CARD)
    store.async_add(
        sample_virtual_key.lockMac,
        TtlockBleKnownCredential(TtlockBleCredentialType.CARD, "7", "7"),
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={"credential": "0"}
    )
    assert result["errors"] == {"base": "invalid_credential"}
    assert (
        store.user_id_of(sample_virtual_key.lockMac, TtlockBleCredentialType.CARD, "7")
        is None
    )


async def test_cancelling_mapping_leaves_account_and_connection_option_unchanged(
    hass, setup_integration, sample_virtual_key
):
    user = await hass.auth.async_create_user("Chosen account")
    store = await _seed(hass, sample_virtual_key)
    store.async_set_user_id(
        sample_virtual_key.lockMac, TtlockBleCredentialType.CARD, "42", user.id
    )
    original_options = dict(setup_integration.options)
    result = await hass.config_entries.options.async_init(setup_integration.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        user_input={"manage_accounts": True, "permanent_connection": True},
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={"credential": "0"}
    )
    hass.config_entries.options.async_abort(result["flow_id"])
    assert dict(setup_integration.options) == original_options
    assert (
        store.user_id_of(sample_virtual_key.lockMac, TtlockBleCredentialType.CARD, "42")
        == user.id
    )


async def test_renamed_account_remains_the_explicit_identity(
    hass, setup_integration, sample_virtual_key
):
    user = await hass.auth.async_create_user("Alice")
    store = await _seed(hass, sample_virtual_key)
    store.async_set_user_id(
        sample_virtual_key.lockMac, TtlockBleCredentialType.CARD, "42", user.id
    )
    await hass.auth.async_update_user(user, name="Renamed account")
    other = await hass.auth.async_create_user("Alice")
    state = await _record(hass, sample_virtual_key)
    assert state.context.user_id == user.id
    assert state.context.user_id != other.id
    assert state.attributes["credential_name"] == "Alice"


async def test_mapping_revoked_during_account_lookup_is_not_used(
    hass, setup_integration, sample_virtual_key
):
    user = await hass.auth.async_create_user("Chosen account")
    store = await _seed(hass, sample_virtual_key)
    store.async_set_user_id(
        sample_virtual_key.lockMac, TtlockBleCredentialType.CARD, "42", user.id
    )
    original_get_user = hass.auth.async_get_user

    async def get_user(user_id):
        result = await original_get_user(user_id)
        store.async_set_user_id(
            sample_virtual_key.lockMac, TtlockBleCredentialType.CARD, "42", None
        )
        return result

    with patch.object(hass.auth, "async_get_user", side_effect=get_user):
        state = await _record(hass, sample_virtual_key)
    assert state.context.user_id is None


async def test_app_record_keeps_original_context_despite_other_credential_mapping(
    hass, setup_integration, sample_virtual_key
):
    from homeassistant.components.event import DATA_COMPONENT

    from custom_components.ttlock_ble.event import TtlockBleLogEvent

    user = await hass.auth.async_create_user("Alice")
    store = await _seed(hass, sample_virtual_key)
    store.async_set_user_id(
        sample_virtual_key.lockMac, TtlockBleCredentialType.CARD, "42", user.id
    )
    entity = next(
        e
        for e in hass.data[DATA_COMPONENT].entities
        if isinstance(e, TtlockBleLogEvent)
    )
    context = Context(user_id="original-ha-caller")
    entity.async_set_context(context)
    state = await _record(hass, sample_virtual_key, LogOperate.MOBILE_UNLOCK)
    assert state.context is context
