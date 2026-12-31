# Stellantis HA Add-ons

Brings Peugeot, Citroën, DS, Opel and Vauxhall vehicles into Home Assistant, with the
Stellantis login running on your own hardware.

[![Add this add-on repository to your Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fktaubmann%2FStellantisHAAddon)

The button adds this repository to your Home Assistant. Then install **Stellantis Vehicles Add-on** from
the store ([all steps](#installation)).

## Recommended: Stellantis Vehicles Add-on

One add-on for everything: vehicle data, remote commands and login. HACS and a separate
login service are not needed.

- **Enter your login once, locally.** E-mail and password go into the add-on options, are
  stored on your Home Assistant system and are sent only to Stellantis.
- **No tokens to fetch.** You start the first login with one click. The add-on gets and
  renews the token itself; no browser developer tools, no external website, no code to copy.
- **Signs in again by itself.** If Stellantis invalidates the login, the add-on logs in
  again with the stored credentials
  ([details](stellantis_vehicles/DOCS.md#when-the-login-expires)).
- **Works alongside the official app.** You can keep using the app of your brand with the
  same account.
- **Appears automatically in Home Assistant.** Each vehicle becomes a device via MQTT
  discovery.

Remote commands are optional. Setting them up takes an SMS code and the PIN of the vehicle
app. Vehicle data works without them.

The add-on is based on the HACS integration
[homeassistant-stellantis-vehicles](https://github.com/andreadegiovine/homeassistant-stellantis-vehicles).

[Install the add-on](#installation) · [Documentation](stellantis_vehicles/DOCS.md)

### Screenshots

The page of the add-on in the Home Assistant sidebar (sample data). It is shown in German if
Home Assistant is set to German, otherwise in English (option `language`).

**1. Sign in.** E-mail and password are taken from the add-on options.

<img src="docs/screenshots/login.png" width="600" alt="Sign-in page with e-mail and password fields and a Sign in button">

**2. Set up remote commands (optional).** Enter the SMS code and the PIN of the vehicle app,
or continue without remote commands.

<img src="docs/screenshots/remote-commands.png" width="600" alt="Page for the SMS code and the app PIN, with a button to continue without remote commands">

**3. Done.** The status page shows the login, the MQTT connection and your vehicles.

<img src="docs/screenshots/status.png" width="600" alt="Status page with account, token validity, MQTT connection, two sample vehicles and actions">

**4. Use the vehicle in Home Assistant.** Each vehicle is a device with its entities. This is
a sample electric car; the entities depend on the vehicle, and the buttons that control the
vehicle need remote commands.

<table>
<tr>
<td valign="top">
<img src="docs/screenshots/entities-controls.png" width="340" alt="Controls: charging, door lock, horn, lights, preconditioning and wake-up buttons"><br>
<img src="docs/screenshots/entities-configuration.png" width="340" alt="Configuration: ABRP, charging limit, value corrections and refresh interval"><br>
<img src="docs/screenshots/entities-diagnostic.png" width="340" alt="Diagnostic: command status, last charge, last trip, privacy and vehicle type">
</td>
<td valign="top">
<img src="docs/screenshots/entities-sensors.png" width="340" alt="Sensors: battery, charging, range, mileage, doors, seatbelts, maintenance and position">
</td>
</tr>
</table>

### Use the vehicle in evcc

[evcc](https://evcc.io) can read the vehicle from Home Assistant, so solar charging knows its
state of charge and range. evcc does not need your Stellantis login for this.

<img src="docs/screenshots/evcc.png" width="440" alt="evcc charging point with a sample Peugeot charging at 7.4 kW, 67 % charged, 210 km range and a limit of 80 %">

**1. Create the charging status in Home Assistant.** evcc expects one entity with `A` (not
connected), `B` (connected) or `C` (charging). Go to Settings → Devices & services → Helpers →
Create helper → Template → Sensor, name it for example `Vehicle evcc status` and use this state
template. Replace `<vin>` with your VIN in lower case:

```jinja
{% if is_state('binary_sensor.stellantis_<vin>_battery_charging', 'on') %}C
{% elif is_state('binary_sensor.stellantis_<vin>_battery_plugged', 'on') %}B
{% elif is_state('binary_sensor.stellantis_<vin>_battery_plugged', 'off') %}A
{% else %}unknown{% endif %}
```

**2. Add the vehicle in evcc.** Go to Configuration → Add vehicle and select *Home Assistant* as
the manufacturer. Pick your Home Assistant instance and connect evcc to it; if evcc runs as a
Home Assistant app, pick `http://supervisor/core`, which needs no sign-in. Then assign the
entities:

| Field in evcc | Entity |
|---|---|
| State of charge | `sensor.stellantis_<vin>_battery` |
| Remaining range | `sensor.stellantis_<vin>_autonomy` |
| Charging status | the helper from step 1, e.g. `sensor.vehicle_evcc_status` |
| Odometer | `sensor.stellantis_<vin>_mileage` |
| Climatisation active (optional) | `binary_sensor.stellantis_<vin>_preconditioning` |
| Service to wake up vehicle (optional) | `button.stellantis_<vin>_wakeup`, needs remote commands |

Also enter the battery capacity of the vehicle, then select *Validate & save*.

**3. Assign the vehicle** to your charging point in evcc.

Leave the fields for starting and stopping the charge empty: with a wallbox, evcc controls the
charging there. The fields are described for evcc 0.321; more in the
[evcc documentation](https://docs.evcc.io/en/smarthome/home-assistant).

## Alternative: Stellantis Login Worker

Only if you want to keep the HACS integration: point its *Login service URL* at this add-on,
and the login runs on your machine instead of a third-party server. You do not need both
add-ons. [Documentation](stellantis_login_worker/DOCS.md)

## Supported brands

Supported brands are the ones the upstream integration supports: Peugeot, Citroën, DS,
Opel and Vauxhall (the former PSA apps). Fiat, Jeep, Alfa Romeo and the other FCA brands
use a different backend and are not covered.

## Disclaimer

This is an unofficial community project. It is not affiliated with, endorsed by or
supported by Stellantis or any of its brands, and it uses the same non-public vehicle
APIs as the upstream integration, which may change or stop working at any time.
Stellantis, Peugeot, Citroën, DS, Opel, Vauxhall and all other brand names and logos
mentioned here are trademarks of Stellantis N.V. and its subsidiaries. Use at your own risk.

## Installation

[![Add this add-on repository to your Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fktaubmann%2FStellantisHAAddon)

Or add it by hand: Settings → Add-ons → Add-on Store → ⋮ → Repositories →
`https://github.com/ktaubmann/StellantisHAAddon`

Then install **Stellantis Vehicles Add-on** from the store, enter app, country, e-mail and password
in the options, start it and sign in on its page in the sidebar. All steps:
[Setup](stellantis_vehicles/DOCS.md#setup).

**Stellantis Vehicles Add-on** requires an MQTT broker (the
Mosquitto broker add-on or an external one), the MQTT integration and Home Assistant 2025.10
or newer. Its image takes about 2 GB of disk space because it contains a full Chromium.
If you use the HACS integration for the same account, disable it before you start this
add-on.

**Stellantis Login Worker** has no requirements beyond the HACS integration it serves.

## Layout

```
stellantis_vehicles/
├── config.yaml / build.yaml / Dockerfile     add-on packaging
├── rootfs/etc/services.d/stellantis/run     s6 service
├── tests/                                   offline smoke tests
└── app/
    ├── main.py               entry point
    ├── runtime.py            vehicles, coordinators, bridge wiring
    ├── hass_shim/            minimal stand-in for the `homeassistant` package
    ├── stellantis_vehicles/  upstream code (unchanged, see UPSTREAM.md) + own base.py
    ├── bridge/               MQTT discovery bridge
    ├── oauth_browser/        Playwright login (clean-room)
    └── web/                  ingress UI (login, OTP, status)

stellantis_login_worker/
├── config.yaml / build.yaml / Dockerfile     add-on packaging
├── rootfs/etc/services.d/loginworker/run    s6 service
├── tests/                                   offline tests (HTTP contract, login outcomes)
└── app/
    ├── server.py            aiohttp service, worker-v2 wire format
    ├── discovery.py         announces the worker to Home Assistant (Supervisor discovery)
    └── login.py             copy of oauth_browser/login.py, without its CLI
```

Design principle: the upstream code stays untouched, its Home Assistant dependencies are
provided by `hass_shim/`. Upstream fixes can therefore be taken over by copying files.

`stellantis_login_worker/app/login.py` is a copy, not a shared module: the add-on
builder uses each add-on folder as its own build context, so it cannot reach outside.
Keep the two copies in sync when the Stellantis login flow changes.

## Development

```bash
cd stellantis_vehicles
pip install -r requirements.txt
python -m playwright install chromium
python app/main.py          # uses ./data as data directory, UI on http://localhost:8099/
```

Offline tests (no network, no broker):

```bash
for test in tests/smoke_*.py; do python "$test"; done

cd ../stellantis_login_worker
python tests/smoke_worker.py
pip install pytest pytest-asyncio
python -m pytest -q tests/test_request_reliability.py tests/test_login_outcomes.py
```

Local image build: `docker build --build-arg BUILD_VERSION=0.1.0 -t stellantis-vehicles:dev stellantis_vehicles`.
CI builds aarch64 and amd64 images of both add-ons and pushes them to GHCR.

## Status

**Stellantis Vehicles Add-on** works end to end (login, OTP, vehicle status, MQTT discovery),
including on a Raspberry Pi. Images are built by CI. Changes per version:
[CHANGELOG](stellantis_vehicles/CHANGELOG.md).

**Stellantis Login Worker**: the HTTP contract is covered by offline tests, and the
discovery by Home Assistant was verified on a Raspberry Pi. A live Stellantis login through
the standalone add-on has not been confirmed yet; it uses the same login code as the other
add-on. Changes per version: [CHANGELOG](stellantis_login_worker/CHANGELOG.md).

## License

MIT, see `LICENSE`. Upstream parts are MIT as well (Andrea De Giovine).
