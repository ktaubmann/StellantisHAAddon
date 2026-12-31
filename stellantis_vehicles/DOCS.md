# Stellantis Vehicles Add-on

Unofficial community project, not affiliated with or endorsed by Stellantis. All brand
names are trademarks of Stellantis N.V. and its subsidiaries.

## Setup

**Coming from the HACS integration?** Disable homeassistant-stellantis-vehicles for this
account first. Otherwise both poll the vehicles, and setting up remote commands twice counts
towards the limit of associated devices (see `NOK:MAXNBTOOLS` below).

The add-on image takes about 2 GB of disk space because it contains a full Chromium.

1. Install the Mosquitto broker add-on (or use an external broker and enter it under `mqtt`
   in the options) and set up the MQTT integration in Home Assistant.
2. Fill in the add-on options: app (`mobile_app`), country code, e-mail and password of the
   Stellantis account.
3. Start the add-on and open the ingress page (sidebar entry "Stellantis"). The login runs
   inside the add-on in a headless Chromium (`oauth_mode: browser`); e-mail and password from
   the options are pre-filled. Alternative `manual`: open the login page via the link, sign in
   with your own browser, look for the failed `mym…://oauth2redirect/…?code=…` request in the
   network tab of the browser DevTools and paste the URL (or just the code) on the ingress page.
4. With `remote_commands: true` the OTP step follows immediately: Stellantis sends an SMS code,
   which is entered together with the PIN code of the vehicle app. "Resend SMS" and
   "Continue without remote commands" are available as a way out.
5. The status page shows account, token expiry, vehicles and notifications; from there remote
   commands can be reconfigured or disabled and a new login can be started.

The vehicles then appear as devices of the MQTT integration (one device per VIN).
Requires Home Assistant 2025.10 or newer (MQTT discovery with `default_entity_id`).

### No vehicle in Home Assistant

The add-on page shows whether the vehicles have arrived in Home Assistant, and otherwise the
cause. For this it looks for them in the device list of Home Assistant, which can take up to
5 minutes after the first start. After you switch brokers, a device from before can hide a
problem.

If the log shows `Vehicle …: 42 entities` but the MQTT integration has no such device, the
messages do not reach Home Assistant:

- With the Mosquitto broker add-on, leave `host`, `username` and `password` under `mqtt`
  empty and restart the add-on. It then gets the access data from the Supervisor.
- With an external broker, enter the same broker that the MQTT integration uses. The user
  needs read and write access to `stellantis/#` and `homeassistant/#`.

`stellantis/status` is `online` on the right broker while the add-on runs.

### When the login expires

Stellantis can invalidate the stored login (e.g. a token refresh that timed out on their
side). With `oauth_mode: browser` and e-mail and password in the options, the add-on then
signs in again by itself: right away, and after a failed attempt again after 15 minutes,
1 hour, 6 hours and then daily. The waiting times count from the last attempt, survive an
add-on restart and start over after two days without an attempt. If Stellantis rejects the
credentials or the account is disabled, it stops trying (to avoid an account lock) and asks
for a login on the ingress page; it tries again once the e-mail or password in the options
changes. A temporary refusal (account temporarily locked, failed challenge) is retried after
6 hours at the earliest.

With `manual` mode or without stored credentials, you have to sign in again on the ingress
page. The request for a new login appears only there and in the add-on log, **not** as a
Home Assistant notification. In Home Assistant you notice it because the vehicle data is no
longer updated.

Remote commands that were switched off because of the expired login need the OTP step
again ("Reconfigure remote commands"): the SMS code cannot be entered automatically.

### Limit of associated devices / SMS reached (`NOK:MAXNBTOOLS`)

Stellantis refuses the OTP step with this error, probably because the account has reached
its limit of associated devices or SMS codes. Setting up remote commands again and again
(here, in the HACS integration or in other tools) can use it up.

1. Do not request further SMS codes for now.
2. Choose "Continue without remote commands". Vehicle data keeps working without them.
3. Reset the account as described in the
   [upstream documentation](https://github.com/andreadegiovine/homeassistant-stellantis-vehicles/blob/main/docs/PSA.md#otp-error---nokmaxnbtools).
   This removes the associated devices, so the official app may have to be set up again;
   according to upstream no vehicle data is lost.
4. Then choose "Reconfigure remote commands" on the status page.

## Options

The first column shows the key used in YAML, the second the name in the Home Assistant UI.

| Option | Name | Meaning |
|---|---|---|
| `mobile_app` | Vehicle app | Brand app of the vehicle (MyPeugeot, MyCitroen, MyDS, MyOpel, MyVauxhall), no default. A change needs a new login, see below |
| `country_code` | Country code | Two-letter country code of the account, no default. A change needs a new login, see below |
| `email`, `password` | E-mail, Password | Stellantis credentials, used locally only |
| `oauth_mode` | Login method | `browser` (automatic, also renews an expired login by itself) or `manual` |
| `remote_commands` | Remote commands | Enable remote commands (requires OTP). `false` switches them off at every start; `true` leaves the decision to the ingress page ("Continue without remote commands" / "Reconfigure remote commands") |
| `language` | Language | `auto` (default) uses the language of Home Assistant, read when the add-on starts. Language of the entity names (15 languages from the upstream integration, English for anything untranslated) and of the ingress page (German or English) |
| `log_level` | Log level | `debug`, `info` (default), `warning` or `error` |
| `mqtt.*` | MQTT broker (external only) | Leave `host` empty to use the broker provided by the Supervisor, the other fields are then ignored; fill in for an external broker |

Changing `mobile_app` or `country_code` drops the stored login when the add-on restarts: sign
in again on the ingress page, with remote commands also with a new SMS code. An unknown
country code is reported on the ingress page and the current login is kept. If the new login
has other vehicles, the old ones stay in Home Assistant until you delete their MQTT devices.

## Entities

The entities match the HACS integration homeassistant-stellantis-vehicles (sensors, binary
sensors, buttons, charge limit, refresh interval, ABRP, location).
Entity IDs: `<platform>.stellantis_<vin>_<key>`, e.g. `sensor.stellantis_vr3…_battery`.

Settings per vehicle, changed on the device page in Home Assistant:

| Entity | Meaning |
|---|---|
| `number.…_refresh_interval` | Seconds between two polls: 30 to 3600, default 60 |
| `number.…_battery_charging_limit`, `switch.…_battery_charging_limit` | Charge limit in percent (15 to 95) and its switch; needs remote commands |
| `text.…_abrp_token`, `switch.…_abrp_sync` | Token for A Better Routeplanner and the switch that sends the vehicle status there; the switch is available once a 36-character token is set |
| `switch.…_battery_values_correction` | Applies a correction factor to the battery energy values (kWh), off by default. For vehicles that report wrong values |

The charge limit, ABRP and battery correction exist for electric and hybrid vehicles only.

### Vehicle picture

The location entity shows the vehicle picture on the map. The add-on saves it once as
`www/stellantis_vehicles/<customer id>/<vin>.png` in the Home Assistant configuration folder;
a picture saved there by the HACS integration is reused. Like everything in `www`, it can be
opened without a login by anyone who can reach Home Assistant and knows the address. Requirements:

- The `www` folder exists. After creating it, restart Home Assistant, then the add-on.
- A URL is set in Home Assistant under Settings → System → Network. The external URL is used
  first, then the internal one. Restart the add-on after a change. If you open Home Assistant
  via `https`, the browser may block a picture from an `http` URL.

Otherwise the add-on uses the manufacturer's picture URL, which some browsers do not show.
A picture set under `homeassistant: customize:` takes precedence.

### Differences to the integration

- **Charge start time** (`text.…_battery_charging_start`): HA MQTT has no time entities,
  so this is a text field in `HH:MM` format.
- **Command status** (`sensor.…_command_status`): the latest status as state, the last
  20 entries as attributes.
- **Last charge**, charge limit, ABRP token etc. are stored inside the add-on (see Data),
  not via the HA state restore.
- **Pending command**: while a command still waits for the vehicle's answer (at most 3 minutes),
  another one is rejected. HA shows no message for that; the add-on log does, and
  `binary_sensor.…_command_pending` is on meanwhile.
- **Average speed correction** (`switch.…_avg_speed_correction`, on by default): some
  vehicles report the average speed of the last trip in m/s, others in km/h. Switch it off
  if the average speed of the last trip is 3.6 times too high.
- **Live updates via MQTT** from the integration are not available yet; the status comes
  from polling. Leapmotor and Uconnect vehicles are not supported.
- **Maintenance** (`sensor.…_mileage_before_maintenance`, `…_days_before_maintenance`): if
  the endpoint fails once, the last values stay; vehicles without maintenance data stop
  being asked.

## MQTT topics

Prefix `stellantis`, all states retained:

| Topic | Content |
|---|---|
| `stellantis/status` | `online`/`offline` of the add-on (last will) |
| `stellantis/<vin>/available` | `online` when the last Stellantis poll succeeded |
| `stellantis/<vin>/<component>/<key>/state` | state; `None` = unknown |
| `stellantis/<vin>/<component>/<key>/attributes` | attributes as JSON (including the data timestamp) |
| `stellantis/<vin>/<component>/<key>/available` | only for entities with their own rules (buttons, charge limit switch, …) |
| `stellantis/<vin>/<component>/<key>/set` | command: `PRESS` (button), number (number), `ON`/`OFF` (switch), text |

Discovery: `homeassistant/<component>/stellantis_<vin>/<key>/config`.

## Data

Tokens, OTP data and vehicle configuration live under `/data` of the add-on and are part of
the add-on backup. Such a backup gives access to the Stellantis account, so protect it with a
password and do not share it.
