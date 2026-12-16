"""TtlockBleCredentialResolver — whose credential an operation record was."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Self

from homeassistant.helpers.translation import async_get_translations

from ttlock_ble import LogOperate

from .account_badge import async_badge_context
from .const import DOMAIN
from .credential_type import TtlockBleCredentialType
from .data import TtlockBleEnrolledFingerprint, TtlockBleLogCredential
from .data.known_credential import passcode_key
from .lock_command import TtlockBleLockCommand
from .operation_types import LOCK_RECORD_TYPES, UNLOCK_RECORD_TYPES

if TYPE_CHECKING:
    from collections.abc import Mapping

    from homeassistant.core import Context, HomeAssistant

    from ttlock_ble import LogEntry

    from .command_journal import TtlockBleCommandJournal
    from .credential_store import TtlockBleCredentialStore

HOME_ASSISTANT_NAME = "Home Assistant"

# Record types whose `password` field is a working door code rather than an
# identifier. The SDK reuses one field for keypad codes, card numbers,
# fingerprint ids and fob MACs; only the first are secret, and an HA event
# or state attribute lands in the recorder database and is readable through
# the API by any user, so those never leave this module.
PASSCODE_RECORD_TYPES: frozenset[int] = frozenset(
    {
        LogOperate.KEYBOARD_PASSWORD_UNLOCK,
        LogOperate.KEYBOARD_MODIFY_PASSWORD,
        LogOperate.KEYBOARD_REMOVE_SINGLE_PASSWORD,
        LogOperate.ERROR_PASSWORD_UNLOCK,
        LogOperate.KEYBOARD_REMOVE_ALL_PASSWORDS,
        LogOperate.KEYBOARD_PASSWORD_KICKED,
        LogOperate.USE_DELETE_CODE,
        LogOperate.PASSCODE_EXPIRED,
        LogOperate.SPACE_INSUFFICIENT,
        LogOperate.PASSCODE_IN_BLACK_LIST,
        LogOperate.PASSCODE_LOCK,
        LogOperate.PASSCODE_UNLOCK_FAILED_LOCK_REVERSE,
        LogOperate.DOUBLE_CHECK_PASSCODE_UNLOCK,
        LogOperate.ADMIN_CODE_UNLOCK,
        LogOperate.ADD_PASSCODE_SUCCESSFULLY,
    },
)

# Commands sent over BLE by an app holding an eKey, by what they asked of
# the bolt. This integration and the official app signed in to the same
# account are filed alike, user id included.
BLE_APP_RECORD_COMMANDS: dict[int, TtlockBleLockCommand] = {
    LogOperate.MOBILE_UNLOCK: TtlockBleLockCommand.UNLOCK,
    LogOperate.APP_UNLOCK_FAILED_LOCK_REVERSE: TtlockBleLockCommand.UNLOCK,
    LogOperate.OPERATE_BLE_LOCK: TtlockBleLockCommand.LOCK,
    LogOperate.APP_DEAD_LOCK: TtlockBleLockCommand.LOCK,
}


# These records identify the credential being managed, not the input method
# used by whoever created or changed it.
_MANAGEMENT_RECORD_TYPES: frozenset[int] = frozenset(
    {
        LogOperate.ADD_FR,
        LogOperate.DELETE_FR_SUCCEED,
        LogOperate.CLEAR_FR_SUCCEED,
        LogOperate.ADD_IC,
        LogOperate.DELETE_IC_SUCCEED,
        LogOperate.CLEAR_IC_SUCCEED,
        LogOperate.KEYBOARD_MODIFY_PASSWORD,
        LogOperate.KEYBOARD_REMOVE_SINGLE_PASSWORD,
        LogOperate.KEYBOARD_REMOVE_ALL_PASSWORDS,
        LogOperate.KEYBOARD_PASSWORD_KICKED,
        LogOperate.ADD_PASSCODE_SUCCESSFULLY,
        LogOperate.FACE_3D_ADD_SUCCESS,
        LogOperate.FACE_3D_DELETE_SUCCESS,
        LogOperate.FACE_3D_CLEAR_SUCCESS,
        LogOperate.PALM_VEIN_ADD_SUCCESS,
        LogOperate.PALM_VEIN_DELETE_SUCCESS,
        LogOperate.PALM_VEIN_CLEAR_SUCCESS,
    }
)


class TtlockBleCredentialResolver:
    """Tells the type, identifier and name of the credential behind a record."""

    def __init__(
        self,
        credentials: TtlockBleCredentialStore,
        commands: TtlockBleCommandJournal,
        *,
        method_labels: Mapping[str, str],
        name_format: str,
    ) -> None:
        """Bind to the names given to credentials and to the commands sent."""
        self._credentials = credentials
        self._commands = commands
        self._method_labels = method_labels
        self._name_format = name_format

    @classmethod
    async def async_create(
        cls,
        hass: HomeAssistant,
        credentials: TtlockBleCredentialStore,
        commands: TtlockBleCommandJournal,
    ) -> Self:
        """Load localized attribution labels for a record consumer."""
        translations = await async_get_translations(
            hass, hass.config.language, "common", {DOMAIN}
        )
        prefix = f"component.{DOMAIN}.common.methods."
        methods = {
            key.removeprefix(prefix): value
            for key, value in translations.items()
            if key.startswith(prefix)
        }
        return cls(
            credentials,
            commands,
            method_labels=methods,
            name_format=translations[f"component.{DOMAIN}.common.attribution"],
        )

    def _display_name(self, name: str, method: str) -> str:
        return self._name_format.format(name=name, method=self._method_labels[method])

    def resolve(self, mac: str, record: LogEntry) -> TtlockBleLogCredential:
        """Return what `record`, read from the lock `mac`, says about its credential."""
        credential_type = TtlockBleCredentialType.of_record(record.record_type)
        key = self._key_of(mac, credential_type, record.password)
        return TtlockBleLogCredential(
            credential_type=credential_type,
            identifier=self._identifier_of(mac, record, credential_type, key),
            name=self._name_of(mac, record, credential_type, key),
            context=self._context_of(mac, record),
            source=self._source_of(mac, record),
            person_name=self._person_name_of(mac, record, credential_type, key),
        )

    async def async_resolve(
        self, hass: HomeAssistant, mac: str, record: LogEntry
    ) -> TtlockBleLogCredential:
        """Resolve any successful credential method's owner independently."""
        credential = self.resolve(mac, record)
        if credential.context is not None or record.record_type not in (
            UNLOCK_RECORD_TYPES | LOCK_RECORD_TYPES
        ):
            return credential
        context = await async_badge_context(hass, credential.person_name, None)
        return replace(credential, context=context)

    def _person_name_of(
        self,
        mac: str,
        record: LogEntry,
        kind: TtlockBleCredentialType | None,
        key: str | None,
    ) -> str | None:
        if kind is not None and key is not None:
            return self._credentials.name_of(mac, kind, key)
        command = BLE_APP_RECORD_COMMANDS.get(record.record_type)
        if command is None:
            return None
        issued = self._commands.find_record(
            mac, command, record.uid, record.record_id, record.record_number
        )
        return issued.person_name if issued is not None else None

    def _context_of(self, mac: str, record: LogEntry) -> Context | None:
        """Return a caller context only for an exactly matched BLE command."""
        command = BLE_APP_RECORD_COMMANDS.get(record.record_type)
        if command is None:
            return None
        issued = self._commands.find_record(
            mac, command, record.uid, record.record_id, record.record_number
        )
        return (issued.badge_context or issued.context) if issued is not None else None

    def _source_of(self, mac: str, record: LogEntry) -> str | None:
        command = BLE_APP_RECORD_COMMANDS.get(record.record_type)
        if command is None:
            return None
        issued = self._commands.find_record(
            mac, command, record.uid, record.record_id, record.record_number
        )
        return issued.source if issued is not None else None

    def _identifier_of(
        self,
        mac: str,
        record: LogEntry,
        credential_type: TtlockBleCredentialType | None,
        key: str | None,
    ) -> str | None:
        """
        Return what a record may show of its credential.

        A passcode shows only the label of one already known, never the
        code, and nothing at all for a code the lock refused.
        """
        if record.record_type not in PASSCODE_RECORD_TYPES:
            return record.password
        if credential_type is not TtlockBleCredentialType.PASSCODE or key is None:
            return None
        return self._credentials.label_of(mac, credential_type, key)

    def _name_of(
        self,
        mac: str,
        record: LogEntry,
        credential_type: TtlockBleCredentialType | None,
        key: str | None,
    ) -> str | None:
        if credential_type is not None and key is not None:
            name = self._credentials.name_of(mac, credential_type, key)
            if name is not None and record.record_type not in _MANAGEMENT_RECORD_TYPES:
                return self._display_name(name, credential_type.value)
            return name
        return self._home_assistant_name_of(mac, record)

    def _home_assistant_name_of(self, mac: str, record: LogEntry) -> str | None:
        """
        Name a Home Assistant command from its matched journal entry.

        A supplied, named passcode takes precedence over the HA caller because
        some controllers do not provide a person as HA's user context.
        UID zero preserves the historical generic Home Assistant fallback.
        It never identifies a person and is not proof of the calling app.
        """
        command = BLE_APP_RECORD_COMMANDS.get(record.record_type)
        if command is None:
            return None
        issued = self._commands.find_record(
            mac, command, record.uid, record.record_id, record.record_number
        )
        if issued is not None and issued.person_name is not None:
            method = issued.source or self._method_labels["home_assistant"]
            return self._name_format.format(name=issued.person_name, method=method)
        if issued is not None:
            if issued.source is None and issued.user_name is not None:
                return self._display_name(issued.user_name, "home_assistant")
            return (
                None
                if issued.source is not None
                else self._method_labels["home_assistant"]
            )
        if record.uid == 0:
            return HOME_ASSISTANT_NAME
        return None

    @staticmethod
    def _key_of(
        mac: str,
        credential_type: TtlockBleCredentialType | None,
        password: str | None,
    ) -> str | None:
        """Return the store key of the credential a record names, if it has one."""
        if not password:
            return None
        if credential_type is TtlockBleCredentialType.FINGERPRINT:
            if not password.isdigit():
                return None
            fingerprint = TtlockBleEnrolledFingerprint.from_number(int(password))
            return None if fingerprint is None else fingerprint.token
        if credential_type is TtlockBleCredentialType.CARD:
            return password
        if credential_type is TtlockBleCredentialType.PASSCODE:
            return passcode_key(mac, password)
        return None
