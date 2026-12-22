"""The limits of number entities follow the device (issue #15).

On a Synco living QAX910 the comfort heating setpoint may not exceed the comfort
cooling setpoint and vice versa, so the device reports each one's current value as
the other's limit. The integration kept the limits from discovery, which blocked
valid writes and left entities outside their own range.
"""
import copy
from unittest.mock import patch

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.siemens_ozw672.api import (
    SiemensOzw672ApiClient,
    SiemensOzw672ApiError,
)
from custom_components.siemens_ozw672.const import (
    CONF_DATAPOINTS,
    DOMAIN,
    PRIORITY_FAST,
    PRIORITY_MEDIUM,
    PRIORITY_SLOW,
)

from .test_remap import TESTDATA_TREESTAMP, _dp, _entry, _setup, _state, _unique_id

HEAT, COOL, OTHER, METER = "319", "318", "400", "500"
ROOM = "Jochem->Setpoints"


def _number(id, name, menu=ROOM, priority=PRIORITY_MEDIUM, unit="°C", low="5.0", high="35.0"):
    return _dp(id, id, name, menu, "Numeric", "number", priority=priority, descr_name=name,
               Unit=unit, Min=low, Max=high, Resolution="0.1", DecimalDigits="1")


def _datapoints(cool_priority=PRIORITY_MEDIUM):
    """What discovery stored while heating was at 20 and cooling at 21."""
    return [
        _number(HEAT, "Comfort heating", low="16.0", high="21.0"),
        _number(COOL, "Comfort cooling", low="20.0", high="35.0", priority=cool_priority),
        _number(OTHER, "Elsewhere", menu="Wouter->Setpoints"),
    ]


class FakeDevice:
    """An OZW772 whose heating and cooling setpoints limit each other."""

    def __init__(self, datapoints):
        self.names = {dp["Id"]: dp["DPDescr"]["Name"] for dp in datapoints}
        self.units = {dp["Id"]: dp["DPDescr"]["Unit"] for dp in datapoints}
        self.values = {HEAT: 20.0, COOL: 21.0, OTHER: 20.0, METER: 100.0}
        self.described = []
        self.failing = set()

    def limits(self, id):
        if id == HEAT:
            return 16.0, self.values[COOL]
        if id == COOL:
            return self.values[HEAT], 35.0
        return 5.0, 35.0

    async def get_data(self, datapoints):
        return {
            dp["Id"]: {"Data": {"Type": "Numeric", "Unit": self.units[dp["Id"]],
                                "Value": f"   {self.values[dp['Id']]}"},
                       "Result": {"Success": "true"}}
            for dp in datapoints
        }

    async def get_description(self, id):
        self.described.append(id)
        if id in self.failing:
            raise SiemensOzw672ApiError("no answer")
        low, high = self.limits(id)
        return {"Type": "Numeric", "Name": self.names[id], "Unit": self.units[id],
                "Min": f"{low:.6f}", "Max": f"{high:.6f}", "Resolution": "0.100000"}

    async def write(self, datapoint, value):
        low, high = self.limits(datapoint["Id"])
        if low <= float(value) <= high:  # otherwise accepted, but ignored
            self.values[datapoint["Id"]] = float(value)
        return {"Result": {"Success": "true"}}


@pytest.fixture
def start(hass):
    """Set up an entry against a FakeDevice and return both."""
    patches = []

    async def _start(datapoints=None, before=None):
        datapoints = datapoints or _datapoints()
        device = FakeDevice(datapoints)
        if before:
            before(device)
        for name, fake in (
            ("async_get_data", device.get_data),
            ("async_get_description", device.get_description),
            ("async_write_data", device.write),
        ):
            patcher = patch.object(SiemensOzw672ApiClient, name, side_effect=fake)
            patcher.start()
            patches.append(patcher)
        entry = _entry(hass, datapoints, treestamp=TESTDATA_TREESTAMP)
        await _setup(hass, entry)
        return entry, device

    yield _start
    for patcher in patches:
        patcher.stop()


async def _poll(hass, entry, priority=PRIORITY_MEDIUM):
    await hass.data[DOMAIN][entry.entry_id].coordinators[priority].async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)


async def _set(hass, opline, value):
    entity_id = er.async_get(hass).async_get_entity_id(
        "number", DOMAIN, _unique_id(hass, opline)
    )
    await hass.services.async_call(
        "number", "set_value", {"entity_id": entity_id, "value": value}, blocking=True
    )
    await hass.async_block_till_done(wait_background_tasks=True)


def _range(hass, opline):
    attributes = _state(hass, "number", opline).attributes
    return attributes["min"], attributes["max"]


async def test_raising_the_linked_setpoint_on_the_device_moves_the_limit(hass, start):
    """The reported case. Heating never leaves its own old range, so only the change
    of the *other* setpoint can tell that its limit moved."""
    entry, device = await start()
    with pytest.raises(ServiceValidationError):
        await _set(hass, HEAT, 23.0)

    device.values[COOL] = 25.3
    await _poll(hass, entry)

    assert _range(hass, HEAT) == (16.0, 25.3)
    await _set(hass, HEAT, 23.0)
    assert device.values[HEAT] == 23.0


async def test_a_write_moves_the_limit_of_the_linked_setpoint(hass, start):
    _, device = await start()

    await _set(hass, COOL, 24.4)

    assert _range(hass, HEAT) == (16.0, 24.4)
    assert device.values[COOL] == 24.4


async def test_linked_setpoints_may_be_polled_at_different_priorities(hass, start):
    entry, device = await start(_datapoints(cool_priority=PRIORITY_FAST))

    device.values[COOL] = 25.3
    await _poll(hass, entry, PRIORITY_FAST)

    assert _range(hass, HEAT) == (16.0, 25.3)


async def test_limits_that_moved_before_startup_are_picked_up(hass, start):
    """Reloading the entry did not help before; now the first poll re-reads them."""
    entry, _ = await start(before=lambda device: device.values.update({COOL: 25.3}))

    assert _range(hass, HEAT) == (16.0, 25.3)
    # Kept in memory only: storing them would reload the entry on every change.
    assert entry.data[CONF_DATAPOINTS] == _datapoints()


async def test_an_ignored_write_rereads_the_limits(hass, start):
    """Lowered on the device since the last poll: the write is accepted and ignored."""
    _, device = await start()
    device.values[COOL] = 20.5

    await _set(hass, HEAT, 20.9)

    assert device.values[HEAT] == 20.0
    assert _range(hass, HEAT) == (16.0, 20.5)


async def test_steady_values_cost_no_extra_requests(hass, start):
    entry, device = await start()
    device.described.clear()

    for _ in range(3):
        await _poll(hass, entry)

    # Just the spot check that every poll makes anyway.
    assert len(device.described) == 3


async def test_only_the_same_menu_is_reread(hass, start):
    entry, device = await start()
    await _poll(hass, entry)
    await _poll(hass, entry)  # the spot check comes round to HEAT again after OTHER
    device.described.clear()

    device.values[COOL] = 25.3
    await _poll(hass, entry)

    spot_check, *reread = device.described
    assert sorted(reread) == [COOL, HEAT]


async def test_the_spot_check_refreshes_limits_without_a_value_change(hass, start):
    """Covers a limit that depends on something that is not configured here."""
    entry, device = await start()
    original = device.limits
    device.limits = lambda id: (7.0, 28.0) if id == OTHER else original(id)

    for _ in range(3):
        await _poll(hass, entry)

    assert _range(hass, OTHER) == (7.0, 28.0)


async def test_a_running_meter_does_not_reread_its_menu(hass, start):
    """A meter changes on every poll, which would mean a re-read on every poll."""
    datapoints = [
        *_datapoints(),
        _number(METER, "Meter", unit="kWh", high="100000.0", priority=PRIORITY_SLOW),
    ]
    entry, device = await start(datapoints)
    device.described.clear()

    device.values[METER] = 101.0
    await _poll(hass, entry, PRIORITY_SLOW)

    assert device.described == [METER]  # the spot check


async def test_an_unreadable_description_keeps_the_known_limits(hass, start):
    entry, device = await start()
    device.failing = {HEAT, COOL}
    device.values[COOL] = 25.3
    await _poll(hass, entry)

    assert _range(hass, HEAT) == (16.0, 21.0)
    assert _state(hass, "number", COOL).state == "25.3"

    device.failing = set()
    for _ in range(3):
        await _poll(hass, entry)
    assert _range(hass, HEAT) == (16.0, 25.3)


@pytest.mark.parametrize("bad", [None, "", "----", "nan", "inf"])
async def test_an_unusable_limit_is_not_taken_over(hass, start, bad):
    entry, device = await start()
    description = await device.get_description(HEAT)
    limits = hass.data[DOMAIN][entry.entry_id].limits

    limits.update(HEAT, {**copy.deepcopy(description), "Max": bad})

    assert _range(hass, HEAT) == (16.0, 21.0)
    assert limits.get(HEAT, "Max") == 21.0
