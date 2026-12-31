## 0.4.0

- The add-on page now says whether your vehicles have arrived in Home Assistant. If not, it
  names the cause and what to do: no MQTT broker, broker not reachable, access data refused,
  or connected but the vehicle is missing in Home Assistant (e.g. another broker than the
  one Home Assistant uses).
- The log now also says when the MQTT broker is not reachable, and reports a refused
  connection once instead of at every attempt.

## 0.3.7

Easier first setup. Existing installations keep their settings, login and entities.

- The add-on is now called "Stellantis Vehicles Add-on", to tell it apart from the HACS
  integration "Stellantis Vehicles".
- New default `auto` for the `language` option: entity names and add-on page use the language
  of Home Assistant (the page is available in German and English). A language that is already
  set stays; choose `auto` to switch.
- Vehicle app and country code are no longer preset to MyPeugeot and DE. New installations
  have to select them before the first start.
- During the setup, the add-on page points out an installed HACS integration, which should be
  disabled if it uses the same account.

## 0.3.6

Update of the browser used for the login, no functional changes.

- Playwright 1.66.1 (was 1.63.0) with Chromium 161 (was 153).

## 0.3.5

- Fix: after a Stellantis outage it could take up to half an hour longer until the vehicle
  data came back, especially when the add-on was restarted during the outage. It used up its
  limited login refreshes within minutes. It now waits longer between attempts and is
  usually back within about 10 minutes after the outage. No restart is needed.
- The log and the add-on page now say when the Stellantis login server is not available
  (e.g. HTTP 503), instead of "rejected the access token".

## 0.3.4

- The add-on options now have readable names and explanations, in German and English. The
  MQTT fields say that they stay empty with the Mosquitto broker add-on.
- Fix: with an empty MQTT `host`, the port and access data from the options could override
  those provided by Home Assistant. The MQTT options now only apply when a host is set.

## 0.3.3

- Fix: the vehicle picture could stay empty on the map, because the manufacturer's picture
  URL does not load in every browser. The add-on now saves the picture in the `www` folder
  of Home Assistant, in the same place as the HACS integration, and uses it from there.
  This needs the `www` folder and a Home Assistant URL under Settings → System → Network,
  see "Vehicle picture" in the documentation.
- Fix: the misleading warning `Folder "www" not found in configuration folder` is gone. The
  add-on looked for the folder in its own data directory.
- Documentation: what to check when no vehicle appears in Home Assistant.
- pycryptodome 4.8.0 (was 3.24.0), used for the remote command activation. An existing
  activation is kept, no new SMS code is needed.

## 0.3.2

- Fix: a changed `mobile_app` or `country_code` in the add-on options was ignored after the
  first login. It now applies after the add-on restart and asks for a new login on the
  ingress page (with remote commands also for a new SMS code). An unknown country code
  keeps the current login and shows an error.
  **Note:** if you changed one of these options earlier, this update applies it. Set the
  option back before updating if you want to keep the current login.
- Fix: the messages about an expired login were always German. They are now German or
  English, depending on the `language` option.
- Documentation corrected and extended.

## 0.3.1

Dependency update, no functional changes.

- aiohttp 3.14.5 (was 3.14.4), a bug fix release.

## 0.3.0

Update to version 2026.12.1 of the Stellantis integration (was 2026.10.1-beta.1). The
existing login and the remote command activation are kept, no new SMS code is needed.

Login:

- Two token refreshes at the same time no longer use the same refresh token, which
  Stellantis answered by invalidating the login.
- The login code is sent in the request body instead of the URL.
- When Stellantis rejects the token for remote commands early, a new one is requested with
  the stored activation before remote commands are switched off.
- E-mail, password and codes no longer appear in the debug log of failed requests.

Remote commands:

- Commands are dated correctly (they were sent 1 to 2 hours in the future), and the last
  trip is requested with a correct time filter.
- A command counts as pending for up to 3 minutes instead of 60 seconds, because the final
  answer can take about 2 minutes. "Wakeup Vehicle" is now shown as command status.
- A command that could not be sent is reported in the log, and a charge stop at the
  charge limit that could not be sent is tried again on the next update.
- The preconditioning buttons are also available while the doors are unlocked.
- After a reconnect, the connection for remote commands uses the current token.

Other:

- New switch "Average speed correction" for vehicles that report the average speed of the
  last trip in km/h already.
- Changing several settings in a row causes at most one extra poll per 10 seconds.
- Going back to 0.2.x after remote commands were used needs a new activation by SMS.

## 0.2.8

Dependency security update, no functional changes.

- Pillow 13.0.0 (was 12.3.0) and certifi 2026.11.20 (was 2026.7.22), fixing the known
  vulnerabilities that the weekly dependency audit reported for both packages.

## 0.2.7

Fixes for the automatic login from 0.2.6, found in a code review.

- Credentials that Stellantis refused are remembered across add-on restarts: a restart no
  longer repeats the refused login. New credentials in the options are tried again.
- The waiting times between automatic logins (15 minutes, 1 hour, 6 hours, daily) now
  count from the last attempt and survive restarts. They only start over after two days
  without an attempt, so a login that expires again right away no longer causes one
  browser login after the other.
- A temporary refusal (account temporarily locked, failed challenge, or the identity
  provider's generic failure page) no longer stops the automatic login for good: the next
  attempt follows after 6 hours at the earliest. Only refused credentials or a disabled
  account stop it.
- No extra browser login when the new login worked but the Stellantis API was not
  reachable right after it; the vehicle list is simply retried.
- A rejected refresh token at start-up is no longer forgotten when the old access token
  still worked for the vehicle list.
- Logging in on the ingress page while remote commands are switched off now restarts
  polling right away and no longer sends an SMS code nobody asked for.
- "Sign in again" on the status page returns to the status page when the login fails
  (the existing login keeps working).
- An unexpected error during an automatic login no longer ends the attempts.

## 0.2.6

- When Stellantis invalidates the login, the add-on signs in again by itself with the
  e-mail and password from the options (`oauth_mode: browser`): right away, then after
  15 minutes, 1 hour, 6 hours and daily. A rejected login stops the attempts and asks for
  a manual login. Polling resumes on its own, the notification disappears.
- After a failed new login the ingress page keeps showing the login form instead of the
  status page

## 0.2.5

- While a new login is required, the add-on reports it once: its "login required" error
  and notification no longer repeat every 30 minutes (and a dismissed notification stays
  dismissed) until the next successful login. The upstream "OAuth refresh token rejected"
  line still appears with each 30-minute retry.

## 0.2.4

- Fix: restarting the add-on while the vehicle is charging no longer closes the recorded
  `last_charge` and starts a new one on the first poll (regression in 0.2.3: the vehicle
  MQTT connect updated the entities before the first status had arrived)

## 0.2.3

Upstream integration updated from develop da32364 (2026.9.5-beta.1) to develop 7f75d7d
(2026.10.1-beta.1).

- `remote_commands` and the command buttons follow the vehicle MQTT connection right away
  instead of on the next poll; a refused MQTT connection no longer counts as connected
- Failed commands show the vehicle's reason in `command_status` (e.g. door open, charging
  already in progress) instead of a bare result code
- OTP: a failed activation is reported as an error instead of producing an invalid code
- Token refresh timers are no longer re-armed while the add-on shuts down
- The "vehicle no longer linked" notification disappears once the vehicle answers again
- Updated French, German, Italian and Polish translations

## 0.2.2

- Keep browser-login handling in sync with the login worker: conservative
  provider rejection detection, bounded cleanup and safe phase/URL diagnostics.
  Each page step has 60 s, the whole login 240 s.
- The login page shows only known failure reasons (rejected login, failed page
  step, deadline); raw browser error text with URLs is no longer displayed.
- Restore structured ForgeRock and console diagnostics without logging raw
  page text, response bodies or console contents.

## 0.2.1

- Fix: installing or updating failed with `403 denied` from `ghcr.io/taubenhorst/…`.
  The GitHub account was renamed to `ktaubmann`; the add-on now pulls its image from
  `ghcr.io/ktaubmann/stellantis-vehicles-{arch}`
- Repository, support and image source links point to `ktaubmann/StellantisHAAddon`

## 0.2.0

Upstream integration updated from 2026.9.1 (69fddda) to develop da32364 (after 2026.9.5-beta.1).

- New entities: maintenance sensors (mileage / days before maintenance), native 80 % charge
  limit (binary sensor `battery_charging_limit`, buttons `charge_limit_on` / `charge_limit_off`),
  binary sensor `command_pending`
- While a command waits for the vehicle's answer (max. 60 s), a second one is rejected and
  logged; buttons no longer turn unavailable meanwhile
- Own charge limit (number/switch) is unavailable and does not send a stop command while the
  vehicle's native limit is active
- Token handling from upstream: retry once after HTTP 401, OAuth/MQTT token refresh with backoff
  and timers that survive unexpected errors, reauth started directly by the refresh timers
- MQTT: connect/disconnect serialized, commands check the connection first, the retry after an
  "invalid token" answer resends the right command, "vehicle asleep" (901) no longer in the history
- Logs: sensitive data filter attached once and bounded (upstream #414), also masks OTP PIN,
  ABRP token, GPS position, e-mail and password
- Fix: a stale range of 0 from a sleeping car no longer zeroes the battery level
- Command history limited to 50 entries; device manufacturer from the API brand
- Slovenian translation (15 languages)
- Stored config is written by the entry update itself (upstream no longer triggers the save)

## 0.1.1

- All 14 upstream translations with per-key English fallback; `language` option offers all of them
- Browser login uses the locale of the account's country instead of a fixed `de-DE`
- Retained offline status is delivered before a clean disconnect (entities go unavailable when the add-on stops)
- Number commands are clamped to their min/max; charge limit and refresh interval cannot be set out of range via MQTT
- Entities are rebuilt when remote commands are switched on or off; option `remote_commands: false` wins at start
- Inconsistent stored last-charge data is dropped instead of freezing the sensor
- No empty notification on a failed browser login; login-required hint stays while a vehicle still fails
- README/DOCS: unofficial community project and trademark notice; vehicle picture as `entity_picture`

## 0.1.0

First working version.

- Repository layout, `config.yaml`, Debian based Dockerfile with Playwright/Chromium
- Upstream code (stellantis.py, otp, const, utils) vendored unchanged, commit 69fddda
- `hass_shim`: stand-in for the `homeassistant` imports the upstream code uses
- Own coordinator (`base.py`): port of the upstream logic without HA (polling, command
  history, remote commands, charge limit, ABRP, last trip)
- MQTT discovery bridge (`bridge/`): all upstream entities (sensor, binary_sensor, button,
  number, switch, text, device_tracker) as one HA device per vehicle; command topics for
  buttons, numbers, switches, texts and the charge start time
- Ingress UI (`web/`): login (Chromium inside the add-on or manual via code/URL), OTP setup
  with SMS code + PIN, status page with token expiry, vehicles, notifications; disable or
  reconfigure remote commands, re-login
- Runtime (`runtime.py`): load vehicles, start coordinators, attach the bridge, retry on API
  errors, re-login after an expired session without restart
- MQTT broker from the options or from the Supervisor (`services: mqtt`)
- Clean-room Playwright login in `oauth_browser/`; real Chromium in the new headless mode
  (the headless shell is rejected by the Stellantis identity provider)
- Offline smoke tests `tests/smoke_bridge.py`, `tests/smoke_web.py`, `tests/smoke_runtime.py`
- `mobile_app` restricted to the apps supported upstream
- Real login and status retrieval verified; vehicle picture as `entity_picture`
- Docker image built and started locally (amd64, 1.9 GB); `.dockerignore`
- CI builds amd64 and aarch64 images to GHCR

Open: installation on the Pi.
