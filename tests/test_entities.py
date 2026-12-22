"""End-to-end setup of a config entry against the built-in TESTDATA device.

Nothing exercised the entity platforms before, which is why a NameError in
number.py (ICON_POWER was used but never imported) shipped in a release: the
class it sits on is only reached by a *writeable* energy datapoint.
"""
import copy
from unittest.mock import patch

import pytest

from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .test_remap import TESTDATA_TREESTAMP

from custom_components.siemens_ozw672.api import SiemensOzw672ApiClient
from custom_components.siemens_ozw672.const import (
    CONF_DATAPOINTS,
    CONF_INTERVAL_MEDIUM,
    CONF_INTERVAL_SLOW,
    CONF_PRIORITY,
    CONF_SCANINTERVAL,
    PRIORITY_FAST,
    PRIORITY_MEDIUM,
    PRIORITY_SLOW,
    CONF_DEVICE,
    CONF_DEVICE_ID,
    CONF_TREESTAMP,
    CONF_DEVICE_LONGNAME,
    CONF_HOST,
    CONF_MINOR_VERSION,
    CONF_PASSWORD,
    CONF_PREFIX_FUNCTION,
    CONF_PREFIX_OPLINE,
    CONF_PROTOCOL,
    CONF_USERNAME,
    CONF_VERSION,
    DEFAULT_OPTIONS,
    DOMAIN,
)


def _dp(id, opline, name, dptype, hatype, priority=PRIORITY_MEDIUM, **descr):
    return {
        "Id": id,
        "WriteAccess": "true" if hatype in ("switch", "select", "number") else "false",
        "OpLine": opline,
        "Name": name,
        "MenuItem": "Diagnostics",
        CONF_PRIORITY: priority,
        "DPDescr": {"Type": dptype, "HAType": hatype, **descr},
    }


ENTRY_ID = "entity_entry"

DATAPOINTS = [
    _dp("1960", "39", "Outside temp", "Numeric", "sensor", priority=PRIORITY_FAST, Unit="\u00b0C", DecimalDigits="1"),
    # The device reports "----" for this one: no reading at all.
    _dp("1963", "44", "Flow temp", "Numeric", "sensor", Unit="\u00b0C", DecimalDigits="1"),
    _dp("1961", "40", "Energy total", "Numeric", "sensor", priority=PRIORITY_SLOW, Unit="kWh", DecimalDigits="0"),
    # Writeable energy - the only shape that reaches SiemensOzw672EnergyControl.
    _dp("1962", "41", "Energy setpoint", "Numeric", "number", Unit="kWh",
        Min="0.000000", Max="100000.000000", Resolution="1.000000", DecimalDigits="1"),
    _dp("1439", "3516", "DHW setpoint", "Numeric", "number", Unit="\u00b0C",
        Min="45.000000", Max="60.000000", Resolution="1.000000", DecimalDigits="0"),
    _dp("1438", "3514", "DHW operating mode", "Enumeration", "switch"),
    _dp("1441", "3522", "DHW release", "Enumeration", "select",
        Enums=[{"Text": "24h/day", "Value": "0"},
               {"Text": "Heating programs with forward shift", "Value": "1"},
               {"Text": "Time switch program 4", "Value": "2"}]),
    _dp("1966", "5328", "Heat circuit pump 1", "RadioButton", "binarysensor"),
    # A writeable switching time - the shape the time platform exists for.
    _dp("1970", "3560", "Standby start", "TimeOfDay", "time"),
]


def _entry(hass, datapoints=None, options=None):
    """A config entry pointed at the built-in "test" host, so no network is used."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=CONF_VERSION,
        minor_version=CONF_MINOR_VERSION,
        entry_id=ENTRY_ID,
        title="RVS43",
        data={
            CONF_HOST: "test",
            CONF_PROTOCOL: "http",
            CONF_USERNAME: "user",
            CONF_PASSWORD: "pass",
            CONF_DEVICE: "RVS43",
            CONF_DEVICE_LONGNAME: "0.1 RVS43.345/109",
            CONF_DEVICE_ID: "00FD3100033C:008600004EBF",
            # Verified against the TESTDATA tree before, so setup trusts the Ids.
            CONF_TREESTAMP: TESTDATA_TREESTAMP,
            CONF_DATAPOINTS: copy.deepcopy(datapoints if datapoints is not None else DATAPOINTS),
            # Prefixes off so entity ids stay predictable in the assertions.
            CONF_PREFIX_FUNCTION: False,
            CONF_PREFIX_OPLINE: False,
        },
        options={**DEFAULT_OPTIONS, CONF_PREFIX_FUNCTION: False, CONF_PREFIX_OPLINE: False,
                 **(options or {})},
    )
    entry.add_to_hass(hass)
    return entry


async def _setup(hass, **kwargs):
    entry = _entry(hass, **kwargs)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _entity_id(hass, domain, opline):
    """Look an entity up by its unique id rather than guessing its entity_id.

    Home Assistant decides entity_id naming itself and has changed it: from
    2026.8 an entity attached to a device is prefixed with the device name
    ("sensor.rvs43_outside_temp", not "sensor.outside_temp"). The unique id is
    ours, so that is what the tests key on.
    """
    return er.async_get(hass).async_get_entity_id(
        domain, DOMAIN, f"{ENTRY_ID}_{opline}_diagnostics"
    )


def _state(hass, domain, opline):
    """The state object of the entity for one datapoint, or None if it has none."""
    entity_id = _entity_id(hass, domain, opline)
    return hass.states.get(entity_id) if entity_id else None


# Operating line numbers of the fixture datapoints. Together with the menu path
# ("diagnostics") they make up the unique id suffixes.
OUTSIDE_TEMP = "39"
FLOW_TEMP = "44"
ENERGY_TOTAL = "40"
ENERGY_SETPOINT = "41"
DHW_SETPOINT = "3516"
DHW_MODE = "3514"
DHW_RELEASE = "3522"
PUMP = "5328"
STANDBY_START = "3560"


async def test_every_platform_produces_its_entities(hass):
    """One datapoint of each shape ends up in the right domain."""
    await _setup(hass)

    assert _state(hass, "sensor", OUTSIDE_TEMP) is not None
    assert _state(hass, "sensor", ENERGY_TOTAL) is not None
    assert _state(hass, "number", ENERGY_SETPOINT) is not None
    assert _state(hass, "number", DHW_SETPOINT) is not None
    assert _state(hass, "switch", DHW_MODE) is not None
    assert _state(hass, "select", DHW_RELEASE) is not None
    assert _state(hass, "binary_sensor", PUMP) is not None
    assert _state(hass, "time", STANDBY_START) is not None


async def test_writeable_energy_entity_renders(hass):
    """SiemensOzw672EnergyControl used to raise NameError: ICON_POWER.

    The class referenced ICON_POWER without importing it, so reading the state of
    a writeable kWh datapoint blew up.
    """
    await _setup(hass)

    state = _state(hass, "number", ENERGY_SETPOINT)
    assert state.state == "120.0"
    assert state.attributes["icon"] == "mdi:lightning-bolt"
    assert state.attributes["unit_of_measurement"] == "kWh"
    assert state.attributes["device_class"] == "energy"


async def test_decimals_are_not_truncated(hass):
    """A reading of " 15.8" stays 15.8 rather than being truncated to 15."""
    assert (await _setup(hass)) is not None

    assert _state(hass, "sensor", OUTSIDE_TEMP).state == "15.8"


async def test_missing_reading_is_unknown_not_zero(hass):
    """The device's "----" sentinel must not be recorded as a real zero."""
    await _setup(hass)

    assert _state(hass, "sensor", FLOW_TEMP).state == "unknown"


async def test_descriptions_without_min_max_do_not_break_number_entities(hass):
    """A description missing Min/Max/Resolution/DecimalDigits used to raise KeyError."""
    datapoints = copy.deepcopy(DATAPOINTS)
    for datapoint in datapoints:
        if datapoint["Id"] == "1439":
            datapoint["DPDescr"] = {"Type": "Numeric", "HAType": "number"}

    # Neither the stored description nor the one the device returns now has them.
    with patch.object(
        SiemensOzw672ApiClient, "async_get_description", return_value={"Type": "Numeric"}
    ):
        await _setup(hass, datapoints=datapoints)
        await hass.async_block_till_done(wait_background_tasks=True)

    state = _state(hass, "number", DHW_SETPOINT)
    assert state.state == "52.0"
    assert state.attributes["min"] == 0.0
    assert state.attributes["max"] == 100.0
    assert state.attributes["step"] == 1.0


async def test_select_options_come_from_the_description(hass):
    """The enum list drives the options and the current value is one of them."""
    await _setup(hass)

    state = _state(hass, "select", DHW_RELEASE)
    assert state.state == "24h/day"
    assert state.attributes["options"] == [
        "24h/day", "Heating programs with forward shift", "Time switch program 4",
    ]


async def test_select_without_enums_does_not_raise(hass):
    """A select whose description carries no Enums reports no options, not KeyError."""
    datapoints = copy.deepcopy(DATAPOINTS)
    for datapoint in datapoints:
        if datapoint["Id"] == "1441":
            datapoint["DPDescr"] = {"Type": "Enumeration", "HAType": "select"}

    await _setup(hass, datapoints=datapoints)

    state = _state(hass, "select", DHW_RELEASE)
    assert state.attributes["options"] == []
    # The reported value is not a known option, so it is not claimed as the state.
    assert state.state == "unknown"


async def test_disabled_domain_creates_no_entities(hass):
    """The five domain toggles were stored in the options and never read."""
    await _setup(hass, options={"switch": False})

    assert _entity_id(hass, "switch", DHW_MODE) is None
    assert _state(hass, "sensor", OUTSIDE_TEMP) is not None


async def test_entities_do_not_write_back_into_the_config_entry(hass):
    """Setting up entities must not mutate the stored datapoint dicts."""
    entry = await _setup(hass)

    for stored in entry.data[CONF_DATAPOINTS]:
        assert "entry_id" not in stored
        assert "device_name" not in stored


async def test_unique_ids_use_the_operating_line_and_menu(hass):
    """Entity ids survive the OZW672 regenerating its menu tree."""
    await _setup(hass)

    registry = er.async_get(hass)
    entity_id = _entity_id(hass, "sensor", OUTSIDE_TEMP)
    assert entity_id is not None
    assert registry.async_get(entity_id).unique_id == f"{ENTRY_ID}_{OUTSIDE_TEMP}_diagnostics"


def _room(menu, id):
    """The same datapoint in one room of a Synco living QAX910."""
    return {
        **_dp(id, "303", "Room temperature actual", "Numeric", "sensor",
              Unit="\u00b0C", DecimalDigits="1"),
        "MenuItem": menu,
    }


async def test_the_same_operating_line_in_two_rooms_gives_two_entities(hass):
    """A QAX910 repeats its menus per room, so an operating line is not unique (#10)."""
    await _setup(hass, datapoints=[
        _room("Rooms->Cellar->Room state", "1960"),
        _room("Rooms->Living room->Room state", "1961"),
    ])

    registry = er.async_get(hass)
    unique_ids = {
        registry.async_get(entity_id).unique_id
        for entity_id in hass.states.async_entity_ids("sensor")
    }
    assert unique_ids == {
        f"{ENTRY_ID}_303_rooms_cellar_room_state",
        f"{ENTRY_ID}_303_rooms_living_room_room_state",
    }


async def test_entities_registered_under_the_old_unique_id_are_carried_over(hass):
    """An entity from 0.11.0 or older keeps its entity_id, and so its history."""
    entry = _entry(hass)
    registry = er.async_get(hass)
    old = registry.async_get_or_create(
        "sensor", DOMAIN, f"{ENTRY_ID}_{OUTSIDE_TEMP}",
        config_entry=entry, suggested_object_id="my_outside_temp",
    )

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert _entity_id(hass, "sensor", OUTSIDE_TEMP) == old.entity_id
    assert registry.async_get_entity_id("sensor", DOMAIN, f"{ENTRY_ID}_{OUTSIDE_TEMP}") is None


async def test_a_shared_old_unique_id_goes_to_the_datapoint_that_had_it(hass):
    """Of several rooms on one old unique id, only the first had an entity."""
    entry = _entry(hass, datapoints=[
        _room("Rooms->Cellar->Room state", "1960"),
        _room("Rooms->Living room->Room state", "1961"),
    ])
    registry = er.async_get(hass)
    old = registry.async_get_or_create(
        "sensor", DOMAIN, f"{ENTRY_ID}_303",
        config_entry=entry, suggested_object_id="cellar_temp",
    )

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert registry.async_get(old.entity_id).unique_id == f"{ENTRY_ID}_303_rooms_cellar_room_state"
    living = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{ENTRY_ID}_303_rooms_living_room_room_state"
    )
    assert living is not None and living != old.entity_id


async def test_one_coordinator_per_populated_tier(hass):
    """Each polling tier that has datapoints gets its own coordinator and interval."""
    entry = await _setup(hass)
    runtime = hass.data[DOMAIN][entry.entry_id]

    intervals = {
        priority: coordinator.update_interval.total_seconds()
        for priority, coordinator in runtime.coordinators.items()
    }
    assert intervals == {PRIORITY_FAST: 60, PRIORITY_MEDIUM: 300, PRIORITY_SLOW: 900}
    # One client shared by all three, so the request lock still serialises everything.
    assert {id(c.api) for c in runtime.coordinators.values()} == {id(runtime.client)}


async def test_empty_tiers_get_no_coordinator(hass):
    """A tier with no datapoints must not poll the device for an empty list."""
    datapoints = [dp for dp in copy.deepcopy(DATAPOINTS) if dp["Id"] in ("1960", "1963")]
    for datapoint in datapoints:
        datapoint[CONF_PRIORITY] = PRIORITY_FAST

    entry = await _setup(hass, datapoints=datapoints)

    assert set(hass.data[DOMAIN][entry.entry_id].coordinators) == {PRIORITY_FAST}


async def test_each_entity_binds_to_its_own_tier(hass):
    """An entity reads from the coordinator that actually polls its datapoint."""
    entry = await _setup(hass)
    runtime = hass.data[DOMAIN][entry.entry_id]

    # The fast tier only ever polls its own datapoints.
    assert set(runtime.coordinators[PRIORITY_FAST].data) == {"1960"}
    assert "1961" in runtime.coordinators[PRIORITY_SLOW].data
    # ... and both entities still resolve their value.
    assert _state(hass, "sensor", OUTSIDE_TEMP).state == "15.8"
    assert _state(hass, "sensor", ENERGY_TOTAL).state == "15.0"


async def test_changing_intervals_reloads_the_entry(hass):
    """The update listener now actually reloads, so new intervals take effect.

    It used to rewrite the registry by hand and never reload, leaving the old
    interval, timeout and retry count in place until Home Assistant restarted.
    """
    entry = await _setup(hass)
    runtime = hass.data[DOMAIN][entry.entry_id]
    assert runtime.coordinators[PRIORITY_FAST].update_interval.total_seconds() == 60

    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, CONF_SCANINTERVAL: 90, CONF_INTERVAL_MEDIUM: 600,
                 CONF_INTERVAL_SLOW: 1800},
    )
    await hass.async_block_till_done()

    reloaded = hass.data[DOMAIN][entry.entry_id]
    assert reloaded.coordinators[PRIORITY_FAST].update_interval.total_seconds() == 90
    assert reloaded.coordinators[PRIORITY_MEDIUM].update_interval.total_seconds() == 600
    assert reloaded.coordinators[PRIORITY_SLOW].update_interval.total_seconds() == 1800


async def test_unload_removes_the_coordinator(hass):
    """Unloading cleans up after itself."""
    entry = await _setup(hass)

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.entry_id not in hass.data[DOMAIN]


async def test_writeable_time_of_day_becomes_a_time_entity(hass):
    """Writeable TimeOfDay datapoints were discovered and then silently dropped.

    api.py classified them as a "time" HAType that no platform claimed, so between
    0.4.0 and 0.5.0 they produced no entity at all and nothing said so.
    """
    await _setup(hass)

    state = _state(hass, "time", STANDBY_START)
    assert state.state == "06:30:00"
    assert state.attributes["icon"] == "mdi:clock-outline"


async def test_an_unreadable_time_is_unknown(hass):
    """An undocumented wire format must not become a plausible but wrong time."""
    datapoints = copy.deepcopy(DATAPOINTS)
    for datapoint in datapoints:
        if datapoint["Id"] == "1970":
            datapoint["Id"] = "1963"  # a datapoint whose value is the "----" sentinel

    await _setup(hass, datapoints=datapoints)

    assert _state(hass, "time", STANDBY_START).state == "unknown"


async def test_setting_a_time_writes_it_in_the_reported_shape(hass):
    """The write matches how the device renders its own reading."""
    from datetime import time as dt_time
    from unittest.mock import AsyncMock, patch

    entry = await _setup(hass)
    entity_id = _entity_id(hass, "time", STANDBY_START)

    with patch(
        "custom_components.siemens_ozw672.api.SiemensOzw672ApiClient.async_write_data",
        new_callable=AsyncMock,
    ) as write:
        await hass.services.async_call(
            "time", "set_value",
            {"entity_id": entity_id, "time": dt_time(21, 45)},
            blocking=True,
        )

    # The reading is "06:30", so the write carries no seconds either.
    assert write.await_args.args[1] == "21:45"
    assert write.await_args.args[0]["Id"] == "1970"
    assert entry.entry_id in hass.data[DOMAIN]


async def test_the_time_domain_can_be_switched_off(hass):
    """The new domain has its own toggle like the other five."""
    await _setup(hass, options={"time": False})

    assert _entity_id(hass, "time", STANDBY_START) is None


# --- setup must not block on polling ---------------------------------------

async def test_setup_completes_even_if_polling_never_finishes(hass):
    """Setup made one HTTP request per datapoint, serialised, before returning.

    With a couple of hundred datapoints that runs past Home Assistant's
    300-second setup budget (SLOW_SETUP_MAX_WAIT); setup is then cancelled with a
    bare CancelledError, and because a config flow awaits the setup it triggers,
    the wizard reports "Unknown error occurred" and the integration never loads.

    The property that prevents it: setup finishes regardless of how long the poll
    takes. Here it never finishes at all.
    """
    import asyncio
    from unittest.mock import AsyncMock, patch

    never = asyncio.Event()

    async def _hang(_datapoints):
        await never.wait()
        return {}

    with patch(
        "custom_components.siemens_ozw672.api.SiemensOzw672ApiClient.async_get_data",
        side_effect=_hang,
    ), patch(
        "custom_components.siemens_ozw672.api.SiemensOzw672ApiClient.async_get_sessionid",
        new_callable=AsyncMock, return_value=True,
    ) as login:
        entry = _entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)

        # Reachability is all setup waits for: one request, not one per datapoint.
        assert login.await_count == 1
        # Entities exist already, waiting for their first reading.
        assert _state(hass, "sensor", OUTSIDE_TEMP).state == "unavailable"

        never.set()
        await hass.async_block_till_done()


async def test_an_unreachable_device_is_not_ready(hass):
    """A device that cannot be reached must retry, not fail the entry outright."""
    from unittest.mock import AsyncMock, patch

    from homeassistant.config_entries import ConfigEntryState

    from custom_components.siemens_ozw672.api import SiemensOzw672ApiError

    with patch(
        "custom_components.siemens_ozw672.api.SiemensOzw672ApiClient.async_get_sessionid",
        new_callable=AsyncMock, side_effect=SiemensOzw672ApiError("no route to host"),
    ):
        entry = _entry(hass)
        await hass.config_entries.async_setup(entry.entry_id)

    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_rejected_credentials_ask_for_new_ones(hass):
    """A login the device refuses starts a reauth flow instead of retrying forever.

    ConfigEntryNotReady retried, every few minutes for good, against credentials
    that were never going to work.
    """
    from unittest.mock import AsyncMock, patch

    from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState

    with patch(
        "custom_components.siemens_ozw672.api.SiemensOzw672ApiClient.async_get_sessionid",
        new_callable=AsyncMock, return_value=False,
    ):
        entry = _entry(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_a_password_changed_while_running_asks_for_new_credentials(hass):
    """The poll stops and a reauth flow starts rather than failing every interval."""
    from unittest.mock import AsyncMock, patch

    from homeassistant.config_entries import SOURCE_REAUTH

    from custom_components.siemens_ozw672.api import SiemensOzw672CredentialsError

    entry = await _setup(hass)
    coordinator = hass.data[DOMAIN][entry.entry_id].coordinators[PRIORITY_FAST]

    with patch(
        "custom_components.siemens_ozw672.api.SiemensOzw672ApiClient.async_get_data",
        new_callable=AsyncMock, side_effect=SiemensOzw672CredentialsError("rejected"),
    ):
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    assert coordinator.last_update_success is False
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_entities_are_classified_without_a_poll(hass):
    """The entity class comes from the stored description, not from live data.

    Reading the unit out of the coordinator is what forced setup to wait for a
    complete poll in the first place.
    """
    from unittest.mock import AsyncMock, patch

    with patch(
        "custom_components.siemens_ozw672.api.SiemensOzw672ApiClient.async_get_data",
        new_callable=AsyncMock, return_value={},
    ):
        entry = _entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    # No reading ever arrived, yet the temperature sensor is a temperature sensor.
    state = _state(hass, "sensor", OUTSIDE_TEMP)
    assert state.attributes["device_class"] == "temperature"
    assert state.attributes["unit_of_measurement"] == "°C"
    # ... and it is unavailable, because there is genuinely no reading yet.
    assert state.state == "unavailable"

    energy = _state(hass, "sensor", ENERGY_TOTAL)
    assert energy.attributes["device_class"] == "energy"


async def test_a_datapoint_without_a_stored_unit_is_reported(hass, caplog):
    """Entries discovered before 0.8.0 carry no unit, so they cannot be classified.

    Say so, rather than quietly producing a plain number sensor where a
    temperature sensor belongs.
    """
    datapoints = copy.deepcopy(DATAPOINTS)
    for datapoint in datapoints:
        if datapoint["Id"] == "1960":
            datapoint["DPDescr"].pop("Unit")

    await _setup(hass, datapoints=datapoints)

    assert "Outside temp (1960)" in caplog.text
    assert "Re-run the integration's setup" in caplog.text
    # It still becomes an entity, just a generic numeric one.
    assert _state(hass, "sensor", OUTSIDE_TEMP) is not None


# --- writing a value and seeing it take -----------------------------------

async def test_a_write_rereads_only_that_datapoint(hass):
    """Refreshing the coordinator re-reads the whole tier and publishes nothing
    until all of it is in, so a setting in a large slow tier took minutes to show
    whether it had taken. One write, one read-back."""
    from unittest.mock import AsyncMock, patch

    await _setup(hass)
    entity_id = _entity_id(hass, "switch", DHW_MODE)

    with patch(
        "custom_components.siemens_ozw672.api.SiemensOzw672ApiClient.async_write_data",
        new_callable=AsyncMock,
    ), patch(
        "custom_components.siemens_ozw672.api.SiemensOzw672ApiClient.async_get_data",
        new_callable=AsyncMock, return_value={},
    ) as read:
        await hass.services.async_call(
            "switch", "turn_off", {"entity_id": entity_id}, blocking=True
        )
        await hass.async_block_till_done()

    # Exactly the datapoint that was written, not its whole tier.
    assert read.await_count == 1
    assert [dp["Id"] for dp in read.await_args.args[0]] == ["1438"]


async def test_the_new_reading_reaches_the_entity_immediately(hass):
    """The point of the read-back: the state is the device's, not an assumption."""
    from unittest.mock import AsyncMock, patch

    await _setup(hass)
    entity_id = _entity_id(hass, "switch", DHW_MODE)
    assert hass.states.get(entity_id).state == "on"

    with patch(
        "custom_components.siemens_ozw672.api.SiemensOzw672ApiClient.async_write_data",
        new_callable=AsyncMock,
    ), patch(
        "custom_components.siemens_ozw672.api.SiemensOzw672ApiClient.async_get_data",
        new_callable=AsyncMock,
        return_value={"1438": {"Data": {"Type": "Enumeration", "Value": "Off", "Unit": ""}}},
    ):
        await hass.services.async_call(
            "switch", "turn_off", {"entity_id": entity_id}, blocking=True
        )
        await hass.async_block_till_done()

    assert hass.states.get(entity_id).state == "off"


async def test_a_write_the_device_ignored_is_reported(hass, caplog):
    """The OZW672 accepts some writes and then ignores them. Say so."""
    from unittest.mock import AsyncMock, patch

    await _setup(hass)
    entity_id = _entity_id(hass, "switch", DHW_MODE)

    with patch(
        "custom_components.siemens_ozw672.api.SiemensOzw672ApiClient.async_write_data",
        new_callable=AsyncMock,
    ), patch(
        "custom_components.siemens_ozw672.api.SiemensOzw672ApiClient.async_get_data",
        new_callable=AsyncMock,
        # The device still reports the old value.
        return_value={"1438": {"Data": {"Type": "Enumeration", "Value": "On", "Unit": ""}}},
    ):
        await hass.services.async_call(
            "switch", "turn_off", {"entity_id": entity_id}, blocking=True
        )
        await hass.async_block_till_done()

    assert "still reports" in caplog.text
    assert "check the datapoint in its own web interface" in caplog.text


async def test_the_other_tiers_are_left_alone_by_a_write(hass):
    """A write must not drag every other tier into a poll as a side effect."""
    from unittest.mock import AsyncMock, patch

    entry = await _setup(hass)
    runtime = hass.data[DOMAIN][entry.entry_id]
    before = {p: c.data for p, c in runtime.coordinators.items()}
    entity_id = _entity_id(hass, "switch", DHW_MODE)

    with patch(
        "custom_components.siemens_ozw672.api.SiemensOzw672ApiClient.async_write_data",
        new_callable=AsyncMock,
    ), patch(
        "custom_components.siemens_ozw672.api.SiemensOzw672ApiClient.async_get_data",
        new_callable=AsyncMock,
        return_value={"1438": {"Data": {"Type": "Enumeration", "Value": "Off", "Unit": ""}}},
    ):
        await hass.services.async_call(
            "switch", "turn_off", {"entity_id": entity_id}, blocking=True
        )
        await hass.async_block_till_done()

    for priority, coordinator in runtime.coordinators.items():
        if priority != PRIORITY_MEDIUM:  # the switch's own tier
            assert coordinator.data == before[priority]


async def test_a_failed_readback_does_not_fail_the_write(hass):
    """The write already happened; a read-back that fails falls back to a refresh."""
    from unittest.mock import AsyncMock, patch

    from custom_components.siemens_ozw672.api import SiemensOzw672ApiError

    await _setup(hass)
    entity_id = _entity_id(hass, "switch", DHW_MODE)

    with patch(
        "custom_components.siemens_ozw672.api.SiemensOzw672ApiClient.async_write_data",
        new_callable=AsyncMock,
    ), patch(
        "custom_components.siemens_ozw672.api.SiemensOzw672ApiClient.async_get_data",
        new_callable=AsyncMock, side_effect=SiemensOzw672ApiError("gone"),
    ):
        await hass.services.async_call(
            "switch", "turn_off", {"entity_id": entity_id}, blocking=True
        )
        await hass.async_block_till_done()


GERMAN_BUTTONS = [{"TextOpt0": "Aus", "TextOpt1": "Ein", "Significance": "1", "IsActive": "true"}]


def _german(hatype):
    """A RadioButton datapoint on a device set to German."""
    return {
        **_dp("1438", "3514", "Trinkwasserbetrieb", "RadioButton", hatype),
        "DPDescr": {"Type": "RadioButton", "HAType": hatype, "Buttons": GERMAN_BUTTONS},
    }


def _reading(value):
    return {"1438": {"Data": {"Type": "RadioButton", "Value": value, "Unit": ""}}}


@pytest.mark.parametrize(("domain", "hatype"), [("switch", "switch"), ("binary_sensor", "binarysensor")])
@pytest.mark.parametrize(("value", "expected"), [("Ein", "on"), ("Aus", "off"), ("On", "on")])
async def test_on_and_off_are_read_in_the_device_language(hass, domain, hatype, value, expected):
    """A German OZW672 reports "Ein"/"Aus"; comparing with "On" made it always off."""
    from unittest.mock import AsyncMock, patch

    with patch(
        "custom_components.siemens_ozw672.api.SiemensOzw672ApiClient.async_get_data",
        new_callable=AsyncMock, return_value=_reading(value),
    ):
        await _setup(hass, datapoints=[_german(hatype)])

    assert _state(hass, domain, DHW_MODE).state == expected


async def test_switching_a_german_switch_is_not_reported_as_ignored(hass, caplog):
    """The read-back says "Ein", which is what turning it on should produce."""
    from unittest.mock import AsyncMock, patch

    with patch(
        "custom_components.siemens_ozw672.api.SiemensOzw672ApiClient.async_get_data",
        new_callable=AsyncMock, return_value=_reading("Aus"),
    ):
        await _setup(hass, datapoints=[_german("switch")])
    entity_id = _entity_id(hass, "switch", DHW_MODE)

    with patch(
        "custom_components.siemens_ozw672.api.SiemensOzw672ApiClient.async_write_data",
        new_callable=AsyncMock,
    ) as write, patch(
        "custom_components.siemens_ozw672.api.SiemensOzw672ApiClient.async_get_data",
        new_callable=AsyncMock, return_value=_reading("Ein"),
    ):
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": entity_id}, blocking=True
        )
        await hass.async_block_till_done()

    assert write.await_args.args[1] == "1"
    assert hass.states.get(entity_id).state == "on"
    assert "ignores some writes" not in caplog.text
