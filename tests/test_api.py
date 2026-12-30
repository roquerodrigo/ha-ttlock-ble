from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import httpx2
import pytest
from ttlock_ble import CLOUD_APPS, CloudConnectionError, CloudError, SliderCheckError

from custom_components.ttlock_ble.api import TtlockBleApiClient
from custom_components.ttlock_ble.exceptions import (
    TtlockBleApiClientAuthenticationError,
    TtlockBleApiClientCommunicationError,
    TtlockBleApiClientError,
    TtlockBleApiClientSliderCheckError,
    TtlockBleApiClientVerificationRequiredError,
)


def _client(mock_cloud: MagicMock) -> TtlockBleApiClient:
    """Wrap the patched TTLockCloud instance in a fresh TtlockBleApiClient."""
    return TtlockBleApiClient(
        httpx_client=MagicMock(spec=httpx2.AsyncClient),
        cloud_app="dlock_xp",
    )


@pytest.mark.parametrize("cloud_app", ["dlock_xp", "schlage_breeze"])
def test_client_signs_in_as_the_selected_app(cloud_app: str) -> None:
    httpx_client = MagicMock(spec=httpx2.AsyncClient)
    with patch("custom_components.ttlock_ble.api.TTLockCloud") as cls:
        TtlockBleApiClient(httpx_client=httpx_client, cloud_app=cloud_app)
    cls.for_app.assert_called_once_with(CLOUD_APPS[cloud_app], client=httpx_client)


def test_communication_error_is_api_error() -> None:
    assert issubclass(
        TtlockBleApiClientCommunicationError,
        TtlockBleApiClientError,
    )


def test_auth_error_is_api_error() -> None:
    assert issubclass(
        TtlockBleApiClientAuthenticationError,
        TtlockBleApiClientError,
    )


def test_verification_required_is_api_error() -> None:
    assert issubclass(
        TtlockBleApiClientVerificationRequiredError,
        TtlockBleApiClientError,
    )


def test_api_error_is_exception() -> None:
    assert issubclass(TtlockBleApiClientError, Exception)


async def test_login_happy_path(mock_cloud: MagicMock) -> None:
    await _client(mock_cloud).async_login("user@example.com", "pw")
    mock_cloud.discover_site.assert_awaited_once()
    mock_cloud.login.assert_awaited_once_with("user@example.com", "pw")


async def test_login_swallows_discover_site_cloud_error(mock_cloud: MagicMock) -> None:
    mock_cloud.discover_site = AsyncMock(side_effect=CloudError({"errmsg": "no site"}))
    await _client(mock_cloud).async_login("u", "p")
    mock_cloud.login.assert_awaited_once_with("u", "p")


async def test_login_maps_minus_1014_to_verification_required(
    mock_cloud: MagicMock,
) -> None:
    mock_cloud.login = AsyncMock(
        side_effect=CloudError({"errorCode": -1014, "errmsg": "new device"}),
    )
    with pytest.raises(TtlockBleApiClientVerificationRequiredError):
        await _client(mock_cloud).async_login("u", "p")


async def test_login_maps_other_cloud_error_to_auth(mock_cloud: MagicMock) -> None:
    mock_cloud.login = AsyncMock(
        side_effect=CloudError({"errorCode": -2003, "errmsg": "bad password"}),
    )
    with pytest.raises(TtlockBleApiClientAuthenticationError):
        await _client(mock_cloud).async_login("u", "p")


async def test_login_maps_connection_error_to_communication(
    mock_cloud: MagicMock,
) -> None:
    mock_cloud.login = AsyncMock(
        side_effect=CloudConnectionError(
            {"message": "Failed to reach the TTLock cloud: no route"}
        )
    )
    with pytest.raises(
        TtlockBleApiClientCommunicationError, match="Failed to reach the TTLock cloud"
    ):
        await _client(mock_cloud).async_login("u", "p")


async def test_request_verification_code_happy(mock_cloud: MagicMock) -> None:
    await _client(mock_cloud).async_request_verification_code("user@example.com")
    mock_cloud.request_login_verification_code.assert_awaited_once_with(
        "user@example.com",
        x_width=0,
    )


async def test_request_verification_code_unclassifiable_error_stays_generic(
    mock_cloud: MagicMock,
) -> None:
    """A body with no errcode says nothing about the credentials."""
    mock_cloud.request_login_verification_code = AsyncMock(
        side_effect=CloudError({"errmsg": "blocked"}),
    )
    with pytest.raises(TtlockBleApiClientError) as raised:
        await _client(mock_cloud).async_request_verification_code("x")
    assert type(raised.value) is TtlockBleApiClientError


async def test_request_verification_code_connection_error_becomes_communication(
    mock_cloud: MagicMock,
) -> None:
    mock_cloud.request_login_verification_code = AsyncMock(
        side_effect=CloudConnectionError({"message": "unreachable"}),
    )
    with pytest.raises(TtlockBleApiClientCommunicationError):
        await _client(mock_cloud).async_request_verification_code("x")


async def test_request_verification_code_sends_the_slider_position(
    mock_cloud: MagicMock,
) -> None:
    await _client(mock_cloud).async_request_verification_code("x", slider_position=486)
    mock_cloud.request_login_verification_code.assert_awaited_once_with(
        "x",
        x_width=486,
    )


async def test_request_verification_code_slider_refusal(mock_cloud: MagicMock) -> None:
    mock_cloud.request_login_verification_code = AsyncMock(
        side_effect=SliderCheckError({"errorCode": -3018, "alert": "Check failed"}),
    )
    with pytest.raises(TtlockBleApiClientSliderCheckError, match="Check failed"):
        await _client(mock_cloud).async_request_verification_code("x")


async def test_get_slider_challenge_returns_what_cloud_returns(
    mock_cloud: MagicMock,
) -> None:
    mock_cloud.get_slider_challenge = AsyncMock(return_value="puzzle")
    result = await _client(mock_cloud).async_get_slider_challenge("x")
    assert result == "puzzle"


async def test_get_slider_challenge_connection_error_becomes_communication(
    mock_cloud: MagicMock,
) -> None:
    mock_cloud.get_slider_challenge = AsyncMock(
        side_effect=CloudConnectionError({"message": "down"}),
    )
    with pytest.raises(TtlockBleApiClientCommunicationError):
        await _client(mock_cloud).async_get_slider_challenge("x")


async def test_validate_new_device_happy(mock_cloud: MagicMock) -> None:
    await _client(mock_cloud).async_validate_new_device_and_login(
        "user", "pw", "123456"
    )
    mock_cloud.validate_new_device.assert_awaited_once_with("user", "123456")
    mock_cloud.login.assert_awaited_once_with("user", "pw")


async def test_validate_new_device_rejected_code_becomes_auth(
    mock_cloud: MagicMock,
) -> None:
    """A server-reported errcode is a rejection, and reads as one."""
    mock_cloud.validate_new_device = AsyncMock(
        side_effect=CloudError({"errcode": -2012, "errmsg": "bad code"}),
    )
    with pytest.raises(TtlockBleApiClientAuthenticationError):
        await _client(mock_cloud).async_validate_new_device_and_login(
            "u", "p", "000000"
        )


async def test_validate_new_device_connection_error_becomes_communication(
    mock_cloud: MagicMock,
) -> None:
    mock_cloud.validate_new_device = AsyncMock(
        side_effect=CloudConnectionError({"message": "unreachable"})
    )
    with pytest.raises(TtlockBleApiClientCommunicationError):
        await _client(mock_cloud).async_validate_new_device_and_login("u", "p", "1")


async def test_list_keys_returns_what_cloud_returns(
    mock_cloud: MagicMock,
    sample_virtual_key,
) -> None:
    mock_cloud.list_keys = AsyncMock(return_value=[sample_virtual_key])
    result = await _client(mock_cloud).async_list_keys()
    assert result == [sample_virtual_key]


async def test_list_keys_expired_session_becomes_auth(mock_cloud: MagicMock) -> None:
    mock_cloud.list_keys = AsyncMock(
        side_effect=CloudError({"errcode": -2019, "errmsg": "session"}),
    )
    with pytest.raises(TtlockBleApiClientAuthenticationError):
        await _client(mock_cloud).async_list_keys()


async def test_list_keys_connection_error_becomes_communication(
    mock_cloud: MagicMock,
) -> None:
    mock_cloud.list_keys = AsyncMock(
        side_effect=CloudConnectionError({"message": "unreachable"})
    )
    with pytest.raises(TtlockBleApiClientCommunicationError):
        await _client(mock_cloud).async_list_keys()


@pytest.mark.parametrize("status", [500, 502, 503, 429, 408])
def test_classify_maps_transport_failures_to_communication(status: int) -> None:
    """An outage or a rate limit must never read as a wrong password."""
    err = CloudError({"http_status": status, "text": "boom"})
    classified = TtlockBleApiClient._classify_cloud_error(err)
    assert isinstance(classified, TtlockBleApiClientCommunicationError)


@pytest.mark.parametrize("status", [401, 403])
def test_classify_maps_unauthorized_statuses_to_auth(status: int) -> None:
    err = CloudError({"http_status": status, "text": "nope"})
    classified = TtlockBleApiClient._classify_cloud_error(err)
    assert isinstance(classified, TtlockBleApiClientAuthenticationError)


def test_classify_keeps_an_unidentified_body_generic() -> None:
    """No errcode and no status: nothing here blames the credentials."""
    classified = TtlockBleApiClient._classify_cloud_error(
        CloudError({"message": "no uid in login response"}),
    )
    assert type(classified) is TtlockBleApiClientError


def test_classify_still_detects_the_2fa_errcode() -> None:
    classified = TtlockBleApiClient._classify_cloud_error(
        CloudError({"errorCode": -1014, "errmsg": "new device"}),
    )
    assert isinstance(classified, TtlockBleApiClientVerificationRequiredError)


def test_classify_maps_an_unreachable_cloud_to_communication() -> None:
    """A request that never got an answer is an outage, not a wrong password."""
    classified = TtlockBleApiClient._classify_cloud_error(
        CloudConnectionError({"message": "Failed to reach the TTLock cloud"}),
    )
    assert isinstance(classified, TtlockBleApiClientCommunicationError)
