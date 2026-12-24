"""The vendored PSA client with the adjustments the add-on needs.

Kept outside the vendored package so that its files stay unmodified.
"""
import importlib
import json
import logging
import os
import sys
from typing import Any

from homeassistant.exceptions import ConfigEntryAuthFailed

from stellantis_vehicles.client.psa.client import StellantisVehicles
from stellantis_vehicles.const import FIELD_COUNTRY_CODE, FIELD_MOBILE_APP, FIELD_MQTT_LIVE_UPDATES
from stellantis_vehicles.utils import SENSITIVE_DATA_FILTER

_LOGGER = logging.getLogger(__name__)
# Filters apply per logger, so this module needs the shared one as well.
_LOGGER.addFilter(SENSITIVE_DATA_FILTER)

# Module paths of the OTP package before upstream moved it to client/psa.
_OTP_OLD_PACKAGE = "stellantis_vehicles.otp"
_OTP_PACKAGE = "stellantis_vehicles.client.psa.otp"


def _alias_old_otp_modules() -> None:
    """Keep OTP files saved by add-on versions before 0.3.0 loadable.

    The file is a pickle naming its classes by module path. Upstream only maps
    its own old path (custom_components....); without this alias the user would
    need a new SMS activation. The next save writes the new path.
    """
    sys.modules.setdefault(_OTP_OLD_PACKAGE, importlib.import_module(_OTP_PACKAGE))
    for name in ("load", "oaep", "otp", "tokenizer"):
        sys.modules.setdefault(f"{_OTP_OLD_PACKAGE}.{name}", importlib.import_module(f"{_OTP_PACKAGE}.{name}"))


_alias_old_otp_modules()


def merge_preconditioning_programs(status: dict[str, Any]) -> None:
    """Make the programs available under "preconditioning", in place.

    The API sends the section as "preconditioning", "preconditionning" or
    both, depending on the vehicle. Upstream reads the programs from the first
    only; for a vehicle that has them in the second one, every preconditioning
    command would overwrite the programs stored in the car with empty ones.
    """
    programs = ((status.get("preconditionning") or {}).get("airConditioning") or {}).get("programs")
    if not programs:
        return
    section = status.get("preconditioning") or {}
    air_conditioning = section.get("airConditioning") or {}
    if air_conditioning.get("programs"):
        return
    status["preconditioning"] = {**section, "airConditioning": {**air_conditioning, "programs": programs}}


def home_assistant_url(ha_config_dir: str | None) -> str | None:
    """The URL set in Home Assistant under Settings > System > Network, the
    external one first. Read from its storage instead of the API: the add-on
    starts before Home Assistant does."""
    if not ha_config_dir:
        return None
    try:
        with open(os.path.join(ha_config_dir, ".storage", "core.config"), encoding="utf-8") as f:
            data = json.load(f)["data"]
        urls = [data.get("external_url"), data.get("internal_url")]
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as err:
        _LOGGER.debug("Could not read the Home Assistant URL: %s", err)
        return None
    for url in urls:
        if isinstance(url, str) and url.startswith(("http://", "https://")):
            return url.rstrip("/")
    return None


class AddonVehicles(StellantisVehicles):
    def __init__(self, hass) -> None:
        super().__init__(hass)
        # Upstream defaults to on. Not supported by the bridge yet, so the
        # client does not subscribe to the vehicle events.
        self.save_config({FIELD_MQTT_LIVE_UPDATES: False})
        self._last_maintenance: dict[str, dict] = {}

    def switch_app(self, mobile_app: str, country_code: str) -> None:
        """Use another brand app or country. The tokens and the customer id
        belong to the old one, so they are dropped and a new login is needed.
        Only at startup, before anything uses the login."""
        login_keys = ("oauth", "mqtt", "customer_id")
        for key in (*login_keys, FIELD_MOBILE_APP, FIELD_COUNTRY_CODE):
            # App and country too: saving them one by one would look up the
            # new app with the old country.
            self._config.pop(key, None)
        app = {FIELD_MOBILE_APP: mobile_app, FIELD_COUNTRY_CODE: country_code}
        self.save_config(app)
        data = {key: value for key, value in self._entry.data.items() if key not in login_keys}
        self._hass.config_entries.async_update_entry(self._entry, data={**data, **app})

    async def resize_and_save_picture(self, url, vin, load=None):
        """Save the picture in Home Assistant's www folder like upstream, but
        return an absolute URL: MQTT discovery rejects the whole entity if
        entity_picture is a path like /local/... Without a www folder or a
        known Home Assistant URL the manufacturer's URL is used."""
        config = self._hass.config
        if not os.path.isdir(config.path("www")):
            _LOGGER.info("Home Assistant has no www folder, using the manufacturer's vehicle picture URL")
            return url
        base_url = await self._hass.async_add_executor_job(home_assistant_url, config.ha_config_dir)
        if not base_url:
            _LOGGER.info("No Home Assistant URL set (Settings > System > Network), "
                         "using the manufacturer's vehicle picture URL")
            return url
        try:
            picture = await super().resize_and_save_picture(url, vin, load)
        except Exception as err:  # noqa: BLE001 - the picture is optional
            _LOGGER.warning("Could not save the vehicle picture, using the manufacturer's URL: %s", err)
            return url
        return f"{base_url}{picture}" if picture.startswith("/") else picture

    async def get_vehicle_status(self, vehicle):
        status = await super().get_vehicle_status(vehicle)
        if status:
            merge_preconditioning_programs(status)
        return status

    async def get_vehicle_maintenance(self, vehicle):
        """Deviation from upstream: an error on this optional endpoint keeps
        the last known values instead of failing the whole vehicle update."""
        try:
            maintenance = await super().get_vehicle_maintenance(vehicle)
        except ConfigEntryAuthFailed:
            raise
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Could not fetch maintenance data for %s: %s", vehicle["vin"], err)
            # Never empty: that would switch the polling off for good
            return self._last_maintenance.get(vehicle["vin"]) or {"updatedAt": None}
        if maintenance:
            self._last_maintenance[vehicle["vin"]] = maintenance
        return maintenance
