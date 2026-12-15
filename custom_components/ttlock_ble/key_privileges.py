"""Which lock settings a `VirtualKey` is allowed to touch, and what it may find."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ttlock_ble import LockFeature, VirtualKey


def can_administer(key: VirtualKey) -> bool:
    """
    Report whether `key` may read or change lock settings at all.

    The SDK authorizes settings with the numeric admin password. Manual
    keys have no cloud userType, so missing role metadata must not hide
    these features. Keep an explicit non-admin cloud role restricted;
    the lock still verifies the credentials during the BLE handshake.
    """
    return key.adminPs.isdigit() and (not key.userType or key.is_admin())


def may_hold(key: VirtualKey, feature: LockFeature) -> bool:
    """
    Report whether the lock behind `key` may hold a kind of credential.

    A key carrying no feature bits at all, as a manually entered one
    does, says nothing either way, so it is not taken as a refusal.
    """
    return key.feature_mask == 0 or key.has_feature(feature)
