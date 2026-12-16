# CLAUDE.md

## Always read `CODE_STYLE.md` first

Before creating, renaming or restructuring any file/class/function, **read [`CODE_STYLE.md`](./CODE_STYLE.md)**. It is the single source of truth for conventions: language, file organisation, naming, typing, properties vs `__init__`, imports, docstrings, comments, coordinator pattern, diagnostics layout, translations, lint workflow.

## Verification workflow

**After every code change, always run lint then tests, in that order, before declaring the task done:**

```bash
uv run ruff format --check . && uv run ruff check . && uv run mypy custom_components/ttlock_ble && uv run pytest
```

- `ruff format --check .`, `ruff check .` and `mypy custom_components/ttlock_ble` enforce formatting, linting and strict typing. Fix any failure and re-run before moving on.
- `pytest` runs with the `--cov` flags (configured in `pyproject.toml`) and enforces the coverage gate. Both ruff and mypy configuration also live in `pyproject.toml`.

Both gates mirror CI (`.github/workflows/ci.yml`). Skip this only when the change literally cannot affect lint or tests (e.g., README-only edits).

## Bumping the Home Assistant version

The Home Assistant version is pinned in two places and **must be updated together**, otherwise CI, HACS and the test harness drift apart:

1. `pyproject.toml` — the `dependency-groups.dev` list pins both `homeassistant==<X.Y.Z>` (runtime/CI lint + mypy) and `pytest-homeassistant==<X.Y.Z>` (the test harness Home Assistant publishes itself, versioned with the core and pinning its own `homeassistant`; the two pins must be equal, otherwise lint and tests resolve different cores).
2. `hacs.json` — `"homeassistant": "<X.Y.Z>"` (minimum HA core enforced by HACS; it follows the dev-group pin).

Run `uv sync --all-groups` after bumping so `uv.lock` picks up the new pins.

`pytest` and `pytest-asyncio` are not pinned directly: the harness pins them, so they move with it. `pytest-cov` does not come with the harness and is pinned in `pyproject.toml`. Dependabot ignores both `homeassistant` and the harness.

The Bluetooth and USB stack in the dev group (`aiohasupervisor`, `aiousbwatcher`, `bleak`, `bluetooth-adapters`, `dbus-fast`, `habluetooth`, `serialx`) is pinned by Home Assistant's own `bluetooth`, `usb` and `hassio` components (`usb` imports `hassio`, whose `aiohasupervisor` no package in the dev group brings), so Dependabot ignores it too (`.github/dependabot.yml`): a Home Assistant bump must move those pins to the versions the new release ships, or the suite runs against a stack Home Assistant never installs.

## The `ttlock-ble` SDK pin

This integration wraps the sibling repo [`ttlock-ble`](https://github.com/roquerodrigo/ttlock-ble), which owns all BLE protocol/crypto logic and the cloud login client. The pin lives in **two places that can drift**:

- `custom_components/ttlock_ble/manifest.json` → `requirements: ["ttlock-ble==<version>"]` — this is what HACS/HA actually installs for end users.
- `pyproject.toml` → `dependency-groups.dev` → `"ttlock-ble==<version>"` — this is what lint/mypy/pytest run against locally and in CI.

If these two pins diverge, the tests would pass against an SDK version users never get — `tests/test_packaging.py` fails the suite when they differ. A breaking change in the SDK's public API (`TTLockCloud`, `TTLockClient`, `VirtualKey`, `CloudError`, the `disconnected_callback` signature) requires bumping both pins together, then re-running lint + tests here — the SDK repo's own release does not by itself update anything on this side.

Dependabot bumps only the `pyproject.toml` pin; on its own pull requests `.github/workflows/manifest-requirements.yml` copies every tested `==` pin over to `manifest.json` and pushes the commit. A bump made by hand gets no such help and must edit both files.

## Architecture

### Entry typing

State lives on `entry.runtime_data` (auto-discarded on unload), never on `hass.data`.

The four stores are the deliberate exception: `record_store.py`, `device_description_store.py`, `clock_sync_store.py` and `credential_store.py` each expose a `singleton`-decorated getter, so one instance is shared per Home Assistant instance rather than per entry. Their files are keyed by MAC and hold every lock of every entry, and an instance writes the whole file from what it loaded — two of them would take turns dropping what the other had written since.

### Config flow surface

`config_flow.py` implements the user-facing steps, sharing one module-level `_credentials_schema` builder for the credential ones and one `_manual_key_schema` for the manual one:

- `async_step_user` — a menu, nothing else: the entry can come from a cloud account or from a key entered by hand.
- `async_step_bluetooth` / `async_step_bluetooth_confirm` — the discovery entry point (see below); the confirm step is the same two-option menu, with the lock already identified.
- `async_step_cloud` — the credential step (named `user` before the menu existed); also asks which TTLock-based app the account belongs to (`CLOUD_APPS` in the SDK), stored as `cloud_app`. Sets unique_id from the username — prefixed with the app for any app but the default, since the same email can hold unrelated accounts in two apps, while the default keeps the bare username older entries carry — and aborts on duplicate. Branches to `async_step_verify_code` when the cloud rejects the login with the 2FA "new device" error code. Reauth and reconfigure never ask for the app: they sign in as the one stored on the entry, `dlock_xp` when it predates the field.
- `async_step_verify_code` — second step of the 2FA branch; submits the emailed code via `_async_validate_code_and_login` and finalizes entry creation on success.
- `async_step_reauth` / `async_step_reauth_confirm` — HA's reauth entry points. Nothing in this integration currently raises `ConfigEntryAuthFailed` to trigger them automatically — the coordinator and `connection.py` only ever talk BLE after setup, never the cloud again — so today these steps are reachable only by manually starting a reauth flow for the entry. `async_update_reload_and_abort` rotates credentials in place on success.
- `async_step_manual` — takes a key obtained outside the cloud (see below); unique_id is the lock's MAC.
- `async_step_reconfigure` — lets the user edit credentials via the integration's three-dot menu, no delete-and-re-add cycle. **Branches on how the entry was created**: an entry with no `username` has no account to re-prompt for, so it goes to `async_step_reconfigure_manual` and re-opens the key form pre-filled instead.

### Bluetooth discovery

`manifest.json` carries one matcher, `manufacturer_id: 773` with `connectable: false`. 773 is `0x0305`: bleak splits the two leading bytes of the manufacturer data off as the company id, and on a V3 lock those bytes are the protocol type and version themselves. `connectable: false` is what lets a lock heard only through a non-connectable proxy still raise the flow. `loader.py`'s `async_get_bluetooth` reads custom integrations' manifests, so no core-side registration is involved.

Four things shape the flow:

- **The matcher is deliberately broad and the flow is what narrows it.** A manufacturer id is not proof of anything, so `async_step_bluetooth` runs `decode_lock_advertisement` and aborts with `not_a_lock` unless the payload decodes *and* the address it carries matches the one it was heard from — the same cross-check the tracker applies, which is why that decoder is now a module-level function in `advertisement.py` shared by the tracker, the manual key form and the flow.
- **Both collision checks run.** `_abort_if_unique_id_configured` catches a manual entry, whose unique id is the MAC; `_abort_if_lock_configured` catches a cloud entry, whose unique id is the account. Without the second, a lock already managed through an account would keep offering itself as a new discovery.
- **Discovery never completes an entry on its own.** The advertisement carries the address and the frame header, never the AES and unlock keys — those exist only in a TTLock account or in whatever provisioned the lock locally. So the confirm step is the ordinary menu, and the manual form is pre-filled from the advertisement (`_discovered_defaults`), which also removes the class of typo the header cross-check exists to catch.
- **The cloud branch is bound to the lock that was found.** `_discovered_lock_missing_from` rejects an account whose key set does not contain the discovered MAC, because the flow was started from a card naming one lock: creating an entry for a different set of locks and leaving that one unconfigured is not what the user asked for. Started from `async_step_user` there is no discovery, and the check is inert.

Locks older than the 5.3 header are out of reach here — that branch of the decoder reads the protocol type at `raw[4]` under a company id we have no sample of — and they stay on the manual entry point. A TTLock belonging to somebody else, in range, also raises a discovery card; Home Assistant's own "Ignore" is the answer, as it is for every passive BLE integration.

### Manual key entry

`manual_key.py` defines `TtlockBleManualKey`, for locks initialised by a local BLE bridge and never registered in a TTLock account. It asks only for what reaches the wire — MAC, AES key, unlock key, optional admin passcode, and the five frame-header integers — because the rest of what the cloud returns per key is never read: `payload_check_user_time()` is called with no arguments, so uid and lockFlagPos go out zeroed and the dates are the firmware's "permanent key" literals whatever the validity window said.

Four things are load-bearing:

- **The unlock key and admin passcode are stored verbatim.** The cloud path runs them through `decode_password()`; a locally obtained one is already plain, and decoding it again would corrupt it.
- **The AES key is normalised to continuous hex on save.** The form accepts more separators than the library's `hex_key_to_bytes` parses (which takes comma, dot or continuous only), so a space-separated paste would be accepted and then fail at the first connection.
- **The advertisement cross-checks the frame header.** Protocol type, version and scene are compared against what the lock broadcasts when it is in range, turning a typo into a form error instead of a lock that never answers. `group_id`/`org_id` are not in the advertisement and cannot be checked this way.
- **A lock already held by another entry is rejected.** `_abort_if_lock_configured` scans the stored keys of every entry, because a cloud entry's unique id is the account, not the MAC — without it the same lock could be added twice and the second entry would silently collide on entity unique ids and get no entities. Both directions are checked: `async_step_manual` for a single MAC, and `_abort_if_any_lock_configured` over every key a cloud login returns. The reconfigure paths pass `ignore_entry_id` so an entry never collides with itself.

`username`/`password` are `NotRequired` on `TtlockBleConfigData` for exactly this reason; anything reading them must cope with their absence.

`async_step_reauth_confirm` and `async_step_reconfigure` both funnel through the shared `_async_step_credentials_for_entry` body, which applies `_abort_if_unique_id_mismatch` first — the entry is keyed by the account, so credentials for a *different* account are a mistake, not a re-authentication — then logs in and calls `async_update_reload_and_abort`. `async_step_reconfigure_manual` may change the MAC, which is that entry's unique id, so it moves the unique id along with it. `async_get_options_flow` returns `TtlockBleOptionsFlow` from `options_flow.py` (one class per file).

Every cloud call in the flow, `_async_fetch_keys` included, maps its exceptions onto form errors rather than letting them escape; `_classify_cloud_error` only reports an authentication failure when the cloud actually rejected the request, so an outage or a rate limit no longer reads as a wrong password.

### Options flow

`options_flow.py` exposes a single option, `permanent_connection` (bool; default off). Changing it reloads the entry, because `TtlockBleOptionsFlow` is an `OptionsFlowWithReload`. The entry registers no update listener: Home Assistant reports one as deprecated when a reauth or reconfigure flow reloads the entry itself. There is no polling interval and no reconnect pacing to configure: nothing connects unless a command needs the lock, the lock advertises records worth reading, or this option asks for a session to be held open.

### API client

`api.py` exposes `TtlockBleApiClient`, a thin async wrapper around the SDK's `TTLockCloud` used only by the config flow (cloud login + 2FA + key sync). `_classify_cloud_error` maps the SDK's `CloudError` body onto the `exceptions/` classes by inspecting `errorCode` / `errcode` (-1014 → the 2FA branch). Runtime BLE state never goes through this client — that path is `connection.py` → SDK `TTLockClient` → bleak.

### BLE connection layer

`connection.py` defines `TtlockBleConnection`, one per `VirtualKey`. Each owns:

- A long-lived `TTLockClient` (the SDK).
- An `asyncio.Lock` serializing query/lock/unlock commands.
- A reconnect maintain loop driven by an `asyncio.Event` the SDK's `disconnected_callback` toggles.
- A maintain loop that only runs for `permanent_connection`, reading real state immediately after connecting and waiting `PERMANENT_STATE_REFRESH_SECONDS` between completed reads. Reads keep idle firmware responsive and reconcile missing notifications; their battery impact is unmeasured. A drop wakes the loop immediately; failures retain exponential backoff. The loop also reads the operation log after every (re)connect and every push: a held session silences the lock's advertisements, and with them the unsynced-records flag `coordinator.py` reads the log on, so without this the records of operations at the door would wait for the next command. Without the option there are no periodic reads or background reconnects.
- A push listener registered before `connect()` and removed if connection setup fails. Notifications can arrive after subscription but before `connect()` returns.
- Queried positions are dispatched on `ttlock_ble_state_read_<mac>` with their monotonic observation time, separately from push events. The lock entity adopts them through `_adopt`, preserving stale-reading rejection and command settle windows; a periodic read must not be treated as a bolt-completion notification.
- A dispatcher forwarder: any push event the SDK emits is fanned out on `ttlock_ble_event_<mac>` so the lock, sensor, and event entities can subscribe. The BLE drop is announced from bleak's own callback, not from the teardown that follows the cooldown, so the connectivity sensor does not claim a live link for five minutes after the link died.
- A retry timer for the operation log: a read that did not reach the lock leaves the advertised records flag up, and the lock then repeats the very same payload, which HA's bluetooth manager does not forward a second time. Waiting for another advertisement to retry therefore waits forever, so `coordinator.py` arms a timer instead and cancels it when an advertisement reports the flag down.
- Backlog seeding: on a lock with no restored cursor, the first operation-log fetch that actually reaches it only fills `_seen_records` and dispatches nothing. The lock returns everything unsynced since its last cursor sync, and replaying that history as live events would fire automations for unlocks from days ago. Tying it to a *successful* fetch matters — a lock out of range at setup must not spend its seeding pass on a poll that read nothing. `record_store.py` persists the cursor, so the pass runs once per lock rather than once per HA start; keying it to the start is what made a restart swallow whatever happened at the door just after it.
- A connect step that catches every exception, not just `TTLockError`: the SDK leaves `start_notify` unwrapped, so bleak's own `BleakError` escaped the wrapper each command path relies on, and the half-open session is closed rather than left to the firmware's idle timeout.
- A refusal to reconnect after `async_stop`: a late caller would otherwise take the lock's single central slot with no maintain loop left to release it.

`coordinator.py` overrides `async_shutdown` to cancel both timer dicts. Nothing else does, and the log retry re-arms itself while the lock still advertises unsynced records — a flag only an advertisement lowers, and the subscription that would deliver one is gone by the time an entry unloads. Left armed, the retry outlived the entry, kept the coordinator and its connections alive with it, and logged against a lock the user may have removed, every cooldown, for the rest of the run.

### Last-seen sensor

`sensor.py`'s `TtlockBleLastSeenSensor` re-reads `async_last_service_info` on a timer of its own instead of following the advertisement callback. The timer is deliberately not `should_poll`: on a `CoordinatorEntity` polling calls `async_request_refresh`, which opens a BLE session — turning a read of local memory into a connection to the lock every refresh interval. HA's bluetooth manager does not dispatch an advertisement whose payload matches the previous one, and an idle lock repeats the same bytes for as long as nothing about it changes — so a callback-driven sensor stops moving exactly while the lock is healthy. The manager updates `_all_history` before that short-circuit, so the history is the honest source. The stored time is monotonic and is cached against on read, otherwise every poll would walk the timestamp and write a new state for an advertisement that never changed.

### Connection quality sensors

`sensor.py` adds four diagnostics per lock. `TtlockBleSignalStrengthSensor` reads the RSSI and scanner of the last advertisement from `async_last_service_info` on the same kind of timer as the last-seen sensor, for the same reasons. `TtlockBleSignalQualitySensor` subclasses it to report the same reading as a percentage (`rssi_to_percentage`, −100 → 0%, −50 → 100%), as a separate entity because `SensorDeviceClass.SIGNAL_STRENGTH` only accepts decibel units. `TtlockBleConnectTimeSensor` and `TtlockBleConnectionSuccessRateSensor` read `TtlockBleConnectionQuality` (`connection_quality.py`), which `connection.py` feeds from `_async_ensure_connected_locked` and announces on `ttlock_ble_quality_<mac>`. Two choices shape it:

- **Only attempts that reached the radio count.** A lock no scanner has heard is never dialled; counting that as a failure would make the rate report presence, which is the last-seen sensor's job, and an idle lock out of the connectable scanners' recent history would read as a broken link.
- **The window lives in memory.** It is the last `CONNECTION_ATTEMPT_WINDOW` attempts of this run; a rate carried across a restart would describe a link that may since have changed proxy.

### Passive advertisement tracking

`advertisement.py` defines `TtlockBleAdvertisementTracker`, subscribed per MAC through HA's `async_register_callback`. The firmware folds the bolt position, a "new records pending" flag and the battery percentage into the manufacturer data of every advertisement, so `LockAdvertisement.from_manufacturer_data` (SDK) turns them into state for free.

This is the **only** channel that reports an auto-lock: the firmware writes no operation-log record for it, and the lock drops the BLE session it pushes events on within seconds of going idle. The same applies to anything done from the official app or the keypad while we are not connected.

Three details are load-bearing:

- The decoded trailing address must equal the lock's MAC. A payload long enough to decode is not proof it is a TTLock payload, and that address is the only field whose value can be checked independently.
- An advertisement that decodes reaches the entities via `async_set_updated_data`. Nothing here opens a session and nothing falls back to one.
- Its battery may lower the sensor, never raise it. About a minute after a BLE session the firmware advertises once with the battery byte set to the standard GATT battery characteristic, which some firmware hard-codes to 100%. The snapshot carries `battery_advertised` so the sensor can tell; a rise, fresh batteries included, comes from the lock's own reply on a poll or a push.

An advertisement we cannot decode, or one from a dormant lock, carries no bolt position. While none is known at all the coordinator reads one over BLE — being heard is proof the lock is in range, which is the one moment a connect is worth attempting — rate-limited by `STATE_PROBE_COOLDOWN_SECONDS` so a lock that keeps refusing is not connected to on every advertisement it sends, and disarmed the moment a position becomes known. Until the lock is heard awake the entity reports `unknown`, which is what is actually known — the bolt position is not something anyone can state before the lock does.

The diagnostics dump carries the last advertisement per lock, raw bytes included, with `decoded: null` when the payload does not match the layout we know — that is what makes a "state never updates" report answerable without a round trip.

### Device description

`device_description_store.py` keeps, per MAC, the model, hardware and firmware strings the lock answers over the standard BLE Device Information Service (`get_device_info()` in the SDK). Four things shape it:

- **Nothing connects for them.** The read rides on a poll that just reached the lock, in `coordinator.py`'s `_async_describe`. A lock only grants a session while it is awake, and hardware strings are not worth waking one for.
- **Once per Home Assistant run, not once ever.** The values are static until a firmware upgrade changes them, so the store is what a restart displays, and the first successful poll of each run re-reads and replaces it.
- **An unknown field is left unset on `device_info`, not spelled as `None`.** `DeviceInfo` is a dataclass whose unset fields hold the `Undefined` sentinel, and every field set is written to the registry device — `None` included, since only an unset field means "leave this alone". Spelling out an unknown version blanked what a poll had already stamped and reverted the model to the protocol fallback, on any entity re-registration before the store had an answer. Fields are set as attributes: the mapping-style access left over from the TypedDict is deprecated and stops working in Home Assistant 2027.12.
- **The registry device is updated in place.** An entity's `device_info` is only read when the entity is registered, so a description learned mid-run would otherwise wait for the next restart to appear. A field the lock did not answer is left untouched rather than blanked — `entity.py` falls back to the key's protocol version for the model, which beats an empty one.

### Clock alignment

The lock stamps every operation-log record from an RTC it keeps itself: no NTP, no gateway, and no offset stored alongside the value. Home Assistant reads those stamps as local time, so a drifted clock files a whole day of door events at the wrong hour. `coordinator.py`'s `_async_align_clock` is what keeps them honest, and four things shape it:

- **Nothing connects for it.** Like `_async_describe`, the comparison rides a session another read just opened — a poll that reached the lock, or an advertised operation-log read that landed. The log path is the one that matters on a mostly idle lock: every use of the door writes a record, and the read that follows is a session for free. It is deliberately in the `else` of that read's `try`, because a read that failed is no proof of a session and must not reach the retry bookkeeping in the `finally`.
- **Once a day, paced from disk.** `clock_sync_store.py` keeps the timestamp per MAC. The answer moves by seconds a day, and holding the pacing only in memory would re-read on every restart. After a correction, a readback determines only whether the next check should retry in five minutes. `TtlockBleClockSync.drift_seconds` remains the original measured drift, so the diagnostic records what prompted the correction. A failed write or readback also gets the five-minute retry.
- **The reference is the midpoint of the read, and the write takes a fresh one.** A BLE round trip through a proxy costs seconds — enough that charging all of it to the lock reports a healthy clock as drifted by more than the SDK's 2 s default. `CLOCK_DRIFT_THRESHOLD_SECONDS` is 30 s for the same reason. This is also why `sync_time()` is not used: it captures its reference before the read and then writes that same, now stale, value.
- **Reading is unauthenticated; writing is not.** `get_lock_time` needs no handshake, so a lock reached through a key with no admin password still reports its drift — the integration just cannot correct it. `TtlockBleClockDriftSensor` publishes the measured drift as a diagnostic, `unknown` until a session has carried a comparison.

### Lock entity

`lock.py` reports the transitional states the platform defines — `locking` and `unlocking` — from the moment a command starts until the bolt stops, which is seconds: a BLE session has to be opened, the lock has to answer, and the bolt keeps travelling after it does. Four things keep that honest:

- A successful command opens a settle window. It ends on the state push the lock sends once the bolt has stopped, adopted whatever it says, or after `COMMAND_SETTLE_SECONDS` if that push never comes, when the lock is queried once more. Inside the window a reading that contradicts the commanded state is suppressed, since it was taken while the bolt was still moving.
- A command that fails clears the flags in `finally`. A command also ends in `asyncio.CancelledError` (HA cancels the service call when the client that issued it disconnects), and `LockEntity.state` ranks `is_locking` above `is_locked`, so any escape that skipped the reset left the entity claiming a movement that had ended.
- `_command_lock` serializes the bookkeeping. The BLE layer's lock orders the round trips only; without an entity-level one, the first of two concurrent commands to finish published a settled state while the second was still turning the bolt.
- `jammed`, `open` and `opening` are never reported. The firmware exposes no jam signal — only a bolt position and a success/failure byte — and has no latch command distinct from unlocking, so any value there would be a guess.

`connection.py` converts everything that is not already a `TTLockError` into one, because the SDK's command path leaks `BleakError` from an unwrapped `write_gatt_char`, a bare `RuntimeError` from a rejected `checkUserTime`, and `ValueError` from the decrypt step.

### Event entity

`event.py` republishes decoded `LogEntry` records. Every `LogOperate` the SDK knows is accounted for: the four buckets plus `UNBUCKETED_RECORD_TYPES`, an explicit list of records no bucket describes honestly (storage full, reboot, `illegal_unlock`, door left open, a two-factor verification step). A test asserts the union covers the enum, so a record type added to the SDK later fails the suite instead of quietly becoming `other`. Note that an auto-lock produces no record at all — the firmware writes none — which is why the advertisement channel is the only way to see one. The SDK carries keypad codes, card numbers, fingerprint ids and fob MACs in one `password` field; only the first are secret, so `PASSCODE_RECORD_TYPES` lists the record types whose value is a working door code and those never reach an event attribute. An attribute lands in the recorder database and is readable through the API by any user, admin or not. `credential_resolver.py` turns a record into a `TtlockBleLogCredential`: its `credential_type` (`TtlockBleCredentialType.of_record`, an explicit record-type list per credential), its identifier and its name. The identifier is the `password` field, except for `PASSCODE_RECORD_TYPES`, where it is the label of a known passcode and nothing for any other code. The name comes from `credential_store.py`, under the key the record maps to: a fingerprint record's 6-byte id is the number the official app shows, so `TtlockBleEnrolledFingerprint.from_number` turns it back into the fingerprint's token; a card record carries the card number the list reads; a passcode record carries the code, which `passcode_key` digests. A BLE app record receives a command's caller or supplied passcode name only when its UID and record ID match the successful bolt-command acknowledgement preserved by the SDK. Nearby timestamps are not evidence of command identity. Missing acknowledgement identity and duplicate identities among issued commands produce no personal match. `lock.py` records the acknowledgement identity with the caller metadata. The acknowledgement's local timestamp is retained; a separate clock read is a fallback for older replies, never proof of attribution. This requires the companion SDK change that returns `LockCommandResult`; the stock pinned release does not yet export it. The journal lives in memory, so a record first read after a restart is not attributed. A record with `uid == 0` retains the generic `Home Assistant` fallback without a personal match; this legacy label does not prove the originating app; gateway records are left out, since their uid comes from the cloud. The event entity and the last-unlocked-by sensor share the resolver, so both say the same thing about a record.

### Last unlocked by

`sensor.py`'s `TtlockBleLastUnlockedBySensor` follows the same log signal as the event entity and keeps the last unlock record: its state is the credential's name, then its identifier, then `unknown`. Three things shape it:

- **A door-sensor record does not count.** `DOOR_SENSOR_UNLOCK` is in the `unlock` bucket, but it reports the door opening after whoever unlocked it, and would replace that person with nobody.
- **An older record never replaces a newer one.** One read can carry several records, and a restored state may be newer than the first records read after a restart.
- **It is a `RestoreSensor`.** An unlock may not come for days, and `unknown` after every restart would read as nobody having unlocked.

### Sound switch

`switch.py` toggles the lock's keypad/lock beep. Two constraints shape it. Its value comes from the coordinator, which reads the setting with `get_lock_sound()` on a session opened for something else — the poll after a command, or an advertised operation-log read that landed — never by connecting for it, and at most once per `SOUND_CHECK_INTERVAL_SECONDS`, because the read costs the admin handshake and the official app is the only thing that changes the setting behind our back. A write the lock accepted is adopted straight away through `async_note_sound_enabled`, and the next paced read confirms it. Until either has happened the entity reports `unknown`. And it is only created for a key that `can_administer` (`key_privileges.py`: both `is_admin()` and an `adminPs`): the firmware gates the command and the read behind CHECK_ADMIN, and a manual-key entry usually has neither, where the entity could only ever fail — the coordinator applies the same test before reading, so such a key is never asked.

### Credentials

Every fingerprint, card and passcode a lock is known to hold gets a `text` entity on the lock's own device, named after its number — a passcode after its first digit and last two only — and holding the name of whose it is. An admin key also gets a count sensor per listed kind and a refresh button. Five things shape it:

- **The store is the source of truth.** `credential_store.py` keeps, per MAC and per `TtlockBleCredentialType`, every known credential as a `TtlockBleKnownCredential` (`key` to match it by, `label` to show it with) and the name given to it. The text entities read and write the names there, and the credential resolver reads them for log events. Nothing depends on an entity being enabled or on the state machine.
- **Fingerprints and cards come from complete lists.** The coordinator reads them with `get_fingerprints()` and `get_cards()` on the same sessions and the same terms as the sound setting (admin keys only, at most once per `CREDENTIAL_CHECK_INTERVAL_SECONDS`), only for the kinds `may_hold` allows — a key with no feature bits at all, as a manual one, is asked for everything. Each list replaces the stored one, keeping the names of what is still enrolled. The pacing moves once any list landed, so a list the lock refuses waits for the interval instead of being asked on every session; the refresh button forces a read and raises unless every list landed.
- **Passcodes come from the operation log.** `get_passcodes()` leaves out a passcode the official app generated offline until it has been used, so its result is only added to what is known. `passcode_ledger.py` follows every lock's log, for any key, and learns a passcode from an accepted use or an addition, moves its name along on a change, and forgets it on a deletion, an expiry, a blacklisting or a clear-all. A refused code is never learned. It follows each log twice: learning is subscribed before the platforms are set up, so the event entity and the last-unlocked-by sensor already see a passcode the same record introduced; changing and forgetting is subscribed after them, so the record that deletes or changes a passcode is still published with its label and name. Dispatcher targets run in subscription order, which is what this relies on.
- **A passcode is never kept or shown in clear.** It is stored under `passcode_key`, a PBKDF2 derivation salted with the lock's MAC, with no raw-PIN argument cache, and labelled `1•••56`. The digest is no barrier to whoever holds the store, since a keypad code is short enough to try every value, but that file sits next to the lock's own keys; what matters is that no state, attribute, entity name or unique id carries the code, because those reach every user through the API. Two passcodes showing the same digits are told apart by a `#2` suffix.
- **The entities follow the store.** `credential_tracker.py` creates one text entity per stored credential at setup, so a named credential is available without waiting for a session, then follows the coordinator, which the ledger also notifies: new credentials get an entity, missing ones are removed from the entity registry.

### Door sensor

`binary_sensor.py`'s `TtlockBleDoorBinarySensor` reads the door from the operation log: record 31 (`DOOR_SENSOR_UNLOCK`) and 64 (`DOOR_NOT_CLOSE_ALARM`) mean open, 30 (`DOOR_SENSOR_LOCK`) closed. Two things shape it:

- **It is created by the first door record, not at setup.** The key's feature bits only say the lock *supports* a sensor, not that one is paired, and a manual key carries none. Once registered, setup creates it straight away and `RestoreEntity` brings back the last state, because a door record may not come for days.
- **One listener per lock feeds it, before and after it exists.** Records are dispatched in a synchronous batch; an entity that subscribed itself once added would miss the rest of the batch that created it, and an "opened, closed" pair would leave it reporting open.

### Diagnostics

`diagnostics.py` returns `TtlockBleDiagnosticsPayload`, with the entry's credentials and keys redacted through `TO_REDACT`. `.github/ISSUE_TEMPLATE/bug.yml` asks users to attach the dump.


### Supplied unlock code attribution

The HA `lock.unlock` action's `code` is optional caller metadata. Only its
digest enters the issued-command journal; it never becomes the Bluetooth
credential. The BLE eKey remains the wire authentication credential. A named
code resolved against the local credential store is shown as `Name (via Home
Assistant)` and retains the app record type. Authenticated HA context is the
fallback for an exact acknowledgement match without a named code, followed by
generic Home Assistant. Missing or ambiguous identity does not reuse a previous
person. UID-zero generic fallback is preserved. A keypad record resolves its
own credential and is independent of this journal. All named operation
records share the localized `{name} (via {method})` format: Keypad,
Fingerprint, Card and Home Assistant are derived from their actual paths.
Labels and format live in all three locales under `common`, loaded through
Home Assistant's translation cache by the resolver factory. Credential
management events keep their credential names without an inferred input
method.

The issued command retains a detached copy of the original HA Context IDs in memory, without the originating service event or raw code. The lock
captures it before awaiting user lookup or command serialization. The resolver
returns the command's display context (owner child or original caller fallback)
only through the same exact acknowledgement match used for naming;
the event and sensor call async_set_context before publishing the record. An
unmatched app record gets a fresh Context with no user_id or parent_id. Physical
records independently map their resolved credential owner rather than inheriting
any earlier command context. The caller's HA account
and the resolved named passcode owner remain distinct identities.


The standard action does not transfer Matter Hub's stored userName or a
trustworthy Google/Matter source. No bridge-specific name lookup is performed.
See README's fallback table. Tests exercise the HA action, journal, both record
listeners, nearby unrelated records, missing/ambiguous/reused identity, and
integration diagnostics/log/state/storage privacy. Framework-level service
logging is outside the integration's control.


### Shared WebSocket attribution receiver

See README for the version-one wire contract. `attribution_protocol.py` owns the
shared `hass.data["lock_attribution"]` layout: `version: 1` and `handlers`, mapping
entity IDs to synchronous `(user_id, action, context_id, source) -> bool` callbacks.
This shared infrastructure is deliberately separate from per-entry runtime state.
Receivers must use that same layout and join the existing command registrations;
collisions are refused rather than overwriting another receiver. Incompatible
registration disables metadata support without preventing lock control.

`lock.py` captures the HA context before awaits, samples a matching credential's
name during the original command, and journals only successful acknowledgements.
The bounded, monotonic-expiring report index matches all operation fields and
rejects absent/ambiguous acknowledgement identity and conflicting replay. Source
updates notify the sensor and event entity for metadata correction, not another
bolt command or event trigger. Account context remains the original caller's.
The event timestamp is stable during a correction. Native text-sensor corrections
still appear as state changes in Activity; no recorder/history manipulation or
restart-duplication workaround is included.

For sourced commands without a matching named credential, the person remains
unidentified. The verified controller label is the display fallback (for example,
`Google`) and remains available in `source` metadata. It does not identify a Google
user or select an HA account. Named credentials keep `Name (via Source)`. Event attributes are recomputed through
the public extra_state_attributes property without retriggering the event.

### Method-agnostic credential-owner account badges

`TtlockBleLogCredential.person_name` carries the raw resolved owner independently
of localized formatting or method. `async_resolve` applies the same exact unique
HA-user match to successful operations, using the shared operation-type sets in
`operation_types.py`. Existing HA command badge contexts and report authorization
remain unchanged; physical records receive an independently resolved fresh owner
context. No source-label parsing, account-name normalization or previous-user
fallback is used. Unknown and ambiguous names retain their existing context.

Event and sensor dispatcher handlers await account lookup in receipt order using
per-consumer locks, then publish once. Only app records can receive late correlated
source reports. Their retained copies omit password/new_password; physical log
records are not retained for this purpose. Failed/management records do not claim
the named affected credential owner as the operator. Tests cover generic resolved
methods, native Activity for keypad/card/fingerprint lock and unlock, unknown and
duplicate names, different owners, delayed lookup ordering and PIN retention.
