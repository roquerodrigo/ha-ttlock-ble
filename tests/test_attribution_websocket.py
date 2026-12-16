"""Authenticated WebSocket attribution and native Activity acceptance tests."""

from __future__ import annotations

import datetime as dt
from unittest.mock import patch

import pytest
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from ttlock_ble import LockCommandResult, LogEntry, LogOperate, TTLockError

from custom_components.ttlock_ble.attribution_protocol import async_register_receiver
from custom_components.ttlock_ble.connection import log_signal
from custom_components.ttlock_ble.credential_store import async_get_credential_store
from custom_components.ttlock_ble.credential_type import TtlockBleCredentialType
from custom_components.ttlock_ble.data import TtlockBleKnownCredential

MAC = "AA:BB:CC:DD:EE:FF"
PIN = "86753091"
MOMENT = dt.datetime(2026, 12, 15, 10, 30)  # noqa: DTZ001 -- lock RTC


@pytest.fixture
async def ws(hass, hass_ws_client, setup_integration):
    return await hass_ws_client(hass)


async def _request(ws, kind, **fields):
    await ws.send_json(
        {
            "id": ws._attribution_id if hasattr(ws, "_attribution_id") else 100,
            "type": "lock_attribution/" + kind,
            "version": 1,
            **fields,
        }
    )
    response = await ws.receive_json()
    ws._attribution_id = response["id"] + 1
    return response


async def _command(ws, connection, *, service="unlock", code=PIN, record_id=100):
    connection.last_command_result = LockCommandResult(
        uid=1234, record_id=record_id, lock_time=MOMENT
    )
    connection.async_unlock.return_value = MOMENT
    connection.async_lock.return_value = MOMENT
    await ws.send_json(
        {
            "id": ws._attribution_id if hasattr(ws, "_attribution_id") else 1,
            "type": "call_service",
            "domain": "lock",
            "service": service,
            "service_data": {
                "entity_id": "lock.front_door_lock",
                **({"code": code} if code is not None else {}),
            },
        }
    )
    response = await ws.receive_json()
    ws._attribution_id = response["id"] + 1
    return response


async def _named(hass):
    store = await async_get_credential_store(hass)
    credential = TtlockBleKnownCredential.from_passcode(MAC, PIN)
    store.async_replace(MAC, TtlockBleCredentialType.PASSCODE, [credential])
    store.async_set_name(MAC, TtlockBleCredentialType.PASSCODE, credential.key, "Guest")


async def _record(
    hass, *, number=1, identity=100, kind=LogOperate.MOBILE_UNLOCK, password=None
):
    async_dispatcher_send(
        hass,
        log_signal(MAC),
        LogEntry(
            record_number=number,
            record_type=kind,
            operate_date=MOMENT,
            lock_battery=80,
            uid=1234,
            record_id=identity,
            password=password,
        ),
    )
    await hass.async_block_till_done()


async def _report(ws, context_id, **overrides):
    return await _request(
        ws,
        "report",
        **{
            "entity_id": "lock.front_door_lock",
            "action": "lock.unlock",
            "context_id": context_id,
            "source": "Google",
            **overrides,
        },
    )


def _name(hass):
    return hass.states.get("sensor.front_door_last_unlocked_by").state


async def test_complete_authenticated_flow(
    ws, hass, mock_ttlock_connection, hass_admin_user
):
    await _named(hass)
    capabilities = await _request(ws, "capabilities")
    assert capabilities["result"] == {
        "version": 1,
        "entities": ["lock.front_door_lock"],
    }
    response = await _command(ws, mock_ttlock_connection)
    assert response["success"], response
    context_id = response["result"]["context"]["id"]
    assert (await _report(ws, context_id))["result"] == {"accepted": True}
    await _record(hass)
    assert _name(hass) == "Guest (via Google)"
    state = hass.states.get("sensor.front_door_last_unlocked_by")
    assert state.context.id == context_id
    assert state.context.user_id == hass_admin_user.id
    assert PIN not in repr(state.as_dict())
    mock_ttlock_connection.async_unlock.assert_awaited_once()


@pytest.mark.parametrize(
    "overrides",
    [
        {"context_id": "wrong"},
        {"entity_id": "lock.other"},
        {"action": "lock.lock"},
        {"action": "lock.open"},
    ],
)
async def test_report_requires_every_operation_field(
    ws, mock_ttlock_connection, overrides
):
    response = await _command(ws, mock_ttlock_connection)
    context_id = response["result"]["context"]["id"]
    fields = {"context_id": context_id, **overrides}
    context_id = fields.pop("context_id")
    assert (await _report(ws, context_id, **fields))["result"] == {"accepted": False}
    mock_ttlock_connection.async_unlock.assert_awaited_once()


@pytest.mark.parametrize(
    "source", ["", " ", "x" * 129, "bad\nsource", "bad\x00source", "bad\u202esource"]
)
async def test_invalid_source_never_changes_a_command(
    ws, mock_ttlock_connection, source
):
    response = await _command(ws, mock_ttlock_connection)
    assert (await _report(ws, response["result"]["context"]["id"], source=source))[
        "result"
    ] == {"accepted": False}
    mock_ttlock_connection.async_unlock.assert_awaited_once()


@pytest.mark.parametrize(
    "source", ["Google", "  Arbitrary Δ  ", "x" * 128, "Vendor <display>"]
)
async def test_arbitrary_source_label(ws, hass, mock_ttlock_connection, source):
    await _named(hass)
    response = await _command(ws, mock_ttlock_connection)
    assert (await _report(ws, response["result"]["context"]["id"], source=source))[
        "result"
    ] == {"accepted": True}
    await _record(hass)
    assert _name(hass) == "Guest (via " + source.strip() + ")"


async def test_replay_and_nearby_operations(ws, hass, mock_ttlock_connection):
    await _named(hass)
    response = await _command(ws, mock_ttlock_connection)
    context_id = response["result"]["context"]["id"]
    assert (await _report(ws, context_id))["result"]["accepted"]
    await _record(hass)
    first = hass.states.get("sensor.front_door_last_unlocked_by")
    assert (await _report(ws, context_id))["result"]["accepted"]
    assert not (await _report(ws, context_id, source="Other"))["result"]["accepted"]
    await hass.async_block_till_done()
    assert hass.states.get(first.entity_id) is first
    await _record(hass, number=2, identity=101)
    assert _name(hass) == "unknown"
    await _record(
        hass, number=3, kind=LogOperate.KEYBOARD_PASSWORD_UNLOCK, password=PIN
    )
    assert _name(hass) == "Guest (via Keypad)"
    assert hass.states.get(first.entity_id).context.user_id is None
    mock_ttlock_connection.async_unlock.assert_awaited_once()


async def test_failed_command_has_no_report_target(ws, mock_ttlock_connection):
    mock_ttlock_connection.async_unlock.side_effect = TTLockError("unreachable")
    response = await _command(ws, mock_ttlock_connection)
    assert not response["success"]
    assert not (await _report(ws, "not-acknowledged"))["result"]["accepted"]
    mock_ttlock_connection.async_unlock.assert_awaited_once()


async def test_other_receiver_shares_commands_and_unloads_independently(ws, hass):
    hass.states.async_set("lock.other", "locked")
    calls = []

    def handler(user_id, action, context_id, source):
        calls.append((user_id, action, context_id, source))
        return True

    remove = async_register_receiver(hass, "lock.other", handler)
    assert (await _request(ws, "capabilities"))["result"]["entities"] == [
        "lock.front_door_lock",
        "lock.other",
    ]
    assert (await _report(ws, "other-context", entity_id="lock.other"))["result"][
        "accepted"
    ]
    assert len(calls) == 1
    remove()
    assert (await _request(ws, "capabilities"))["result"]["entities"] == [
        "lock.front_door_lock"
    ]


@pytest.fixture
async def activity(recorder_mock, hass, hass_client):
    start = dt_util.utcnow() - dt.timedelta(seconds=1)
    hass.config.components.add("frontend")
    with patch("homeassistant.components.frontend.async_register_built_in_panel"):
        assert await async_setup_component(hass, "logbook", {})
    client = await hass_client()

    async def read(entity_id):
        await hass.async_block_till_done()
        await recorder_mock.async_block_till_done()
        response = await client.get(
            "/api/logbook/" + start.isoformat(),
            params={"entity": entity_id, "end_time": dt_util.utcnow().isoformat()},
        )
        assert response.status == 200
        return await response.json()

    return read


async def test_late_report_corrects_display_without_retriggering_event(
    activity, ws, hass, mock_ttlock_connection
):
    await _named(hass)
    response = await _command(ws, mock_ttlock_connection)
    context_id = response["result"]["context"]["id"]
    await _record(hass)
    sensor = "sensor.front_door_last_unlocked_by"
    event = next(s.entity_id for s in hass.states.async_all("event"))
    original_timestamp = hass.states.get(event).state
    before = await activity(sensor)
    assert len([row for row in before if row.get("entity_id") == sensor]) == 1, before
    assert (await _report(ws, context_id))["result"]["accepted"]
    await hass.async_block_till_done()
    assert _name(hass) == "Guest (via Google)"
    assert hass.states.get(event).state == original_timestamp
    after = await activity(sensor)
    assert len([row for row in after if row.get("entity_id") == sensor]) == 2, after
    event_rows = await activity(event)
    assert len([row for row in event_rows if row.get("entity_id") == event]) == 1, (
        event_rows
    )


async def _operator_ws(hass, hass_ws_client):
    from homeassistant.auth.const import GROUP_ID_USER

    user = await hass.auth.async_create_user("Operator", group_ids=[GROUP_ID_USER])
    token = await hass.auth.async_create_refresh_token(user, "http://test")
    return user, await hass_ws_client(
        hass, access_token=hass.auth.async_create_access_token(token)
    )


async def test_non_admin_can_report_only_their_own_command(
    ws, hass, hass_ws_client, mock_ttlock_connection
):
    await _named(hass)
    user, other = await _operator_ws(hass, hass_ws_client)
    assert not user.is_admin
    response = await _command(other, mock_ttlock_connection)
    assert response["success"], response
    context_id = response["result"]["context"]["id"]
    assert not (await _report(ws, context_id))["result"]["accepted"]
    assert (await _report(other, context_id))["result"]["accepted"]
    await _record(hass)
    assert _name(hass) == "Guest (via Google)"
    assert (
        hass.states.get("sensor.front_door_last_unlocked_by").context.user_id == user.id
    )


async def test_read_only_cannot_discover_or_report(
    ws, hass, hass_ws_client, hass_read_only_access_token, mock_ttlock_connection
):
    response = await _command(ws, mock_ttlock_connection)
    other = await hass_ws_client(hass, access_token=hass_read_only_access_token)
    assert (await _request(other, "capabilities"))["result"]["entities"] == []
    assert not (await _report(other, response["result"]["context"]["id"]))["result"][
        "accepted"
    ]


async def test_ttl_and_bounded_map(ws, hass, mock_ttlock_connection, setup_integration):
    from dataclasses import replace

    from homeassistant.core import Context

    journal = setup_integration.runtime_data.command_journal
    response = await _command(ws, mock_ttlock_connection)
    context_id = response["result"]["context"]["id"]
    issued = journal._reports[-1][1]
    with patch(
        "custom_components.ttlock_ble.command_journal.time.monotonic",
        return_value=issued.acknowledged_at + 120,
    ):
        assert not (await _report(ws, context_id))["result"]["accepted"]
    for index in range(257):
        journal.note(
            MAC,
            replace(
                issued, context=Context(user_id=issued.context.user_id), record_id=index
            ),
        )
    assert len(journal._reports) == 256
    assert not (await _report(ws, context_id))["result"]["accepted"]


async def test_missing_ack_identity_and_rtc_are_independent(
    ws, hass, mock_ttlock_connection
):
    await _named(hass)
    response = await _command(ws, mock_ttlock_connection, record_id=None)
    assert not (await _report(ws, response["result"]["context"]["id"]))["result"][
        "accepted"
    ]
    # A failed optional RTC read must not discard the acknowledgement's identity.
    mock_ttlock_connection.async_unlock.return_value = None
    mock_ttlock_connection.last_command_result = LockCommandResult(
        uid=1234, record_id=101
    )
    await ws.send_json(
        {
            "id": 900,
            "type": "call_service",
            "domain": "lock",
            "service": "unlock",
            "service_data": {"entity_id": "lock.front_door_lock", "code": PIN},
        }
    )
    response = await ws.receive_json()
    ws._attribution_id = 901
    assert response["success"]
    assert (await _report(ws, response["result"]["context"]["id"]))["result"][
        "accepted"
    ]
    await _record(hass, identity=101)
    assert _name(hass) == "Guest (via Google)"


async def test_report_for_old_operation_does_not_rewrite_newer_display(
    ws, hass, mock_ttlock_connection
):
    await _named(hass)
    response = await _command(ws, mock_ttlock_connection)
    await _record(hass)
    await _record(hass, number=2, identity=101)
    assert _name(hass) == "unknown"
    before = hass.states.get("sensor.front_door_last_unlocked_by")
    assert (await _report(ws, response["result"]["context"]["id"]))["result"][
        "accepted"
    ]
    await hass.async_block_till_done()
    assert hass.states.get(before.entity_id) is before


async def test_unsupported_version_and_malformed_payload(ws, mock_ttlock_connection):
    for version in [0, 2, "1", True, 1.0]:
        response = await _request(ws, "capabilities", version=version)
        assert not response["success"]
    response = await _request(
        ws,
        "report",
        entity_id="lock.front_door_lock",
        action="lock.unlock",
        context_id="x",
        source=42,
    )
    assert not response["success"]
    mock_ttlock_connection.async_unlock.assert_not_awaited()


async def test_lock_action_matches_its_acknowledgement(
    ws, hass, mock_ttlock_connection
):
    await _named(hass)
    response = await _command(ws, mock_ttlock_connection, service="lock")
    context_id = response["result"]["context"]["id"]
    assert not (await _report(ws, context_id))["result"]["accepted"]
    assert (await _report(ws, context_id, action="lock.lock"))["result"]["accepted"]
    await _record(hass, kind=LogOperate.OPERATE_BLE_LOCK)
    event = next(s for s in hass.states.async_all("event"))
    assert event.attributes["credential_name"] == "Guest (via Google)"
    mock_ttlock_connection.async_lock.assert_awaited_once()
    mock_ttlock_connection.async_unlock.assert_not_awaited()


async def test_pending_operation_is_not_queued(
    ws, hass, mock_ttlock_connection, hass_admin_user
):
    import asyncio

    from homeassistant.core import Context

    started = asyncio.Event()
    finish = asyncio.Event()

    async def acknowledge():
        started.set()
        await finish.wait()
        return MOMENT

    mock_ttlock_connection.async_unlock.side_effect = acknowledge
    mock_ttlock_connection.last_command_result = LockCommandResult(
        uid=1234, record_id=100, lock_time=MOMENT
    )
    context = Context(user_id=hass_admin_user.id)
    task = hass.async_create_task(
        hass.services.async_call(
            "lock",
            "unlock",
            {"entity_id": "lock.front_door_lock", "code": PIN},
            context=context,
            blocking=True,
        )
    )
    await started.wait()
    assert not (await _report(ws, context.id))["result"]["accepted"]
    finish.set()
    await task
    journal = hass.config_entries.async_entries("ttlock_ble")[
        0
    ].runtime_data.command_journal
    assert journal._reports[-1][1].source is None
    mock_ttlock_connection.async_unlock.assert_awaited_once()


async def test_same_user_new_connection_can_report(
    ws, hass, hass_ws_client, mock_ttlock_connection
):
    response = await _command(ws, mock_ttlock_connection)
    other = await hass_ws_client(hass)
    assert (await _report(other, response["result"]["context"]["id"]))["result"][
        "accepted"
    ]


async def test_unload_removes_capability_and_pending_operations(
    ws, hass, setup_integration, mock_ttlock_connection
):
    response = await _command(ws, mock_ttlock_connection)
    context_id = response["result"]["context"]["id"]
    await hass.config_entries.async_unload(setup_integration.entry_id)
    assert (await _request(ws, "capabilities"))["result"]["entities"] == []
    assert not (await _report(ws, context_id))["result"]["accepted"]


async def test_registration_collision_does_not_override_handler(ws, hass):
    from custom_components.ttlock_ble.attribution_protocol import COMMANDS

    commands = dict(hass.data["websocket_api"])
    with pytest.raises(ValueError, match="duplicate receiver"):
        async_register_receiver(hass, "lock.front_door_lock", lambda *_: False)
    for command in COMMANDS:
        assert hass.data["websocket_api"][command] is commands[command]


async def test_existing_incompatible_protocol_does_not_break_lock(
    hass, enable_bluetooth, sample_stored_key, mock_cloud, mock_ttlock_connection
):
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.ttlock_ble.attribution_protocol import REGISTRY_KEY

    hass.data[REGISTRY_KEY] = {"version": 2, "handlers": {}}
    entry = MockConfigEntry(
        domain="ttlock_ble", data={"keys": [sample_stored_key]}, unique_id=MAC
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("lock.front_door_lock") is not None
    await hass.services.async_call(
        "lock", "unlock", {"entity_id": "lock.front_door_lock"}, blocking=True
    )
    mock_ttlock_connection.async_unlock.assert_awaited_once()


async def test_duplicate_ack_identity_is_not_used(ws, mock_ttlock_connection):
    first = await _command(ws, mock_ttlock_connection)
    await _command(ws, mock_ttlock_connection)
    assert not (await _report(ws, first["result"]["context"]["id"]))["result"][
        "accepted"
    ]


async def test_credential_name_is_sampled_during_original_command(
    ws, hass, mock_ttlock_connection
):
    await _named(hass)
    response = await _command(ws, mock_ttlock_connection)
    store = await async_get_credential_store(hass)
    credential = TtlockBleKnownCredential.from_passcode(MAC, PIN)
    store.async_set_name(
        MAC, TtlockBleCredentialType.PASSCODE, credential.key, "Renamed later"
    )
    assert (await _report(ws, response["result"]["context"]["id"]))["result"][
        "accepted"
    ]
    await _record(hass)
    assert _name(hass) == "Guest (via Google)"


async def test_no_new_source_service_or_report_secrets(
    ws, hass, mock_ttlock_connection, setup_integration
):
    from custom_components.ttlock_ble.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    assert not hass.services.has_service("ttlock_ble", "unlock_with_source")
    await _named(hass)
    response = await _command(ws, mock_ttlock_connection)
    report = await _report(ws, response["result"]["context"]["id"])
    assert report["result"] == {"accepted": True}
    await _record(hass)
    journal = setup_integration.runtime_data.command_journal
    diagnostics = await async_get_config_entry_diagnostics(hass, setup_integration)
    assert PIN not in repr(journal._reports)
    context = journal._reports[-1][1].context
    assert context is not None
    assert PIN not in repr(context.origin_event)
    assert PIN not in repr(diagnostics)
    assert PIN not in repr([s.as_dict() for s in hass.states.async_all()])


async def test_ambiguous_same_context_is_refused(
    ws, hass, mock_ttlock_connection, hass_admin_user
):
    from homeassistant.core import Context

    context = Context(user_id=hass_admin_user.id)
    mock_ttlock_connection.async_unlock.return_value = MOMENT
    for identity in [100, 101]:
        mock_ttlock_connection.last_command_result = LockCommandResult(
            uid=1234, record_id=identity
        )
        await hass.services.async_call(
            "lock",
            "unlock",
            {"entity_id": "lock.front_door_lock"},
            blocking=True,
            context=context,
        )
    assert not (await _report(ws, context.id))["result"]["accepted"]


@pytest.mark.parametrize("code", [None, "wrong-pin", PIN])
async def test_unknown_person_stays_unknown_with_source(
    ws, hass, mock_ttlock_connection, code
):
    # No named credential exists, even when a code is supplied.
    response = await _command(ws, mock_ttlock_connection, code=code)
    assert response["success"], response
    assert (await _report(ws, response["result"]["context"]["id"]))["result"][
        "accepted"
    ]
    await _record(hass)
    sensor = hass.states.get("sensor.front_door_last_unlocked_by")
    event = next(s for s in hass.states.async_all("event"))
    assert sensor.state == "unknown"
    assert sensor.attributes["source"] == "Google"
    assert event.attributes.get("credential_name") is None
    assert event.attributes["source"] == "Google"


async def test_no_operation_after_sender_pin_rejection_has_no_report_target(
    ws, mock_ttlock_connection
):
    # The Matter PIN gate belongs to the sender: rejection means no HA call.
    assert not (await _report(ws, "no-service-call-context"))["result"]["accepted"]
    mock_ttlock_connection.async_unlock.assert_not_awaited()
    mock_ttlock_connection.async_lock.assert_not_awaited()


async def test_overlapping_callers_keep_exact_sources_and_contexts(
    ws, hass, hass_ws_client, mock_ttlock_connection, hass_admin_user
):
    import asyncio

    await _named(hass)
    user, other = await _operator_ws(hass, hass_ws_client)
    started = asyncio.Event()
    release = asyncio.Event()
    count = 0

    async def acknowledge():
        nonlocal count
        count += 1
        identity = 100 + count
        if count == 1:
            started.set()
            await release.wait()
        mock_ttlock_connection.last_command_result = LockCommandResult(
            uid=1234, record_id=identity, lock_time=MOMENT
        )
        return MOMENT

    mock_ttlock_connection.async_unlock.side_effect = acknowledge
    first_task = asyncio.create_task(_command(ws, mock_ttlock_connection))
    await started.wait()
    second_task = asyncio.create_task(_command(other, mock_ttlock_connection))
    await asyncio.sleep(0)
    release.set()
    first, second = await asyncio.gather(first_task, second_task)
    first_context = first["result"]["context"]["id"]
    second_context = second["result"]["context"]["id"]
    assert first_context != second_context
    assert (await _report(ws, first_context))["result"]["accepted"]
    assert (await _report(other, second_context, source="Other controller"))["result"][
        "accepted"
    ]
    await _record(hass, identity=101)
    sensor = hass.states.get("sensor.front_door_last_unlocked_by")
    assert sensor.state == "Guest (via Google)"
    assert sensor.context.user_id == hass_admin_user.id
    await _record(hass, number=2, identity=102)
    sensor = hass.states.get(sensor.entity_id)
    assert sensor.state == "Guest (via Other controller)"
    assert sensor.context.user_id == user.id
    await _record(hass, number=3, identity=103)
    sensor = hass.states.get(sensor.entity_id)
    assert sensor.state == "unknown"
    assert sensor.context.user_id is None
    assert "source" not in sensor.attributes
    assert mock_ttlock_connection.async_unlock.await_count == 2
