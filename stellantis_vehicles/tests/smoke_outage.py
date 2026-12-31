"""Offline check of a Stellantis outage (HTTP 503 with an HTML page from the
login server, as in issue #55): the add-on must not use up the refresh limit
of 6 requests in 30 minutes, and must come back soon after the outage.

Runs hours of add-on time in moments: the event loop jumps to the next timer.

    .venv/Scripts/python tests/smoke_outage.py
"""
import asyncio
import json
import logging
import os
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")
sys.path.insert(0, os.path.join(APP_DIR, "hass_shim"))
sys.path.insert(0, APP_DIR)

from aiohttp import ContentTypeError  # noqa: E402

import homeassistant.helpers.event as shim_event  # noqa: E402
from homeassistant.core import HomeAssistant  # noqa: E402

import stellantis_vehicles.client.psa.client as psa  # noqa: E402
import stellantis_vehicles.utils as utils  # noqa: E402
from bridge.client import AddonVehicles  # noqa: E402
from runtime import Runtime  # noqa: E402
from stellantis_vehicles.exceptions import CommunicationError  # noqa: E402

MINUTE = 60
EPOCH = datetime(2026, 12, 28, 8, 0, tzinfo=UTC)


def check(condition, message):
    print(("  ok   " if condition else "  FAIL ") + message)
    if not condition:
        check.failures += 1


check.failures = 0


class JumpingLoop(asyncio.SelectorEventLoop):
    """Moves its clock forward instead of waiting for the next timer."""

    def __init__(self):
        super().__init__()
        self.now = 0.0
        select = self._selector.select

        def jump(timeout=None):
            events = select(0)
            if not events and timeout:
                self.now += timeout
            return events

        self._selector.select = jump

    def time(self):
        return self.now


class Response:
    def __init__(self, status, body):
        self.status = status
        self._body = body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def text(self):
        return self._body if isinstance(self._body, str) else json.dumps(self._body)

    async def json(self):
        if isinstance(self._body, str):
            raise ContentTypeError(SimpleNamespace(real_url="https://idp.example/token"), (), status=self.status,
                                   message="Attempt to decode JSON with unexpected mimetype: text/html")
        return self._body


class Provider:
    """Login server and API; the login server is down until ``up_at``."""

    def __init__(self, loop, up_at, access_token="old"):
        self.loop = loop
        self.up_at = up_at
        self.valid_token = "new"
        self.token_requests = []
        self.api_requests = []
        self.initial_token = access_token

    def request(self, method, url, headers=None, **_):
        if "access_token?" in url or url.endswith("/access_token"):
            self.token_requests.append(self.loop.time())
            if self.loop.time() < self.up_at:
                return Response(503, "<html>Service Unavailable</html>")
            return Response(200, {"access_token": "new", "refresh_token": "rt-new", "expires_in": 3600})
        self.api_requests.append(self.loop.time())
        if headers.get("Authorization") != "Bearer new":
            return Response(401, {"error": "invalid_token"})
        return Response(200, {"_embedded": {"vehicles": []}})

    def most_in_window(self):
        times = self.token_requests
        return max(sum(1 for t in times if start <= t < start + 30 * MINUTE) for start in times)


def new_client(loop, up_at, expires_in=timedelta(minutes=-1)):
    hass = HomeAssistant(config_dir=tempfile.mkdtemp(prefix="stellantis_smoke_"), language="en", loop=loop)
    client = AddonVehicles(hass)
    entry = hass.config_entries.entry
    client.set_entry(entry)
    config = {"mobile_app": "MyCitroen", "country_code": "DE", "customer_id": "MN-1", "remote_commands": False,
              "oauth": {"access_token": "old", "refresh_token": "rt-old",
                        "expires_in": (psa.get_datetime() + expires_in).isoformat()}}
    for key, value in config.items():
        client.update_stored_config(key, value)
    client.save_config(config)
    provider = Provider(loop, up_at)

    async def close_session():
        pass

    client.start_session = lambda: None
    client.close_session = close_session
    client._session = provider
    return hass, client, provider


def new_runtime(hass, client):
    flow = SimpleNamespace(can_relogin=False, credentials_id=None, busy=False, reauth=lambda **_: None)
    state = {"vehicles": []}
    return Runtime(hass, client, None, flow, state), state


async def start_during_outage(outage_minutes):
    """Start with an expired token; returns (provider, minutes from the end
    of the outage until the vehicle list was there, state during it)."""
    loop = asyncio.get_running_loop()
    begin = loop.time()
    hass, client, provider = new_client(loop, begin + outage_minutes * MINUTE)
    runtime, state = new_runtime(hass, client)
    await runtime.start()
    error = state.get("vehicles_error")
    while "vehicles_error" in state and loop.time() < provider.up_at + 120 * MINUTE:
        await asyncio.sleep(5)
    delay = (loop.time() - provider.up_at) / MINUTE
    check(not runtime._login_required, f"{outage_minutes} min outage: no new login requested")
    await runtime.stop()
    client.reset_scheduled_tokens()
    return provider, delay, error


async def main():
    loop = asyncio.get_running_loop()
    # Everything that looks at a clock follows the loop
    now = lambda: EPOCH + timedelta(seconds=loop.time())  # noqa: E731
    psa.get_datetime = now
    shim_event.datetime = SimpleNamespace(now=lambda _tz=None: now())
    utils.monotonic = loop.time
    import bridge.client as bridge_client
    bridge_client.get_datetime = now
    bridge_client.monotonic = loop.time

    messages = []
    handler = logging.Handler()
    handler.emit = lambda record: messages.append(record.getMessage())
    for name in ("runtime", "stellantis_vehicles.client.psa.client", "bridge.client"):
        logging.getLogger(name).addHandler(handler)
        logging.getLogger(name).propagate = False

    print("add-on start during an outage")
    worst = 0.0
    for minutes in (2, 4, 7, 10, 15, 20, 29, 45, 60, 120):
        provider, delay, error = await start_during_outage(minutes)
        worst = max(worst, delay)
        check(provider.most_in_window() <= 6 and not any("Rate limit exceeded" in m for m in messages),
              f"{minutes} min outage: refresh limit not used up")
        check(delay <= 12, f"{minutes} min outage: back {delay:.1f} min after its end")
        messages.clear()
    print(f"  longest delay after an outage: {worst:.1f} min")
    check("HTTP 503" in error and "401" not in error, f"the state names the cause: {error}")

    print("no request per minute with a token known to be expired")
    provider, _, _ = await start_during_outage(60)
    check(len([t for t in provider.api_requests if t < provider.up_at]) == 0, "API not asked during the outage")
    check(len([m for m in messages if "Could not fetch the vehicle list" in m]) == 1, "logged once, not every minute")
    messages.clear()

    print("outage while polling")
    begin = loop.time()
    hass, client, provider = new_client(loop, begin + 90 * MINUTE, timedelta(minutes=6))
    await client.scheduled_tokens_refresh()
    back = None
    for _ in range(140):
        await asyncio.sleep(MINUTE)
        try:
            await client.make_http_request("https://api.example/status", headers={
                "Authorization": f"Bearer {client.get_config('oauth')['access_token']}"})
        except CommunicationError:
            continue
        back = (loop.time() - provider.up_at) / MINUTE
        break
    check(provider.most_in_window() <= 6 and not any("Rate limit exceeded" in m for m in messages),
          "refresh limit not used up")
    check(back is not None and back <= 12, f"back after {back if back is None else round(back, 1)} min")
    client.reset_scheduled_tokens()

    print("a new login ends the waiting time")
    hass, client, provider = new_client(loop, loop.time() + 60 * MINUTE)
    await client.scheduled_tokens_refresh()
    provider.up_at = loop.time()
    client.get_config("oauth")["refresh_token"] = "rt-from-login"
    await client.refresh_oauth_token_request("old")
    check(client.get_config("oauth")["access_token"] == "new", "refreshed right away")
    client.reset_scheduled_tokens()

    print(f"\n{check.failures} failures")
    return check.failures


if __name__ == "__main__":
    event_loop = JumpingLoop()
    sys.exit(event_loop.run_until_complete(main()))
