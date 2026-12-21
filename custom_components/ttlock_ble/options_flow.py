"""Options flow for ttlock_ble."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

import probatio
from homeassistant.config_entries import ConfigFlowResult, OptionsFlowWithReload
from homeassistant.helpers import selector

from .const import CONF_PERMANENT_CONNECTION
from .credential_store import async_get_credential_store
from .credential_tracker import TRACKED_CREDENTIAL_TYPES

if TYPE_CHECKING:
    from .credential_type import TtlockBleCredentialType
    from .data import (
        TtlockBleConfigEntry,
        TtlockBleCredentialAccountInput,
        TtlockBleOptionsData,
    )


class TtlockBleOptionsFlow(OptionsFlowWithReload):
    """Options flow for TTLock BLE; a changed option reloads the entry."""

    _options: TtlockBleOptionsData
    _credentials: dict[str, tuple[str, TtlockBleCredentialType, str]] | None = None
    _selected: tuple[str, TtlockBleCredentialType, str]

    async def async_step_init(
        self,
        user_input: TtlockBleOptionsData | None = None,
    ) -> ConfigFlowResult:
        """Manage the options."""
        if user_input is not None:
            self._options = {
                "permanent_connection": user_input.get("permanent_connection", False)
            }
            if user_input.get("manage_accounts", False):
                return await self.async_step_credential()
            return self.async_create_entry(title="", data=dict(self._options))

        current_permanent_connection: bool = self.config_entry.options.get(
            CONF_PERMANENT_CONNECTION,
            False,
        )

        return self.async_show_form(
            step_id="init",
            data_schema=probatio.Schema(
                {
                    probatio.Optional(
                        CONF_PERMANENT_CONNECTION,
                        default=current_permanent_connection,
                    ): selector.BooleanSelector(),
                    probatio.Optional(
                        "manage_accounts", default=False
                    ): selector.BooleanSelector(),
                },
            ),
        )

    async def async_step_credential(
        self,
        user_input: TtlockBleCredentialAccountInput | None = None,
    ) -> ConfigFlowResult:
        """Choose a stored credential belonging to this entry."""
        store = await async_get_credential_store(self.hass)
        previous_choices = self._credentials or {}
        self._credentials = {}
        options: list[selector.SelectOptionDict] = []
        entry = cast("TtlockBleConfigEntry", self.config_entry)
        for lock in entry.runtime_data.virtual_keys:
            for kind in TRACKED_CREDENTIAL_TYPES:
                for credential in store.known(lock.lockMac, kind) or []:
                    value = str(len(options))
                    self._credentials[value] = (lock.lockMac, kind, credential.key)
                    name = store.name_of(lock.lockMac, kind, credential.key)
                    options.append(
                        {
                            "value": value,
                            "label": f"{lock.lockAlias} / {kind} / {credential.label}"
                            + (f" / {name}" if name else ""),
                        }
                    )
        if not options:
            return self.async_abort(reason="no_credentials")
        errors: dict[str, str] = {}
        if user_input is not None:
            selected = previous_choices.get(user_input.get("credential", ""))
            if selected is not None and store.label_of(*selected) is not None:
                self._selected = selected
                return await self.async_step_account()
            errors["base"] = "invalid_credential"
        return self.async_show_form(
            step_id="credential",
            errors=errors,
            data_schema=probatio.Schema(
                {
                    probatio.Required("credential"): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=options, mode=selector.SelectSelectorMode.DROPDOWN
                        )
                    )
                }
            ),
        )

    async def async_step_account(
        self,
        user_input: TtlockBleCredentialAccountInput | None = None,
    ) -> ConfigFlowResult:
        """Explicitly assign an active account, or remove the association."""
        users = [
            user
            for user in await self.hass.auth.async_get_users()
            if user.is_active and not user.system_generated
        ]
        valid_users = {user.id for user in users}
        errors: dict[str, str] = {}
        store = await async_get_credential_store(self.hass)
        if user_input is not None:
            user_id = user_input.get("account") or None
            if user_id is not None and user_id not in valid_users:
                errors["base"] = "invalid_account"
            elif store.label_of(*self._selected) is None:
                errors["base"] = "invalid_credential"
            else:
                store.async_set_user_id(*self._selected, user_id)
                return self.async_create_entry(title="", data=dict(self._options))
        options: list[selector.SelectOptionDict] = [
            {"value": user.id, "label": f"{user.name or user.id} ({user.id})"}
            for user in users
        ]
        schema = probatio.Schema(
            {
                probatio.Optional("account"): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=options, mode=selector.SelectSelectorMode.DROPDOWN
                    )
                )
            }
        )
        current = store.user_id_of(*self._selected)
        if current in valid_users:
            schema = self.add_suggested_values_to_schema(schema, {"account": current})
        return self.async_show_form(
            step_id="account", errors=errors, data_schema=schema
        )
