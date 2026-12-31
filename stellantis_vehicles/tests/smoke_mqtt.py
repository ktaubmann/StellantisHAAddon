"""Offline test of the MQTT diagnosis (bridge/diagnosis.py) and its texts on
the ingress page. The connection cases use the real paho client against a tiny
local broker that only answers CONNECT.

    .venv/Scripts/python tests/smoke_mqtt.py
"""
import asyncio
import json
import logging
import os
import sys
import tempfile
from types import SimpleNamespace

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")
sys.path.insert(0, os.path.join(APP_DIR, "hass_shim"))
sys.path.insert(0, APP_DIR)

from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

from homeassistant.core import HomeAssistant  # noqa: E402

from bridge import diagnosis  # noqa: E402
from bridge.diagnosis import diagnose  # noqa: E402
from bridge.mqtt_bridge import MqttBridge  # noqa: E402
from web import server as web_server  # noqa: E402
from web.setup import STEP_DONE, STEP_LOGIN  # noqa: E402

VIN = "VR3TESTVIN0000001"


def check(condition, message):
    print(("  ok   " if condition else "  FAIL ") + message)
    if not condition:
        check.failures += 1


check.failures = 0


async def until(condition, timeout=10):
    for _ in range(int(timeout / 0.05)):
        if condition():
            return True
        await asyncio.sleep(0.05)
    return False


async def connection_cases(loop):
    print("connection (real paho client)")
    code = 5

    async def broker(reader, writer):
        try:
            await reader.read(1024)
            writer.write(bytes([0x20, 2, 0, code]))
            await writer.drain()
            if code == 0:
                await reader.read()
        except ConnectionError:
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(broker, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    bridge = MqttBridge("127.0.0.1", port, "user", "wrong", loop=loop)
    check(diagnose(bridge, True, None)["status"] == diagnosis.CONNECTING, "before the first attempt: connecting")
    bridge.connect()
    await until(lambda: bridge.refused_code is not None)
    result = diagnose(bridge, True, None)
    check(result["status"] == diagnosis.LOGIN_REFUSED_BY_BROKER and result["broker"] == f"127.0.0.1:{port}",
          f"access data refused: {result}")
    code = 3
    await until(lambda: bridge.refused_code == 3)
    check(diagnose(bridge, True, None)["status"] == diagnosis.REFUSED, "refused for another reason")
    code = 0
    await until(lambda: bridge.is_connected)
    check(diagnose(bridge, True, None)["status"] == diagnosis.CONNECTED and bridge.refused_code is None,
          "accepted later: connected, refusal forgotten")
    bridge.disconnect()
    server.close()

    gone = MqttBridge("127.0.0.1", port, None, None, loop=loop)
    gone.refused_code = 5
    gone.connect()
    check(await until(lambda: gone._unreachable_logged) and gone.refused_code is None, "closed port is noticed")
    check(diagnose(gone, True, None)["status"] == diagnosis.CONNECTING, "not reachable yet: connecting")
    gone.disconnected_since -= diagnosis.CONNECT_GRACE_S
    check(diagnose(gone, True, None)["status"] == diagnosis.UNREACHABLE, "after 30 s: unreachable")
    gone.disconnect()


def arrival_cases():
    print("arrival in Home Assistant")
    ha_dir = tempfile.mkdtemp(prefix="stellantis_mqtt_ha_")
    os.makedirs(os.path.join(ha_dir, ".storage"))

    def registry(data):
        with open(os.path.join(ha_dir, ".storage", "core.device_registry"), "w", encoding="utf-8") as f:
            json.dump(data, f)

    def devices(*identifiers, deleted=()):
        registry({"data": {"devices": [{"identifiers": [i]} for i in identifiers],
                           "deleted_devices": [{"identifiers": [i]} for i in deleted]}})

    now = diagnosis.monotonic()
    announced = {VIN: now}
    bridge = SimpleNamespace(is_connected=True, address="core-mosquitto:1883", announced_vehicles=lambda: announced)

    def status():
        return diagnose(bridge, False, ha_dir)["status"]

    check(status() == diagnosis.CONNECTED, "no registry: no statement about the arrival")
    for broken in ([], {"data": {}}, {"data": {"devices": [{"identifiers": None}]}}):
        registry(broken)
        check(status() == diagnosis.CONNECTED, f"unusable registry {broken}: no statement")
    # Identifiers with three parts exist in the wild (older integrations)
    devices(["hue", "1"], ["old", "a", "b"], ["other", f"stellantis_{VIN}"])
    check(status() == diagnosis.WAITING, "just announced: waiting")
    announced[VIN] = now - diagnosis.ARRIVAL_GRACE_S
    check(diagnose(bridge, False, ha_dir)["missing"] == [VIN] and status() == diagnosis.MISSING, "after 5 min: missing")
    devices(deleted=(["mqtt", f"stellantis_{VIN}"],))
    check(status() == diagnosis.MISSING, "a deleted device does not count")
    devices(["mqtt", f"stellantis_{VIN}"])
    check(status() == diagnosis.ARRIVED, "device present: arrived")
    announced["VIN2"] = now
    check(status() == diagnosis.WAITING, "second vehicle just announced: waiting")
    announced.clear()
    check(status() == diagnosis.CONNECTED, "no vehicle yet: connected")
    check(diagnose(None, False, ha_dir)["status"] == diagnosis.NO_BROKER, "no broker")


async def page_cases(loop):
    print("ingress page")
    hass = HomeAssistant(config_dir=tempfile.mkdtemp(prefix="stellantis_mqtt_"), language="de", loop=loop)
    snapshot = dict.fromkeys(("error", "message", "oauth_url", "oauth_expires", "mqtt_expires", "remote_commands",
                              "remote_commands_ready", "customer_id", "busy"))
    snapshot.update(step=STEP_DONE, mobile_app="MyPeugeot", country_code="DE", email="", oauth_mode="browser")
    flow = SimpleNamespace(snapshot=lambda: snapshot, step=STEP_DONE)
    result = {"status": None, "broker": "<b>:1883", "own_broker": True, "missing": [VIN]}
    client = TestClient(TestServer(web_server.build_app({"vehicles": []}, flow, hass, lambda: result)))
    await client.start_server()

    async def page():
        return await (await client.get("/")).text()

    statuses = list(web_server.MQTT_TEXT)
    check(set(diagnosis.PROBLEMS) < set(statuses) and len(statuses) == 9, "a text for every status")
    bad = []
    for language in ("de", "en"):
        pages = web_server.Pages(flow, hass, {})
        pages._de = language == "de"
        for status in statuses:
            for own in (True, False):
                text = pages._mqtt({**result, "status": status, "own_broker": own}, True)
                if "{" in text or "<b>" in text or "None" in text:
                    bad.append((language, status, own))
    check(not bad, f"texts complete and escaped {bad or ''}")
    result["status"] = diagnosis.MISSING
    text = await page()
    check("card err" in text and VIN in text and "homeassistant/#" in text, "missing vehicle: cause and hint")
    check("http-equiv" not in text, "no reload once the result is known")
    result["status"] = diagnosis.WAITING
    check("content='15'" in await page(), "waiting: page reloads")
    api = await (await client.get("/api/state")).json()
    check(api["mqtt_diagnosis"]["status"] == diagnosis.WAITING, "api/state")
    snapshot["step"] = STEP_LOGIN
    text = await page()
    check("http-equiv" not in text and "5 Minuten" not in text, "login form: no reload, no progress")
    result["status"] = diagnosis.NO_BROKER
    check("Kein MQTT-Broker" in await page(), "login form: problems are shown")
    await client.close()


async def main():
    logging.disable(logging.CRITICAL)
    loop = asyncio.get_running_loop()
    await connection_cases(loop)
    arrival_cases()
    await page_cases(loop)
    print(f"\n{check.failures} failures")
    return check.failures


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
