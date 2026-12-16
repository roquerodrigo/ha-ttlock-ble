"""All named credential methods use the same exact-owner account matching."""

from __future__ import annotations

import pytest
from homeassistant.auth.const import GROUP_ID_USER
from ttlock_ble import LogEntry, LogOperate

from custom_components.ttlock_ble.command_journal import TtlockBleCommandJournal
from custom_components.ttlock_ble.credential_resolver import TtlockBleCredentialResolver
from custom_components.ttlock_ble.credential_store import async_get_credential_store
from custom_components.ttlock_ble.credential_type import TtlockBleCredentialType
from custom_components.ttlock_ble.data import TtlockBleKnownCredential
from tests.test_attribution_websocket import MAC, PIN, _record

pytest_plugins = ("tests.test_attribution_websocket",)

METHODS = [
    (LogOperate.KEYBOARD_PASSWORD_UNLOCK, "86753091"),
    (LogOperate.PASSCODE_LOCK, "86753091"),
    (LogOperate.FR_UNLOCK_SUCCEED, "2752513"),
    (LogOperate.FR_LOCK, "2752513"),
    (LogOperate.IC_UNLOCK_SUCCEED, "3819472054"),
    (LogOperate.IC_LOCK, "3819472054"),
    (LogOperate.WIRELESS_KEY_FOB, "key-fob-1"),
    (LogOperate.WIRELESS_KEY_PAD, "wireless-keypad-1"),
    (LogOperate.FACE_3D_UNLOCK_SUCCESS, "face-1"),
    (LogOperate.PALM_VEIN_UNLOCK_SUCCESS, "palm-1"),
    (LogOperate.QR_CODE_UNLOCK_SUCCESS, "qr-1"),
    (LogOperate.OPERATE_KEY_UNLOCK, "key-1"),
    (LogOperate.GATEWAY_UNLOCK, "gateway-credential-1"),
    (LogOperate.MOBILE_UNLOCK, "app-credential-1"),
]


async def _known(hass, record_type, identifier, name="Guest"):
    store = await async_get_credential_store(hass)
    kind = TtlockBleCredentialType.of_record(record_type)
    key = TtlockBleCredentialResolver._key_of(MAC, kind, identifier)
    assert kind is not None
    assert key is not None
    store.async_replace(MAC, kind, [TtlockBleKnownCredential(kind, key, "Credential")])
    store.async_set_name(MAC, kind, key, name)
    return store


@pytest.mark.parametrize(("record_type", "identifier"), METHODS)
async def test_every_named_method_gets_the_owner_badge(
    hass, setup_integration, record_type, identifier
):
    from unittest.mock import patch

    from custom_components.ttlock_ble.data import TtlockBleLogCredential

    owner = await hass.auth.async_create_user("Guest", group_ids=[GROUP_ID_USER])
    store = await async_get_credential_store(hass)
    resolver = await TtlockBleCredentialResolver.async_create(
        hass, store, TtlockBleCommandJournal()
    )
    # The badge consumes a resolved owner, independent of credential method.
    # This does not claim this integration can enroll/name every hardware type.
    resolved = TtlockBleLogCredential(
        credential_type=TtlockBleCredentialType.of_record(record_type),
        identifier="credential",
        name="Guest",
        person_name="Guest",
    )
    record = LogEntry(
        record_number=1,
        record_type=record_type,
        lock_battery=80,
        operate_date=None,
        password=identifier,
    )
    with patch.object(resolver, "resolve", return_value=resolved):
        credential = await resolver.async_resolve(hass, MAC, record)
    assert credential.context.user_id == owner.id
    assert credential.context.parent_id is None


@pytest.mark.parametrize(("record_type", "identifier"), METHODS[:6])
async def test_native_activity_uses_credential_owner_for_physical_methods(
    activity, hass, setup_integration, record_type, identifier
):
    owner = await hass.auth.async_create_user("Guest", group_ids=[GROUP_ID_USER])
    await _known(hass, record_type, identifier)
    await _record(hass, kind=record_type, password=identifier)
    event = next(s for s in hass.states.async_all("event"))
    assert event.context.user_id == owner.id
    rows = await activity(event.entity_id)
    assert rows[-1]["context_user_id"] == owner.id
    if "unlock" in record_type.name.lower():
        sensor = hass.states.get("sensor.front_door_last_unlocked_by")
        assert sensor.context.user_id == owner.id
        assert (await activity(sensor.entity_id))[-1]["context_user_id"] == owner.id


@pytest.mark.parametrize("names", [[], ["guest"], ["Guest", "Guest"]])
async def test_physical_unknown_or_ambiguous_owner_keeps_no_account(
    activity, hass, setup_integration, names
):
    for name in names:
        await hass.auth.async_create_user(name, group_ids=[GROUP_ID_USER])
    await _known(hass, LogOperate.KEYBOARD_PASSWORD_UNLOCK, PIN)
    await _record(hass, kind=LogOperate.KEYBOARD_PASSWORD_UNLOCK, password=PIN)
    sensor = hass.states.get("sensor.front_door_last_unlocked_by")
    assert sensor.state == "Guest (via Keypad)"
    assert sensor.context.user_id is None
    assert "context_user_id" not in (await activity(sensor.entity_id))[-1]


@pytest.mark.parametrize(
    "record_type",
    [
        LogOperate.ERROR_PASSWORD_UNLOCK,
        LogOperate.KEYBOARD_MODIFY_PASSWORD,
        LogOperate.ADD_IC,
    ],
)
async def test_failed_or_management_records_do_not_claim_owner_as_operator(
    hass, setup_integration, record_type
):
    await hass.auth.async_create_user("Guest", group_ids=[GROUP_ID_USER])
    identifier = PIN if record_type != LogOperate.ADD_IC else "3819472054"
    store = await _known(hass, record_type, identifier)
    resolver = await TtlockBleCredentialResolver.async_create(
        hass, store, TtlockBleCommandJournal()
    )
    record = LogEntry(
        record_number=1,
        record_type=record_type,
        lock_battery=80,
        operate_date=None,
        password=identifier,
    )
    credential = await resolver.async_resolve(hass, MAC, record)
    assert credential.context is None


async def test_different_method_owners_and_delayed_lookup_stay_in_order(
    activity, hass, setup_integration, monkeypatch
):
    import asyncio

    from homeassistant.helpers.dispatcher import async_dispatcher_send

    from custom_components.ttlock_ble.connection import log_signal
    from tests.test_attribution_websocket import MOMENT

    guest = await hass.auth.async_create_user("Guest", group_ids=[GROUP_ID_USER])
    bob = await hass.auth.async_create_user("Bob", group_ids=[GROUP_ID_USER])
    await _known(hass, LogOperate.KEYBOARD_PASSWORD_UNLOCK, PIN)
    await _known(hass, LogOperate.IC_UNLOCK_SUCCEED, "42", name="Bob")
    original = TtlockBleCredentialResolver.async_resolve
    started = asyncio.Event()
    release = asyncio.Event()
    waiting = 0

    async def delayed(self, ha, mac, record):
        nonlocal waiting
        if record.record_number == 1:
            waiting += 1
            if waiting == 2:
                started.set()
            await release.wait()
        return await original(self, ha, mac, record)

    monkeypatch.setattr(TtlockBleCredentialResolver, "async_resolve", delayed)
    for number, kind, identifier in [
        (1, LogOperate.KEYBOARD_PASSWORD_UNLOCK, PIN),
        (2, LogOperate.IC_UNLOCK_SUCCEED, "42"),
    ]:
        async_dispatcher_send(
            hass,
            log_signal(MAC),
            LogEntry(
                record_number=number,
                record_type=kind,
                lock_battery=80,
                operate_date=MOMENT,
                password=identifier,
            ),
        )
        if number == 1:
            await started.wait()
    release.set()
    await hass.async_block_till_done()
    sensor = hass.states.get("sensor.front_door_last_unlocked_by")
    assert sensor.state == "Bob (via Card)"
    assert sensor.context.user_id == bob.id
    rows = [
        row
        for row in await activity(sensor.entity_id)
        if row.get("state") in ["Guest (via Keypad)", "Bob (via Card)"]
    ]
    assert [row["state"] for row in rows] == ["Guest (via Keypad)", "Bob (via Card)"]
    assert [row["context_user_id"] for row in rows] == [guest.id, bob.id]


async def test_keypad_record_is_not_retained_with_a_full_pin(hass, setup_integration):
    await hass.auth.async_create_user("Guest", group_ids=[GROUP_ID_USER])
    await _known(hass, LogOperate.KEYBOARD_PASSWORD_UNLOCK, PIN)
    await _record(hass, kind=LogOperate.KEYBOARD_PASSWORD_UNLOCK, password=PIN)
    sensor = hass.data["sensor"].get_entity("sensor.front_door_last_unlocked_by")
    event_state = next(state for state in hass.states.async_all("event"))
    event = hass.data["event"].get_entity(event_state.entity_id)
    assert sensor._last_record is None
    assert event._last_record is None
    assert PIN not in repr(hass.states.get(sensor.entity_id).as_dict())
    assert PIN not in repr(event_state.as_dict())
