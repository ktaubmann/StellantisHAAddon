## 0.2.4

Update of the browser used for the login, no functional changes.

- Playwright 1.66.1 (was 1.63.0) with Chromium 161 (was 153).

## 0.2.3

Dependency update, no functional changes.

- aiohttp 3.14.5 (was 3.14.4), a bug fix release.

## 0.2.2

- The `timeout` option bounds each page step again; the whole login is limited
  to 240 seconds, with bounded browser cleanup.
- HTTP errors from the provider's login endpoint (e.g. 429/503) no longer abort
  the login; the page may retry within the deadline.
- `locale` in the request must be a language tag (e.g. `de-DE`), otherwise 400.
- Concurrent requests now receive HTTP 429 with `Retry-After: 10` instead of
  waiting in a credentials queue. Reauthenticate multiple accounts one at a time;
  retry the other account after the active login has completed.
- Return known, locally constructed failure reasons; unexpected browser errors
  keep a generic response without page text, credentials or token values.
- Keep the redacted stuck-page URL even without a debug directory. Debug logs
  include ForgeRock HTTP/numeric status, known callback types and console event
  levels; raw response bodies and console contents are omitted.
- Only documented login rejections abort early. Pending verification and unknown
  numeric provider codes keep waiting for the browser redirect within the deadline.

## 0.2.1

- Fix: installing or updating failed with `403 denied` from `ghcr.io/taubenhorst/…`.
  The GitHub account was renamed to `ktaubmann`; the add-on now pulls its image from
  `ghcr.io/ktaubmann/stellantis-login-worker-{arch}`
- Repository, support and image source links point to `ktaubmann/StellantisHAAddon`

## 0.2.0

- Supervisor discovery: on start the add-on announces itself as service
  `stellantis_vehicles` with its internal hostname and port, so the integration
  can take over the Login service URL without typing it in
  (`app/discovery.py`; best effort, a failure is logged and the worker still
  starts)
- The add-on log prints the internal URL, for integration versions without
  discovery support
- **Breaking:** port 3000 is no longer published on the host by default. Home
  Assistant reaches the worker via `http://<hostname>:3000` on the internal
  network. If you used `http://<home-assistant-ip>:3000`, either switch to the
  internal URL or set the host port again under the add-on's Network settings
- `tests/smoke_worker.py`: 8 more checks against a fake Supervisor (28 total)

## 0.1.0

First version.

- Standalone login service for the HACS integration `homeassistant-stellantis-vehicles`,
  for users who want to keep that integration but run the login locally
- `app/server.py`: aiohttp service speaking the wire format of the community
  `worker-v2` service (`POST /` → `{"code": …}`, `GET /health`), so it can be
  used as the integration's **Login service URL** without any other change
- `app/login.py`: our clean-room Playwright login, copied from the Stellantis
  Vehicles add-on minus its diagnostics CLI. No code from `worker-v2`, which
  carries no license
- Full Chromium instead of the headless shell (`channel="chromium"`); the shell
  is detected by the Stellantis identity provider, which then answers with
  `#failedLogin`
- One login at a time, Chromium started per request and closed afterwards, so
  the add-on idles at a few MB on small hosts
- `boot: manual` — the service is only needed for login and re-authentication
- Options: `log_level`, `timeout`
- `tests/smoke_worker.py`: 20 offline checks of the HTTP contract
