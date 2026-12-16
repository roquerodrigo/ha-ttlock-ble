# TTLock BLE

<!-- ha-marketplace:exclude-start -->
[![CI](https://github.com/roquerodrigo/ha-ttlock-ble/actions/workflows/ci.yml/badge.svg)](https://github.com/roquerodrigo/ha-ttlock-ble/actions/workflows/ci.yml)
[![GitHub release](https://img.shields.io/github/v/release/roquerodrigo/ha-ttlock-ble)](https://github.com/roquerodrigo/ha-ttlock-ble/releases/latest)
[![Sponsor](https://img.shields.io/badge/Sponsor-%E2%9D%A4-db61a2?logo=githubsponsors&logoColor=white)](https://github.com/sponsors/roquerodrigo)

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=roquerodrigo&repository=ha-ttlock-ble&category=integration)
<!-- ha-marketplace:exclude-end -->

Lock and unlock your TTLock smart lock from Home Assistant, follow its
battery and see who opened the door. Home Assistant talks to the lock over
Bluetooth, through the adapter or ESPHome Bluetooth proxy it already uses.
The TTLock cloud is contacted only once, at setup, to download the lock's
keys, and not at all if you enter the key yourself. Built on the
[ttlock-ble](https://github.com/roquerodrigo/ttlock-ble) library.

## Features

- Lock and unlock from Home Assistant. The lock shows Locking or Unlocking
  while the bolt moves.
- Follow the bolt and the battery even when the lock is used some other way:
  auto-lock, the keypad, a fingerprint or the official app. Home Assistant
  reads them from what the lock broadcasts, without connecting to it.
- Use every operation the lock records as an automation trigger: unlocks,
  locks, refused attempts and changes to its codes, cards and fingerprints.
- Name each fingerprint, card and passcode after the person it belongs to,
  and see who unlocked last.
- See whether the door is open, on locks with a paired door sensor.
- Turn the lock's beep on or off.
- Keep the lock's clock on time, so the times in its log are right.
- Locks in range show up on their own in Home Assistant, ready to set up.
- Check the signal and how reliably the lock connects, to find a weak link
  or a struggling Bluetooth proxy.

## Requirements

- Home Assistant 2026.12.2 or newer.
- Bluetooth in Home Assistant within range of the lock: a local adapter or
  an ESPHome Bluetooth proxy.
- A lock that works with the TTLock app or the Schlage Breeze app.
- The email and password of the TTLock or Schlage Breeze account that holds
  a key for the lock. A lock set up without an account can be added with its
  MAC address, AES key and unlock key instead.

<!-- ha-marketplace:exclude-start -->
## Installation

### Home Assistant Marketplace (recommended)

1. Select the **Open your Home Assistant instance** button above, or go to
   **Settings → Marketplace**, select **Add from link** in the upper-right
   corner, enter `roquerodrigo/ha-ttlock-ble` and select **Add**.
2. Select **Install**.
3. Restart Home Assistant.

The Marketplace ships with Home Assistant 2026.11 and later. On older
versions, add the repository to HACS as a custom repository of type
**Integration** and install it from there.

### Manual

1. Download `ttlock_ble.zip` from the
   [latest release](https://github.com/roquerodrigo/ha-ttlock-ble/releases/latest).
2. Extract it into `config/custom_components/ttlock_ble/`.
3. Restart Home Assistant.
<!-- ha-marketplace:exclude-end -->

## Configuration

A lock in range of Home Assistant's Bluetooth appears under **Discovered** in
**Settings → Devices & services**. Select **Add** on it. You can also go to
**Settings → Devices & services → Add integration** and search for
**TTLock BLE**.

Then choose how Home Assistant gets the lock's keys.

### Sign in to a TTLock account

| Field    | What to enter                                                                |
|----------|------------------------------------------------------------------------------|
| Email    | The email of your account                                                    |
| Password | The password of your account                                                 |
| App      | The app the account was created in: **TTLock / DLock-XP** or **Schlage Breeze** |

Accounts are separate per app, even with the same email. The first time you
sign in from this Home Assistant, TTLock emails you a verification code.
Enter it in the next step.

Every lock on the account is added at once. If you started from a
discovered lock, the account must hold a key for that lock.

To pick up a lock you added to the account later, or to drop one you
removed, open the integration and select **Reconfigure**. Enter the email and
password of the same account, and the keys are downloaded again. If TTLock
asks to verify Home Assistant again at that point, delete the integration
and add it back.

### Adding a lock without a TTLock account

A lock set up by a local Bluetooth tool, without a TTLock account, can be
added with its key. Each lock is added on its own.

| Field                     | What to enter                                                 | Default            |
|---------------------------|---------------------------------------------------------------|--------------------|
| Lock MAC address          | In the form `AA:BB:CC:DD:EE:FF`                               |                    |
| AES key                   | 16 bytes of hex, continuous or separated (`2c,3d,...`)        |                    |
| Unlock key                | Digits, as your setup tool produced them                      |                    |
| Admin passcode (optional) | Digits. Lets Home Assistant correct the lock's clock          |                    |
| Name (optional)           | A name for the lock                                           | `TTLock` + the MAC |
| Protocol type             | Part of the header the lock expects, from 0 to 255            | 5                  |
| Protocol version          | Part of the header the lock expects, from 0 to 255            | 3                  |
| Scene                     | Part of the header the lock expects, from 0 to 255            | 2                  |
| Group ID                  | Part of the header the lock expects, from 0 to 255            | 1                  |
| Organisation ID           | Part of the header the lock expects, from 0 to 255            | 1                  |

The defaults suit most locks. When you start from a discovered lock, the MAC
address, the name, the protocol type, the protocol version and the scene are
already filled in, so only the keys are left to type. If the lock is in range
when you submit, Home Assistant checks the protocol type, version and scene
against what the lock broadcasts.

To correct any value later, open the integration and select
**Reconfigure**.

## Options

Open the integration and select **Configure**.

| Setting              | Default | Effect                                                                 |
|----------------------|---------|------------------------------------------------------------------------|
| Permanent connection | Off     | Keeps a Bluetooth connection to the lock open and reopens it when it drops |

With the option off, Home Assistant connects only to run a command or to read
new records the lock announces. The bolt and the battery come from the lock's
broadcasts, which cost nothing.

With the option on, commands answer right away and Home Assistant reads the
bolt about every two seconds while connected. This costs the lock battery. While
the connection is open the lock stops broadcasting, so Home Assistant reads
its log after every event the lock sends instead.

## Entities

Each lock is a device, named after the lock, with the model, hardware and
firmware the lock reports about itself.

| Entity                  | Type          | Shows                                                         |
|-------------------------|---------------|---------------------------------------------------------------|
| Lock                    | Lock          | Locked, Unlocked, Locking or Unlocking                        |
| Last unlocked by        | Sensor        | Who unlocked last (see Who unlocked below)                    |
| Log                     | Event         | Every operation the lock records (see Events below)           |
| Door                    | Binary sensor | Open or Closed. Appears the first time the lock reports its door |
| Battery                 | Sensor        | Percentage. Diagnostic                                        |
| Bluetooth connection    | Binary sensor | Whether a connection is open right now. Diagnostic            |
| Last seen               | Sensor        | When the lock was last heard. Diagnostic                      |
| Signal strength         | Sensor        | dBm of the last broadcast heard. Diagnostic                   |
| Signal quality          | Sensor        | The same signal as a percentage. Diagnostic                   |
| Connection time         | Sensor        | Seconds the last connection took to open. Diagnostic          |
| Connection success rate | Sensor        | Share of the last 20 connection attempts that worked. Diagnostic |
| Clock drift             | Sensor        | Seconds the lock's clock was off when last checked. Diagnostic |
| Sound                   | Switch        | The lock's beep. Admin key only (see Credentials below)       |

Bluetooth connection is off most of the time on a healthy lock, because Home
Assistant connects only when needed. Last seen and the signal sensors tell
you whether the lock is in range. Signal strength names the adapter or proxy
that heard the lock in its `source` attribute. Signal quality reads 0 % at
-100 dBm and 100 % at -50 dBm.

### Credentials

| Entity                  | Type   | Shows                                                         |
|-------------------------|--------|---------------------------------------------------------------|
| Passcode \<label\>      | Text   | The name of the person a passcode belongs to                  |
| Fingerprint \<number\>  | Text   | The name of the person a fingerprint belongs to               |
| Card \<number\>         | Text   | The name of the person a card belongs to                      |
| Enrolled fingerprints   | Sensor | How many fingerprints the lock holds. Diagnostic              |
| Enrolled cards          | Sensor | How many cards the lock holds. Diagnostic                     |
| Refresh credentials     | Button | Reads the fingerprints, cards and passcodes from the lock now |

A passcode is labelled with its first digit and its last two, as in
`1•••56`. Two passcodes that look the same get a suffix, as in `1•••56 #2`.
The code itself is never shown or stored in clear.

Passcode entities appear for every lock. A passcode appears the first time
someone uses it at the keypad, and disappears when the lock records that it
was deleted or expired, or that all passcodes were cleared. With an admin
key, the passcodes the lock lists appear too.

The fingerprint and card entities, the counts, the Refresh credentials
button and the Sound switch need the admin key of the TTLock account that
set up the lock. A lock added with a manually entered key does not get them.
Fingerprints and cards appear on locks that support them, and come and go
as the lock lists them. Home Assistant reads the lists at most every 30
minutes, on a connection opened for something else. Press
**Refresh credentials** after you add or remove one to see it at once.
Home Assistant shows an error if the lock is out of reach. The counts and
the Sound switch read Unknown until Home Assistant has read them from the
lock.

### Who unlocked

Type a name into a fingerprint, card or passcode entity, and that name shows
up in the Log events and in Last unlocked by. Named operation records use
one format: `Name (via Method)`. Examples are `Alice (via Keypad)`,
`Alice (via Fingerprint)`, `Alice (via Card)` and
`Alice (via Home Assistant)`. The event and sensor use the same localized
formatter and method labels. Supplying a code to a Home Assistant command
keeps its app record type and Home Assistant method.

The method comes from the actual operation record or an exactly matched
Home Assistant acknowledgement. Credential creation, change and deletion
records keep the credential's name without inventing an input method.
An unknown person is never filled in from another operation.

Any caller of the standard `lock.unlock` action can supply a numeric `code`.
TTLock BLE derives its digest and looks up an existing named TTLock BLE
passcode. The configured eKey authenticates the Bluetooth command; the
supplied code is attribution metadata and is not validated by the lock as
a keypad PIN. Matter Hub's stored user name is not transferred through this
action. A bridge that supplies a verified PIN uses the matching name from
TTLock BLE's passcode list. No controller source is inferred from the PIN.

Log attribution requires the UID and record ID from the successful Bluetooth
acknowledgement to identify a single issued command and log row. A nearby
timestamp alone never assigns a person. The event and sensor share the same
match, but a different log row cannot reuse it.

| Situation | Last unlocked by / event credential name |
| --- | --- |
| Exact acknowledgement match and a named supplied passcode | `Name (via Home Assistant)` |
| Exact match and source report, named supplied passcode | `Name (via Source)` |
| Exact match and source report, no named supplied passcode | `Source`; source also retained in a separate attribute |
| Exact match without source report, no named code, authenticated HA user known | `HA user (via Home Assistant)` |
| Exact match, no named code or HA user | `Home Assistant` |
| Missing, ambiguous or reused acknowledgement identity | No personal name; `unknown` sensor and no event credential name for an ordinary app UID |
| UID zero on a recognized BLE app record | Generic `Home Assistant`, preserving the existing fallback |
| Named keypad, card or fingerprint operation | `Name (via Keypad)`, `Name (via Card)` or `Name (via Fingerprint)`, independently of HA command attribution |
| Unnamed physical credential | Its existing identifier or masked passcode label; no personal name is invented |

An unattributed app record replaces an earlier personal sensor value, so a
previous person's name is not left on an unrelated unlock. PIN values never
enter the command journal, credential storage, event attributes, sensor state,
integration logs or integration diagnostics. The journal keeps only a digest;
the digest helper does not cache raw PIN arguments. Home Assistant or a calling
bridge may separately retain or log the service payload under its own settings.

The journal preserves the original Home Assistant command context, including
its submitting account and parent. Published sensor/event entries may use a
child context for an exact, unique credential-owner account match (see account
badges below); otherwise they retain the original context. The bridge remains
the authenticated caller for permission and report matching. Physical operations
resolve their own credential owner; unmatched, ambiguous or reused app records
receive no preceding command's badge. Context is kept only in memory and is not guessed after a restart.

Last unlocked by keeps its value across restarts. Its attributes are
`credential_type`, `credential`, `unlocked_at` and `record_number`. The record
number distinguishes operations with identical names and lock timestamps, so
the sensor retains the correct context for the latest operation.

### Caller-supplied source labels over WebSocket

Participating callers use their existing authenticated Home Assistant WebSocket.
This is a proposed shared protocol, not a Home Assistant Core standard. No new
lock action, credentials, connection or per-lock setting is needed.

Before a sourced operation, discover receivers with
`{"id":1,"type":"lock_attribution/capabilities","version":1}`. The result contains
`{"version":1,"entities":["lock.front_door"]}` for loaded participating locks the
caller may control. Other integrations can join the same versioned registry;
commands are registered once and each entity has one receiver. Callers should
cache discovery for 60 seconds and invalidate it on reconnect, without polling.

After the normal `lock.lock` or `lock.unlock` action succeeds, send its returned
context ID as metadata:

```json
{"id":2,"type":"lock_attribution/report","version":1,"entity_id":"lock.front_door","action":"lock.unlock","context_id":"EXACT_HA_SERVICE_CONTEXT_ID","source":"Google"}
```

The receiver checks entity control permission, exact service context, authenticated
caller user ID, action and successful BLE acknowledgement. It never matches by
nearby timestamps, shared user identity or PIN alone. The result is
`{"accepted":true}` only for a matching operation. Pending, failed, missing,
ambiguous, expired or conflicting reports return false. Identical replay is
idempotent. TTLock BLE does not currently implement `lock.open`; a report for that
action cannot match a successful TTLock command.

Source labels are trimmed strings of 1-128 characters without control/format
characters. Labels are generic authenticated caller claims, not proof of a Google
identity. The report contains no PIN, hash or credential name. Any original action
`code` is resolved against existing named TTLock credentials while the command is
processed; the source never changes that person's name. Without a named code match,
an acknowledged sourced operation displays the controller source alone (for example,
`Google`), while the person remains unidentified. This fallback does not assign
an HA account or identify a Google user. No Matter stored username is transferred. Standard HA user attribution and keypad/app records retain their
existing separate paths.

Acknowledged report targets are kept in memory for 120 seconds, with at most 256
entries per config-entry journal. Unloading a lock drops its targets. The report
never operates the lock or queues an unconfirmed operation. Callers must use a
five-second delivery timeout and must not repeat physical commands on metadata
failure.

A report arriving after the record corrects the current Last unlocked by display
and event attributes without retriggering the operation event. It cannot rewrite
recorded history: a text correction is a native sensor state change visible in
Activity. Restart-duplication behavior is outside this change's scope.

This development requires the acknowledgement API proposed in SDK PR #144. The
published dependency pins remain unchanged until an SDK release exists; local
validation uses the explicitly patched SDK. It is not ready for installation
against the currently pinned published SDK. Live caller-to-lock validation has
not been performed.

## Events

The Log entity fires for each new record read from the lock, with one of
these event types:

| Event type        | Fires for                                                          |
|-------------------|--------------------------------------------------------------------|
| `unlock`          | Any successful unlock, and the door sensor reporting the door open |
| `lock`            | Any lock, and the door sensor reporting the door closed            |
| `unlock_failed`   | A wrong code, an expired code, a refused card or fingerprint       |
| `password_change` | A passcode, card, fingerprint, face or palm vein added, changed or removed |
| `other`           | Anything else, such as a reboot or an alarm                        |

Each event carries these attributes:

| Attribute           | Meaning                                                                    |
|---------------------|----------------------------------------------------------------------------|
| `record_type`       | The exact record, for example `fr_unlock_succeed`                          |
| `battery`           | The lock's battery when the record was written                             |
| `timestamp`         | When it happened, by the lock's clock                                      |
| `credential_type`   | `fingerprint`, `card`, `passcode`, `app`, `gateway`, `key_fob`, `wireless_keypad`, `mechanical_key`, `face`, `palm_vein` or `qr_code` |
| `credential`        | The fingerprint number, card number, accessory MAC or passcode label       |
| `credential_name`   | The name you gave the credential, or `Home Assistant`                      |
| `uid`               | The user ID in the record                                                  |
| `key_id`            | The key ID in the record                                                   |
| `accessory_battery` | The battery of the keypad or key fob used                                  |

All but `record_type` and `battery` appear only when the record carries them.
A refused passcode has no `credential`.

To get a notification when the door is unlocked (replace
`event.front_door_log` with your lock's Log entity):

```yaml
triggers:
  - trigger: state
    entity_id: event.front_door_log
    not_from: unavailable
conditions:
  - condition: state
    entity_id: event.front_door_log
    attribute: event_type
    state: unlock
actions:
  - action: notify.notify
    data:
      message: >-
        Front door unlocked by
        {{ trigger.to_state.attributes.credential_name
           or trigger.to_state.attributes.credential
           or trigger.to_state.attributes.credential_type }}
```

## How it works

The lock broadcasts its bolt position and battery level over Bluetooth.
Home Assistant follows those broadcasts and connects only when there is a
reason to: a lock or unlock command, new records the lock announces, or a
bolt position Home Assistant does not know yet. Everything stays between
Home Assistant and the lock.

After a lock or unlock, the connection stays open for 25 seconds, so what
happens at the lock in that time reaches Home Assistant at once. The log
records follow a few seconds after each operation, once Home Assistant has
read them.

After a restart, the lock reads Unknown until it is next heard awake.
Nothing connects to the lock at startup.

While a connection is open anyway, Home Assistant also checks the lock's
clock once a day and corrects it when it is more than 30 seconds off. The
correction needs the admin passcode. After writing the time, Home Assistant
reads it back to confirm it; if the correction did not land, it tries again
on a later connection, at least five minutes after. Clock drift keeps
showing how far off the clock was before the correction. A key without the
admin passcode can still report how far off the clock is.

## Troubleshooting

**Commands through an ESPHome proxy take 20 seconds or fail now and then.**
Look at Connection time and Connection success rate. Connections that either
open within a couple of seconds or not at all point at how the proxy listens
for the lock, not at the signal. An idle lock broadcasts about every 0.9
seconds. While opening a connection, an ESP32 listens 30 ms out of every
60 ms, and the lock's interval is a multiple of that cycle. A broadcast that
falls in the half the proxy is not listening to keeps falling there, and the
attempt runs out its 20 seconds. Make the proxy listen the whole time by
adding this to its ESPHome configuration, on the ESP-IDF framework:

```yaml
esphome:
  build_flags:
    - -DBTM_BLE_SCAN_FAST_INT=56
    - -DBTM_BLE_SCAN_FAST_WIN=56
```

Both values are in units of 0.625 ms, so 56 is 35 ms. They change the ESP32
Bluetooth defaults, which ESPHome has no option for, and apply to every
connection the proxy opens. On an ESP32-C6 proxy running ESPHome 2026.10,
this took a lock from about two failed attempts in three to 45 connections
out of 45 on the first attempt, usually in about 2 seconds. Keep the proxy's
`logger` at `WARN` too: on a Wi-Fi proxy the logs share the radio with
Bluetooth, and more detailed levels can slow connections down.

**The lock shows Unknown after a restart.** Home Assistant waits for the
lock to broadcast while awake instead of connecting at startup. Using the
lock, or sending it a command, fills it in.

**A neighbour's lock keeps showing up under Discovered.** Select **Ignore**
on it.

**"This account holds no key for the lock that was found."** The account you
signed in with does not hold the discovered lock. Sign in with the account
that owns it, or enter its key manually.

**"The lock is broadcasting a different protocol type, version or scene than
the one entered."** One of those three values is wrong. Check them against
your lock data.

**Something else is wrong.** Download the diagnostics from the integration's
menu and attach them to an
[issue](https://github.com/roquerodrigo/ha-ttlock-ble/issues), with debug
logs if you can. The email, password and lock keys are removed from the
file.

## Known limitations

- An auto-lock writes no record in the lock's log. The Lock entity follows
  it, but no Log event fires.
- A lock or unlock sent from Home Assistant is named after the user only if
  its record is read before Home Assistant restarts.
- A passcode the official app generated offline appears only after it is
  first used at the keypad.
- Day-of-week and time-of-day limits on a credential are not shown.
- The lock has no jam signal and no separate latch, so the Lock entity never
  shows Jammed or Open.
- Connection success rate starts over at every restart.
- Some older locks are not discovered automatically. Add them from
  **Add integration** instead.

## Support

This integration is built and maintained on personal time, on hardware bought
for the purpose. If it is useful to you, consider
[sponsoring the work](https://github.com/sponsors/roquerodrigo). It keeps the
devices, the testing and the releases coming.

Report bugs and ideas in the
[issue tracker](https://github.com/roquerodrigo/ha-ttlock-ble/issues).

<!-- ha-marketplace:exclude-start -->
## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for the development setup and
workflow, and [CODE_STYLE.md](CODE_STYLE.md) for the code conventions.

## License

[MIT](LICENSE)
<!-- ha-marketplace:exclude-end -->

### Home Assistant account badges

Every successful lock/unlock record with an independently resolved credential
owner uses the same account-badge rule, regardless of method. TTLock BLE looks for
one HA account whose name equals the owner's name exactly. Matching is
case-sensitive and does not trim or normalize names. With no match or multiple
matches, the entry retains its submitting account; physical operations without a
submitting HA account keep no badge. Unknown identities and arbitrary source
labels cannot select an account. Methods with no identifiable/named credential
remain unknown; this does not add hardware credential support.

An HA-issued operation keeps its original command context and report authorization.
When its matched owner differs from the submitting account, the published entry
uses a child context parented to the original command. A physical operation maps
its own resolved owner to a fresh entry context, never a previous command's user.
No HA account permissions are granted by this display rule. Failed attempts and
credential-management records do not identify an affected credential's owner as
the operator.

Account lookup occurs before publication. Each sensor/event consumer preserves
receipt order across that lookup. Physical records containing a PIN are not kept
for later source corrections; only app records that can receive a correlated
report are retained, with password fields removed.

This separate behavior changes published `context.user_id`, including for physical
credential operations. Automations that inspect that field can therefore behave
differently. It is not merely a visual badge change. The WebSocket receiver and
its source-only display fallback do not require this account mapping.
