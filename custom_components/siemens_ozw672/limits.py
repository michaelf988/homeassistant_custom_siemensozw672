"""Keep the limits of number entities in step with the device.

A datapoint's Min and Max are part of its description, which discovery stores in the
config entry. They are not constants, though: on a Synco living QAX910 the comfort
heating setpoint may not exceed the comfort cooling setpoint and vice versa, so the
device reports each one's current value as the other's limit (issue #15). Limits kept
from discovery block valid writes and leave entities outside their own range.

Reading every description on every poll would double the traffic for these datapoints,
so a description is re-read only when there is a reason to:

* on the first reading after setup, since anything may have moved in the meantime;
* when a value changed: then for every number in the same menu, because the limit that
  moved is the *other* setpoint's, whose own value gives no hint of it;
* after a write, even one that changed nothing: a write the device ignored may well
  have been outside a range that had already moved.

The spot check in remap.py reads one description per poll anyway and hands it over
here, which covers limits that depend on something else.

The current limits live in memory only. Storing them in the config entry would reload
the whole integration each time one moved.
"""
from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Callable

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback

from .api import SiemensOzw672ApiClient, SiemensOzw672ApiError
from .const import DOMAIN, DP_UNRESOLVED, NUMBER
from .helpers import (
    datapoint_unit,
    dp_configs_for_hatype,
    parse_numeric,
    platform_enabled,
)

_LOGGER: logging.Logger = logging.getLogger(__package__)

LIMIT_KEYS = ("Min", "Max")

# A meter reading changes on nearly every poll and no setpoint depends on it, so a
# change of one says nothing about the limits in its menu.
METER_UNITS = ("kWh", "Wh")


class DatapointLimits:
    """The limits the device currently reports, for every configured number.

    One per loaded config entry, shared by all polling tiers: setpoints that limit
    each other need not be polled at the same priority.
    """

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, client: SiemensOzw672ApiClient
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.client = client
        self._numbers: dict[str, dict] = {}
        if platform_enabled(entry, NUMBER):
            self._numbers = {
                dp["Id"]: dp
                for dp in dp_configs_for_hatype(entry, "number")
                if not dp.get(DP_UNRESOLVED)
            }
        self._limits: dict[str, dict[str, float]] = {}
        self._values: dict[str, float] = {}
        self._stale: dict[str, None] = {}  # an ordered set
        self._listeners: dict[str, CALLBACK_TYPE] = {}
        self._task: asyncio.Task | None = None

    def get(self, id: str, key: str) -> float | None:
        """The limit last read from the device, or None if none was read yet."""
        return self._limits.get(id, {}).get(key)

    @callback
    def async_add_listener(self, id: str, listener: CALLBACK_TYPE) -> Callable[[], None]:
        """Call `listener` whenever a limit of this datapoint moves."""
        self._listeners[id] = listener

        @callback
        def remove() -> None:
            self._listeners.pop(id, None)

        return remove

    @callback
    def update(self, id: str, description: dict) -> None:
        """Take over the limits from a description that was just read."""
        if id not in self._numbers:
            return
        current = dict(self._limits.get(id, {}))
        for key in LIMIT_KEYS:
            limit = parse_numeric(description.get(key))
            if limit is not None and math.isfinite(limit):
                current[key] = limit
        if current == self._limits.get(id, {}):
            return
        _LOGGER.debug("Limits of OZW672 datapoint %s are now %s", id, current)
        self._limits[id] = current
        if id in self._listeners:
            self._listeners[id]()

    @callback
    def observe(self, readings: dict) -> None:
        """Look at fresh readings and re-read the limits they put in doubt."""
        for id, reading in readings.items():
            datapoint = self._numbers.get(id)
            value = parse_numeric(reading.get("Data", {}).get("Value"))
            if datapoint is None or value is None:
                continue
            previous = self._values.get(id)
            self._values[id] = value
            if previous is None:
                self._stale[id] = None
            elif value != previous and datapoint_unit(datapoint) not in METER_UNITS:
                self._stale.update(dict.fromkeys(
                    other for other in self._values
                    if self._numbers[other].get("MenuItem") == datapoint.get("MenuItem")
                ))
        self._schedule()

    @callback
    def written(self, id: str) -> None:
        """Re-read the limits of a datapoint that was just written."""
        if id in self._numbers:
            self._stale[id] = None
            self._schedule()

    @callback
    def _schedule(self) -> None:
        """Re-read in the background, so that no reading has to wait for it."""
        if self._stale and (self._task is None or self._task.done()):
            self._task = self.entry.async_create_background_task(
                self.hass, self._async_reread(), f"{DOMAIN} limits", eager_start=False
            )

    async def _async_reread(self) -> None:
        while self._stale:
            id = next(iter(self._stale))
            # Dropped before the request: a change arriving while it is under way
            # queues the datapoint again. It also means a description that cannot be
            # read is not retried on every poll; the spot check gets to it in time.
            del self._stale[id]
            try:
                description = await self.client.async_get_description(id)
            except SiemensOzw672ApiError as exception:
                # The rest stays queued for after the next poll. If the device is
                # gone, asking for each of them would only pile up timeouts.
                _LOGGER.debug("Could not re-read the limits of %s: %s", id, exception)
                return
            if description:
                self.update(id, description)
