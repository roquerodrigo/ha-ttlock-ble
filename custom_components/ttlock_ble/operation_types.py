"""Successful operation types, shared by event classification and attribution."""

from __future__ import annotations

from ttlock_ble import LogOperate

UNLOCK_RECORD_TYPES: frozenset[int] = frozenset(
    {
        LogOperate.MOBILE_UNLOCK,
        LogOperate.SERVER_UNLOCK,
        LogOperate.KEYBOARD_PASSWORD_UNLOCK,
        LogOperate.IC_UNLOCK_SUCCEED,
        LogOperate.FR_UNLOCK_SUCCEED,
        LogOperate.BONG_UNLOCK,
        LogOperate.GATEWAY_UNLOCK,
        LogOperate.WIRELESS_KEY_FOB,
        LogOperate.WIRELESS_KEY_PAD,
        LogOperate.REMOTE_CONTROL_KEY,
        LogOperate.OPERATE_KEY_UNLOCK,
        LogOperate.DOOR_SENSOR_UNLOCK,
        LogOperate.QR_CODE_UNLOCK_SUCCESS,
        LogOperate.FACE_3D_UNLOCK_SUCCESS,
        LogOperate.APP_AUTH_KEY_UNLOCK_SUCCESS,
        LogOperate.GATEWAY_AUTH_KEY_UNLOCK_SUCCESS,
        LogOperate.DOUBLE_CHECK_KEY_UNLOCK,
        LogOperate.DOUBLE_CHECK_PASSCODE_UNLOCK,
        LogOperate.DOUBLE_CHECK_FINGER_PRINT_UNLOCK,
        LogOperate.DOUBLE_CHECK_CARD_UNLOCK,
        LogOperate.DOUBLE_CHECK_FACE_UNLOCK,
        LogOperate.DOUBLE_CHECK_KEY_FOB_UNLOCK,
        LogOperate.DOUBLE_CHECK_PALM_VEIN_UNLOCK,
        LogOperate.PALM_VEIN_UNLOCK_SUCCESS,
        LogOperate.ADMIN_CODE_UNLOCK,
        LogOperate.THIRD_DEVICE_UNLOCK_SUCCESS,
        LogOperate.HIGH_TEMPERATURE_UNLOCK,
        LogOperate.LOW_BATTERY_AUTO_UNLOCK,
    },
)

LOCK_RECORD_TYPES: frozenset[int] = frozenset(
    {
        LogOperate.OPERATE_BLE_LOCK,
        LogOperate.PASSCODE_LOCK,
        LogOperate.IC_LOCK,
        LogOperate.FR_LOCK,
        LogOperate.DOOR_SENSOR_LOCK,
        LogOperate.OPERATE_KEY_LOCK,
        LogOperate.APP_DEAD_LOCK,
        LogOperate.FACE_3D_LOCK,
        LogOperate.PALM_VEIN_LOCK,
        LogOperate.THIRD_DEVICE_LOCK_SUCCESS,
        LogOperate.QR_CODE_LOCK_SUCCESS,
    },
)
