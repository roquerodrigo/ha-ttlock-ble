"""Admin eligibility for locally supplied and account-imported keys."""

from __future__ import annotations

from dataclasses import replace

import pytest

from custom_components.ttlock_ble.key_privileges import can_administer


@pytest.mark.parametrize(
    ("user_type", "admin_passcode", "expected"),
    [
        ("", "999999", True),
        ("", "", False),
        ("", "invalid", False),
        ("110301", "999999", True),
        ("110301", "", False),
        ("110301", "invalid", False),
        ("110302", "999999", False),
        ("unexpected", "999999", False),
    ],
)
def test_admin_eligibility(sample_virtual_key, user_type, admin_passcode, expected):
    key = replace(sample_virtual_key, userType=user_type, adminPs=admin_passcode)
    assert can_administer(key) is expected
