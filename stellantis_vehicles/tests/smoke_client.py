"""Offline check of the vendored PSA client as the add-on uses it: OAuth
token exchange and refresh, MQTT token fallback, dates sent to the API, OTP
files of older add-on versions, programs and maintenance adjustments.

    .venv/Scripts/python tests/smoke_client.py
"""
import asyncio
import json
import logging
import os
import re
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from io import BytesIO
from types import SimpleNamespace

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")
sys.path.insert(0, os.path.join(APP_DIR, "hass_shim"))
sys.path.insert(0, APP_DIR)

from PIL import Image  # noqa: E402

from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.exceptions import ConfigEntryAuthFailed  # noqa: E402

from bridge.client import AddonVehicles, home_assistant_url, merge_preconditioning_programs  # noqa: E402
from stellantis_vehicles.client.psa.client import _redact_body  # noqa: E402
from stellantis_vehicles.client.psa.otp.otp import Otp, load_otp, save_otp  # noqa: E402
from stellantis_vehicles.utils import get_datetime  # noqa: E402


def check(condition, message):
    print(("  ok   " if condition else "  FAIL ") + message)
    if not condition:
        check.failures += 1


check.failures = 0


class Client(AddonVehicles):
    """Records HTTP requests; ``answer`` decides on the response."""

    def __init__(self, hass):
        super().__init__(hass)
        self.requests = []
        self.answer = None

    async def make_http_request(self, url, method="GET", headers=None, params=None, json_data=None, data=None, timeout=60, _retried=False):
        self.requests.append(SimpleNamespace(url=url, method=method, headers=headers, json=json_data, data=data))
        await asyncio.sleep(0)
        result = self.answer(self.requests[-1])
        if isinstance(result, Exception):
            raise result
        return result


def new_client():
    hass = HomeAssistant(config_dir=tempfile.mkdtemp(prefix="stellantis_smoke_"), language="en",
                         loop=asyncio.get_running_loop())
    client = Client(hass)
    client.set_entry(hass.config_entries.entry)
    client.save_config({
        "mobile_app": "MyPeugeot", "country_code": "DE", "customer_id": "MN-1",
        "oauth": {"access_token": "at1", "refresh_token": "rt1", "expires_in": get_datetime().isoformat()},
        "mqtt": {"access_token": "m1", "refresh_token": "mr1", "expires_in": get_datetime().isoformat(),
                 "refresh_token_expires_at": (get_datetime() + timedelta(days=2)).isoformat()}})
    return client


async def main():
    print("OAuth code exchange")
    client = new_client()
    client.save_config({"oauth_code": "SECRETCODE"})
    client.answer = lambda _request: {"access_token": "a", "refresh_token": "r", "expires_in": 3600}
    await client.get_access_token()
    request = client.requests[-1]
    check("SECRETCODE" not in request.url and "?" not in request.url, "code is not part of the URL")
    check(request.data["code"] == "SECRETCODE" and request.data["grant_type"] == "authorization_code"
          and re.fullmatch(r"\w+://oauth2redirect/de", request.data["redirect_uri"]), f"form body: {sorted(request.data)}")
    check(_redact_body({"email": "e", "password": "p", "code": "c", "x": 1})
          == {"email": "###", "password": "###", "code": "###", "x": 1}, "credentials masked in the failed-request log")

    print("concurrent OAuth refreshes")
    client = new_client()
    client.answer = lambda _request: {"access_token": "at2", "refresh_token": "rt2", "expires_in": 3600}
    await asyncio.gather(client.refresh_oauth_token_request("at1"), client.refresh_oauth_token_request("at1"),
                         client.refresh_oauth_token_request())
    check(len(client.requests) == 1, f"one request for three callers: {len(client.requests)}")
    check(client._entry.data["oauth"]["refresh_token"] == "rt2", "rotated token stored")

    print("rejected MQTT refresh token")
    client = new_client()

    async def otp_code():
        return "123456"

    client.get_otp_code = otp_code
    client.answer = lambda r: (ConfigEntryAuthFailed("invalid_grant") if r.json["grant_type"] == "refresh_token"
                               else {"access_token": "m2", "refresh_token": "mr2", "expires_in": 900})
    await client.scheduled_mqtt_token_refresh(force=True)
    check([r.json["grant_type"] for r in client.requests] == ["refresh_token", "password"], "OTP tried after invalid_grant")
    check(client.remote_commands and client.get_config("mqtt")["access_token"] == "m2", "remote commands stay enabled")
    client.reset_scheduled_tokens()

    print("dates are sent as UTC")
    client = new_client()
    published = []
    client._mqtt = SimpleNamespace(is_connected=lambda: True, username_pw_set=lambda *_: None,
                                   publish=lambda topic, data, **_: published.append(json.loads(data)) or SimpleNamespace(rc=0))
    client.get_config("mqtt")["expires_in"] = (get_datetime() + timedelta(hours=1)).isoformat()
    await client.send_mqtt_message("/Horn", {}, {"vin": "V"})
    client.reset_scheduled_tokens()
    sent = datetime.fromisoformat(published[0]["req_date"])
    check(abs((datetime.now(UTC) - sent).total_seconds()) < 5, f"command req_date {published[0]['req_date']}")
    client.answer = lambda _request: {}
    await client.get_vehicle_last_trip({"vin": "V", "vehicle_id": "1"})
    check(re.search(r"timestamps=\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ/", client.requests[-1].url) is not None, "trips filter")

    print("OTP file written before 0.3.0")
    path = os.path.join(tempfile.mkdtemp(prefix="stellantis_smoke_"), "otp.pickle")
    # Written by 0.2.8 (inactive OTP object, no account data)
    old = load_otp(os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "otp_0.2.8.pickle"))
    check(isinstance(old, Otp) and old.macid == "4a5b", "old module path still loads")
    save_otp(old, path)
    with open(path, "rb") as file:
        raw = file.read()
    check(b"stellantis_vehicles.client.psa.otp.otp" in raw and b"stellantis_vehicles.otp." not in raw, "saved with the new module path")
    check(load_otp(path).macid == "4a5b", "and loads again")

    print("preconditioning programs")
    programs = [{"slot": 1}]
    status = {"preconditioning": {"airConditioning": {"status": "Disabled"}},
              "preconditionning": {"airConditioning": {"programs": programs}}}
    merge_preconditioning_programs(status)
    check(status["preconditioning"]["airConditioning"] == {"status": "Disabled", "programs": programs}, "taken over from the other section")
    status = {"preconditionning": {"airConditioning": {"programs": programs}}}
    merge_preconditioning_programs(status)
    check(status["preconditioning"]["airConditioning"]["programs"] == programs, "section missing altogether")
    own = [{"slot": 2}]
    status = {"preconditioning": {"airConditioning": {"programs": own}},
              "preconditionning": {"airConditioning": {"programs": programs}}}
    merge_preconditioning_programs(status)
    check(status["preconditioning"]["airConditioning"]["programs"] == own, "existing programs win")

    print("maintenance error before the first answer")
    client = new_client()
    client.answer = lambda _request: RuntimeError("down")
    result = await client.get_vehicle_maintenance({"vin": "V", "links": {"maintenance": {"href": "https://x/m"}}})
    check(bool(result) and "mileageBeforeMaintenance" not in result, "no values, but polling goes on")

    print("VIN in the maintenance error log")
    vin = "VR3TESTVIN0000001"
    client.save_config({"anonymize_logs": True})
    client.logger_filter.add_custom_value(vin)
    messages = []
    handler = logging.Handler()
    handler.emit = lambda record: messages.append(record.getMessage())
    logger = logging.getLogger("bridge.client")
    level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    await client.get_vehicle_maintenance({"vin": vin, "links": {"maintenance": {"href": "https://x/m"}}})
    logger.removeHandler(handler)
    logger.setLevel(level)
    check(len(messages) == 1 and vin not in messages[0], f"masked: {messages}")

    print("vehicle picture")
    remote = "https://maker.example/pic?view=1"
    png = BytesIO()
    Image.new("RGB", (80, 40)).save(png, "PNG")

    async def load():
        return png.getvalue()

    async def broken():
        raise OSError("no picture")

    client = new_client()
    client.save_config({"customer_id": "cust"})
    check(await client.resize_and_save_picture(remote, "V", load) == remote, "no HA folder: manufacturer URL")
    ha_dir = tempfile.mkdtemp(prefix="stellantis_smoke_ha_")
    client._hass.config.ha_config_dir = ha_dir
    check(await client.resize_and_save_picture(remote, "V", load) == remote, "no www folder: manufacturer URL")
    os.makedirs(os.path.join(ha_dir, "www"))
    check(await client.resize_and_save_picture(remote, "V", load) == remote, "no HA URL: manufacturer URL")
    check(os.listdir(os.path.join(ha_dir, "www")) == [], "nothing saved without a HA URL")
    os.makedirs(os.path.join(ha_dir, ".storage"))

    def ha_urls(external, internal):
        with open(os.path.join(ha_dir, ".storage", "core.config"), "w", encoding="utf-8") as f:
            json.dump({"data": {"external_url": external, "internal_url": internal}}, f)

    ha_urls(None, None)
    check(home_assistant_url(ha_dir) is None, "HA URLs not set")
    ha_urls(None, "http://ha.local:8123")
    check(home_assistant_url(ha_dir) == "http://ha.local:8123", "internal URL as fallback")
    ha_urls("https://ha.example/", "http://ha.local:8123")
    check(await client.resize_and_save_picture(remote, "V", broken) == remote, "failed download: manufacturer URL")
    picture = await client.resize_and_save_picture(remote, "V", load)
    check(picture == "https://ha.example/local/stellantis_vehicles/cust/V.png", f"absolute local URL: {picture}")
    check(os.path.isfile(os.path.join(ha_dir, "www", "stellantis_vehicles", "cust", "V.png")), "saved in HA's www")
    check(await client.resize_and_save_picture(remote, "V", broken) == picture, "existing picture is reused")
    with open(os.path.join(ha_dir, ".storage", "core.config"), "w", encoding="utf-8") as f:
        f.write("[]")
    check(home_assistant_url(ha_dir) is None, "unreadable HA configuration")

    print(f"\n{check.failures} failures")
    return check.failures


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
