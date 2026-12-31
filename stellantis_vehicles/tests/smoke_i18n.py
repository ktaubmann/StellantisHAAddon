"""Offline check of the translation loader: all vendored languages load,
partially translated files fall back to English per key, aliases resolve.

    .venv/Scripts/python tests/smoke_i18n.py
"""
import asyncio
import json
import os
import re
import sys
import tempfile

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")
sys.path.insert(0, os.path.join(APP_DIR, "hass_shim"))
sys.path.insert(0, APP_DIR)

from homeassistant.helpers import translation  # noqa: E402

from main import mqtt_settings, resolve_language  # noqa: E402

DOMAIN = "stellantis_vehicles"
LANGS = ["cz", "da", "de", "en", "es", "fi", "fr", "it", "nb", "nl", "no", "pl", "pt", "sl", "sv"]
BATTERY = f"component.{DOMAIN}.entity.sensor.battery.name"
OTP_ERR = f"component.{DOMAIN}.config.error.get_mqtt_access_token_nok_access"


def check(condition, message):
    print(("  ok   " if condition else "  FAIL ") + message)
    if not condition:
        check.failures += 1


check.failures = 0


def option_paths(path, root):
    """Option keys below ``root:`` as dotted paths; PyYAML is no runtime dependency."""
    lines = open(path, encoding="utf-8").read().split(f"\n{root}:\n" if root == "schema" else f"{root}:\n", 1)[1]
    result, stack = {}, []
    for line in lines.splitlines():
        match = re.match(r"( +)(\w+):\s*(.*)$", line)
        if not match:
            break
        depth = len(match[1]) // 2
        stack = stack[:depth - 1] + [match[2]]
        result[".".join(stack)] = match[3]
    return result


async def main():
    en_entity = await translation.async_get_translations(None, "en", "entity", {DOMAIN})
    en_config = await translation.async_get_translations(None, "en", "config", {DOMAIN})
    check(en_entity[BATTERY] == "Battery" and OTP_ERR in en_config, "english base")

    print("all vendored languages")
    for lang in LANGS:
        entity = await translation.async_get_translations(None, lang, "entity", {DOMAIN})
        config = await translation.async_get_translations(None, lang, "config", {DOMAIN})
        # Every English key must exist (fallback); extra upstream keys are fine
        check(set(en_entity) <= set(entity) and set(en_config) <= set(config),
              f"{lang}: {len(entity)} entity / {len(config)} config keys (battery = {entity.get(BATTERY)!r})")

    print("fallback and aliases")
    fr = await translation.async_get_translations(None, "fr-FR", "entity", {DOMAIN})
    check(fr[BATTERY] == "Niveau batterie", "region code fr-FR -> fr")
    no = await translation.async_get_translations(None, "no", "config", {DOMAIN})
    check(no[OTP_ERR] == en_config[OTP_ERR], "untranslated key in no.json falls back to English text")
    cs = await translation.async_get_translations(None, "cs", "entity", {DOMAIN})
    check(cs[BATTERY] == "Baterie", "alias cs -> cz.json")
    xx = await translation.async_get_translations(None, "xx", "entity", {DOMAIN})
    check(xx[BATTERY] == "Battery", "unknown language -> English")

    print("names and descriptions of the add-on options")
    addon = os.path.join(APP_DIR, "..")
    options = option_paths(os.path.join(addon, "config.yaml"), "schema")
    check("mqtt.host" in options, f"{len(options)} options in config.yaml")
    for lang in ("de", "en"):
        texts = option_paths(os.path.join(addon, "translations", f"{lang}.yaml"), "configuration")
        paths = {option.replace(".", ".fields.") for option in options}
        missing = [f"{path}.{leaf}" for path in paths for leaf in ("name", "description") if not texts.get(f"{path}.{leaf}")]
        check(not missing, f"{lang}: all options described {missing or ''}")
        known = {path.rsplit(".", 1)[0] for path in texts if path.endswith(".name")}
        check(known == paths, f"{lang}: no texts for unknown options {known - paths or ''}")

    print("language option")
    ha_dir = tempfile.mkdtemp(prefix="stellantis_smoke_ha_")
    os.makedirs(os.path.join(ha_dir, ".storage"))

    def ha_config(data):
        with open(os.path.join(ha_dir, ".storage", "core.config"), "w", encoding="utf-8") as f:
            json.dump(data, f)

    check(resolve_language({"language": "auto"}, None) == "en", "auto without the HA folder: English")
    check(resolve_language({"language": "auto"}, ha_dir) == "en", "auto without HA settings: English")
    ha_config({"data": {"language": "fr"}})
    check(resolve_language({"language": "auto"}, ha_dir) == "fr", "auto: language of Home Assistant")
    check(resolve_language({}, ha_dir) == "fr", "missing option behaves like auto")
    check(resolve_language({"language": "de"}, ha_dir) == "de", "a set language wins")
    for broken in ([], {"data": []}, {"data": {"language": None}}):
        ha_config(broken)
        check(resolve_language({"language": "auto"}, ha_dir) == "en", f"unusable HA settings {broken}: English")

    print("MQTT broker: options or Supervisor, never mixed")
    supervisor = {"HOST": "core-mosquitto", "PORT": "1884", "USER": "addons", "PASSWORD": "x"}
    os.environ.update({f"STELLANTIS_MQTT_{key}": value for key, value in supervisor.items()})
    broker = mqtt_settings({"mqtt": {"host": "", "port": 1883, "username": "me", "password": "y"}})
    check(broker == {"host": "core-mosquitto", "port": 1884, "username": "addons", "password": "x"}, "empty host: Supervisor")
    broker = mqtt_settings({"mqtt": {"host": "broker", "port": 1885, "username": "", "password": ""}})
    check(broker == {"host": "broker", "port": 1885, "username": None, "password": None}, "own host: options only")
    for key in supervisor:
        del os.environ[f"STELLANTIS_MQTT_{key}"]
    check(mqtt_settings({"mqtt": {"host": "", "port": 1883}}) is None, "no broker")

    print(f"\n{check.failures} failures")
    return check.failures


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
