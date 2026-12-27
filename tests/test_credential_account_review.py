"""Independent review regressions for native Activity and delayed account lookups."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from ttlock_ble import LogEntry, LogOperate

from custom_components.ttlock_ble.connection import log_signal
from custom_components.ttlock_ble.credential_type import TtlockBleCredentialType
from custom_components.ttlock_ble.data import TtlockBleKnownCredential
from tests.test_credential_accounts import _record, _seed


@pytest.fixture
async def activity(recorder_mock, hass, hass_client):
    start = dt_util.utcnow() - timedelta(seconds=1)
    hass.config.components.add("frontend")
    with patch("homeassistant.components.frontend.async_register_built_in_panel"):
        assert await async_setup_component(hass, "logbook", {})
    client = await hass_client()

    async def read(entity_id):
        await hass.async_block_till_done()
        await recorder_mock.async_block_till_done()
        response = await client.get(
            "/api/logbook/" + start.isoformat(), params={"entity": entity_id}
        )
        assert response.status == 200
        return [r for r in await response.json() if r.get("entity_id") == entity_id]

    return read


@pytest.mark.parametrize("assigned", [True, False])
async def test_native_activity_explicit_account_then_unmapped(
    activity, hass, setup_integration, sample_virtual_key, assigned
):
    owner = await hass.auth.async_create_user("Selected account")
    store = await _seed(hass, sample_virtual_key)
    store.async_set_user_id(
        sample_virtual_key.lockMac,
        TtlockBleCredentialType.CARD,
        "42",
        owner.id if assigned else None,
    )
    first = await _record(hass, sample_virtual_key)
    store.async_set_user_id(
        sample_virtual_key.lockMac, TtlockBleCredentialType.CARD, "42", None
    )
    second = await _record(hass, sample_virtual_key, number=11)
    rows = await activity(second.entity_id)
    assert len(rows) == 2
    if assigned:
        assert rows[0]["context_user_id"] == owner.id
    else:
        assert "context_user_id" not in rows[0]
    assert "context_user_id" not in rows[1]
    assert first.attributes == second.attributes


@pytest.mark.parametrize("change", ["remove", "rename"])
async def test_receipt_name_survives_change_during_account_lookup(
    hass, setup_integration, sample_virtual_key, change
):
    owner = await hass.auth.async_create_user("Selected account")
    store = await _seed(hass, sample_virtual_key)
    store.async_set_user_id(
        sample_virtual_key.lockMac, TtlockBleCredentialType.CARD, "42", owner.id
    )
    started = asyncio.Event()
    release = asyncio.Event()
    original = hass.auth.async_get_user

    async def delayed(user_id):
        started.set()
        await release.wait()
        return await original(user_id)

    with patch.object(hass.auth, "async_get_user", side_effect=delayed):
        async_dispatcher_send(
            hass,
            log_signal(sample_virtual_key.lockMac),
            LogEntry(
                record_number=50,
                record_type=LogOperate.IC_UNLOCK_SUCCEED,
                operate_date=None,
                lock_battery=80,
                password="42",
            ),
        )
        await started.wait()
        if change == "remove":
            store.async_remove(
                sample_virtual_key.lockMac,
                TtlockBleKnownCredential(TtlockBleCredentialType.CARD, "42", "42"),
            )
        else:
            store.async_set_name(
                sample_virtual_key.lockMac,
                TtlockBleCredentialType.CARD,
                "42",
                "Renamed",
            )
        release.set()
        await hass.async_block_till_done()
    state = next(s for s in hass.states.async_all("event") if "log" in s.entity_id)
    assert state.context.user_id == (None if change == "remove" else owner.id)
    assert state.attributes["credential_name"] == "Alice"
