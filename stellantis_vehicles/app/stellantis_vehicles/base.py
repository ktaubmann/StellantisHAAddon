"""Own replacement for the upstream base.py (2026.12.1), coordinator half only.

Port of the coordinator every cloud client shares, without anything
Home-Assistant-specific. The PSA part (commands, maintenance, charge limit,
last trip, MQTT live events) is the vendored client/psa/coordinator.py, which
subclasses ``StellantisVehicleCoordinator`` from here and relies on:
  - the constructor signature, ``_vehicle`` / ``_stellantis`` / ``_sensors`` /
    ``_last_trip`` / ``_supported_features`` and the assignable ``data``
  - the hooks ``_fetch_vehicle_data``, ``_on_status_received``,
    ``_prepare_new_data``, ``_send_remote_command``, ``after_async_update_data``
  - ``send_command``, ``get_translation``, ``async_update_listeners``
client/psa/client.py additionally touches ``_commands_history`` (per action_id:
name, updates, service, message, retried, sent_at - the MQTT 400 retry resends
the entry's own service/message), ``async_refresh()`` and
``update_command_history()``.

Not ported, no PSA vehicle uses them: trips built from the statuses
(``builds_trips``), polled command results, client specific entities and
limits held by the vehicle.

Entities do not exist here; the MQTT bridge registers a listener and reads
``data`` / ``_sensors`` exactly like the upstream entity classes did. The
``_sensors`` dict is shared state: the bridge writes the converted entity
values into it and the coordinator reads them back (charge limit, ABRP sync,
last trip detection) - same one-cycle lag as upstream.
"""
import asyncio
import json
import logging
from datetime import UTC, timedelta
from time import monotonic
from typing import Any, Awaitable, Callable

from homeassistant.components import persistent_notification
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError, ServiceValidationError
from homeassistant.helpers import translation

from .const import (
    COMMAND_HISTORY_LIMIT,
    COMMAND_STATUS_STILL_IN_PROGRESS,
    DOMAIN,
    EMPTY_STATUS_LIMIT,
    PENDING_ACTION_TIMEOUT,
    UPDATE_INTERVAL,
    VEHICLE_TYPE_ELECTRIC,
    VEHICLE_TYPE_HYBRID,
)
from .utils import (
    SENSITIVE_DATA_FILTER,
    get_datetime,
    log_call,
    parse_timestamp,
    vehicle_removed_issue_id,
)

_LOGGER = logging.getLogger(__name__)
# Shared filter instance, attached once at import (upstream issue #414).
_LOGGER.addFilter(SENSITIVE_DATA_FILTER)

Listener = Callable[["StellantisVehicleCoordinator"], Awaitable[None] | None]

# Same as the debouncer of HA's DataUpdateCoordinator.async_request_refresh
REQUEST_REFRESH_COOLDOWN = 10  # seconds


class StellantisVehicleCoordinator:
    # Seconds between two polls of the vehicle, unless the user sets another
    # refresh interval.
    default_update_interval = UPDATE_INTERVAL

    def __init__(self, hass, config, vehicle, stellantis, translations, config_entry=None) -> None:
        self._hass = hass
        self._config = config
        self._vehicle = vehicle
        self._stellantis = stellantis
        self._translations = translations
        self._config_entry = config_entry
        self.name = DOMAIN
        self.update_interval = timedelta(seconds=self.default_update_interval)
        self.last_update_success = False

        self._data: dict = {}
        self._sensors: dict = {}
        self._commands_history: dict = {}
        self._disabled_commands: list[str] = []
        # action_id of the command currently blocking further remote commands,
        # or None; cleared once that command reaches a final status.
        self._pending_action_id: str | None = None
        self._last_trip = None
        self._phase_offset = 0
        self._empty_status_count = 0
        self._vehicle_removed = False
        # Written by the PSA coordinator (upstream diagnostics only)
        self._supported_features: dict[str, dict[str, Any]] | None = None

        self._listeners: list[Listener] = []
        self._task: asyncio.Task | None = None
        # Strong references for fire-and-forget listener notifications.
        self._notify_tasks: set[asyncio.Task] = set()
        self._refresh_lock = asyncio.Lock()
        self._request_refresh_timer: asyncio.TimerHandle | None = None
        self._last_requested_refresh = float("-inf")
        # Called once when polling stops because the token is dead
        # (upstream: config_entry.async_start_reauth). Set by main.py.
        self.on_auth_failed: Callable[[], None] | None = None

    # --- public API used by the bridge -------------------------------------
    @property
    def data(self) -> dict:
        """Last accepted vehicle status, {} before the first successful poll."""
        return self._data

    @data.setter
    def data(self, value: dict) -> None:
        self._data = value

    @property
    def vehicle(self) -> dict:
        return self._vehicle

    @property
    def vin(self) -> str:
        return self._vehicle.get("vin", "")

    @property
    def vehicle_type(self) -> str:
        return self._vehicle["type"]

    @property
    def stellantis(self):
        return self._stellantis

    @property
    def config(self) -> dict:
        return self._config

    @property
    def disabled_commands(self) -> list[str]:
        return self._disabled_commands

    @property
    def last_trip(self):
        return self._last_trip

    def get_translation(self, path, default=None):
        return self._translations.get(path, default)

    def add_listener(self, listener: Listener) -> None:
        self._listeners.append(listener)

    def remove_listener(self, listener: Listener) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)

    def start(self) -> None:
        """Start polling; also restarts a loop that ended after an auth failure."""
        if self._task is None or self._task.done():
            self._task = self._hass.loop.create_task(self._run(), name=f"{DOMAIN}:{self.vin}")

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def stop(self) -> None:
        if self._request_refresh_timer:
            self._request_refresh_timer.cancel()
            self._request_refresh_timer = None
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    def stagger_first_poll(self, offset_seconds) -> None:
        """Push this vehicle's first poll back once so several vehicles do not all
        poll at the same instant after a restart."""
        offset_seconds = int(offset_seconds)
        if offset_seconds <= 0:
            return
        self._phase_offset = offset_seconds

    def async_update_listeners(self) -> None:
        """Upstream name: schedule a listener notification from sync code."""
        task = self._hass.loop.create_task(self._notify())
        self._notify_tasks.add(task)
        task.add_done_callback(self._notify_tasks.discard)

    # --- polling -------------------------------------------------------------
    async def _run(self) -> None:
        if self._phase_offset:
            await asyncio.sleep(self._phase_offset)
            self._phase_offset = 0
        while True:
            try:
                await self.async_refresh()
            except ConfigEntryAuthFailed:
                _LOGGER.error("Authentication failed for %s, stopping polling", self.vin)
                if self.on_auth_failed:
                    self.on_auth_failed()
                return
            await asyncio.sleep(self._current_interval())

    def _current_interval(self) -> float:
        refresh_interval = self._sensors.get("number_refresh_interval")
        if refresh_interval and refresh_interval > 0:
            self.update_interval = timedelta(seconds=refresh_interval)
        else:
            self.update_interval = timedelta(seconds=self.default_update_interval)
        return self.update_interval.total_seconds()

    async def async_refresh(self) -> None:
        async with self._refresh_lock:
            try:
                await self._async_update_data()
            except ConfigEntryAuthFailed:
                self.last_update_success = False
                await self._notify()
                raise
            except Exception as err:  # noqa: BLE001 - upstream raises UpdateFailed here
                _LOGGER.debug("Error communicating with Stellantis API: %s", err)
                self.last_update_success = False
                await self._notify()
                return
            self.last_update_success = True
            await self._notify()

    async def async_request_refresh(self) -> None:
        """Debounced refresh after a changed setting: the first one runs right
        away, further ones within the cooldown are merged into one at its end."""
        if self._request_refresh_timer:
            return
        remaining = self._last_requested_refresh + REQUEST_REFRESH_COOLDOWN - monotonic()
        if remaining > 0:
            self._request_refresh_timer = self._hass.loop.call_later(remaining, self._start_requested_refresh)
            return
        await self._requested_refresh()

    def _start_requested_refresh(self) -> None:
        self._request_refresh_timer = None
        task = self._hass.loop.create_task(self._requested_refresh())
        self._notify_tasks.add(task)
        task.add_done_callback(self._notify_tasks.discard)

    async def _requested_refresh(self) -> None:
        self._last_requested_refresh = monotonic()
        try:
            await self.async_refresh()
        except ConfigEntryAuthFailed as err:
            _LOGGER.debug("Requested refresh of %s failed: %s", self.vin, err)
            if self.on_auth_failed:
                self.on_auth_failed()

    @log_call
    async def _async_update_data(self) -> None:
        """Update vehicle data from the cloud client (upstream logic, minus UpdateFailed)."""
        new_data = await self._fetch_vehicle_data()

        if not new_data:
            # Keep the last known data instead of blanking every entity on a
            # single empty response (404 / empty body).
            self._empty_status_count += 1
            _LOGGER.debug("Empty vehicle status response (%s in a row), keeping last known data",
                          self._empty_status_count)
            if self._empty_status_count < EMPTY_STATUS_LIMIT:
                return
            if self._empty_status_count % EMPTY_STATUS_LIMIT == 0 and not self._vehicle_removed:
                await self._reconcile_vehicle()
            raise RuntimeError("Empty vehicle status response")

        self._empty_status_count = 0
        self._clear_vehicle_removed()
        self._on_status_received(new_data)

        if self._is_stale(new_data):
            return

        self._prepare_new_data(new_data)
        # Like upstream: self.data still holds the previous status in there
        try:
            await self.after_async_update_data(new_data)
        except ConfigEntryAuthFailed:
            raise
        except Exception:  # noqa: BLE001
            # Deviation from upstream: a failing follow-up action must not
            # discard the fetched status, it would fail again on every poll.
            _LOGGER.exception("Follow-up actions after the update of %s failed", self.vin)
        self._data = new_data

    # --- hooks implemented by the client's coordinator -------------------------
    async def _fetch_vehicle_data(self) -> dict[str, Any] | None:
        """Fetch the vehicle status from the client; clients may add more data to it."""
        return await self._stellantis.get_vehicle_status(self._vehicle)

    def _on_status_received(self, new_data: dict[str, Any]) -> None:
        """A non-empty status arrived (called before the staleness check)."""

    def _prepare_new_data(self, new_data: dict[str, Any]) -> None:
        """Adjust a fresh status in place before it reaches the entities."""

    async def _send_remote_command(self, service: str, message: dict[str, Any]) -> str | None:
        """Hand a command to the client; returns its action id, or None if it was not sent."""
        raise NotImplementedError

    def _is_stale(self, new_data: dict) -> bool:
        """Whether new_data's updatedAt is not newer than the data already held."""
        if "updatedAt" not in new_data or "updatedAt" not in self._data:
            return False
        current_dt = parse_timestamp(self._data["updatedAt"])
        new_dt = parse_timestamp(new_data["updatedAt"])
        if current_dt is None or new_dt is None:
            _LOGGER.debug("Invalid updatedAt values, proceeding without timestamp comparison")
            return False
        if new_dt <= current_dt:
            _LOGGER.debug("API did not return updated vehicle data, skipping sensor update")
            return True
        return False

    async def _reconcile_vehicle(self) -> None:
        """Re-fetch the account vehicle list to check whether this vehicle was unpaired."""
        try:
            live = await self._stellantis.get_user_vehicles(force=True)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Could not refresh the vehicle list for %s: %s", self.vin, err)
            return
        live_vins = {vehicle.get("vin") for vehicle in live}
        if not live_vins or self.vin in live_vins:
            return
        self._vehicle_removed = True
        _LOGGER.warning("Vehicle %s is no longer linked to this Stellantis account", self.vin)
        # No repair issues without HA core: surface it as a notification instead.
        persistent_notification.async_create(
            self._hass,
            f"Vehicle {self.vin} is no longer linked to this Stellantis account.",
            title="Stellantis Vehicles",
            notification_id=vehicle_removed_issue_id(self.vin),
        )

    def _clear_vehicle_removed(self) -> None:
        if not self._vehicle_removed:
            return
        self._vehicle_removed = False
        _LOGGER.info("Vehicle %s is reachable again", self.vin)
        # Upstream deletes its repair issue here.
        persistent_notification.async_dismiss(self._hass, vehicle_removed_issue_id(self.vin))

    async def _notify(self) -> None:
        for listener in list(self._listeners):
            try:
                result = listener(self)
                if asyncio.iscoroutine(result):
                    await result
            except Exception as err:  # noqa: BLE001 - one broken listener must not stop polling
                _LOGGER.exception("Coordinator listener failed for %s: %s", self.vin, err)

    # --- command history -----------------------------------------------------
    @property
    def command_history(self) -> dict:
        if not self._commands_history:
            return {}
        history_items = []
        for action_id in self._commands_history:
            action_name = self._commands_history[action_id]["name"]
            for update in self._commands_history[action_id]["updates"]:
                status = update["info"]
                translation_path = f"component.stellantis_vehicles.entity.sensor.command_status.state.{status}"
                status = self.get_translation(translation_path, status)
                history_items.append((update["date"], f"{action_name}: {status}"))
        history_items.sort(key=lambda x: x[0], reverse=True)
        return {
            item[0].strftime("%d/%m/%y %H:%M:%S:%f")[:-4]: item[1]
            for item in history_items
        }

    @property
    def pending_action(self) -> bool:
        """A sent command without final status blocks further commands, but
        only for PENDING_ACTION_TIMEOUT seconds after its last activity."""
        if self._pending_action_id is None:
            return False
        pending_command = self._commands_history.get(self._pending_action_id)
        if not pending_command:
            return False
        last_activity_at = pending_command["updates"][-1]["date"] if pending_command["updates"] else pending_command["sent_at"]
        return (get_datetime() - last_activity_at).total_seconds() < PENDING_ACTION_TIMEOUT

    def _prune_command_history(self) -> None:
        """Drop the oldest entries beyond COMMAND_HISTORY_LIMIT."""
        excess = len(self._commands_history) - COMMAND_HISTORY_LIMIT
        for _ in range(max(0, excess)):
            del self._commands_history[next(iter(self._commands_history))]

    async def update_command_history(self, action_id, update=None) -> None:
        if action_id not in self._commands_history:
            return
        if update:
            self._commands_history[action_id]["updates"].append({"info": update, "date": get_datetime()})
            if update == "not_compatible":
                disabled_name = self._commands_history[action_id]["name"]
                if disabled_name not in self._disabled_commands:
                    self._disabled_commands.append(disabled_name)
            if update not in COMMAND_STATUS_STILL_IN_PROGRESS and self._pending_action_id == action_id:
                self._pending_action_id = None
        await self._notify()

    def update_command_history_rate_limit(self, name) -> None:
        current_datetime = get_datetime()
        self._commands_history.update({
            current_datetime.time(): {"name": name, "updates": [{"info": "rate_limit", "date": current_datetime}]}
        })
        self._prune_command_history()
        self.async_update_listeners()

    # --- commands ------------------------------------------------------------
    async def _exception_message(self, key: str, default: str, placeholders: dict) -> str:
        translations = await translation.async_get_translations(
            self._hass, self._hass.config.language, "exceptions", {DOMAIN})
        return translations.get(f"component.{DOMAIN}.exceptions.{key}.message", default).format(**placeholders)

    async def send_command(self, name: str, service: str, message: dict[str, Any]) -> None:
        if self.pending_action:
            placeholders = {"name": name, "pending_name": self._commands_history[self._pending_action_id]["name"]}
            raise ServiceValidationError(
                await self._exception_message(
                    "command_already_pending",
                    'Cannot send "{name}": "{pending_name}" is still waiting for a response from the vehicle.',
                    placeholders),
                translation_domain=DOMAIN,
                translation_key="command_already_pending",
                translation_placeholders=placeholders,
            )
        try:
            action_id = await self._send_remote_command(service, message)
        except ConfigEntryAuthFailed as e:
            _LOGGER.warning("Authentication failed while sending command '%s' to vehicle '%s': %s", name, self.vin, e)
            if self.on_auth_failed:
                self.on_auth_failed()
            action_id = None
        except Exception as e:
            _LOGGER.error("Failed to send command %s: %s", name, e)
            raise
        if action_id is None:
            placeholders = {"name": name}
            raise HomeAssistantError(
                await self._exception_message(
                    "command_not_sent", 'Cannot send "{name}" to the vehicle. See the log for details.', placeholders),
                translation_domain=DOMAIN,
                translation_key="command_not_sent",
                translation_placeholders=placeholders,
            )
        # service/message: a 400 "invalid token" answer for this action_id is
        # retried with its own payload (client/psa/client.py); sent_at:
        # pending_action fallback before any update arrived.
        self._commands_history.update({action_id: {
            "name": name, "updates": [], "service": service, "message": message,
            "retried": False, "sent_at": get_datetime(),
        }})
        self._prune_command_history()
        self._pending_action_id = action_id
        await self._notify()

    async def send_abrp_data(self, new_data: dict[str, Any]) -> None:
        tlm = {
            "utc": int(get_datetime().astimezone(UTC).timestamp()),
            "soc": None,
            "power": None,
            "speed": None,
            "lat": None,
            "lon": None,
            "is_charging": False,
            "is_dcfc": False,
            "is_parked": False,
        }
        sensors = self._sensors
        position = new_data.get("lastPosition")
        position = position if isinstance(position, dict) else {}
        coordinates = (position.get("geometry") or {}).get("coordinates") or []
        if sensors.get("battery") is not None:
            tlm["soc"] = sensors.get("battery")
        if sensors.get("speed") is not None:
            tlm["speed"] = sensors.get("speed")
        if len(coordinates) >= 2:
            tlm["lat"] = float(coordinates[1])
            tlm["lon"] = float(coordinates[0])
        if sensors.get("battery_charging") is not None:
            tlm["is_charging"] = sensors.get("battery_charging") == "InProgress"
        if sensors.get("battery_charging_type") is not None:
            tlm["is_dcfc"] = tlm["is_charging"] and sensors.get("battery_charging_type") == "Quick"
        if sensors.get("engine") is not None:
            tlm["is_parked"] = sensors.get("engine") == "Stop"
        if sensors.get("battery_health_resistance") is not None:
            tlm["soh"] = float(sensors.get("battery_health_resistance"))
        if sensors.get("battery_health_capacity") is not None:
            tlm["soh"] = float(sensors.get("battery_health_capacity"))
        if (position.get("properties") or {}).get("heading") is not None:
            tlm["heading"] = float(position["properties"]["heading"])
        if len(coordinates) == 3:
            tlm["elevation"] = float(coordinates[2])
        if sensors.get("temperature") is not None:
            tlm["ext_temp"] = sensors.get("temperature")
        if sensors.get("mileage") is not None:
            tlm["odometer"] = sensors.get("mileage")
        if sensors.get("autonomy") is not None:
            tlm["est_battery_range"] = sensors.get("autonomy")

        params = {"tlm": json.dumps(tlm), "token": sensors.get("text_abrp_token")}
        await self._stellantis.send_abrp_data(params)

    async def after_async_update_data(self, new_data: dict[str, Any]) -> None:
        """Do actions after a vehicle data update.

        Reads ``_sensors`` as filled by the bridge on the *previous* update,
        exactly like upstream (entities update after the coordinator).
        """
        if self.vehicle_type in [VEHICLE_TYPE_ELECTRIC, VEHICLE_TYPE_HYBRID]:
            await self._sync_abrp_if_enabled(new_data)

    async def _sync_abrp_if_enabled(self, new_data: dict[str, Any]) -> None:
        """Push the current status to ABRP if sync is enabled with a valid token."""
        if not self._sensors.get("switch_abrp_sync"):
            return
        token = self._sensors.get("text_abrp_token")
        if not token or len(token) != 36:
            return
        await self.send_abrp_data(new_data)
