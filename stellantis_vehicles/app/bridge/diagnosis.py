"""Says whether the vehicles reach Home Assistant, and if not, where it stops.

A working broker connection proves little: the add-on may use another broker
than Home Assistant, or lack the rights to publish (brokers drop such messages
silently). Home Assistant's device registry shows whether they arrived.
"""
import json
import logging
import os
from time import monotonic

_LOGGER = logging.getLogger(__name__)

# Until then "connecting" is normal, e.g. while the broker is starting
CONNECT_GRACE_S = 30
# Home Assistant saves its registry after 10 s, during its own start after 180 s
ARRIVAL_GRACE_S = 300
# CONNACK codes: bad user name or password, not authorized
LOGIN_REFUSED = (4, 5)

NO_BROKER = "no_broker"
CONNECTING = "connecting"
UNREACHABLE = "unreachable"
LOGIN_REFUSED_BY_BROKER = "login_refused"
REFUSED = "refused"
CONNECTED = "connected"  # no vehicle yet, or no way to look into Home Assistant
WAITING = "waiting"
MISSING = "missing"
ARRIVED = "arrived"
PROBLEMS = (NO_BROKER, UNREACHABLE, LOGIN_REFUSED_BY_BROKER, REFUSED, MISSING)


def registered_devices(ha_config_dir: str | None) -> set[str] | None:
    """MQTT device identifiers known to Home Assistant, None if unknown."""
    if not ha_config_dir:
        return None
    try:
        with open(os.path.join(ha_config_dir, ".storage", "core.device_registry"), encoding="utf-8") as f:
            devices = json.load(f)["data"]["devices"]
        return {identifier[1] for device in devices for identifier in device["identifiers"]
                if len(identifier) == 2 and identifier[0] == "mqtt"}
    except (OSError, ValueError, KeyError, TypeError) as err:
        _LOGGER.debug("Could not read the Home Assistant device registry: %s", err)
        return None


def diagnose(bridge, own_broker: bool, ha_config_dir: str | None) -> dict:
    """``own_broker``: set in the add-on options instead of by the Supervisor.
    Reads a file, so not to be called on the event loop."""
    if bridge is None:
        return {"status": NO_BROKER, "broker": None, "own_broker": False, "missing": []}
    status, missing = CONNECTED, []
    if not bridge.is_connected:
        if bridge.refused_code is not None:
            status = LOGIN_REFUSED_BY_BROKER if bridge.refused_code in LOGIN_REFUSED else REFUSED
        else:
            status = CONNECTING if monotonic() - bridge.disconnected_since < CONNECT_GRACE_S else UNREACHABLE
    else:
        announced = bridge.announced_vehicles()
        known = registered_devices(ha_config_dir) if announced else None
        if known is not None:
            absent = {vin: since for vin, since in announced.items() if f"stellantis_{vin}" not in known}
            missing = sorted(vin for vin, since in absent.items() if monotonic() - since >= ARRIVAL_GRACE_S)
            status = MISSING if missing else WAITING if absent else ARRIVED
    return {"status": status, "broker": bridge.address, "own_broker": own_broker, "missing": missing}
