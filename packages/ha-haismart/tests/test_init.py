"""Entry setup, coordinator read cycle, entity state, and localKey-rotation reauth."""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from conftest import (
    find_device,
    heat_capable_digital_model,
    locking_digital_model,
    make_compact12_frame,
    make_extended36_frame,
    make_extended_frame,
    make_status_frame,
    vane_positions_digital_model,
)
from ha_compat import (
    MockConfigEntry,
    async_fire_time_changed,
)
from haismart_extractor import HaierCloud
from homeassistant.components.climate import ClimateEntityFeature
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.haismart.const import (
    CONF_DEVICE_ID,
    CONF_DEVICE_TYPE,
    CONF_HOST,
    CONF_LOCAL_KEY,
    CONF_LOCALKEY_VERSION,
    CONF_PRODUCT_CODE,
    CONF_SCAN_INTERVAL,
    CONF_UPLUS_ID,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    EXTENDED_MISSES,
    OUTDOOR_TEMP_MAX_AGE,
    REDISCOVER_COOLDOWN,
    TELEMETRY_MAX_AGE,
    UDISCOVERY_INTERVAL,
    UDISCOVERY_MISSES,
    UDISCOVERY_RETIRE_INTERVAL,
)

CLIMATE = "climate.downstairs_ac"
VANE_H = "select.downstairs_ac_left_right_vane"
VANE_V = "select.downstairs_ac_up_down_vane"



# Real 133-byte reports from issue #12's cabinets: `.102` reads humanSensingStatus = 3 at
# canonical w23.b6; `.64` -- same model, same module firmware -- reads 0 there.
STATUS_133_PRESENCE_ON = (
    "00002715000000004e5601000003020000040100000000000000000000000000000000000000000000000000"
    "000000000000000000000000000000000000000000000000000000000000000000000035ffff320000000000"
    "00066d0104042200020114c30000000000000003021330325b80000300000000000000000000000000000000"
    "02"
)
STATUS_133_PRESENCE_OFF = (
    "0000271500000000000000000000000000000000000000000000000000000000000000000000000033433136"
    "343030463444363300000000000000000000000000000000000000000000000000000035ffff320000000000"
    "00066d0108024100020114030000000000000003020330325980000700000000000000000000000000000000"
    "55"
)

def _entry(**overrides) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Downstairs AC",
        unique_id="A1B2C3D4E5F6",
        data={
            CONF_HOST: "192.168.1.50",
            CONF_DEVICE_ID: "A1B2C3D4E5F6",
            CONF_LOCAL_KEY: "00112233445566778899aabbccddeeff",
            CONF_PRODUCT_CODE: "AAC1UKZ01",
            CONF_LOCALKEY_VERSION: 4,
            **overrides,
        },
    )


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    entry = _entry()
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _tick(hass: HomeAssistant, freezer) -> None:
    freezer.tick(timedelta(seconds=DEFAULT_SCAN_INTERVAL + 1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_setup_creates_entities_from_status(hass: HomeAssistant, mock_uss) -> None:
    entry = await _setup(hass)
    assert entry.state is ConfigEntryState.LOADED

    climate = hass.states.get(CLIMATE)
    assert climate is not None
    assert climate.state == "cool"
    assert climate.attributes["current_temperature"] == 26.5
    assert climate.attributes["temperature"] == 24.0
    assert climate.attributes["fan_mode"] == "auto"
    assert climate.attributes["swing_mode"] == "on"          # the up-down vane sweeps
    assert climate.attributes["swing_horizontal_mode"] == "off"   # the left-right vane does not
    # the axes are independent fields on the wire, so each gets its own control
    assert climate.attributes["swing_modes"] == ["off", "on"]
    assert climate.attributes["swing_horizontal_modes"] == ["off", "on"]
    assert climate.attributes["min_temp"] == 16.0
    assert climate.attributes["max_temp"] == 30.0
    assert climate.attributes["fan_modes"] == ["high", "medium", "low", "auto"]
    # OFF + the model's own enum order (cooling-only unit: no HEAT)
    assert climate.attributes["hvac_modes"] == ["off", "auto", "cool", "dry", "fan_only"]

    indoor = hass.states.get("sensor.downstairs_ac_indoor_temperature")
    outdoor = hass.states.get("sensor.downstairs_ac_outdoor_temperature")
    assert indoor is not None and float(indoor.state) == 26.5
    assert outdoor is not None and float(outdoor.state) == 33.0


async def test_extended_status_creates_power_sensors(hass: HomeAssistant, mock_uss) -> None:
    """A unit that answers the extended query gets power / current / frequency entities.

    Their names come from their device classes (Home Assistant translates those), so the entity ids
    are the device-class slugs rather than anything this integration names.
    """
    mock_uss.read.return_value = [make_status_frame(), make_extended_frame()]
    entry = await _setup(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.supports_extended is True

    power = hass.states.get("sensor.downstairs_ac_power")
    assert power is not None and float(power.state) == 910.0
    assert power.attributes["device_class"] == "power"
    assert power.attributes["unit_of_measurement"] == "W"
    # MEASUREMENT is what puts it into long-term statistics, which the energy helper builds on
    assert power.attributes["state_class"] == "measurement"

    current = hass.states.get("sensor.downstairs_ac_current")
    assert current is not None and float(current.state) == 4.0
    frequency = hass.states.get("sensor.downstairs_ac_frequency")
    assert frequency is not None and float(frequency.state) == 43.0
    coil = hass.states.get("sensor.downstairs_ac_coil_temperature")
    assert coil is not None and float(coil.state) == 12.0
    discharge = hass.states.get("sensor.downstairs_ac_discharge_temperature")
    assert discharge is not None and float(discharge.state) == 58.0

    # These units measure, but they keep no running total: their cumulative register exists and
    # stays at zero for the unit's life, so the Energy sensor is unavailable rather than reporting a
    # permanent 0 kWh into the Energy dashboard.
    energy = hass.states.get("sensor.downstairs_ac_energy")
    assert energy is not None and energy.state == "unknown"

    # running-state binary sensors
    comp = hass.states.get("binary_sensor.downstairs_ac_compressor")
    assert comp is not None and comp.state == "on"
    fan = hass.states.get("binary_sensor.downstairs_ac_fan")
    assert fan is not None and fan.state == "on"

    # the ordinary status fields still decode from the same cycle
    assert hass.states.get(CLIMATE).state == "cool"


async def test_unit_without_extended_status_stops_asking(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """A unit that ignores every form of the extended query keeps working, and we stop asking.

    It takes EXTENDED_MISSES cycles per published form rather than one cycle in total: a single
    dropped reply must not be mistaken for a unit with no extended report, and silence to one form
    must not be mistaken for silence to the command, since one generation publishes it under a
    different frame type.

    The sensors exist while the answer is still unknown -- a dropped reply must not delete a
    working entity -- and are REMOVED once the appliance has refused every form of the question.
    An entity that will read `unknown` for the life of the installation is worse than no entity:
    it fills a row, appears in every picker, and cannot be told apart from one still waiting for
    its first reading.
    """
    mock_uss.read.return_value = [make_status_frame()]        # status only, no extended report
    entry = await _setup(hass)
    assert entry.state is ConfigEntryState.LOADED
    coordinator = entry.runtime_data
    assert coordinator.supports_extended is None             # not concluded yet, one cycle in

    power = hass.states.get("sensor.downstairs_ac_power")
    assert power is not None and power.state == "unknown"

    from custom_components.haismart.coordinator import EXTENDED_STATUS_FRAME_TYPES

    for _ in range(EXTENDED_MISSES * len(EXTENDED_STATUS_FRAME_TYPES) - 1):
        await _tick(hass, freezer)
    assert coordinator.supports_extended is False

    # and the next poll must not ask again
    mock_uss.read.reset_mock()
    await _tick(hass, freezer)
    for call in mock_uss.read.await_args_list:
        assert call.kwargs.get("extra_request") is None

    # the entities the appliance refused are gone -- from the registry, so a rename or a dashboard
    # placement does not keep a dead one alive -- and the refusal is remembered on the entry so
    # they are not created again on the next restart
    from custom_components.haismart.const import CONF_ABSENT_READINGS, EXTENDED_READING_KEYS

    registry = er.async_get(hass)
    for key in EXTENDED_READING_KEYS:
        assert registry.async_get_entity_id("sensor", DOMAIN, f"A1B2C3D4E5F6_{key}") is None
        assert registry.async_get_entity_id("binary_sensor", DOMAIN, f"A1B2C3D4E5F6_{key}") is None
    assert hass.states.get("sensor.downstairs_ac_power") is None
    assert set(entry.data[CONF_ABSENT_READINGS]) == set(EXTENDED_READING_KEYS)

    # ...while everything the appliance DOES report is untouched
    assert hass.states.get(CLIMATE).state == "cool"
    assert hass.states.get("sensor.downstairs_ac_indoor_temperature").state not in (None, "unknown")


async def test_a_refused_reading_is_not_offered_again_after_a_restart(
    hass: HomeAssistant, mock_uss
) -> None:
    """The verdict costs several polls to reach, so it is remembered rather than re-derived.

    Without this the entities would be created on every restart, sit blank for a minute or two
    while the query was asked in each of its forms, and vanish again -- which looks far more like a
    fault than like an appliance that simply has no wattmeter.
    """
    from custom_components.haismart.const import CONF_ABSENT_READINGS, EXTENDED_READING_KEYS

    mock_uss.read.return_value = [make_status_frame()]
    entry = _entry(**{CONF_ABSENT_READINGS: list(EXTENDED_READING_KEYS)})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get("sensor.downstairs_ac_power") is None
    assert hass.states.get("sensor.downstairs_ac_current") is None
    assert hass.states.get("binary_sensor.downstairs_ac_compressor") is None
    # and the appliance is otherwise entirely normal
    assert hass.states.get(CLIMATE).state == "cool"


async def test_an_appliance_that_starts_reporting_gets_its_entities_back(
    hass: HomeAssistant, mock_uss
) -> None:
    """A refusal must not be a one-way door.

    Firmware updates add capabilities, and an entry carrying a verdict reached before one would
    otherwise never offer those entities again. This is the half that makes removing them safe.
    """
    from custom_components.haismart.const import CONF_ABSENT_READINGS, EXTENDED_READING_KEYS

    entry = _entry(**{CONF_ABSENT_READINGS: list(EXTENDED_READING_KEYS)})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.downstairs_ac_power") is None

    # the appliance now answers the extended query
    mock_uss.read.return_value = [make_status_frame(), make_extended_frame()]
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert CONF_ABSENT_READINGS not in entry.data
    assert hass.states.get("sensor.downstairs_ac_power") is not None


async def test_a_reading_the_status_report_carries_survives_the_telemetry_refusal(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """Refusing the telemetry query must not take away a reading the status report itself answers.

    The 175-byte family reads live input power out of its own status report (word 41), and issue
    #8's unit gave no telemetry answer the decoder of the day could read -- both at once, on the
    same unit. Refusing the whole key set
    when the query went unanswered deleted that unit's working power sensor (issue #8, the one
    family with a measured wattage). The refusal may only reach the readings the report does not
    carry.
    """
    frame = make_extended36_frame(
        length=175, power=True, target_temp=24, indoor_temp=26.0, power_w=1432
    )
    mock_uss.read.return_value = [frame]
    entry = await _setup(hass)
    coordinator = entry.runtime_data

    from custom_components.haismart.const import CONF_ABSENT_READINGS, EXTENDED_READING_KEYS
    from custom_components.haismart.coordinator import EXTENDED_STATUS_FRAME_TYPES

    # run the telemetry question all the way to its verdict
    for _ in range(EXTENDED_MISSES * len(EXTENDED_STATUS_FRAME_TYPES) - 1):
        await _tick(hass, freezer)
    await hass.async_block_till_done()
    assert coordinator.supports_extended is False

    # the readings only the telemetry frame carries are refused and removed...
    registry = er.async_get(hass)
    assert set(entry.data[CONF_ABSENT_READINGS]) == set(EXTENDED_READING_KEYS) - {"power_w"}
    assert (
        registry.async_get_entity_id("sensor", DOMAIN, "A1B2C3D4E5F6_compressor_current_a") is None
    )
    # ...while the power sensor, fed by the status report every cycle, stands and reads
    assert registry.async_get_entity_id("sensor", DOMAIN, "A1B2C3D4E5F6_power_w") is not None
    assert float(hass.states.get("sensor.downstairs_ac_power").state) == 1432


async def test_a_wrongly_refused_status_reading_is_healed_on_the_next_poll(
    hass: HomeAssistant, mock_uss
) -> None:
    """An entry that recorded `power_w` absent under the old whole-set refusal gets it back.

    That is the state issue #8's installation was left in: the verdict is remembered on the entry,
    so fixing the refusal alone would never return the sensor. The first decoded status that
    carries the reading must clear the record and re-create the entity, unprompted.
    """
    from custom_components.haismart.const import CONF_ABSENT_READINGS, EXTENDED_READING_KEYS

    frame = make_extended36_frame(
        length=175, power=True, target_temp=24, indoor_temp=26.0, power_w=1318
    )
    mock_uss.read.return_value = [frame]
    entry = _entry(**{CONF_ABSENT_READINGS: list(EXTENDED_READING_KEYS)})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    # the record now holds only what the appliance genuinely does not report
    assert set(entry.data[CONF_ABSENT_READINGS]) == set(EXTENDED_READING_KEYS) - {"power_w"}
    power = hass.states.get("sensor.downstairs_ac_power")
    assert power is not None and float(power.state) == 1318
    # and the genuinely refused readings stay gone
    assert hass.states.get("sensor.downstairs_ac_current") is None


def _honest_read(*, answer_from_ask: int = 1, empty: dict | None = None):
    """A read side effect that returns an extended report ONLY on a cycle that asked for one.

    `mock_uss.read.return_value` cannot express that — it hands back the extended frame whether or
    not the coordinator appended the query — and that difference is the whole subject of the two
    tests below. ``answer_from_ask`` is the first ask that gets an answer (earlier ones dropped);
    ``empty``, if given, is a dict whose truthy ``["now"]`` makes a cycle decode nothing at all.
    """
    asks: list[bool] = []

    async def _read(*args, **kwargs):
        asked = kwargs.get("extra_request") is not None
        asks.append(asked)
        if empty is not None and empty.get("now"):
            return []
        frames = [make_status_frame()]
        if asked and sum(asks) >= answer_from_ask:
            frames.append(make_extended_frame())
        return frames

    _read.asks = asks
    return _read


async def test_one_missing_extended_reply_does_not_retire_the_query(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """A single cycle without an extended report must keep asking.

    Retiring on the first miss meant one dropped reply cost the unit its power, current, frequency,
    coil, discharge, compressor and fan entities until the entry was reloaded.
    """
    mock_uss.read.side_effect = _honest_read(answer_from_ask=2)  # the first reply is dropped
    entry = await _setup(hass)
    coordinator = entry.runtime_data
    assert coordinator.supports_extended is None             # not written off after one miss

    await _tick(hass, freezer)                                # asked again, and answered this time
    assert coordinator.supports_extended is True
    power = hass.states.get("sensor.downstairs_ac_power")
    assert power is not None and float(power.state) == 910.0


async def test_empty_cycle_does_not_disprove_a_proven_extended_unit(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """A cycle that decodes nothing says nothing about the extended query.

    It is the localKey-rotation window or a dropped push, not the extra frame — so a unit that has
    already answered one keeps its telemetry: the query pauses for a cycle and is re-armed as soon
    as status decodes again.
    """
    outage = {"now": False}
    read = _honest_read(empty=outage)
    mock_uss.read.side_effect = read
    entry = await _setup(hass)
    coordinator = entry.runtime_data
    assert coordinator.supports_extended is True

    outage["now"] = True                                      # nothing decodes this cycle
    await _tick(hass, freezer)
    assert coordinator.supports_extended is True              # still believed, only paused
    assert read.asks[-1] is True

    outage["now"] = False
    await _tick(hass, freezer)                                # plain read works again -> re-arm
    assert read.asks[-1] is False

    await _tick(hass, freezer)                                # asking again, and answered
    assert read.asks[-1] is True
    assert float(hass.states.get("sensor.downstairs_ac_power").state) == 910.0


async def test_powered_off_reports_hvac_off(hass: HomeAssistant, mock_uss) -> None:
    mock_uss.read.return_value = [make_status_frame(power=False)]
    await _setup(hass)
    assert hass.states.get(CLIMATE).state == "off"


async def test_hvac_action_follows_the_compressor(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """`hvac_action` is what the unit is DOING, as distinct from the mode it is set to: the
    extended report's compressor flag, restated in the climate card's vocabulary. Home Assistant
    badges the tile-card icon with it (a snowflake while cooling, a clock while idle) and prints
    it under the temperature in the thermostat card, with no dashboard configuration."""
    mock_uss.read.return_value = [make_status_frame(), make_extended_frame(compressor=True)]
    await _setup(hass)
    climate = hass.states.get(CLIMATE)
    assert climate.state == "cool"
    assert climate.attributes["hvac_action"] == "cooling"

    # setpoint reached and the compressor stopped: still SET to cool, no longer cooling
    mock_uss.read.return_value = [make_status_frame(), make_extended_frame(compressor=False)]
    await _tick(hass, freezer)
    climate = hass.states.get(CLIMATE)
    assert climate.state == "cool"
    assert climate.attributes["hvac_action"] == "idle"
    # the two cannot disagree: they read the same flag
    assert hass.states.get("binary_sensor.downstairs_ac_compressor").state == "off"

    # dry cycles the compressor the same way
    mock_uss.read.return_value = [
        make_status_frame(mode_code=2), make_extended_frame(compressor=True),
    ]
    await _tick(hass, freezer)
    assert hass.states.get(CLIMATE).attributes["hvac_action"] == "drying"

    # auto on this cooling-only unit can only be cooling
    mock_uss.read.return_value = [
        make_status_frame(mode_code=0), make_extended_frame(compressor=True),
    ]
    await _tick(hass, freezer)
    climate = hass.states.get(CLIMATE)
    assert climate.state == "auto"
    assert climate.attributes["hvac_action"] == "cooling"


async def test_hvac_action_off_and_fan_only_need_no_telemetry(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """Off and fan-only are settled by the status report alone -- neither depends on the
    compressor -- so a unit that never answers the extended query still reports them."""
    mock_uss.read.return_value = [make_status_frame(power=False)]
    await _setup(hass)
    assert hass.states.get(CLIMATE).attributes["hvac_action"] == "off"

    mock_uss.read.return_value = [make_status_frame(mode_code=6)]
    await _tick(hass, freezer)
    climate = hass.states.get(CLIMATE)
    assert climate.state == "fan_only"
    assert climate.attributes["hvac_action"] == "fan"


async def test_hvac_action_is_unknown_rather_than_the_mode_without_the_compressor_flag(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """A unit SET to Cool whose compressor state is unknown reports no action at all, not
    "cooling": telling idle from cooling is the whole point of the attribute, and a badge that
    said "cooling" on an idle unit would be exactly the wrong answer. That covers a unit that
    answers no extended query, and one whose last reading has aged out."""
    mock_uss.read.return_value = [make_status_frame()]
    await _setup(hass)
    climate = hass.states.get(CLIMATE)
    assert climate.state == "cool"
    assert "hvac_action" not in climate.attributes

    # now it answers: the action appears ...
    mock_uss.read.return_value = [make_status_frame(), make_extended_frame(compressor=True)]
    await _tick(hass, freezer)
    assert hass.states.get(CLIMATE).attributes["hvac_action"] == "cooling"

    # ... stands in through a cycle whose extended reply is missing (every control op is one) ...
    mock_uss.read.return_value = [make_status_frame()]
    await _tick(hass, freezer)
    assert hass.states.get(CLIMATE).attributes["hvac_action"] == "cooling"

    # ... and goes with the reading once that is too old to speak for the unit
    freezer.tick(timedelta(seconds=TELEMETRY_MAX_AGE))
    await _tick(hass, freezer)
    assert hass.states.get("binary_sensor.downstairs_ac_compressor").state == "unknown"
    assert "hvac_action" not in hass.states.get(CLIMATE).attributes


async def test_hvac_action_auto_on_a_heat_pump_is_undecidable_while_running(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """On a unit that can heat, auto with the compressor running is left unknown: nothing decoded
    says which way it is pumping (the reversing-valve field reads "not reported" on every capture
    to hand). Idle is still idle, and a mode the unit was told -- heat -- is still decided."""
    mock_uss.read.return_value = [
        make_status_frame(mode_code=0), make_extended_frame(compressor=True),
    ]
    entry = _entry(digital_model=json.dumps(heat_capable_digital_model()))
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    climate = hass.states.get(CLIMATE)
    assert "heat" in climate.attributes["hvac_modes"]
    assert climate.state == "auto"
    assert "hvac_action" not in climate.attributes

    mock_uss.read.return_value = [
        make_status_frame(mode_code=0), make_extended_frame(compressor=False),
    ]
    await _tick(hass, freezer)
    assert hass.states.get(CLIMATE).attributes["hvac_action"] == "idle"

    mock_uss.read.return_value = [
        make_status_frame(mode_code=4), make_extended_frame(compressor=True),
    ]
    await _tick(hass, freezer)
    climate = hass.states.get(CLIMATE)
    assert climate.state == "heat"
    assert climate.attributes["hvac_action"] == "heating"


async def test_compact12_family_decodes_and_controls_via_4d5f(
    hass: HomeAssistant, mock_uss
) -> None:
    """A non-classic wire family (117-byte compact-12, issue #4) decodes fully — climate + sensor
    populate — WITHOUT the unknown-layout repair, and control goes out as the family's own 4d5f
    group-set (setpoint packed at word 12, per its model's group-command spec)."""
    frame = make_compact12_frame(power=True, target_temp=22, indoor_temp=27, mode_epp=1, fan_epp=3)
    mock_uss.read.return_value = [frame]
    mock_uss.send.baseline = frame   # the AC's in-session push that seeds the group-set
    entry = await _setup(hass)
    assert entry.state is ConfigEntryState.LOADED

    climate = hass.states.get(CLIMATE)
    assert climate is not None and climate.state == "cool"
    assert climate.attributes["current_temperature"] == 27.0
    assert climate.attributes["temperature"] == 22.0
    # issue #4: this family has no writable presets, so the climate entity must build without a
    # preset control -- and without crashing. The preset_modes property reads _attr_preset_modes,
    # which HA's ClimateEntity gives no default, so it has to be assigned unconditionally.
    features = ClimateEntityFeature(climate.attributes["supported_features"])
    assert ClimateEntityFeature.PRESET_MODE not in features
    assert "preset_modes" not in climate.attributes

    coord = entry.runtime_data
    assert coord.unknown_layout is None            # a KNOWN family — no "new model" repair
    assert coord.read_only_layout is None          # writable family — control enabled

    await coord.async_send_control({"targetTemperature": 24 - 16})
    sent = mock_uss.send.last_frame
    # a 4d5f group-set frame, not the classic 6001
    assert sent[:2] == b"\xff\xff" and sent[10:12] == b"\x4d\x5f"
    words = sent[12:-1]
    assert len(words) == 24
    assert words[(12 - 1) * 2 + 1] == 24 - 16  # setpoint packed at word 12


async def test_self_clean_button_fires_one_bit_and_gates_on_state(
    hass: HomeAssistant, mock_uss
) -> None:
    """The self-clean button sends selfCleaningStatus as a one-bit grSetDAC group-set (issue #8).

    Live-confirmed on the classic family — with the unit on and not in auto/sleep the single bit
    landed and the unit's panel showed "CL". This pins the frame it sends (exactly word 5 bit 4,
    nothing else) and that the model's own modifiers gate it: off, and the button disappears from
    reach. It's a start-only trigger, so there is no "off" to test.
    """
    on = make_status_frame(power=True, mode_code=1)  # on, cooling — self-clean writable
    mock_uss.read.return_value = [on]
    mock_uss.send.baseline = on
    await _setup(hass)

    btn = "button.downstairs_ac_start_self_clean"
    state = hass.states.get(btn)
    assert state is not None and state.state != "unavailable"

    await hass.services.async_call("button", "press", {"entity_id": btn}, blocking=True)
    sent = mock_uss.send.last_frame
    assert sent[:2] == b"\xff\xff" and sent[10:12] == b"\x60\x01"  # classic grSetDAC
    data = sent[12:-1]
    base = on[92:104]
    changed = [i for i in range(len(base)) if base[i] != data[i]]
    assert changed == [9] and (data[9] ^ base[9]) == 0x10  # only word 5 bit 4 — selfCleaningStatus


async def test_self_clean_button_absent_where_the_family_cannot_write_it(
    hass: HomeAssistant, mock_uss
) -> None:
    """A family whose write map has no self-clean flag gets no button — the compact-12 case."""
    mock_uss.read.return_value = [make_compact12_frame()]
    await _setup(hass)
    assert hass.states.get("button.downstairs_ac_start_self_clean") is None


async def test_compact12_omits_the_controls_it_cannot_write(
    hass: HomeAssistant, mock_uss
) -> None:
    """A family whose write map has none of the secondary fields must not get their entities.

    They used to be created regardless, so a compact-12 unit showed five switches and an eco select
    that read `unknown` forever and raised the moment they were touched.
    """
    mock_uss.read.return_value = [make_compact12_frame()]
    await _setup(hass)

    assert hass.states.get(CLIMATE) is not None                  # the climate entity still works
    assert hass.states.get("switch.downstairs_ac_sleep") is None
    assert hass.states.get("switch.downstairs_ac_strong") is None
    assert hass.states.get("select.downstairs_ac_eco") is None


async def test_extended36_family_decodes_and_controls_from_word_20(
    hass: HomeAssistant, mock_uss
) -> None:
    """The 165-byte extended-36 family (issue #5): full decode plus control as a `6001` group-set
    whose baseline is sliced from report word 20. Before this family existed the classic partial
    decode read the leading media block and reported a 48 C setpoint on a unit that was off."""
    frame = make_extended36_frame(power=True, target_temp=22, indoor_temp=27.5, fan_code=1)
    mock_uss.read.return_value = [frame]
    mock_uss.send.baseline = frame
    entry = await _setup(hass)
    assert entry.state is ConfigEntryState.LOADED

    climate = hass.states.get(CLIMATE)
    assert climate is not None and climate.state == "cool"
    assert climate.attributes["current_temperature"] == 27.5
    assert climate.attributes["temperature"] == 22.0
    assert climate.attributes["fan_mode"] == "high"

    coord = entry.runtime_data
    assert coord.unknown_layout is None          # a KNOWN family — no "new model" repair
    assert coord.read_only_layout is None        # writable family — control enabled
    # the w22 boolean block is read back through the wire model, so the switches show real state
    assert coord.current_field("screenDisplayStatus") == 1
    assert coord.current_field("rapidMode") == 0
    assert hass.states.get("switch.downstairs_ac_display_light").state == "on"

    await coord.async_send_control({"targetTemperature": 24 - 16})
    sent = mock_uss.send.last_frame
    assert sent[:2] == b"\xff\xff" and sent[10:12] == b"\x60\x01"   # classic group command
    words = sent[12:-1]
    assert len(words) == 10                                        # five words, not the classic six
    assert words[0] == 24 - 16                                     # setpoint at word 1 b8
    assert words[2:] == frame[132:140]                             # words 2..5 preserved (w21..w24)


def _sent_field(send, name: str) -> int:
    """Decode a grSetDAC field out of the EPP frame the coordinator sent to async_send_op."""
    from haismart_hrdp import GRSETDAC_FIELDS

    frame = send.last_frame  # the grSetDAC frame build_frame produced (see conftest)
    assert frame[:2] == b"\xff\xff" and frame[10:12] == b"\x60\x01"  # a grSetDAC frame
    words = frame[12:-1]
    wi, shift, width = GRSETDAC_FIELDS[name]
    off = (wi - 1) * 2
    word = (words[off] << 8) | words[off + 1]
    return (word >> shift) & ((1 << width) - 1)


async def test_set_temperature_sends_grsetdac(hass: HomeAssistant, mock_uss) -> None:
    await _setup(hass)
    await hass.services.async_call(
        "climate", "set_temperature", {"entity_id": CLIMATE, "temperature": 22}, blocking=True
    )
    assert mock_uss.send.await_count == 1
    assert _sent_field(mock_uss.send, "targetTemperature") == 6  # 22 - 16
    # a group-set: every other field is preserved from current state (baseline 24/cool/auto/on)
    assert _sent_field(mock_uss.send, "operationMode") == 1
    assert _sent_field(mock_uss.send, "windSpeed") == 5
    assert _sent_field(mock_uss.send, "onOffStatus") == 1


async def test_set_hvac_mode_off_then_dry(hass: HomeAssistant, mock_uss) -> None:
    await _setup(hass)
    await hass.services.async_call(
        "climate", "set_hvac_mode", {"entity_id": CLIMATE, "hvac_mode": "off"}, blocking=True
    )
    assert _sent_field(mock_uss.send, "onOffStatus") == 0
    await hass.services.async_call(
        "climate", "set_hvac_mode", {"entity_id": CLIMATE, "hvac_mode": "dry"}, blocking=True
    )
    assert _sent_field(mock_uss.send, "onOffStatus") == 1
    assert _sent_field(mock_uss.send, "operationMode") == 2  # dry


async def test_set_fan_mode_sends(hass: HomeAssistant, mock_uss) -> None:
    await _setup(hass)
    await hass.services.async_call(
        "climate", "set_fan_mode", {"entity_id": CLIMATE, "fan_mode": "high"}, blocking=True
    )
    assert _sent_field(mock_uss.send, "windSpeed") == 1


async def test_fan_only_mode_substitutes_concrete_fan(hass: HomeAssistant, mock_uss) -> None:
    """Regression: fan-only mode rejects fan=auto on this unit (the group-set is silently dropped).
    Entering fan-only while the fan is on auto must also send a concrete windSpeed,
    or the mode change does nothing."""
    await _setup(hass)  # baseline: cool, fan auto (make_status_frame default fan_code=5)
    await hass.services.async_call(
        "climate", "set_hvac_mode", {"entity_id": CLIMATE, "hvac_mode": "fan_only"}, blocking=True
    )
    assert _sent_field(mock_uss.send, "operationMode") == 6   # fan_only
    assert _sent_field(mock_uss.send, "onOffStatus") == 1
    # low (3) substituted, NOT auto(5): low is what the unit's own model names for fan-only, and
    # what the unit sends itself when fan-only is selected
    assert _sent_field(mock_uss.send, "windSpeed") == 3


async def test_heat_mode_offered_and_sent_when_the_model_declares_it(
    hass: HomeAssistant, mock_uss
) -> None:
    """Heat works on a unit whose digital model declares it (issue #1).

    Our reference hardware is cooling-only, so heat is deliberately absent from the encoder's
    observed-value allowlist. A heat-pump AC's own model declares operationMode 4, and that is what
    authorizes both the entity offering HEAT and the group-set carrying it.
    """
    mock_uss.read.return_value = [make_status_frame(mode_code=4)]  # AC reports it's heating
    entry = _entry(digital_model=json.dumps(heat_capable_digital_model()))
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    climate = hass.states.get(CLIMATE)
    assert climate.attributes["hvac_modes"] == [
        "off", "auto", "cool", "dry", "heat", "fan_only",
    ]
    assert climate.state == "heat"  # the report's mode code decodes back to heat

    mock_uss.send.baseline = make_status_frame(mode_code=1)  # currently cooling
    await hass.services.async_call(
        "climate", "set_hvac_mode", {"entity_id": CLIMATE, "hvac_mode": "heat"}, blocking=True
    )
    assert _sent_field(mock_uss.send, "operationMode") == 4  # the model's own heat code
    assert _sent_field(mock_uss.send, "onOffStatus") == 1


async def test_heat_refused_on_a_unit_whose_model_excludes_it(
    hass: HomeAssistant, mock_uss
) -> None:
    """The flip side of the guard: a unit whose digital model does not list heat must not get it.

    Heat itself is hardware-confirmed now, so the ENCODER accepts code 4 unconditionally; what keeps
    it off a cooling-only unit is the model gate in the coordinator plus the mode list the entity
    builds from that same model.
    """
    import json as _json

    from custom_components.haismart.const import CONF_DIGITAL_MODEL

    cooling_only = _json.dumps({
        "attributes": [{
            "name": "operationMode", "writable": True,
            "valueRange": {"type": "LIST", "dataList": [
                {"data": "0", "desc": "智能/自动/舒适"}, {"data": "1", "desc": "制冷"},
                {"data": "2", "desc": "除湿"}, {"data": "6", "desc": "送风"},
            ]},
        }]
    })
    entry = _entry(**{CONF_DIGITAL_MODEL: cooling_only})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert "heat" not in hass.states.get(CLIMATE).attributes["hvac_modes"]
    with pytest.raises(HomeAssistantError):
        await entry.runtime_data.async_send_control({"operationMode": 4})
    assert mock_uss.send.last_frame is None  # the op frame was never even encoded


async def test_set_swing_mode_sends_toggle(hass: HomeAssistant, mock_uss) -> None:
    """An axis whose sweep state must change is written, with the vendor's auto/fixed codes."""
    # Start parked: neither axis sweeping, so both requests below are real changes.
    mock_uss.read.return_value = [
        _with_fields(make_status_frame(), windDirectionVertical=0, windDirectionHorizontal=0)
    ]
    await _setup(hass)
    await hass.services.async_call(
        "climate", "set_swing_mode", {"entity_id": CLIMATE, "swing_mode": "on"}, blocking=True
    )
    assert _sent_field(mock_uss.send, "windDirectionVertical") == 0x0C

    mock_uss.read.return_value = [
        _with_fields(make_status_frame(), windDirectionVertical=0x0C, windDirectionHorizontal=0)
    ]
    await hass.config_entries.async_reload(hass.config_entries.async_entries(DOMAIN)[0].entry_id)
    await hass.async_block_till_done()
    await hass.services.async_call(
        "climate", "set_swing_mode", {"entity_id": CLIMATE, "swing_mode": "off"}, blocking=True
    )
    assert _sent_field(mock_uss.send, "windDirectionVertical") == 0


async def test_setting_an_axis_to_what_it_already_does_sends_nothing(
    hass: HomeAssistant, mock_uss
) -> None:
    """⛔ The regression this exists for: `windDirection*` is a POSITION enum, not a flag.

    `on`/`off` are two of its 8-12 values -- the plain sweep, and `fixed`. The rest are real states
    the appliance holds and only the vane selects can reach: the numbered stops, the alternate
    sweep, and the two health-airflow directions the manufacturer's own model names 健康气流(上吹)
    and 健康气流(下吹). Several of those READ as sweeping, so re-asserting `on` over one would
    flatten an alternate or half-range sweep to a plain one, invisibly, with no way back from the
    climate card.

    ⓘ The state below is not invented. `(V=12, H=3)` -- vertical sweeping, horizontal parked on a
    stop -- is observed on real hardware in prior art, `captures/prior-art/haier-esphome-65-
    logs_ac-bedroom_logs.txt`; `haier-esphome-40-logs_klimatizace-c_logs.1.txt` shows the axes
    moving independently throughout. ★ And it is the NORMAL state: across 20 reporter diagnostics
    the vane pairs seen are `(0,0) (2,0) (2,3) (2,4) (2,6) (4,3) (8,7)`.
    """
    mock_uss.read.return_value = [
        _with_fields(
            make_status_frame(), model_values=(0, 3, 4, 5, 6, 7, 0x0C),
            windDirectionVertical=0x0C, windDirectionHorizontal=3,
        )
    ]
    entry = _entry(digital_model=json.dumps(
        vane_positions_digital_model(vertical=(0, 2, 4, 5, 6, 8))
    ))
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).attributes["swing_mode"] == "on"

    mock_uss.send.last_frame = None
    await hass.services.async_call(
        "climate", "set_swing_mode", {"entity_id": CLIMATE, "swing_mode": "on"}, blocking=True
    )
    assert mock_uss.send.last_frame is None, (
        "the axis was already sweeping, so nothing should have been sent"
    )


async def test_each_axis_control_touches_only_its_own_field(
    hass: HomeAssistant, mock_uss
) -> None:
    """Sweeping one axis must not disturb a vane parked at a stop on the other.

    Vertical sits at a declared stop and horizontal is off. Sweeping the LEFT-RIGHT vane changes
    only `windDirectionHorizontal`; the up-down vane keeps its stop, because the group set is
    seeded from the appliance's own baseline and a field nobody asked about goes back out exactly
    as it came in.
    """
    parked = _with_fields(
        make_status_frame(), model_values=(0, 4, 0x0C),
        windDirectionVertical=4, windDirectionHorizontal=0,
    )
    mock_uss.read.return_value = [parked]
    # The write path re-reads in-session and seeds the group-set from THAT, so the baseline the
    # encoder starts from has to be the same parked state.
    mock_uss.send.baseline = parked
    entry = _entry(digital_model=json.dumps(
        vane_positions_digital_model(vertical=(0, 2, 4, 5, 6, 8))
    ))
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    await hass.services.async_call(
        "climate", "set_swing_horizontal_mode",
        {"entity_id": CLIMATE, "swing_horizontal_mode": "on"}, blocking=True,
    )
    assert _sent_field(mock_uss.send, "windDirectionHorizontal") == 0x07
    assert _sent_field(mock_uss.send, "windDirectionVertical") == 4


def _with_fields(frame: bytes, model_values: tuple[int, ...] = (), **fields: int) -> bytes:
    """A status frame with grSetDAC fields set, packed by the library rather than by hand here.

    ``model_values`` are the raw codes a device's digital model declares, for the fields whose
    valid set is the DEVICE's rather than a fixed list -- the vane axes. Without it this helper can
    only express the two values every unit has (``fixed`` and ``auto``), which is exactly the case
    the vane-position tests are not about.
    """
    from haismart_hrdp import uss

    layout = uss.status_layout(frame)
    words = uss.grsetdac_baseline_from_status(frame)
    for name, value in fields.items():
        words = uss.set_grsetdac_field(words, name, value, model_values=model_values or None)
    out = bytearray(frame)
    out[layout.baseline] = words
    return bytes(out)


async def test_presets_are_offered_for_the_comfort_modes(
    hass: HomeAssistant, mock_uss
) -> None:
    """eco / sleep / boost belong on the thermostat, not only on separate switches — that is what
    makes them reachable from the climate card, a voice assistant and climate.set_preset_mode."""
    await _setup(hass)

    climate = hass.states.get(CLIMATE)
    assert climate.attributes["preset_modes"] == ["none", "eco", "sleep", "boost"]
    assert climate.attributes["preset_mode"] == "none"       # nothing set in the default frame


async def test_setting_a_preset_clears_the_others_in_one_group_set(
    hass: HomeAssistant, mock_uss
) -> None:
    """A preset is exclusive, and a group-set writes the whole attribute vector — so one op sets the
    chosen field and clears the rest, instead of three switch writes in three sessions."""
    await _setup(hass)
    mock_uss.send.baseline = _with_fields(make_status_frame(), ecoMode=7)  # eco L3 currently on

    await hass.services.async_call(
        "climate", "set_preset_mode", {"entity_id": CLIMATE, "preset_mode": "boost"}, blocking=True
    )
    assert mock_uss.send.await_count == 1                    # one session, not one per field
    assert _sent_field(mock_uss.send, "rapidMode") == 1
    assert _sent_field(mock_uss.send, "ecoMode") == 0
    assert _sent_field(mock_uss.send, "silentSleepStatus") == 0
    # and the rest of the state is preserved, as any group-set must
    assert _sent_field(mock_uss.send, "operationMode") == 1
    assert _sent_field(mock_uss.send, "onOffStatus") == 1

    await hass.services.async_call(
        "climate", "set_preset_mode", {"entity_id": CLIMATE, "preset_mode": "none"}, blocking=True
    )
    assert _sent_field(mock_uss.send, "rapidMode") == 0
    assert _sent_field(mock_uss.send, "ecoMode") == 0
    assert _sent_field(mock_uss.send, "silentSleepStatus") == 0


async def test_preset_reads_back_the_most_assertive_of_several(
    hass: HomeAssistant, mock_uss
) -> None:
    """The fields are independent on the wire and the switches write them one at a time, so a unit
    can have two on at once. Home Assistant needs one answer: the most assertive wins."""
    mock_uss.read.return_value = [_with_fields(make_status_frame(), ecoMode=5)]
    await _setup(hass)
    assert hass.states.get(CLIMATE).attributes["preset_mode"] == "eco"

    mock_uss.read.return_value = [
        _with_fields(make_status_frame(), ecoMode=5, silentSleepStatus=1)
    ]
    await hass.config_entries.async_reload(hass.config_entries.async_entries(DOMAIN)[0].entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).attributes["preset_mode"] == "sleep"


async def test_presets_absent_on_a_family_that_cannot_write_them(
    hass: HomeAssistant, mock_uss
) -> None:
    """The compact-12 family's write map has none of these fields, so the control must not appear —
    an offered preset that can only raise is worse than no preset."""
    mock_uss.read.return_value = [make_compact12_frame()]
    await _setup(hass)

    climate = hass.states.get(CLIMATE)
    assert "preset_modes" not in climate.attributes
    assert "preset_mode" not in climate.attributes


async def test_each_vane_axis_has_exactly_one_control(hass: HomeAssistant, mock_uss) -> None:
    """One control per axis, which is what Home Assistant asks of an integration that can move the
    axes separately: *"this should only be implemented if the integration has independent control
    of vertical and horizontal swing"*. These are separate fields on the wire, so both are offered.

    ⛔ Two shapes were wrong before this. The four-way `off/vertical/horizontal/both` alone is HA's
    LEGACY shape for integrations that cannot separate the axes -- with it, asking for one axis
    silently commanded the other. The four-way *plus* a horizontal control, which is what actually
    shipped for a while, gave `windDirectionHorizontal` two owners that fought. This guards against
    either coming back.
    """
    await _setup(hass)

    climate = hass.states.get(CLIMATE)
    features = ClimateEntityFeature(climate.attributes["supported_features"])
    assert features & ClimateEntityFeature.SWING_MODE
    assert features & ClimateEntityFeature.SWING_HORIZONTAL_MODE
    assert climate.attributes["swing_modes"] == ["off", "on"]
    assert climate.attributes["swing_horizontal_modes"] == ["off", "on"]
    # ⛔ the legacy four-way values must not be offered: they are what made one control command two
    # fields, and an automation sending "both" should fail loudly rather than move a vane it did
    # not mean to.
    assert "both" not in climate.attributes["swing_modes"]
    assert "vertical" not in climate.attributes["swing_modes"]
    assert "horizontal" not in climate.attributes["swing_modes"]


async def test_switch_toggles_confirmed_bit(hass: HomeAssistant, mock_uss) -> None:
    await _setup(hass)
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.downstairs_ac_sleep"}, blocking=True
    )
    assert _sent_field(mock_uss.send, "silentSleepStatus") == 1
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.downstairs_ac_strong"}, blocking=True
    )
    assert _sent_field(mock_uss.send, "rapidMode") == 0


async def test_eco_select_sends_level(hass: HomeAssistant, mock_uss) -> None:
    await _setup(hass)
    await hass.services.async_call(
        "select", "select_option",
        {"entity_id": "select.downstairs_ac_eco", "option": "level2"}, blocking=True,
    )
    assert _sent_field(mock_uss.send, "ecoMode") == 6  # level2 -> code 6


async def test_extended36_family_covers_its_longer_report_too(
    hass: HomeAssistant, mock_uss
) -> None:
    """A 175-byte report is the same family with five words of counters on the end (issue #8).

    The reporting unit connected, decoded nothing, and raised the new-model repair. It must now come
    up as a fully decoded, controllable unit — the layout is known, so nothing about it is a repair.
    """
    frame = make_extended36_frame(
        length=175, power=True, target_temp=24, indoor_temp=26.0, power_w=1432, energy_wh=37022
    )
    mock_uss.read.return_value = [frame]
    mock_uss.send.baseline = frame
    entry = await _setup(hass)

    climate = hass.states.get(CLIMATE)
    assert climate.state == "cool"
    assert climate.attributes["current_temperature"] == 26.0
    assert climate.attributes["temperature"] == 24.0

    coord = entry.runtime_data
    assert coord.unknown_layout is None and coord.read_only_layout is None
    # this variant reports live power in the status frame itself, so the Power sensor works on a
    # unit that never answers the extended-status query the classic family's telemetry comes from
    assert float(hass.states.get("sensor.downstairs_ac_power").state) == 1432
    assert hass.states.get("sensor.downstairs_ac_current").state == "unknown"
    # and it keeps a cumulative total of its own, which the Energy dashboard can take directly:
    # counted in watt-hours by the unit, shown in kWh
    energy = hass.states.get("sensor.downstairs_ac_energy")
    assert float(energy.state) == 37.022
    assert energy.attributes["unit_of_measurement"] == "kWh"
    assert energy.attributes["state_class"] == "total_increasing"

    await coord.async_send_control({"targetTemperature": 25 - 16})
    sent = mock_uss.send.last_frame
    assert sent[:2] == b"\xff\xff" and sent[10:12] == b"\x60\x01"
    assert sent[12] == 25 - 16                      # setpoint at group-set word 1, from report w20


async def test_vane_positions_come_from_the_units_own_model(
    hass: HomeAssistant, mock_uss
) -> None:
    """The left-right vane is a position, not a flag, so where a unit's model publishes the stops
    they can be selected. Only the two ends have ever been seen written, so the model is what
    authorizes the rest — the same mechanism heat mode uses."""
    mock_uss.read.return_value = [make_status_frame(vane_h=4)]  # parked at position five
    entry = _entry(digital_model=json.dumps(vane_positions_digital_model()))
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    vane = hass.states.get(VANE_H)
    assert vane.attributes["options"] == [
        "fixed", "position_1", "position_2", "position_3",
        "position_4", "position_5", "position_6", "auto",
    ]
    # positions are numbered by their place in the model's list, not by their code: this model lists
    # 1..6 between fixed and auto, so the reported code 4 is the fourth stop it offers
    assert vane.state == "position_4"
    # a parked vane is not a swinging one, and the climate control still says so: this frame has
    # the up-down vane sweeping and the left-right one parked, which the four-way control reads as
    # "vertical" -- not "both"
    assert hass.states.get(CLIMATE).attributes["swing_mode"] == "on"

    await hass.services.async_call(
        "select", "select_option", {"entity_id": VANE_H, "option": "position_3"}, blocking=True,
    )
    assert _sent_field(mock_uss.send, "windDirectionHorizontal") == 3


async def test_vane_positions_not_offered_without_them(hass: HomeAssistant, mock_uss) -> None:
    """Two cases that must not get the entity: a unit whose model lists only the two ends (the
    swing control already expresses those), and one onboarded with no model at all (nothing then
    authorizes a position)."""
    entry = _entry(digital_model=json.dumps(vane_positions_digital_model(codes=(0, 7))))
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(VANE_H) is None
    await hass.config_entries.async_unload(entry.entry_id)

    await _setup(hass)
    assert hass.states.get(VANE_H) is None


async def test_vane_positions_leave_out_a_code_the_field_cannot_hold(
    hass: HomeAssistant, mock_uss
) -> None:
    """The vane's field is three bits wide. A model listing something wider describes an attribute
    this field is not, so that code is left out rather than offered as an option that could only
    ever fail on the way to the unit."""
    entry = _entry(digital_model=json.dumps(vane_positions_digital_model(codes=(0, 4, 7, 9))))
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get(VANE_H).attributes["options"] == ["fixed", "position_1", "auto"]


async def test_vane_positions_not_offered_where_they_cannot_be_placed(
    hass: HomeAssistant, mock_uss
) -> None:
    """A family that packs a vane into a single bit cannot hold a position — it would arrive as
    "sweep" — so the entity must not appear there however many stops the model publishes."""
    mock_uss.read.return_value = [make_compact12_frame()]
    entry = _entry(digital_model=json.dumps(
        vane_positions_digital_model(vertical=(0, 2, 4, 5, 6, 8))
    ))
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get(CLIMATE) is not None                  # the unit still works
    assert hass.states.get(VANE_H) is None
    assert hass.states.get(VANE_V) is None


async def test_vane_positions_on_the_extended36_family(hass: HomeAssistant, mock_uss) -> None:
    """Both axes, on a family that keeps its climate block 19 words in (issue #8).

    The up-down axis is the one that needed settling: its model names stops 0, 2, 4, 5, 6, 8 while
    the unit works in 0, 2, 4, 6, 8, 12, so a position only reaches the wire correctly if the
    translation is applied. Auto lands on the same 0x0c the swing control has always sent.
    """
    frame = make_extended36_frame(length=175, power=True, target_temp=24, indoor_temp=26.0)
    mock_uss.read.return_value = [frame]
    mock_uss.send.baseline = frame
    entry = _entry(digital_model=json.dumps(
        vane_positions_digital_model(codes=(0, 3, 4, 5, 6, 7), vertical=(0, 2, 4, 5, 6, 8))
    ))
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get(VANE_V).attributes["options"] == [
        "fixed", "position_1", "position_2", "position_3", "position_4", "auto",
    ]
    assert hass.states.get(VANE_H).attributes["options"] == [
        "fixed", "position_1", "position_2", "position_3", "position_4", "auto",
    ]

    coord = entry.runtime_data
    # the model's third stop (code 5) is 6 on the wire, not 5
    await hass.services.async_call(
        "select", "select_option", {"entity_id": VANE_V, "option": "position_3"}, blocking=True,
    )
    words = mock_uss.send.last_frame[12:-1]
    assert words[1] & 0x0F == 6
    # and its auto is the 0x0c nibble, so the climate swing control still agrees with this entity
    await hass.services.async_call(
        "select", "select_option", {"entity_id": VANE_V, "option": "auto"}, blocking=True,
    )
    assert mock_uss.send.last_frame[12:-1][1] & 0x0F == 0x0C

    # the left-right axis needs no translation: the model's code is the wire value
    await hass.services.async_call(
        "select", "select_option", {"entity_id": VANE_H, "option": "position_2"}, blocking=True,
    )
    words = mock_uss.send.last_frame[12:-1]
    assert (words[6] << 8 | words[7]) & 0x07 == 4
    assert coord.unknown_layout is None


async def test_control_confirms_from_op_reply_without_extra_read(
    hass: HomeAssistant, mock_uss
) -> None:
    """The AC echoes its updated state on the op connection, so the coordinator confirms from that
    reply directly — the entity updates immediately and NO extra read cycle is issued (the group-set
    is seeded from the op's own in-session status push, not a separate read)."""
    await _setup(hass)
    reads_after_setup = mock_uss.read.await_count
    # the op reply carries the AC's updated full-status report (target now 26)
    mock_uss.send.return_value = [make_status_frame(target_temp=26)]
    await hass.services.async_call(
        "climate", "set_temperature", {"entity_id": CLIMATE, "temperature": 26}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).attributes["temperature"] == 26.0   # from the op reply
    assert mock_uss.read.await_count == reads_after_setup               # no separate read at all


async def test_control_seeds_from_in_session_push_not_stale_cache(
    hass: HomeAssistant, mock_uss
) -> None:
    """Regression (the 'setpoint won't stick' bug): a control group-set must be seeded from the AC's
    live in-session status push, not the cached ``last_raw_status``. Here the cache is stale
    (unit OFF) while the AC's push says it's really ON; a temp change must carry the fresh power
    bit, or it
    would silently turn the unit off. Assert the built op frame equals the fresh-seeded one."""
    from haismart_hrdp import uss

    entry = await _setup(hass)
    coordinator = entry.runtime_data
    stale = make_status_frame(power=False, target_temp=30)   # stale cache: OFF
    fresh = make_status_frame(power=True, target_temp=24)    # what the AC pushes in-session: ON
    coordinator.last_raw_status = stale
    mock_uss.send.baseline = fresh                            # the op-connection status push
    mock_uss.send.return_value = [make_status_frame(power=True, target_temp=25)]

    await hass.services.async_call(
        "climate", "set_temperature", {"entity_id": CLIMATE, "temperature": 25}, blocking=True
    )
    await hass.async_block_till_done()

    sent_frame = mock_uss.send.last_frame
    fresh_seeded = uss.grsetdac_op_frame(
        uss.set_grsetdac_field(
            uss.grsetdac_baseline_from_status(fresh), "targetTemperature", 25 - 16
        )
    )
    stale_seeded = uss.grsetdac_op_frame(
        uss.set_grsetdac_field(
            uss.grsetdac_baseline_from_status(stale), "targetTemperature", 25 - 16
        )
    )
    assert sent_frame == fresh_seeded  # seeded from the live in-session push (power ON preserved)
    assert sent_frame != stale_seeded       # NOT from the stale OFF cache


async def test_control_falls_back_to_read_when_reply_has_no_status(
    hass: HomeAssistant, mock_uss
) -> None:
    """If the op reply carries no decodable full-status report, confirm with a normal read cycle."""
    await _setup(hass)
    reads_after_setup = mock_uss.read.await_count
    mock_uss.send.return_value = []                                # nothing usable in the reply
    mock_uss.read.return_value = [make_status_frame(target_temp=26)]
    await hass.services.async_call(
        "climate", "set_temperature", {"entity_id": CLIMATE, "temperature": 26}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).attributes["temperature"] == 26.0
    # one read: the post-op fallback confirmation cycle (the baseline came from the op's own push)
    assert mock_uss.read.await_count == reads_after_setup + 1


async def test_a_refusal_is_not_masked_by_the_routine_status_push(
    hass: HomeAssistant, mock_uss
) -> None:
    """A refused command must raise, even though the reply also carries a decodable status.

    Every op connection opens with the unit's routine status push (frameType 0x06) and alarm push
    (0x04) *before* the answer to our own frame arrives (0x02 accepted / 0x03 refused). So a refusal
    always travels alongside a perfectly decodable status blob. Taking that blob as "the unit
    answered with its updated state" reported the refusal as SUCCESS and showed the pre-command
    state as though it were the result — the user changes a setting, Home Assistant says fine, and
    nothing happened.

    Verified against real hardware 2026-08-25: a refused `5d0f` on the owner's unit returns exactly
    [0x06 127 B, 0x04 101 B, 0x03 93 B], and the 127-byte push decodes cleanly.
    """
    from haismart_hrdp.uss import EPP_FRAME_TYPE_REFUSED, build_epp_frame

    await _setup(hass)
    refusal = build_epp_frame(EPP_FRAME_TYPE_REFUSED, b"\x00\x00")
    # the real shape: the routine push FIRST, the refusal last
    mock_uss.send.return_value = [make_status_frame(target_temp=21), refusal]
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "climate", "set_temperature", {"entity_id": CLIMATE, "temperature": 26}, blocking=True
        )
    await hass.async_block_till_done()
    # and the pre-command push must not be presented as the new state
    assert hass.states.get(CLIMATE).attributes["temperature"] != 26.0


async def test_concurrent_commands_never_share_the_session(
    hass: HomeAssistant, mock_uss
) -> None:
    """Two commands at once must not open two uSS sessions.

    Applying a scene fires its entities concurrently, so a scene that carries the thermostat *and*
    one of the switches sends two control ops with nothing in between. These units accept one
    connection at a time, and each op seeds its group-set from the status the AC pushes on its OWN
    connection — so an overlap does not half-apply, it REVERTS: the second baseline predates the
    first change and a group-set rewrites the whole attribute vector.
    """
    await _setup(hass)
    depth = peak = 0
    frames: list[bytes] = []

    async def _slow_op(*args, **kwargs):
        nonlocal depth, peak
        depth += 1
        peak = max(peak, depth)
        await asyncio.sleep(0.01)      # an unserialized second op would land inside this window
        frames.append(kwargs["build_frame"](mock_uss.send.baseline))
        depth -= 1
        return [make_status_frame()]

    mock_uss.send.side_effect = _slow_op
    await asyncio.gather(
        hass.services.async_call(
            "climate", "set_temperature", {"entity_id": CLIMATE, "temperature": 22}, blocking=True
        ),
        hass.services.async_call(
            "switch", "turn_on", {"entity_id": "switch.downstairs_ac_sleep"}, blocking=True
        ),
    )
    assert peak == 1            # one session at a time
    assert len(frames) == 2     # and neither command was dropped to get there


async def test_a_command_waits_for_the_poll_holding_the_session(
    hass: HomeAssistant, mock_uss
) -> None:
    """A command that lands mid-poll queues behind it instead of opening a second connection."""
    entry = await _setup(hass)
    order: list[str] = []
    reading = asyncio.Event()

    async def _slow_read(*args, **kwargs):
        order.append("read-start")
        reading.set()
        await asyncio.sleep(0.01)
        order.append("read-end")
        return [make_status_frame()]

    async def _op(*args, **kwargs):
        order.append("op")
        kwargs["build_frame"](mock_uss.send.baseline)
        return [make_status_frame(target_temp=22)]

    mock_uss.read.side_effect = _slow_read
    mock_uss.send.side_effect = _op
    poll = hass.async_create_task(entry.runtime_data.async_refresh())
    await reading.wait()
    await hass.services.async_call(
        "climate", "set_temperature", {"entity_id": CLIMATE, "temperature": 22}, blocking=True
    )
    await poll
    assert order == ["read-start", "read-end", "op"]


async def test_control_keeps_the_telemetry_readings(hass: HomeAssistant, mock_uss) -> None:
    """A command must not blank the power/compressor entities.

    The op connection carries the AC's status echo but no extended report (that query belongs to a
    read cycle), so confirming from the echo alone left every telemetry entity `unknown` until the
    next poll — which the command itself had just pushed a full interval away. The last reading
    stands in instead.
    """
    mock_uss.read.return_value = [make_status_frame(), make_extended_frame()]
    await _setup(hass)
    assert float(hass.states.get("sensor.downstairs_ac_power").state) == 910.0

    mock_uss.send.return_value = [make_status_frame(target_temp=26)]   # status echo, no telemetry
    await hass.services.async_call(
        "climate", "set_temperature", {"entity_id": CLIMATE, "temperature": 26}, blocking=True
    )
    await hass.async_block_till_done()

    assert hass.states.get(CLIMATE).attributes["temperature"] == 26.0   # the command took effect
    assert float(hass.states.get("sensor.downstairs_ac_power").state) == 910.0
    assert float(hass.states.get("sensor.downstairs_ac_current").state) == 4.0
    assert float(hass.states.get("sensor.downstairs_ac_frequency").state) == 43.0
    assert float(hass.states.get("sensor.downstairs_ac_coil_temperature").state) == 12.0
    assert hass.states.get("binary_sensor.downstairs_ac_compressor").state == "on"


async def test_switching_off_drops_the_stale_telemetry(hass: HomeAssistant, mock_uss) -> None:
    """Holding the previous reading stops at an on/off change: an AC that was drawing 910 W draws
    nothing once it is off, so the figures are dropped rather than held as a plausible lie."""
    mock_uss.read.return_value = [make_status_frame(), make_extended_frame()]
    await _setup(hass)
    assert float(hass.states.get("sensor.downstairs_ac_power").state) == 910.0

    mock_uss.send.return_value = [make_status_frame(power=False)]
    await hass.services.async_call(
        "climate", "turn_off", {"entity_id": CLIMATE}, blocking=True
    )
    await hass.async_block_till_done()

    assert hass.states.get(CLIMATE).state == "off"
    assert hass.states.get("sensor.downstairs_ac_power").state == "unknown"
    assert hass.states.get("binary_sensor.downstairs_ac_compressor").state == "unknown"


async def test_telemetry_survives_a_dropped_reply_then_expires(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """A read cycle whose extended reply does not arrive keeps the last reading too — but only for
    TELEMETRY_MAX_AGE, so a unit that has actually stopped reporting reads unknown rather than
    staying frozen on an old number."""
    mock_uss.read.return_value = [make_status_frame(), make_extended_frame()]
    await _setup(hass)

    mock_uss.read.return_value = [make_status_frame()]      # extended reply missing from now on
    await _tick(hass, freezer)
    assert float(hass.states.get("sensor.downstairs_ac_power").state) == 910.0

    freezer.tick(timedelta(seconds=TELEMETRY_MAX_AGE))
    await _tick(hass, freezer)
    assert hass.states.get("sensor.downstairs_ac_power").state == "unknown"
    assert hass.states.get(CLIMATE).state == "cool"        # the status itself still decodes


OUTDOOR = "sensor.downstairs_ac_outdoor_temperature"


async def test_a_parked_outdoor_reading_goes_unknown_once_the_unit_has_been_off(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """The outdoor probe is in the outdoor unit, which sleeps when the AC is off — so the indoor
    board repeats the last value it took, for as long as the unit stays off. Published as a
    MEASUREMENT it would write that number into long-term statistics as though it had been
    measured, so past OUTDOOR_TEMP_MAX_AGE it reads unknown instead."""
    mock_uss.read.return_value = [make_status_frame(outdoor_temp=33)]
    await _setup(hass)
    assert float(hass.states.get(OUTDOOR).state) == 33.0

    # Off, but only just: a recently parked reading is still broadly true and stands.
    mock_uss.read.return_value = [make_status_frame(power=False, outdoor_temp=33)]
    await _tick(hass, freezer)
    assert float(hass.states.get(OUTDOOR).state) == 33.0

    freezer.tick(timedelta(seconds=OUTDOOR_TEMP_MAX_AGE))
    await _tick(hass, freezer)
    assert hass.states.get(OUTDOOR).state == "unknown"
    # ...and only that reading: the indoor probe is on the indoor board, which stays awake.
    assert float(hass.states.get("sensor.downstairs_ac_indoor_temperature").state) == 26.5
    assert hass.states.get(CLIMATE).state == "off"


async def test_a_running_unit_never_has_its_outdoor_reading_suppressed(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """The bound is about a dormant probe, not about a value that looks too steady. An AC that runs
    all day in stable weather reports the same number for hours and every one of them is a real
    measurement — withholding those would hide the decode faults absence is meant to reveal."""
    mock_uss.read.return_value = [make_status_frame(outdoor_temp=33)]
    await _setup(hass)

    freezer.tick(timedelta(seconds=OUTDOOR_TEMP_MAX_AGE * 3))
    await _tick(hass, freezer)
    assert float(hass.states.get(OUTDOOR).state) == 33.0


async def test_an_off_unit_that_keeps_refreshing_its_outdoor_reading_keeps_the_sensor(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """Staleness while off is documented behaviour, not a law, so it is watched for rather than
    assumed: a unit that sends a *different* value while off is plainly still reading its probe, and
    saying so resets the clock. Only a value that has actually sat unchanged is dropped."""
    mock_uss.read.return_value = [make_status_frame(power=False, outdoor_temp=33)]
    await _setup(hass)

    for offset, expected in ((1, 32), (2, 31)):
        freezer.tick(timedelta(seconds=OUTDOOR_TEMP_MAX_AGE))
        mock_uss.read.return_value = [
            make_status_frame(power=False, outdoor_temp=33 - offset)
        ]
        await _tick(hass, freezer)
        assert float(hass.states.get(OUTDOOR).state) == float(expected)


async def test_the_outdoor_bound_raises_nothing_and_warns_about_nothing(
    hass: HomeAssistant, mock_uss, freezer, caplog
) -> None:
    """A switched-off air conditioner is ordinary. Blanking the reading must not look like a fault:
    no repair, no warning in the log, and every other entity untouched."""
    from homeassistant.helpers import issue_registry as ir

    mock_uss.read.return_value = [make_status_frame(outdoor_temp=33)]
    await _setup(hass)
    mock_uss.read.return_value = [make_status_frame(power=False, outdoor_temp=33)]
    before = set(ir.async_get(hass).issues)
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        freezer.tick(timedelta(seconds=OUTDOOR_TEMP_MAX_AGE))
        await _tick(hass, freezer)

    assert hass.states.get(OUTDOOR).state == "unknown"
    # Scoped to this integration on purpose: jumping the clock makes asyncio grumble about a task
    # that took half an hour of frozen time, which says nothing about the code under test.
    assert not [
        r for r in caplog.records
        if r.levelno >= logging.WARNING and r.name.startswith("custom_components.haismart")
    ]
    # Nothing NEW: this entry already carries the rotation warning, which has nothing to do with a
    # parked probe. What matters is that going unknown adds no repair of its own.
    assert set(ir.async_get(hass).issues) == before
    # unknown, never unavailable: the entity is working and the value is simply not known.
    assert hass.states.get(OUTDOOR).state != "unavailable"


async def test_setup_retries_when_unreachable(hass: HomeAssistant, mock_uss) -> None:
    mock_uss.read.side_effect = OSError("connection refused")
    entry = _entry()
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_a_brief_outage_holds_the_reading_and_a_longer_one_does_not(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """A dropped read is not news; a unit that has stopped answering is.

    These modules take one session at a time and close it after ~17 s regardless, so a lost reply is
    ordinary — and taking every entity to `unavailable` for one of them reads as an integration
    erring constantly on a site whose Wi-Fi is rough (issue #6). The last reading stands in for
    STATUS_MISSES_HELD cycles, then the failure surfaces as it always did.
    """
    from custom_components.haismart.const import STATUS_MISSES_HELD

    await _setup(hass)
    assert hass.states.get(CLIMATE).state == "cool"

    mock_uss.read.side_effect = OSError("host down")
    for _ in range(STATUS_MISSES_HELD):
        await _tick(hass, freezer)
        assert hass.states.get(CLIMATE).state == "cool"    # held, not blanked

    await _tick(hass, freezer)
    assert hass.states.get(CLIMATE).state == "unavailable"

    mock_uss.read.side_effect = None
    await _tick(hass, freezer)
    assert hass.states.get(CLIMATE).state == "cool"


async def test_the_hold_expires_on_the_clock_as_well_as_the_count(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """A slow poll must not hold a stale reading for as long as its interval makes two cycles.

    The count alone would let a five-minute poll publish a reading a quarter of an hour old, so the
    hold is bounded by time too and whichever bound comes first ends it.
    """
    from custom_components.haismart.const import STATUS_HOLD_MAX_AGE

    await _setup(hass)
    mock_uss.read.side_effect = OSError("host down")

    await _tick(hass, freezer)
    assert hass.states.get(CLIMATE).state == "cool"

    freezer.tick(timedelta(seconds=STATUS_HOLD_MAX_AGE))
    await _tick(hass, freezer)
    assert hass.states.get(CLIMATE).state == "unavailable"


async def test_localkey_rotation_triggers_reauth(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """Empty read cycles + a newer key version on the AC -> ConfigEntryAuthFailed -> reauth."""
    entry = await _setup(hass)

    mock_uss.read.return_value = []
    mock_uss.read.side_effect = None
    mock_uss.probe.return_value = 5  # AC rotated: stored v4, AC says v5
    await _tick(hass, freezer)  # miss 1 — no probe yet
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    await _tick(hass, freezer)  # miss 2 — probe, mismatch, reauth
    await hass.async_block_till_done()

    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert len(flows) == 1
    assert flows[0]["context"]["source"] == SOURCE_REAUTH
    # the entry stays loaded while reauth is pending; entities go unavailable
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(CLIMATE).state == "unavailable"
    # and an actionable repair is raised advising cloud creds for auto-healing
    from homeassistant.helpers import issue_registry as ir

    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, f"stale_localkey_manual_reauth_{entry.entry_id}"
    )
    assert issue is not None and issue.severity is ir.IssueSeverity.WARNING


def _gateway_entry() -> MockConfigEntry:
    """An entry configured for cloud MQTT-gateway localKey auto-refresh."""
    return _entry(
        gateway_username="0172114171",
        gateway_password="deadbeefdeadbeefdeadbeefdeadbeef",
        cloud_client_id="A1B2C3D4E5F6A1B2C3D4E5F6A1B2C3D4",
        access_token="tok-abc",  # no refresh_token -> uses this token directly
    )


async def test_localkey_rotation_auto_refreshes_via_gateway(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """With gateway creds, a rotation is healed in-place via the cloud gateway — NO reauth flow."""
    from unittest.mock import patch

    from haismart_extractor import LocalKey

    from custom_components.haismart.const import CONF_LOCALKEY_VERSION as VER

    new_key = "ffeeddccbbaa99887766554433221100"
    entry = _gateway_entry()
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    mock_uss.read.return_value = []
    mock_uss.read.side_effect = None
    mock_uss.probe.return_value = 5  # AC rotated v4 -> v5

    def _refresh(_creds, _device_id, **_kw):
        # the fresh key now decrypts the AC's status again
        mock_uss.read.return_value = [mock_uss.frame]
        return LocalKey(key=new_key, version=5)

    with patch(
        "custom_components.haismart.coordinator.get_localkey_via_gateway",
        side_effect=_refresh,
    ) as gw:
        await _tick(hass, freezer)  # miss 1
        await _tick(hass, freezer)  # miss 2 -> probe, rotation, gateway auto-refresh
        await hass.async_block_till_done()
        await _tick(hass, freezer)  # clean cycle now reads with the new key
        await hass.async_block_till_done()

    assert gw.called
    # the fetch was asked to refresh this device's key
    assert gw.call_args.args[1] == "A1B2C3D4E5F6"
    # no reauth flow; the key + version are updated in place and persisted
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert entry.data[CONF_LOCAL_KEY] == new_key
    assert entry.data[VER] == 5
    # the AC recovered on the new key (not stuck unavailable / reauth)
    assert hass.states.get(CLIMATE).state != "unavailable"
    # self-healed silently — no manual-re-key repair is raised
    from homeassistant.helpers import issue_registry as ir

    assert ir.async_get(hass).async_get_issue(
        DOMAIN, f"stale_localkey_manual_reauth_{entry.entry_id}"
    ) is None


async def test_gateway_refresh_targets_the_account_region(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """The in-place re-key fetch goes to the account's own data centre: an India account (zone 91)
    rotates against gw-sea, not the Singapore gateway (issue #18)."""
    from unittest.mock import patch

    from haismart_extractor import LocalKey

    entry = _entry(
        cloud_client_id="A1B2C3D4E5F6A1B2C3D4E5F6A1B2C3D4",
        access_token="tok-abc",   # token direct -> gateway branch, no cloud refresh needed
        zone_info="91",            # India -> the -sea data centre
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    mock_uss.read.return_value = []
    mock_uss.read.side_effect = None
    mock_uss.probe.return_value = 5  # AC rotated v4 -> v5, forcing the gateway refresh

    seen: dict[str, str] = {}

    def _refresh(creds, _device_id, **_kw):
        seen["host"] = creds.host
        mock_uss.read.return_value = [mock_uss.frame]
        return LocalKey(key="ffeeddccbbaa99887766554433221100", version=5)

    with patch(
        "custom_components.haismart.coordinator.get_localkey_via_gateway", side_effect=_refresh
    ):
        await _tick(hass, freezer)  # miss 1
        await _tick(hass, freezer)  # miss 2 -> probe, rotation, gateway refresh
        await hass.async_block_till_done()

    assert seen.get("host") == "gw-sea.haieriot.net"


async def test_token_refresh_uses_has_shared_http_client(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """Regression (#2): minting an access token from the stored refreshToken must go through HA's
    shared httpx client. Letting the cloud library build its own client loads the CA bundle from
    disk on the event loop, which HA reports as a blocking call."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, patch

    from haismart_extractor import LocalKey

    entry = _entry(
        cloud_client_id="A1B2C3D4E5F6A1B2C3D4E5F6A1B2C3D4",
        refresh_token="2_RT",          # -> the token-refresh branch runs
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    mock_uss.read.return_value = []
    mock_uss.read.side_effect = None
    mock_uss.probe.return_value = 5  # AC rotated -> triggers the cloud refresh path

    def _refresh(_creds, _device_id, **_kw):
        mock_uss.read.return_value = [mock_uss.frame]
        return LocalKey(key="ffeeddccbbaa99887766554433221100", version=5)

    with patch(
        "custom_components.haismart.coordinator.get_localkey_via_gateway", side_effect=_refresh
    ), patch("custom_components.haismart.coordinator.HaierCloud") as cloud_cls:
        cloud_cls.return_value.refresh_token = AsyncMock(
            return_value=SimpleNamespace(access_token="tok-new")
        )
        await _tick(hass, freezer)  # miss 1
        await _tick(hass, freezer)  # miss 2 -> probe, rotation, cloud token refresh
        await hass.async_block_till_done()

    assert cloud_cls.call_args is not None
    assert cloud_cls.call_args.kwargs["transport"] is not None


async def test_gateway_refresh_failure_falls_back_to_reauth(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """If the gateway fetch fails, the coordinator still reauths (no silent stall)."""
    from unittest.mock import patch

    from haismart_extractor import GatewayError

    entry = _gateway_entry()
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    mock_uss.read.return_value = []
    mock_uss.read.side_effect = None
    mock_uss.probe.return_value = 5
    with patch(
        "custom_components.haismart.coordinator.get_localkey_via_gateway",
        side_effect=GatewayError("CONNACK rc=4"),
    ):
        await _tick(hass, freezer)
        await _tick(hass, freezer)
        await hass.async_block_till_done()

    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert len(flows) == 1
    assert flows[0]["context"]["source"] == SOURCE_REAUTH
    assert entry.data[CONF_LOCAL_KEY] == "00112233445566778899aabbccddeeff"  # unchanged


async def test_diagnostics_redacts_secrets(hass: HomeAssistant, mock_uss) -> None:
    from custom_components.haismart.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    entry = await _setup(hass)
    diag = await async_get_config_entry_diagnostics(hass, entry)

    assert diag["entry"][CONF_LOCAL_KEY] == "**REDACTED**"
    # The deviceId is NOT redacted: it is just the Wi-Fi MAC, it is not a credential, and it is
    # needed to interpret a status capture. What must never appear is the account credentials -
    # `refresh_token` in particular is durable and reusable, so leaking it in the file users are
    # told to attach to issues would hand over the whole Haier account.
    assert diag["entry"][CONF_DEVICE_ID] == "**REDACTED**"
    assert diag["localkey_version"] == 4
    assert diag["state"]["mode"] == "cool"
    assert diag["profile"]["product_code"] == "AAC1UKZ01"
    # decrypted status bytes carry no secret and are kept for offset debugging
    assert diag["last_raw_status"] == mock_uss.frame.hex()


async def test_diagnostics_redacts_cloud_credentials(hass: HomeAssistant, mock_uss) -> None:
    """Every credential a cloud-onboarded entry stores must be redacted, and must not survive
    anywhere else in the payload. The older test above builds an entry with no tokens in it, so it
    was structurally incapable of noticing that the account tokens were dumped in full — and users
    are asked to attach this file to public issues. `refresh_token` is durable and reusable: leaking
    it hands over the whole Haier account.
    """
    import json

    from custom_components.haismart.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    secrets = {
        "refresh_token": "2_SECRET_REFRESH",
        "access_token": "SECRET_ACCESS",
        "cloud_client_id": "SECRETCLIENTID0123456789ABCDEF01",
        "gateway_username": "0172114171",
        "gateway_password": "SECRETGATEWAYPASSWORD0000000000",
    }
    entry = _entry(**secrets)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    diag = await async_get_config_entry_diagnostics(hass, entry)
    dumped = json.dumps(diag)
    for key, value in secrets.items():
        assert diag["entry"][key] == "**REDACTED**", key
        assert value not in dumped, f"{key} leaked elsewhere in the payload"
    assert diag["entry"][CONF_LOCAL_KEY] == "**REDACTED**"


async def test_empty_reads_same_version_is_transient(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """No decodable status but the key version still matches -> UpdateFailed, no reauth."""
    await _setup(hass)

    mock_uss.read.return_value = []
    await _tick(hass, freezer)
    await _tick(hass, freezer)  # probe runs, versions match (both v4)
    await _tick(hass, freezer)  # ...and past the cycles the last reading stands in for
    assert hass.states.get(CLIMATE).state == "unavailable"
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)


async def test_prolonged_outage_never_falsely_reauths_and_throttles_probe(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """Many empty cycles with a matching key version: never reauth, and the version probe is
    throttled (reset after a matching probe) rather than fired every single cycle."""
    await _setup(hass)
    mock_uss.read.return_value = []
    mock_uss.probe.reset_mock()

    for _ in range(6):
        await _tick(hass, freezer)

    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert hass.states.get(CLIMATE).state == "unavailable"
    # 6 empty cycles, probe every _MISSES_BEFORE_PROBE(=2) -> 3 probes, not 6
    assert mock_uss.probe.call_count == 3


async def test_recovery_after_probe_reset(hass: HomeAssistant, mock_uss, freezer) -> None:
    """A miss that reset the counter still recovers cleanly on the next good read."""
    await _setup(hass)
    mock_uss.read.return_value = []
    await _tick(hass, freezer)
    await _tick(hass, freezer)  # probe + reset
    await _tick(hass, freezer)  # ...and past the hold, so the entity really is unavailable
    assert hass.states.get(CLIMATE).state == "unavailable"

    mock_uss.read.return_value = [make_status_frame(target_temp=22)]
    await _tick(hass, freezer)
    climate = hass.states.get(CLIMATE)
    assert climate.state == "cool"
    assert climate.attributes["temperature"] == 22.0


async def test_coordinator_builds_profile_from_digital_model(hass: HomeAssistant, mock_uss) -> None:
    """A config entry with a stored cloud digital model self-builds the profile from it."""
    import json as _json

    from custom_components.haismart.const import CONF_DIGITAL_MODEL
    from custom_components.haismart.coordinator import _build_profile, _load_digital_model

    # a model whose fan enum differs from the hardcoded AAC1UKZ01 profile — proves it's used
    model = {"attributes": [
        {"name": "windSpeed", "valueRange": {"type": "LIST", "dataList": [
            {"data": "1", "desc": "高"}, {"data": "5", "desc": "自动"}]}},
        {"name": "operationMode", "valueRange": {"type": "LIST", "dataList": [
            {"data": "1", "desc": "制冷"}]}},
    ]}
    entry = _entry(**{CONF_DIGITAL_MODEL: _json.dumps(model)})
    prof = _build_profile(entry, "AAC1UKZ01", _load_digital_model(entry))
    assert prof.fan_values == {"1": "high", "5": "auto"}  # from the model, not the 4-val default
    assert prof.mode_values == {"1": "cool"}


async def test_coordinator_falls_back_to_hardcoded_profile(hass: HomeAssistant, mock_uss) -> None:
    from haismart_hrdp import profile_for

    from custom_components.haismart.coordinator import _build_profile, _load_digital_model

    entry = _entry()  # no digital model stored
    prof = _build_profile(entry, "AAC1UKZ01", _load_digital_model(entry))
    assert prof.fan_values == profile_for("AAC1UKZ01").fan_values


# --- per-model write lockdown (validate_write wired into the send path) ---------------------------
# A deliberately restrictive model: temperature capped at 24, only cool + auto-fan. The capture
# allowlist would still accept e.g. mode=dry or temp=30, but the device model must veto them.
_LOCKED_MODEL = {"attributes": [
    {"name": "targetTemperature", "writable": True, "valueRange": {
        "type": "STEP", "dataStep": {"minValue": "16", "maxValue": "24", "step": "1"}}},
    {"name": "operationMode", "writable": True, "valueRange": {
        "type": "LIST", "dataList": [{"data": "1", "desc": "cool"}]}},
    {"name": "windSpeed", "writable": True, "valueRange": {
        "type": "LIST", "dataList": [{"data": "5", "desc": "auto"}]}},
]}


async def _setup_with_model(hass: HomeAssistant, model: dict, **extra):
    import json as _json

    from custom_components.haismart.const import CONF_DIGITAL_MODEL

    entry = _entry(**{CONF_DIGITAL_MODEL: _json.dumps(model), **extra})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_model_rejects_out_of_range_temperature(hass: HomeAssistant, mock_uss) -> None:
    import pytest
    from homeassistant.exceptions import HomeAssistantError

    entry = await _setup_with_model(hass, _LOCKED_MODEL)
    with pytest.raises(HomeAssistantError, match="does not accept that setting"):
        await entry.runtime_data.async_send_control({"targetTemperature": 30 - 16})
    assert mock_uss.send.await_count == 0  # rejected before any write


async def test_model_rejects_unsupported_enum(hass: HomeAssistant, mock_uss) -> None:
    import pytest
    from homeassistant.exceptions import HomeAssistantError

    entry = await _setup_with_model(hass, _LOCKED_MODEL)
    # dry (2) passes the capture allowlist, but the model lists only cool -> the model vetoes it
    with pytest.raises(HomeAssistantError, match="does not accept that setting"):
        await entry.runtime_data.async_send_control({"operationMode": 2})
    assert mock_uss.send.await_count == 0


async def test_model_allows_in_range_control(hass: HomeAssistant, mock_uss) -> None:
    entry = await _setup_with_model(hass, _LOCKED_MODEL)
    await entry.runtime_data.async_send_control({"targetTemperature": 22 - 16})
    assert mock_uss.send.await_count == 1  # 22 is within [16, 24] -> sent


async def test_device_specific_field_skips_model_gate(hass: HomeAssistant, mock_uss) -> None:
    # ecoMode isn't a standard model attribute, so the model gate must not touch it — the capture
    # allowlist stays its sole gate (a valid eco level still sends under the restrictive model).
    entry = await _setup_with_model(hass, _LOCKED_MODEL)
    await entry.runtime_data.async_send_control({"ecoMode": 6})
    assert mock_uss.send.await_count == 1


# The SHAPE the real cloud model actually uses: booleans are LIST
# enums with codes 'false'/'true' (NOT 0/1), and Haier flags several confirmed grSetDAC fields
# (targetTemperature, rapidMode) as writable=False. Regression guard for both fixes.
_REAL_SHAPE_MODEL = {"attributes": [
    {"name": "targetTemperature", "writable": False, "valueRange": {  # read-only in cloud model...
        "type": "STEP", "dataStep": {"minValue": "16", "maxValue": "30", "step": "1"}}},
    {"name": "operationMode", "writable": True, "valueRange": {
        "type": "LIST", "dataList": [{"data": c} for c in ("0", "1", "2", "6")]}},
    {"name": "screenDisplayStatus", "writable": True, "valueRange": {
        "type": "LIST", "dataList": [{"data": "false"}, {"data": "true"}]}},
    {"name": "rapidMode", "writable": False, "valueRange": {  # ...yet observed in real app writes
        "type": "LIST", "dataList": [{"data": "false"}, {"data": "true"}]}},
]}


async def test_boolean_switch_maps_to_false_true_code(hass: HomeAssistant, mock_uss) -> None:
    # The exact bug: screenDisplayStatus=1 must validate against the model's ['false','true'] codes
    # (was rejected as "screenDisplayStatus='1' not in allowed ['false', 'true']").
    entry = await _setup_with_model(hass, _REAL_SHAPE_MODEL)
    await entry.runtime_data.async_send_control({"screenDisplayStatus": 1})
    assert mock_uss.send.await_count == 1


async def test_model_writable_false_field_still_sends(hass: HomeAssistant, mock_uss) -> None:
    # targetTemperature and rapidMode are writable=False in the cloud model but confirmed —
    # the send path authorizes writability via the capture allowlist, gating only the valueRange.
    entry = await _setup_with_model(hass, _REAL_SHAPE_MODEL)
    await entry.runtime_data.async_send_control({"targetTemperature": 25 - 16})
    await entry.runtime_data.async_send_control({"rapidMode": 1})
    assert mock_uss.send.await_count == 2


async def test_model_valuerange_still_enforced_when_writable_bypassed(
    hass: HomeAssistant, mock_uss
) -> None:
    # Bypassing the writable flag must NOT weaken valueRange gating: a temp above the STEP max is
    # still vetoed even though the field is writable=False.
    import pytest
    from homeassistant.exceptions import HomeAssistantError

    entry = await _setup_with_model(hass, _REAL_SHAPE_MODEL)
    with pytest.raises(HomeAssistantError, match="does not accept that setting"):
        await entry.runtime_data.async_send_control({"targetTemperature": 40 - 16})
    assert mock_uss.send.await_count == 0


async def test_the_local_key_is_never_an_entity(hass: HomeAssistant, mock_uss) -> None:
    """The localKey controls the appliance from anywhere on the network, and an entity's state is
    visible to every user and kept by the recorder -- so no entity carries it, as its state or in
    an attribute, enabled or not."""
    from homeassistant.helpers import entity_registry as er

    await _setup(hass)
    registry = er.async_get(hass)
    rows = [e.entity_id for e in registry.entities.values() if e.unique_id.endswith("_local_key")]
    assert not rows, rows
    key = "00112233445566778899aabbccddeeff"
    carrying = [
        state.entity_id for state in hass.states.async_all()
        if key in state.state or key in str(state.attributes)
    ]
    assert not carrying, carrying


async def test_an_install_that_had_the_key_sensor_loses_it_and_its_history(
    hass: HomeAssistant, mock_uss
) -> None:
    """An install that enabled the localKey sensor has the key in its recorder. Removing the
    registry row alone would leave it there, so its recorded states are purged too."""
    from homeassistant.core import ServiceCall
    from homeassistant.helpers import entity_registry as er

    purged: list[dict] = []

    async def purge_entities(call: ServiceCall) -> None:
        purged.append(dict(call.data))

    hass.services.async_register("recorder", "purge_entities", purge_entities)
    registry = er.async_get(hass)
    old = registry.async_get_or_create(
        "sensor", DOMAIN, "A1B2C3D4E5F6_local_key", suggested_object_id="downstairs_ac_local_key"
    )
    await _setup(hass)

    assert registry.async_get(old.entity_id) is None
    assert purged == [{"entity_id": [old.entity_id], "keep_days": 0}]


async def test_without_a_recorder_the_key_sensor_row_is_still_removed(
    hass: HomeAssistant, mock_uss
) -> None:
    """No recorder, nothing to purge -- and the row goes regardless."""
    from homeassistant.helpers import entity_registry as er

    registry = er.async_get(hass)
    old = registry.async_get_or_create("sensor", DOMAIN, "A1B2C3D4E5F6_local_key")
    await _setup(hass)

    assert registry.async_get(old.entity_id) is None


async def test_unknown_report_layout_degrades_and_reports(hass: HomeAssistant, mock_uss) -> None:
    """An unrecognised report length must work partially, say so, and refuse to write.

    Before, it decoded to nothing and surfaced as "no decodable status" - indistinguishable from a
    stale key - while diagnostics reported a null blob, i.e. the one artefact needed to fix it was
    discarded. Now: the layout-independent fields still drive the thermostat, a repair explains the
    situation, and control is refused rather than guessing where the control words end.
    """
    from homeassistant.exceptions import HomeAssistantError
    from homeassistant.helpers import issue_registry as ir

    from custom_components.haismart.const import ISSUE_UNKNOWN_LAYOUT

    # a real 125-byte report with one byte appended -> an odd span, so not derivable
    mock_uss.read.return_value = [mock_uss.frame + b"\x00"]
    await _setup(hass)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    coordinator = entry.runtime_data

    state = coordinator.data
    assert state["partial"] is True and state["layout"] == "unknown"
    # the thermostat still works ...
    assert "power" in state and "target_temperature" in state and "operation_mode" in state
    # ... and nothing whose offset depends on the word count was invented
    assert "current_temperature" not in state
    assert "outdoor_temperature" not in state

    # the blob is RETAINED, which is what a maintainer needs
    assert coordinator.last_raw_status == mock_uss.frame + b"\x00"
    assert coordinator.unknown_layout == len(mock_uss.frame) + 1

    issues = ir.async_get(hass)
    assert issues.async_get_issue(
        DOMAIN, f"{ISSUE_UNKNOWN_LAYOUT}_{coordinator.config_entry.entry_id}"
    )

    # writing is refused, with a reason rather than a stack trace
    with pytest.raises(HomeAssistantError, match="not recognised"):
        await coordinator.async_send_control({"onOffStatus": 1})


async def test_diagnostics_carry_what_a_new_model_report_needs(
    hass: HomeAssistant, mock_uss
) -> None:
    """Diagnostics must be sufficient to add a layout without a second round-trip."""
    from custom_components.haismart.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    entry = await _setup(hass)
    diag = await async_get_config_entry_diagnostics(hass, entry)

    assert diag["report"]["length"] == len(mock_uss.frame)
    assert diag["report"]["unknown_layout"] is None
    assert 125 in diag["report"]["known_lengths"] and 127 in diag["report"]["known_lengths"]
    assert diag["report"]["layout"]["resolved"] is True
    assert diag["report"]["layout"]["verified"] is True
    assert diag["last_raw_status"] == mock_uss.frame.hex()


async def test_diagnostics_read_the_attributes_the_device_declares(
    hass: HomeAssistant, mock_uss
) -> None:
    """A unit declares far more attributes than any family map carries, all at published positions.

    Diagnostics reads them and reports what they say. They land here rather than in entities first
    because the placement rests on the published map rather than on a capture per attribute, and a
    wrong value in a diagnostics file costs nothing.
    """
    from custom_components.haismart.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    entry = await _setup_with_model(hass, {
        "attributes": [
            {"name": "lockStatus", "valueRange": {"type": "LIST"}},
            {"name": "indoorHumidity", "valueRange": {"type": "STEP"}},
            {"name": "onOffStatus", "valueRange": {"type": "LIST"}},   # the map already has it
            # so does the display light, now that this family reads its comfort settings back
            {"name": "screenDisplayStatus", "valueRange": {"type": "LIST"}},
        ],
    })
    diag = await async_get_config_entry_diagnostics(hass, entry)

    declared = diag["model_declared_fields"]
    assert declared is not None, "a classic unit's declared attributes were not read"
    assert set(declared) == {"lockStatus", "indoorHumidity"}
    assert declared["lockStatus"] is False


async def test_diagnostics_carry_the_values_the_device_reports(
    hass: HomeAssistant, mock_uss
) -> None:
    """The values the device publishes must be in the file, not just the ranges they fall in.

    They are the tie-breaker the layout search uses, so without them a maintainer re-running the
    search over the attachments — which is how a reporter's stated states get scored at all — ranks
    on plausibility alone and cannot reproduce the candidates the file itself carries.
    """
    from custom_components.haismart.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    entry = await _setup_with_model(hass, {
        "attributes": [
            {"name": "targetTemperature", "value": "24",
             "valueRange": {"type": "STEP", "dataStep": {"minValue": "16", "maxValue": "30"}}},
            {"name": "onOffStatus", "value": "true", "valueRange": {"type": "LIST"}},
            # no value reported -- must not appear as a null
            {"name": "windSpeed", "valueRange": {"type": "LIST"}},
        ],
    })
    diag = await async_get_config_entry_diagnostics(hass, entry)

    assert diag["digital_model"]["reported_values"] == {
        "targetTemperature": "24", "onOffStatus": "true"
    }
    # and the ranges are still there beside them
    assert "windSpeed" in diag["digital_model"]["attributes"]


async def test_diagnostics_propose_layouts_for_an_unrecognised_report(
    hass: HomeAssistant, mock_uss
) -> None:
    """An unrecognised report must arrive with candidate layouts attached.

    The point is that a diagnostics download is self-sufficient: without this, every new model costs
    a round-trip to the reporter before anyone can even see what the report might be. The candidates
    are proposals to check, not conclusions — but they turn a blank page into a shortlist.
    """
    from haismart_hrdp import parse_full_status

    from custom_components.haismart.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    # a real report with one byte appended -> a length nothing claims
    mock_uss.read.return_value = [mock_uss.frame + b"\x00"]
    entry = await _setup(hass)
    coordinator = entry.runtime_data
    assert coordinator.unknown_layout is not None

    diag = await async_get_config_entry_diagnostics(hass, entry)
    layout = diag["report"]["layout"]
    assert layout["resolved"] is False
    # This report IS the classic family, so that is what must be proposed -- and the proposal has to
    # reproduce the decode the classic path itself produces, or it is not a usable starting point.
    candidates = layout["candidates"]
    assert candidates, "no layout proposed for a report that is a known map plus a stray byte"
    best = candidates[0]
    assert best["family"] == "classic"
    # ... and it must reproduce what the classic path itself decodes from the unpadded report,
    # field for field. A proposal that merely looks plausible is not a usable starting point.
    truth = parse_full_status(mock_uss.frame)
    assert best["decoded"][0] == {
        key: truth[key]
        for key in (
            "power", "target_temperature", "current_temperature", "outdoor_temperature",
            "operation_mode", "wind_speed", "swing_vertical", "heat_capable",
            "error_code", "last_changed_by",
        )
    }

    # the reports the proposals were derived from are kept, and dropped once a layout is recognised
    assert coordinator.recent_reports
    coordinator._clear_unknown_layout()
    assert coordinator.recent_reports == ()


async def test_control_errors_are_translated_and_name_the_device(
    hass: HomeAssistant, mock_uss
) -> None:
    """Control failures must read as sentences, not as raw Python.

    They used to surface as `failed to send control to 192.168.1.50: [Errno 113] No route to host`
    and `control rejected by the device model: ...` — untranslatable, and written for whoever wrote
    the code rather than whoever is holding the phone.
    """
    from homeassistant.exceptions import HomeAssistantError

    await _setup(hass)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    coordinator = entry.runtime_data

    mock_uss.send.side_effect = OSError("[Errno 113] No route to host")
    with pytest.raises(HomeAssistantError) as err:
        await coordinator.async_send_control({"onOffStatus": 1})

    assert err.value.translation_domain == DOMAIN
    assert err.value.translation_key == "control_failed"
    message = str(err.value)
    assert entry.title in message, "the message should say WHICH air conditioner"
    assert "No route to host" in message, "the underlying cause is still worth keeping"


async def test_undecodable_frames_are_debug_logged(
    hass: HomeAssistant, mock_uss, freezer, caplog
) -> None:
    """A read that decrypts but doesn't decode must log the frame, so the report is actionable:
    the localKey is fine and what the AC pushed simply isn't a status report.

    An unrecognised report *length* is a different case entirely here — it decodes partially and
    raises a repair (see `test_unknown_report_layout_degrades_and_reports`), so it never reaches
    this log.
    """
    await _setup(hass)
    caplog.set_level("DEBUG", logger="custom_components.haismart.coordinator")
    caplog.clear()

    # decrypts fine (it came back from async_read_status) but isn't a full-status report
    mock_uss.read.return_value = [bytes.fromhex("00002799") + bytes(60)]
    await _tick(hass, freezer)

    assert "localKey is good" in caplog.text
    assert "unrecognised frame" in caplog.text
    assert "len=64 00002799" in caplog.text  # length + the frame itself, for offset work


async def test_nothing_decrypted_is_debug_logged_as_key_or_silence(
    hass: HomeAssistant, mock_uss, freezer, caplog
) -> None:
    """The other half: no payloads at all means the AC pushed nothing OR the key is wrong/stale
    (a failed MD5 check is dropped silently), and the log has to say so — they're indistinguishable
    here but need opposite fixes."""
    await _setup(hass)
    caplog.set_level("DEBUG", logger="custom_components.haismart.coordinator")
    caplog.clear()

    mock_uss.read.return_value = []
    await _tick(hass, freezer)

    assert "nothing decrypted this cycle" in caplog.text
    assert "wrong/stale key" in caplog.text
    assert "localKey v4" in caplog.text  # the stored version, for comparing against the AC's


# --- cloud-connectivity sensor (key-free UDISCOVERY query) -----------------------------------

CLOUD = "binary_sensor.downstairs_ac_cloud_connection"


async def test_cloud_sensor_reports_the_ac_reaching_haier(
    hass: HomeAssistant, mock_uss
) -> None:
    """The AC answers a local, unauthenticated query with its own cloud state — the whole point
    being that verifying a firewall block never requires contacting Haier."""
    await _setup(hass)

    state = hass.states.get(CLOUD)
    assert state is not None
    assert state.state == "on"
    assert state.attributes["raw_state"] == 1000


async def test_cloud_sensor_goes_off_when_the_ac_is_firewalled(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """`off` is the state a user who blocked their AC wants to see, and 1006 is the code a unit
    reports while it cannot reach the cloud."""
    from haismart_hrdp.udiscovery import DeviceInfo

    mock_uss.cloud.return_value = DeviceInfo(
        device_id="A1B2C3D4E5F6", host="192.168.1.50", cloud_state=1006
    )
    await _setup(hass)
    freezer.tick(timedelta(seconds=UDISCOVERY_INTERVAL + 1))
    await _tick(hass, freezer)

    state = hass.states.get(CLOUD)
    assert state.state == "off"
    assert state.attributes["raw_state"] == 1006


async def test_silent_unit_reads_unknown_not_disconnected(
    hass: HomeAssistant, mock_uss
) -> None:
    """A module that doesn't implement the query must not be reported as cut off — that would tell
    someone their firewall works when nothing was ever measured."""
    mock_uss.cloud.return_value = None
    await _setup(hass)

    state = hass.states.get(CLOUD)
    assert state.state == "unknown"
    assert state.attributes["raw_state"] is None


async def test_cloud_query_is_throttled_and_then_backed_off(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """Two behaviours that keep this cheap: the query runs on its own slow cadence rather than every
    status read (the flag only moves on a ~4-minute timescale), and a unit that stays silent while
    demonstrably reachable stops being asked on that cadence."""
    await _setup(hass)
    assert mock_uss.cloud.await_count == 1

    await _tick(hass, freezer)  # a normal poll interval is shorter than UDISCOVERY_INTERVAL
    assert mock_uss.cloud.await_count == 1

    mock_uss.cloud.return_value = None
    for _ in range(UDISCOVERY_MISSES + 2):
        freezer.tick(timedelta(seconds=UDISCOVERY_INTERVAL + 1))
        await _tick(hass, freezer)
    # the successful query at setup, then exactly UDISCOVERY_MISSES silent ones, then it stops
    # asking on the minute cadence (see the retry test below for what happens an hour later)
    assert mock_uss.cloud.await_count == 1 + UDISCOVERY_MISSES

    # ...and the entity says "unknown" rather than inventing a state
    assert hass.states.get(CLOUD).state == "unknown"


async def test_a_silent_unit_is_retried_an_hour_later(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """Backing off must not mean giving up for the rest of the run.

    Three lost datagrams in a row is something a busy access point does, and a module can gain the
    capability in a firmware update — so an hour later it is asked again, and an answer restores the
    sensor, the firmware version and the cloud-free uPlusId learning.
    """
    from haismart_hrdp.udiscovery import DeviceInfo

    mock_uss.cloud.return_value = None
    entry = await _setup(hass)
    for _ in range(UDISCOVERY_MISSES + 1):
        freezer.tick(timedelta(seconds=UDISCOVERY_INTERVAL + 1))
        await _tick(hass, freezer)
    assert entry.runtime_data.supports_udiscovery is False
    asked_when_given_up = mock_uss.cloud.await_count

    # nothing more on the minute cadence...
    freezer.tick(timedelta(seconds=UDISCOVERY_INTERVAL + 1))
    await _tick(hass, freezer)
    assert mock_uss.cloud.await_count == asked_when_given_up

    # ...but an hour later it tries again, and the unit is answering now
    mock_uss.cloud.return_value = DeviceInfo(
        device_id="A1B2C3D4E5F6", host="192.168.1.50", cloud_state=1000, firmware=("1.2.3",)
    )
    freezer.tick(timedelta(seconds=UDISCOVERY_RETIRE_INTERVAL))
    await _tick(hass, freezer)
    assert mock_uss.cloud.await_count == asked_when_given_up + 1
    assert entry.runtime_data.supports_udiscovery is True
    assert hass.states.get(CLOUD).state == "on"


async def test_cloud_query_failure_never_breaks_polling(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """It is a diagnostic signal riding along inside the read cycle, so a socket error on it must
    not be able to take the climate entity down."""
    await _setup(hass)
    mock_uss.cloud.side_effect = OSError("network unreachable")
    freezer.tick(timedelta(seconds=UDISCOVERY_INTERVAL + 1))
    await _tick(hass, freezer)

    assert hass.states.get(CLIMATE).state == "cool"
    assert hass.states.get(CLOUD).state == "unknown"


async def test_diagnostics_carry_cloud_reachability(
    hass: HomeAssistant, mock_uss
) -> None:
    """A cut-off AC cannot be re-keyed, so this explains a stale-localKey report that would
    otherwise look like a protocol bug."""
    from custom_components.haismart.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    entry = await _setup(hass)
    diag = await async_get_config_entry_diagnostics(hass, entry)

    assert diag["cloud"] == {
        "connected": True,
        "raw_state": 1000,
        "state_name": "connected",
        "supported": True,
        "reported_host": "**REDACTED**",
        "reported_port": 56800,
        "host_matches": True,
        # The protocol the appliance names for itself. `None` here because the fixture's reply
        # carries no tail; real appliances say UWT and are still driven with the uss_pro adapter,
        # so this selects nothing -- it is recorded so an appliance naming something else is
        # visible rather than silently unusual.
        "reported_protocol": None,
    }


async def test_diagnostics_flags_an_ac_that_moved_on_dhcp(
    hass: HomeAssistant, mock_uss
) -> None:
    """A DHCP move presents as "the AC stopped responding", indistinguishable from a dead unit or a
    bad key. The AC reports where it thinks it is, so say outright when that has diverged."""
    from haismart_hrdp.udiscovery import DeviceInfo

    from custom_components.haismart.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    mock_uss.cloud.return_value = DeviceInfo(
        device_id="A1B2C3D4E5F6", host="192.168.1.77", port=56800, cloud_state=1000
    )
    entry = await _setup(hass)
    diag = await async_get_config_entry_diagnostics(hass, entry)

    assert diag["cloud"]["reported_host"] == "**REDACTED**"
    assert diag["cloud"]["host_matches"] is False


async def test_diagnostics_report_the_stated_device_type_not_just_a_derived_class(
    hass: HomeAssistant, mock_uss
) -> None:
    """A uPlusId yields the device's *class*; the variant digits cannot be derived from it. Cloud
    onboarding is handed the full deviceType, so a report from unfamiliar hardware should name the
    variant exactly rather than leaving a maintainer to guess which sibling it is.

    Absent for manual installs — the LAN discovery payload carries a uPlusId but no deviceType — so
    the field reports None rather than a class dressed up as one."""
    from custom_components.haismart.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    entry = _entry(**{CONF_DEVICE_TYPE: "0201203a"})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.runtime_data.device_type == "0201203a"
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["device_identity"]["device_type"] == "0201203a"
    # Independent identifiers, from different sources: this entry stored no uPlusId, so the derived
    # class is unavailable while the stated deviceType answers anyway.
    assert diag["device_identity"]["device_type_class"] is None

    bare = await _setup(hass)
    assert bare.runtime_data.device_type is None
    assert (await async_get_config_entry_diagnostics(hass, bare))["device_identity"][
        "device_type"
    ] is None


async def test_uplus_id_is_learned_from_the_device_and_persisted(
    hass: HomeAssistant, mock_uss
) -> None:
    """A manual (fully offline) install has no uPlusId, which is what forces the decoder to key on
    report length. The AC hands it over for free, so learn it — and write it to the config entry so
    it survives restarts and rides along in Home Assistant backups like the localKey does."""
    from haismart_hrdp.udiscovery import DeviceInfo

    uplus = "2008610800820324021200118012560000000000000000000000000000000040"
    mock_uss.cloud.return_value = DeviceInfo(
        device_id="A1B2C3D4E5F6", host="192.168.1.50", uplus_id=uplus, cloud_state=1000
    )
    entry = await _setup(hass)

    assert entry.data[CONF_UPLUS_ID] == uplus
    assert entry.runtime_data.uplus_id == uplus


async def test_cloud_provided_uplus_id_wins_over_the_device(
    hass: HomeAssistant, mock_uss
) -> None:
    """When onboarding already stored one, keep it: a mismatch is worth logging but not ours to
    resolve silently, and the cloud value is what the vendor app itself uses."""
    from haismart_hrdp.udiscovery import DeviceInfo

    mock_uss.cloud.return_value = DeviceInfo(
        device_id="A1B2C3D4E5F6", host="192.168.1.50", uplus_id="9" * 64, cloud_state=1000
    )
    entry = _entry(**{CONF_UPLUS_ID: "1" * 64})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.data[CONF_UPLUS_ID] == "1" * 64


async def test_all_zero_uplus_id_is_not_learned(hass: HomeAssistant, mock_uss) -> None:
    """An all-zero field means "not reported" — storing it would poison wire-model selection."""
    from haismart_hrdp.udiscovery import DeviceInfo

    mock_uss.cloud.return_value = DeviceInfo(
        device_id="A1B2C3D4E5F6", host="192.168.1.50", uplus_id="0" * 64, cloud_state=1000
    )
    entry = await _setup(hass)

    assert not entry.data.get(CONF_UPLUS_ID)


async def test_firmware_reaches_the_device_registry(hass: HomeAssistant, mock_uss) -> None:
    """Firmware belongs on the device page as a version, not as an entity."""
    from haismart_hrdp.udiscovery import DeviceInfo

    mock_uss.cloud.return_value = DeviceInfo(
        device_id="A1B2C3D4E5F6",
        host="192.168.1.50",
        firmware=("e_4.3.00", "R_6.0.01"),
        cloud_state=1000,
    )
    await _setup(hass)

    device = find_device(hass)
    assert device is not None
    assert device.sw_version == "e_4.3.00 / R_6.0.01"


async def test_the_device_lookup_avoids_the_deprecated_registry_call(
    hass: HomeAssistant, mock_uss, monkeypatch
) -> None:
    """`async_get_device` is deprecated in Home Assistant 2026.10 and removed in 2027.8.

    Where the entry-scoped lookup exists, the integration must use it -- with its own entry id --
    and never the unscoped one. Stubbed in here so the check also runs on older Home Assistant.
    """
    from homeassistant.helpers import device_registry as dr

    calls: list[tuple] = []

    def _by_identifier(self, identifier, config_entry_id):
        calls.append((identifier, config_entry_id))
        # Not `self.devices` as a mapping: Home Assistant 2026.10 reports that too, and the report
        # is attributed to the integration because the integration is what called this stub.
        return next(
            (d for d in dr.async_entries_for_config_entry(self, config_entry_id)
             if identifier in d.identifiers),
            None,
        )

    def _deprecated(self, *args, **kwargs):
        raise AssertionError("the deprecated async_get_device was called")

    monkeypatch.setattr(dr.DeviceRegistry, "async_get_device_by_identifier", _by_identifier,
                        raising=False)
    monkeypatch.setattr(dr.DeviceRegistry, "async_get_device", _deprecated)
    entry = await _setup(hass)
    entry.runtime_data._sync_device_registry()
    assert calls and calls[-1] == ((DOMAIN, "A1B2C3D4E5F6"), entry.entry_id)


async def test_firmware_learned_late_still_reaches_the_device_page(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """Firmware that arrives after the entities exist must still land on the device page.

    DeviceInfo is built once per entity, so a unit whose first discovery query went unanswered used
    to show no firmware version for the rest of the run even once it started answering.
    """
    from haismart_hrdp.udiscovery import DeviceInfo

    mock_uss.cloud.return_value = None                       # silent at setup
    await _setup(hass)
    device = find_device(hass)
    assert device is not None and device.sw_version is None

    mock_uss.cloud.return_value = DeviceInfo(
        device_id="A1B2C3D4E5F6",
        host="192.168.1.50",
        firmware=("e_4.3.00", "R_6.0.01"),
        cloud_state=1000,
    )
    freezer.tick(timedelta(seconds=UDISCOVERY_INTERVAL + 1))
    await _tick(hass, freezer)

    device = find_device(hass)
    assert device.sw_version == "e_4.3.00 / R_6.0.01"


async def test_ac_that_moved_on_dhcp_is_followed_automatically(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """These modules move on DHCP, which until now looked exactly like an AC that died: the entry
    kept pointing at the old address and only a human could fix it. The broadcast query answers with
    the deviceId, so the unit is recognised wherever it landed and the entry follows it."""

    entry = await _setup(hass)
    assert hass.states.get(CLIMATE).state == "cool"

    # the read fails at the old address, then succeeds once the coordinator follows the move
    mock_uss.read.side_effect = [OSError("no route to host"), [mock_uss.frame]]
    mock_uss.rediscover.return_value = "192.168.1.77"
    await _tick(hass, freezer)

    assert entry.data[CONF_HOST] == "192.168.1.77"
    assert entry.runtime_data.host == "192.168.1.77"
    # recovered inside the same cycle: the user never sees it go unavailable
    assert hass.states.get(CLIMATE).state == "cool"
    # ...and the device page's link follows too, rather than pointing at the address it left

    device = find_device(hass)
    assert device.configuration_url == "http://192.168.1.77"


async def test_rediscovery_leaves_host_alone_when_nothing_matches(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """Nothing on the network claiming to be this AC means the host stays put."""
    entry = await _setup(hass)
    mock_uss.read.side_effect = OSError("host down")
    mock_uss.rediscover.return_value = None
    for _ in range(3):   # past the cycles the previous reading stands in for
        await _tick(hass, freezer)

    assert entry.data[CONF_HOST] == "192.168.1.50"
    assert hass.states.get(CLIMATE).state == "unavailable"


async def test_rediscovery_is_cooled_down(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """A genuinely offline AC (powered off) must not trigger a network sweep on every poll."""
    await _setup(hass)
    mock_uss.read.side_effect = OSError("host down")

    for _ in range(4):
        await _tick(hass, freezer)
    assert mock_uss.rediscover.call_count == 1

    freezer.tick(timedelta(seconds=REDISCOVER_COOLDOWN + 1))
    await _tick(hass, freezer)
    assert mock_uss.rediscover.call_count == 2


async def test_runtime_data_writes_do_not_reload_the_integration(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """The coordinator writes to entry.data at runtime (rotated key, learned uPlusId, followed DHCP
    move). Update listeners fire on data changes too, so an unguarded reload would drop every entity
    in response to a change the integration had just made itself."""
    entry = await _setup(hass)
    before = entry.runtime_data

    mock_uss.read.side_effect = [OSError("no route to host"), [mock_uss.frame]]
    mock_uss.rediscover.return_value = "192.168.1.77"
    await _tick(hass, freezer)
    await hass.async_block_till_done()

    assert entry.data[CONF_HOST] == "192.168.1.77"
    assert entry.runtime_data is before  # same coordinator: no reload happened
    assert hass.states.get(CLIMATE).state == "cool"


async def test_options_change_still_reloads(hass: HomeAssistant, mock_uss) -> None:
    """Saving new options rebuilds the entry: a new poll interval needs one.

    Through the options flow, as a user changes them. The reload is the options flow's own where
    the core has a self-reloading one, and the update listener's on older cores; either way the
    entry is rebuilt with the new interval.
    """
    entry = await _setup(hass)
    before = entry.runtime_data

    result = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(result["flow_id"], {CONF_SCAN_INTERVAL: 60})
    await hass.async_block_till_done()

    assert entry.runtime_data is not before
    assert entry.runtime_data.update_interval == timedelta(seconds=60)


async def test_an_entry_never_combines_a_listener_with_self_reloading_flows(
    hass: HomeAssistant, mock_uss
) -> None:
    """Home Assistant reports an update listener combined with the config flow's own reloads.

    A discovery that moves the host, a reauth and a reconfigure all reload the entry themselves,
    and the core logs a report when the entry they reload has an update listener -- for the
    listener being there, whatever it does -- and marks that to stop working in 2026.12. Where the
    core's options flow reloads by itself, the entry has no listener.
    """
    from custom_components.haismart.const import OPTIONS_FLOW_RELOADS

    entry = await _setup(hass)
    assert bool(entry.update_listeners) is not OPTIONS_FLOW_RELOADS


def test_the_temperature_members_are_the_ones_this_core_defines() -> None:
    """Home Assistant 2026.11 names them `native_*` and logs a deprecation for the old ones.

    Each entity class provides exactly one set -- the core's -- so a newer core logs nothing and
    an older one still has the names it reads.
    """
    from homeassistant.components.climate import ClimateEntity
    from homeassistant.components.water_heater import WaterHeaterEntity

    from custom_components.haismart.climate import HaismartClimate
    from custom_components.haismart.water_heater import HaismartWaterHeater

    native = ("native_current_temperature", "native_target_temperature",
              "_attr_native_temperature_unit")
    legacy = ("current_temperature", "target_temperature", "_attr_temperature_unit")
    pairs = ((HaismartClimate, ClimateEntity), (HaismartWaterHeater, WaterHeaterEntity))
    for entity, base in pairs:
        provided, absent = (
            (native, legacy) if hasattr(base, "native_target_temperature") else (legacy, native)
        )
        own = vars(entity)
        assert all(name in own for name in provided), (entity.__name__, provided)
        assert not any(name in own for name in absent), (entity.__name__, absent)


async def test_model_id_sensor_is_enabled_by_default(
    hass: HomeAssistant, mock_uss
) -> None:
    """The uPlusId is a model identifier, not a secret, and it is what a bug report about an
    undecoded model needs -- so it is an entity, enabled, unlike the localKey, which is none."""
    from haismart_hrdp.udiscovery import DeviceInfo

    uplus = "2008610800820324021200118012560000000000000000000000000000000040"
    mock_uss.cloud.return_value = DeviceInfo(
        device_id="A1B2C3D4E5F6", host="192.168.1.50", uplus_id=uplus, cloud_state=1000
    )
    await _setup(hass)

    state = hass.states.get("sensor.downstairs_ac_model_id")
    assert state is not None                      # enabled by default
    # the state is shortened so a 64-character identifier does not run past the edge of the UI;
    # the exact value stays on the attribute, which is what a report should quote
    assert state.state == "2008610800820324\u20260040"
    assert state.attributes[CONF_UPLUS_ID] == uplus
    assert state.attributes["product_code"] == "AAC1UKZ01"
    assert hass.states.get("sensor.downstairs_ac_local_key") is None


async def test_model_id_sensor_is_unknown_when_never_learned(
    hass: HomeAssistant, mock_uss
) -> None:
    """A manual entry whose AC doesn't answer the discovery query has no model ID — that must read
    unknown, not an empty string that looks like a real value."""
    mock_uss.cloud.return_value = None
    await _setup(hass)

    assert hass.states.get("sensor.downstairs_ac_model_id").state == "unknown"


async def test_cloud_sensor_labels_the_raw_code(hass: HomeAssistant, mock_uss, freezer) -> None:
    """`raw_state=1010` means nothing to a user; the label says which half of an outage they are
    looking at — still ramping down, or settled."""
    from haismart_hrdp.udiscovery import DeviceInfo

    mock_uss.cloud.return_value = DeviceInfo(
        device_id="A1B2C3D4E5F6", host="192.168.1.50", cloud_state=1010
    )
    await _setup(hass)

    state = hass.states.get(CLOUD)
    assert state.state == "off"
    assert state.attributes["raw_state"] == 1010
    assert state.attributes["state_name"] == "retrying"


async def test_fault_sensor_names_the_active_faults(hass: HomeAssistant, mock_uss) -> None:
    """A fault frame arrives with every status push, so the problem sensor costs no extra request.

    Naming the faults matters: "problem: on" tells an owner nothing, while the service code is what
    they quote to an engineer.
    """
    from haismart_hrdp import build_epp_frame

    def alarm_frame(flags: bytes) -> bytes:
        return b"\x00\x00\x27\x15" + bytes(76) + build_epp_frame(0x04, b"\x0f\x5a", flags)

    # position 20 = E1, indoor temperature sensor: low bit of the last byte is position 0, so
    # position 20 is bit 4 of the third byte from the end
    mock_uss.read.return_value = [mock_uss.frame, alarm_frame(bytes(5) + b"\x10" + bytes(2))]
    entry = await _setup(hass)

    fault = hass.states.get("binary_sensor.downstairs_ac_fault")
    assert fault is not None and fault.state == "on"
    assert fault.attributes["faults"] == ["E1 - Indoor temperature sensor failure"]
    assert fault.attributes["fault_codes"] == [20]
    assert entry.runtime_data.data["alarm_count"] == 1


async def test_fault_sensor_reads_clear_when_the_bitmap_is_empty(
    hass: HomeAssistant, mock_uss
) -> None:
    """An all-clear frame is a real answer -- distinct from never having seen one."""
    from haismart_hrdp import build_epp_frame

    mock_uss.read.return_value = [
        mock_uss.frame,
        b"\x00\x00\x27\x15" + bytes(76) + build_epp_frame(0x04, b"\x0f\x5a", bytes(8)),
    ]
    await _setup(hass)
    fault = hass.states.get("binary_sensor.downstairs_ac_fault")
    assert fault is not None and fault.state == "off"
    assert fault.attributes["faults"] == []


async def test_the_unit_can_veto_heat_that_its_model_advertises(
    hass: HomeAssistant, mock_uss
) -> None:
    """A model listing Heat does not make the hardware capable of it.

    The unit states its own heat capability in every status frame, and that has to win over a model
    claiming otherwise -- or the user gets a Heat button that silently does nothing. Putting Heat
    back needs the profile to be able to encode the mode as well, so capability alone is not enough.
    """
    from haismart_hrdp import STATUS_LAYOUTS

    heating_model = {"attributes": [
        {"name": "operationMode", "writable": True, "valueRange": {"type": "LIST", "dataList": [
            {"data": "1", "desc": "cool"}, {"data": "4", "desc": "heat"}]}},
        {"name": "windSpeed", "writable": True, "valueRange": {
            "type": "LIST", "dataList": [{"data": "5", "desc": "auto"}]}},
    ]}

    # the model says the unit heats; the unit says it does not
    cooling_only = bytearray(mock_uss.frame)
    cooling_only[STATUS_LAYOUTS[len(mock_uss.frame)].outdoor_temp + 1] |= 0x80
    mock_uss.read.return_value = [bytes(cooling_only)]

    await _setup_with_model(hass, heating_model)
    climate = hass.states.get("climate.downstairs_ac")
    assert "heat" not in climate.attributes["hvac_modes"], "cooling-only unit was offered Heat"


async def test_heat_is_offered_when_the_unit_and_its_model_agree(
    hass: HomeAssistant, mock_uss
) -> None:
    """The same model on a unit that does report heat capability keeps Heat."""
    heating_model = {"attributes": [
        {"name": "operationMode", "writable": True, "valueRange": {"type": "LIST", "dataList": [
            {"data": "1", "desc": "cool"}, {"data": "4", "desc": "heat"}]}},
        {"name": "windSpeed", "writable": True, "valueRange": {
            "type": "LIST", "dataList": [{"data": "5", "desc": "auto"}]}},
    ]}
    await _setup_with_model(hass, heating_model)
    climate = hass.states.get("climate.downstairs_ac")
    assert "heat" in climate.attributes["hvac_modes"]


_CO_COMMAND_MODEL = {
    "attributes": [
        {"name": "operationMode", "writable": True, "valueRange": {"type": "LIST", "dataList": [
            {"data": "1", "desc": "cool"}, {"data": "6", "desc": "fan"}]}},
        {"name": "windSpeed", "writable": True, "valueRange": {"type": "LIST", "dataList": [
            {"data": "3", "desc": "low"}, {"data": "5", "desc": "auto"}]}},
        {"name": "muteStatus", "writable": True, "valueRange": {"type": "LIST", "dataList": [
            {"data": "false"}, {"data": "true"}]}},
    ],
    "constraints": [
        {"pendingCondition": {"operator": "AND", "commands": {"operationMode": ["6"]}},
         "additionalCommands": {"commands": [
             {"name": "windSpeed", "value": "3"},
             {"name": "muteStatus", "value": "false"}]}},
    ],
}


async def test_the_model_s_co_commands_travel_with_the_change(
    hass: HomeAssistant, mock_uss
) -> None:
    """The unit drops a mode change that conflicts with the state it would leave behind.

    The model states which settings have to travel together, so sending the mode alone is what
    fails. Asserting on the frame proves the extras really reached the unit.
    """
    entry = await _setup_with_model(hass, _CO_COMMAND_MODEL)
    await entry.runtime_data.async_send_control({"operationMode": 6})

    assert _sent_field(mock_uss.send, "operationMode") == 6
    assert _sent_field(mock_uss.send, "windSpeed") == 3       # low, not the auto it was on
    assert _sent_field(mock_uss.send, "muteStatus") == 0


async def test_co_commands_never_override_an_explicit_choice(
    hass: HomeAssistant, mock_uss
) -> None:
    """A rule supplies a default; it must not overwrite what the user actually asked for."""
    entry = await _setup_with_model(hass, _CO_COMMAND_MODEL)
    await entry.runtime_data.async_send_control({"operationMode": 6, "windSpeed": 5})

    assert _sent_field(mock_uss.send, "windSpeed") == 5


# The rules a 209-byte unit is really governed by: its own family asks for the economy setting and a
# fan speed alongside dry, auto and fan-only -- and its group-set can write neither (the settable
# array stops at word 24). Rules are published per product, the write map per report layout, so this
# combination is not a mismatch to be corrected: it is normal, and every unit on the family hits it.
_UNWRITABLE_CO_COMMAND_MODEL = {
    "attributes": [
        {"name": "operationMode", "writable": True, "valueRange": {"type": "LIST", "dataList": [
            {"data": "1", "desc": "cool"}, {"data": "6", "desc": "fan"}]}},
        {"name": "muteStatus", "writable": True, "valueRange": {"type": "LIST", "dataList": [
            {"data": "false"}, {"data": "true"}]}},
    ],
    "constraints": [
        {"pendingCondition": {"operator": "OR", "commands": {"operationMode": ["6"]}},
         "additionalCommands": {"commands": [
             {"name": "generatorMode", "value": "0"},              # ecoMode: absent from ext-46
             {"name": "windDirectionHorizontal", "value": "0"},    # also absent from ext-46
             {"name": "muteStatus", "value": "false"}]}},          # this one it can write
    ],
}


async def test_a_co_command_the_family_cannot_write_does_not_fail_the_command(
    hass: HomeAssistant, mock_uss
) -> None:
    """The mode change goes through, carrying the co-commands that fit and dropping the rest.

    Handing the encoder a field its family has no room for raised, and raising took the *whole*
    group-set with it: every mode change on a 209-byte unit failed with "'ecoMode' is not a writable
    field on extended46", so the air conditioner could not be put into dry, auto or fan-only at all
    (issue #6). A co-command is an addition made on the model's behalf; failing to place one must
    cost that co-command and nothing else.
    """
    from conftest import make_extended46_frame
    from haismart_hrdp.wire_models import select_wire_model

    frame = make_extended46_frame(mode_code=1)
    mock_uss.read.return_value = [frame]
    mock_uss.send.baseline = frame
    entry = await _setup_with_model(hass, _UNWRITABLE_CO_COMMAND_MODEL)

    await entry.runtime_data.async_send_control({"operationMode": 6})

    wm = select_wire_model(len(frame), None)
    sent = mock_uss.send.last_frame[12:-1]

    def field(name: str) -> int:
        wf = wm.write_fields[name]
        off = (wf.word - 1) * 2
        return ((sent[off] << 8) | sent[off + 1]) >> wf.bit & ((1 << wf.length) - 1)

    assert field("operationMode") == 6      # what was asked for, and it reached the unit
    assert field("muteStatus") == 0         # the co-command that this family can place
    assert "ecoMode" not in wm.write_fields
    assert "windDirectionHorizontal" not in wm.write_fields


async def test_fan_only_substitutes_a_concrete_speed_on_the_209_family(
    hass: HomeAssistant, mock_uss
) -> None:
    """Selecting fan-only through the entity carries a real speed with it.

    Our own hardware silently drops fan-only combined with fan=auto, so the entity substitutes a
    concrete speed. This family could not place a fan speed at all for two releases, and the test
    then only asked that the mode change not raise. It can place one now, so the substitution is
    checked for what it is FOR -- a speed the appliance will accept -- rather than for not
    exploding.
    """
    from conftest import make_extended46_frame
    from haismart_hrdp.wire_models import select_wire_model

    frame = make_extended46_frame(mode_code=1)
    mock_uss.read.return_value = [frame]
    mock_uss.send.baseline = frame
    await _setup_with_model(hass, _UNWRITABLE_CO_COMMAND_MODEL)

    await hass.services.async_call(
        "climate", "set_hvac_mode", {"entity_id": CLIMATE, "hvac_mode": "fan_only"}, blocking=True
    )
    assert mock_uss.send.await_count == 1
    wm = select_wire_model(len(frame), None)
    sent = mock_uss.send.last_frame[12:-1]
    wf = wm.write_fields["windSpeed"]
    off = (wf.word - 1) * 2
    speed = ((sent[off] << 8) | sent[off + 1]) >> wf.bit & ((1 << wf.length) - 1)
    # The wire carries the code this family's byte map gives a speed, not the speed's own number
    # (low is 6 here, auto 0), so translate back before asking which speed was sent.
    sent_speed = {epp: std for std, epp in wf.std_to_epp.items()}[speed]
    assert sent_speed == 3                # low, and specifically not the auto the unit drops
    assert speed != wf.std_to_epp[5]


async def test_controls_the_unit_ignores_stay_readable_and_refuse_the_command(
    hass: HomeAssistant, mock_uss
) -> None:
    """A unit in fan-only discards its setpoint, boost, quiet and sleep — its own model says so.

    Offering those controls as if they worked is how an owner ends up believing a setting took
    effect. Taking the entities away is not the answer either: the settings are still perfectly
    readable, so an unavailable entity reads as a fault and leaves a gap in the history for as long
    as the mode lasts. They stay, showing the truth, and the *command* is refused with the reason
    the model gives.

    The climate entity drops the temperature control rather than the whole entity — that is the
    mechanism Home Assistant provides for exactly this, and why the thermostat looks right while
    the switches looked broken.
    """
    mock_uss.read.return_value = [make_status_frame(mode_code=6, fan_code=3)]  # fan-only
    entry = _entry(digital_model=json.dumps(locking_digital_model()))
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.runtime_data.locked_fields == {
        "targetTemperature", "silentSleepStatus", "muteStatus", "rapidMode", "ecoMode",
    }
    # readable throughout — a locked setting is a normal operating state, not a fault
    for key in ("sleep", "quiet", "strong", "health"):
        assert hass.states.get(f"switch.downstairs_ac_{key}").state not in (
            "unavailable", "unknown",
        )
    assert hass.states.get("select.downstairs_ac_eco").state not in ("unavailable", "unknown")

    # ...and the command is refused, naming the condition rather than failing blankly
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            "switch", "turn_on",
            {"entity_id": "switch.downstairs_ac_quiet"}, blocking=True,
        )
    assert "fan-only" in str(err.value) or "current state" in str(err.value)

    # a control the model does NOT lock in this mode still works
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.downstairs_ac_health"}, blocking=True,
    )

    climate = hass.states.get(CLIMATE)
    assert climate.state == "fan_only"                          # the entity itself still works
    features = ClimateEntityFeature(climate.attributes["supported_features"])
    assert ClimateEntityFeature.TARGET_TEMPERATURE not in features
    assert ClimateEntityFeature.FAN_MODE in features            # fan speed is still settable
    assert ClimateEntityFeature.TURN_ON in features
    # every preset's field is locked in this mode, so the control goes rather than standing empty
    assert ClimateEntityFeature.PRESET_MODE not in features
    assert "preset_modes" not in climate.attributes


async def test_a_fault_locks_the_settings_but_never_the_power(
    hass: HomeAssistant, mock_uss
) -> None:
    """A faulted unit ignores nearly every setting. It must still be possible to turn it off."""
    from haismart_hrdp import build_epp_frame

    alarm = b"\x00\x00\x27\x15" + bytes(76) + build_epp_frame(
        0x04, b"\x0f\x5a", bytes(7) + b"\x01"       # position 0 = the model's first real alarm
    )
    mock_uss.read.return_value = [make_status_frame(), alarm]
    entry = _entry(digital_model=json.dumps(locking_digital_model()))
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert "windSpeed" in entry.runtime_data.locked_fields
    features = ClimateEntityFeature(hass.states.get(CLIMATE).attributes["supported_features"])
    assert ClimateEntityFeature.FAN_MODE not in features
    assert ClimateEntityFeature.TARGET_TEMPERATURE not in features
    assert ClimateEntityFeature.TURN_OFF in features and ClimateEntityFeature.TURN_ON in features
    # and the mode picker stays, because it is the way back
    assert hass.states.get(CLIMATE).attributes["hvac_modes"]


async def test_an_off_unit_keeps_its_controls(hass: HomeAssistant, mock_uss) -> None:
    """The model marks nearly everything unwritable while a unit is off, and that rule is not
    honoured on purpose: it also marks the MODE unwritable, which is exactly what this integration
    writes to turn a unit on — and hardware accepts it. Honouring it would hide the controls someone
    reaches for while setting up an air conditioner that is off."""
    mock_uss.read.return_value = [make_status_frame(power=False)]
    entry = _entry(digital_model=json.dumps(locking_digital_model()))
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.runtime_data.locked_fields == frozenset()
    climate = hass.states.get(CLIMATE)
    assert climate.state == "off"
    features = ClimateEntityFeature(climate.attributes["supported_features"])
    assert ClimateEntityFeature.TARGET_TEMPERATURE in features
    assert hass.states.get("switch.downstairs_ac_health").state != "unavailable"


async def test_locking_is_a_no_op_without_a_model(hass: HomeAssistant, mock_uss) -> None:
    """The manual onboarding path stores no model, so nothing states these rules — every control
    stays as it was rather than guessing which ones a unit ignores."""
    mock_uss.read.return_value = [make_status_frame(mode_code=6, fan_code=3)]
    entry = await _setup(hass)

    assert entry.runtime_data.locked_fields == frozenset()
    assert hass.states.get("switch.downstairs_ac_quiet").state != "unavailable"


async def test_sleep_does_not_strand_the_preset_control(hass: HomeAssistant, mock_uss) -> None:
    """Sleep locks boost, so the Strong SWITCH refuses — but Boost must stay selectable as a
    preset, because a preset write clears sleep in the very same command. Filtering it out there
    would leave a unit stuck in whichever preset it was last given."""
    frame = make_status_frame()
    frame = bytes(frame[:97] + bytes([frame[97] | 0x20]) + frame[98:])   # sleep bit on
    mock_uss.read.return_value = [frame]
    mock_uss.send.baseline = frame
    entry = _entry(digital_model=json.dumps(locking_digital_model()))
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert "rapidMode" in entry.runtime_data.locked_fields
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": "switch.downstairs_ac_strong"}, blocking=True,
        )

    climate = hass.states.get(CLIMATE)
    assert climate.attributes["preset_mode"] == "sleep"
    assert "boost" in climate.attributes["preset_modes"]
    await hass.services.async_call(
        "climate", "set_preset_mode", {"entity_id": CLIMATE, "preset_mode": "boost"}, blocking=True
    )
    assert _sent_field(mock_uss.send, "rapidMode") == 1
    assert _sent_field(mock_uss.send, "silentSleepStatus") == 0    # cleared in the same write


async def test_recorded_rules_reach_a_unit_whose_model_arrived_without_them(
    hass: HomeAssistant, mock_uss
) -> None:
    """End to end: the model a real unit hands out has no rules in it, so without filling them in
    nothing is ever locked. With them, fan-only stops offering the settings it discards."""
    from custom_components.haismart.const import CONF_UPLUS_ID

    model = heat_capable_digital_model()          # attributes only, exactly as a unit hands it out
    assert "modifiers" not in model
    mock_uss.read.return_value = [make_status_frame(mode_code=6, fan_code=3)]
    entry = _entry(digital_model=json.dumps(model), **{
        CONF_UPLUS_ID: "2008610800820324021200118012560000000000000000000000000000000040",
    })
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert "targetTemperature" in entry.runtime_data.locked_fields
    # and the lock reaches the entities: quiet is locked in fan-only, so the command is refused
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": "switch.downstairs_ac_quiet"}, blocking=True,
        )


async def test_setting_up_a_credentialed_entry_makes_no_real_request(
    hass: HomeAssistant, mock_uss, refused_cloud_requests
) -> None:
    """Setting an entry up starts the model-rules top-up in the background, and an entry carrying
    credentials makes that a live cloud call.

    That task can outlive the test body and run during teardown, which is how this suite came to
    resolve and dial a real host intermittently. The transport is refused for every test now; this
    asserts the path really is exercised on setup and really is intercepted, so the guard cannot
    quietly stop covering the thing it was added for.
    """
    # A stored model with no rules in it plus credentials is what makes the top-up due, which is
    # the shape the flaking test had.
    entry = _entry(
        digital_model=json.dumps(heat_capable_digital_model()),
        refresh_token="2_RT",
        cloud_client_id="c" * 32,
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert refused_cloud_requests, "the top-up did not reach the transport at all"
    assert entry.state is ConfigEntryState.LOADED   # and a refused fetch changes nothing


async def test_recorded_rules_do_not_suppress_fetching_the_published_ones(
    hass: HomeAssistant, mock_uss
) -> None:
    """The recorded fallback must not stand in for the real thing.

    Rules for a known model are merged into the model in memory, so deciding whether to fetch on
    *that* would mean the one family we hold rules for never fetched its own — the fallback masking
    what it is a fallback for. The decision is made on what the entry stores.
    """
    from custom_components.haismart.const import CONF_UPLUS_ID

    uplus = "2008610800820324021200118012560000000000000000000000000000000040"
    entry = _entry(digital_model=json.dumps(heat_capable_digital_model()), **{
        CONF_UPLUS_ID: uplus, "refresh_token": "r", "cloud_client_id": "c" * 32,
    })
    entry.add_to_hass(hass)
    with patch("custom_components.haismart.coordinator.rules_for_product", return_value=None):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    coord = entry.runtime_data
    assert coord.digital_model["modifiers"]          # the fallback filled the in-memory model
    # ...and the fetch still considers itself due, because the ENTRY holds no rules
    called = False

    async def _fake_config(*args, **kwargs):
        nonlocal called
        called = True
        return {"modifiers": [{"trigger": {}, "actions": []}], "constraints": [{"x": 1}]}

    with patch.object(HaierCloud, "refresh_token", new=AsyncMock(return_value=SimpleNamespace(
        access_token="t"))), patch.object(
        HaierCloud, "list_devices_v2", new=AsyncMock(return_value=[SimpleNamespace(
            device_id="A1B2C3D4E5F6", model="M", uplus_id=uplus, prod_no="P", device_type="T")])
    ), patch.object(HaierCloud, "get_device_config", new=_fake_config):
        assert await coord.async_fetch_model_rules() is True
    assert called
    stored = json.loads(entry.data["digital_model"])
    assert stored["constraints"] == [{"x": 1}]       # written back to the entry


_ECO_MODEL = {"attributes": [
    {"name": "operationMode", "writable": True, "valueRange": {
        "type": "LIST", "dataList": [{"data": c} for c in ("0", "1", "2", "6")]}},
    {"name": "generatorMode", "writable": True, "valueRange": {
        "type": "LIST", "dataList": [{"data": c} for c in ("0", "1", "2", "3")]}},
]}


async def test_economy_control_needs_the_device_to_declare_it(
    hass: HomeAssistant, mock_uss
) -> None:
    """Off the classic family the economy setting is reached through the published map, where the
    upper of its two bits belongs to a neighbouring attribute. So it is offered only where the
    device's own model declares the setting -- otherwise a unit without it would have something
    else written over instead."""
    mock_uss.read.return_value = [make_extended36_frame(length=175, eco=2)]

    entry = await _setup_with_model(hass, _ECO_MODEL)
    assert entry.runtime_data.supports_eco is True
    eco = hass.states.get("select.downstairs_ac_eco")
    assert eco is not None and eco.state == "level2"

    # the same unit whose model says nothing about it gets no control at all
    entry2 = await _setup_with_model(hass, _REAL_SHAPE_MODEL)
    assert entry2.runtime_data.supports_eco is False


async def test_model_rules_fall_back_to_the_public_catalogue(
    hass: HomeAssistant, mock_uss
) -> None:
    """An entry with no cloud credentials still gets its rules.

    The account's resource service can only answer for devices the signed-in account owns, so an
    install set up by hand would never receive the conditional rules or the invisible flags -- and
    so would never get conditional availability or the optional-feature entities that depend on
    knowing a unit's real feature set. A catalogue keyed on product code needs no account, and is
    what such an entry falls back to.
    """
    import json as _json
    from unittest.mock import AsyncMock, patch

    from custom_components.haismart.const import CONF_DIGITAL_MODEL

    shadow = {"attributes": [{"name": "operationMode"}]}
    published = {
        "attributes": [{"name": "operationMode"}, {"name": "freshAirStatus", "invisible": True}],
        "modifiers": [{"trigger": {}, "actions": []}],
        "alarms": [{"name": "F1"}],
    }
    entry = _entry(**{CONF_DIGITAL_MODEL: _json.dumps(shadow)})
    entry.add_to_hass(hass)
    # the shipped rules would satisfy the top-up during setup and leave this scenario with nothing
    # to do, so they are withheld while the entry starts: what is under test here is the fetch.
    with patch("custom_components.haismart.coordinator.rules_for_product", return_value=None):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    with patch(
        "custom_components.haismart.coordinator.get_public_device_config",
        new=AsyncMock(return_value=published),
    ) as fetch:
        assert await entry.runtime_data.async_fetch_model_rules() is True

    # asked the catalogue for THIS entry's product code, with no token of any kind
    assert fetch.await_args.args[0] == "AAC1UKZ01"
    merged = _json.loads(entry.data[CONF_DIGITAL_MODEL])
    assert merged["modifiers"] and merged["alarms"]
    # the invisible set is recorded, which is what the optional-feature entities gate on
    assert merged["invisible_attributes"] == ["freshAirStatus"]


async def test_model_rules_refuse_to_guess_a_product_code(
    hass: HomeAssistant, mock_uss
) -> None:
    """A product code the entry never learned must not be used to look rules up.

    `product_code` falls back to a built-in default, and a default reads exactly like a device
    genuinely carrying that code. Fetching on one would hand this device another model's rulebook --
    the wrong entities unavailable, the wrong faults named -- which is worse than having none.
    """
    import json as _json
    from unittest.mock import AsyncMock, patch

    from custom_components.haismart.const import CONF_DIGITAL_MODEL, CONF_PRODUCT_CODE

    entry = _entry(**{CONF_DIGITAL_MODEL: _json.dumps({"attributes": [{"name": "operationMode"}]})})
    entry.add_to_hass(hass)
    # an entry that never stored one at all
    hass.config_entries.async_update_entry(
        entry, data={k: v for k, v in entry.data.items() if k != CONF_PRODUCT_CODE}
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    with patch(
        "custom_components.haismart.coordinator.get_public_device_config", new=AsyncMock()
    ) as fetch:
        assert await entry.runtime_data.async_fetch_model_rules() is False
    assert fetch.await_count == 0


async def test_diagnostics_say_which_device_a_report_came_from(
    hass: HomeAssistant, mock_uss
) -> None:
    """A report is only useful for adding a model if it identifies its device -- and says when the
    product code is a built-in default rather than one the device actually carries."""
    from custom_components.haismart.const import CONF_PRODUCT_CODE
    from custom_components.haismart.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    entry = await _setup(hass)
    diag = await async_get_config_entry_diagnostics(hass, entry)
    ident = diag["device_identity"]
    assert ident["product_code"] == "AAC1UKZ01"
    assert ident["product_code_is_fallback"] is False

    # an entry that never learned one reports the default, and says so
    entry2 = _entry(unique_id="B1B2C3D4E5F6")
    entry2.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry2, data={k: v for k, v in entry2.data.items() if k != CONF_PRODUCT_CODE}
    )
    await hass.config_entries.async_setup(entry2.entry_id)
    await hass.async_block_till_done()
    ident2 = (await async_get_config_entry_diagnostics(hass, entry2))["device_identity"]
    assert ident2["product_code_is_fallback"] is True


async def test_model_rules_stop_after_a_catalogue_top_up(
    hass: HomeAssistant, mock_uss
) -> None:
    """A model topped up from the open catalogue must not be re-fetched on every startup.

    The catalogue carries a device's feature set but not its conditional rules, so a check that
    required both would never be satisfied for such an entry and would go back to the network on
    every single restart, forever. The signal that a top-up happened is the recorded invisible set,
    which is present even when it is empty.
    """
    import json as _json
    from unittest.mock import AsyncMock, patch

    from custom_components.haismart.const import CONF_DIGITAL_MODEL

    topped_up = {
        "attributes": [{"name": "operationMode"}],
        "alarms": [{"name": "F1"}],
        "invisible_attributes": [],   # recorded, empty -- the "we know the feature set" signal
    }
    entry = _entry(**{CONF_DIGITAL_MODEL: _json.dumps(topped_up)})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    with patch(
        "custom_components.haismart.coordinator.get_public_device_config", new=AsyncMock()
    ) as fetch:
        assert await entry.runtime_data.async_fetch_model_rules() is False
    assert fetch.await_count == 0, "re-fetched a model that was already topped up"


async def test_shipped_rules_answer_when_the_catalogue_is_unreachable(
    hass: HomeAssistant, mock_uss
) -> None:
    """With no internet at all, the rules still arrive -- they travel with the integration.

    This is the configuration the integration exists for: a unit firewalled off the cloud, on a
    network that may have no route out either. Everything else works offline once the key is stored,
    and until now the rule layer was the exception -- locks, fault names and co-commands all quietly
    absent because the only source was a fetch. The shipped bundle is consulted last, so a reachable
    catalogue still wins and stays authoritative.

    The top-up runs during setup, so the failure has to be in place before it, not after.
    """
    import json as _json
    from unittest.mock import AsyncMock, patch

    from custom_components.haismart.const import CONF_DIGITAL_MODEL

    entry = _entry(**{CONF_DIGITAL_MODEL: _json.dumps({"attributes": [{"name": "operationMode"}]})})
    entry.add_to_hass(hass)
    with patch(
        "custom_components.haismart.coordinator.get_public_device_config",
        new=AsyncMock(side_effect=OSError("no route to host")),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    merged = _json.loads(entry.data[CONF_DIGITAL_MODEL])
    # the real published figures for this model, not a placeholder
    assert len(merged["modifiers"]) == 6
    assert len(merged["constraints"]) == 10
    assert len(merged["alarms"]) == 52
    # and the flag only the published model carries, which the optional features gate on
    assert merged["invisible_attributes"]


async def test_shipped_rules_are_not_reached_when_the_catalogue_answers(
    hass: HomeAssistant, mock_uss
) -> None:
    """A reachable catalogue wins: the bundle is a snapshot and the service is current."""
    import json as _json
    from unittest.mock import AsyncMock, patch

    from custom_components.haismart.const import CONF_DIGITAL_MODEL

    entry = _entry(**{CONF_DIGITAL_MODEL: _json.dumps({"attributes": [{"name": "operationMode"}]})})
    entry.add_to_hass(hass)
    live = {"attributes": [{"name": "operationMode"}], "alarms": [{"name": "F1"}], "modifiers": []}
    with patch(
        "custom_components.haismart.coordinator.get_public_device_config",
        new=AsyncMock(return_value=live),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    merged = _json.loads(entry.data[CONF_DIGITAL_MODEL])
    assert [a["name"] for a in merged["alarms"]] == ["F1"]   # the live answer, not the 52 shipped


async def test_a_silent_unit_is_asked_the_other_published_way_first(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """Before giving up on telemetry, the query is re-sent under the other published frame type.

    Two generations of the same product line publish this command differently, and on the wire a
    unit of the second generation looks exactly like a unit that has none: it simply says nothing.
    Concluding "no telemetry" from silence to one form would take the power and compressor sensors
    away from a unit that would have answered the other.
    """
    from custom_components.haismart.coordinator import EXTENDED_STATUS_FRAME_TYPES

    mock_uss.read.return_value = [make_status_frame()]        # never answers the extended query
    entry = await _setup(hass)
    coordinator = entry.runtime_data

    def forms_asked():
        return [
            call.kwargs["extra_request"][9]
            for call in mock_uss.read.await_args_list
            if call.kwargs.get("extra_request")
        ]

    assert set(forms_asked()) == {EXTENDED_STATUS_FRAME_TYPES[0]}

    for _ in range(EXTENDED_MISSES):
        await _tick(hass, freezer)

    assert coordinator.supports_extended is None             # not written off yet
    assert EXTENDED_STATUS_FRAME_TYPES[1] in forms_asked()   # the other form was tried


async def test_the_two_published_copies_are_combined_not_chosen_between(
    hass: HomeAssistant, mock_uss
) -> None:
    """Neither publication of a model is a superset of the other, so take the union of them.

    A device's own account returns the group command and the command pseudo-attributes; the open
    catalogue returns `invalid_reasons` -- the sentences explaining why a control is unavailable --
    which the account copy leaves null. Preferring one wholesale loses whatever only the other has,
    and for a signed-in install that meant controls greying out correctly with nothing to say why.

    Filling gaps only: anything the fetched copy actually answers must stand, because it is current
    where the shipped one is a snapshot.
    """
    from custom_components.haismart.coordinator import _fill_gaps

    fetched = {
        "attributes": [{"name": "operationMode"}],
        "modifiers": [{"a": 1}],
        "invalid_reasons": None,          # the account copy leaves this out
        "groupCommands": [{"name": "grSetDAC"}],
    }
    bundled = {
        "attributes": [{"name": "stale"}],
        "modifiers": [{"b": 2}],          # older; must NOT win
        "invalid_reasons": {"50001": "not available while the unit reports a fault"},
        "alarms": [{"name": "E1"}],       # absent upstream entirely
    }

    merged = _fill_gaps(fetched, bundled)
    assert merged["attributes"] == fetched["attributes"], "current data must not be overridden"
    assert merged["modifiers"] == fetched["modifiers"], "current data must not be overridden"
    assert merged["groupCommands"] == fetched["groupCommands"]
    assert merged["invalid_reasons"] == bundled["invalid_reasons"], "the gap must be filled"
    assert merged["alarms"] == bundled["alarms"], "a section absent upstream must be filled"

    # and with nothing shipped for this product, the fetched copy passes through untouched
    assert _fill_gaps(fetched, None) == fetched


async def test_identity_missing_from_an_older_entry_is_learned_not_asked_for(
    hass: HomeAssistant, mock_uss
) -> None:
    """An entry can be told what its own account already knows, instead of being re-added.

    Entries added through an account before the product code and device type were kept do not store
    them. The credentials are still there, and the device list has always carried both, so the gap
    closes on the next start with nothing asked of anyone.
    """
    from unittest.mock import AsyncMock, patch

    from haismart_extractor.cloud import CloudDevice

    from custom_components.haismart.const import (
        CONF_CLOUD_CLIENT_ID,
        CONF_REFRESH_TOKEN,
    )

    entry = _entry(**{
        CONF_REFRESH_TOKEN: "2_RT",
        CONF_CLOUD_CLIENT_ID: "A1B2C3D4E5F6A1B2C3D4E5F6A1B2C3D4",
        CONF_PRODUCT_CODE: None,        # the older shape: neither was stored
    })
    entry.add_to_hass(hass)
    device = CloudDevice("A1B2C3D4E5F6", "Downstairs", "0201203a", "UPLUS", True,
                         prod_no="AAD180E00")
    with (
        patch("custom_components.haismart.coordinator.HaierCloud.refresh_token",
              new=AsyncMock(return_value=type("R", (), {"access_token": "2_F"})())),
        patch("custom_components.haismart.coordinator.HaierCloud.list_devices_v2",
              new=AsyncMock(return_value=[device])),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.data[CONF_PRODUCT_CODE] == "AAD180E00", "learned, not defaulted"
    assert entry.data[CONF_DEVICE_TYPE] == "0201203a"
    assert entry.data[CONF_UPLUS_ID] == "UPLUS"


async def test_identity_already_known_is_never_overwritten(
    hass: HomeAssistant, mock_uss
) -> None:
    """What is stored may have come from somewhere this lookup cannot see, so it wins."""
    from unittest.mock import AsyncMock, patch

    from haismart_extractor.cloud import CloudDevice

    from custom_components.haismart.const import (
        CONF_CLOUD_CLIENT_ID,
        CONF_REFRESH_TOKEN,
    )

    entry = _entry(**{
        CONF_REFRESH_TOKEN: "2_RT",
        CONF_CLOUD_CLIENT_ID: "A1B2C3D4E5F6A1B2C3D4E5F6A1B2C3D4",
        CONF_PRODUCT_CODE: "AAC1UKZ01",
        # the uPlusId this product code really publishes. A placeholder here made the entry
        # self-contradictory -- a stored code whose own uPlusId is not the one the appliance reports
        # is a *falsified* code, which is the one thing this lookup is now allowed to replace -- so
        # the fixture has to be a coherent appliance for the test to be about overwriting at all.
        CONF_UPLUS_ID: "2008610800820324021200118012560000000000000000000000000000000040",
        CONF_DEVICE_TYPE: "0201203a",
    })
    entry.add_to_hass(hass)
    listed = AsyncMock(return_value=[
        CloudDevice("A1B2C3D4E5F6", "x", "9999", "THEIRS", True, prod_no="WRONG")
    ])
    with (
        patch("custom_components.haismart.coordinator.HaierCloud.refresh_token",
              new=AsyncMock(return_value=type("R", (), {"access_token": "2_F"})())),
        patch("custom_components.haismart.coordinator.HaierCloud.list_devices_v2", new=listed),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.data[CONF_PRODUCT_CODE] == "AAC1UKZ01"      # not the list's "WRONG"
    assert entry.data[CONF_UPLUS_ID].startswith("20086108008203240212001180125")  # not "THEIRS"
    assert listed.await_count == 0, "nothing was missing, so nothing should have been fetched"


async def test_a_product_code_the_appliance_disowns_is_corrected_from_the_account(
    hass: HomeAssistant, mock_uss
) -> None:
    """A stored code whose own uPlusId is not this appliance's has been falsified, not bettered.

    Until v0.34 onboarding pre-filled this project's own product code, so appliances that never
    declared one were recorded as hardware they are not — and that record cannot be corrected by the
    source it came from, because there was none. It decides which controls lock and what a fault is
    called, so an owner otherwise has to delete the appliance and add it again to shift it.
    """
    from unittest.mock import AsyncMock, patch

    from haismart_extractor.cloud import CloudDevice

    from custom_components.haismart.const import CONF_CLOUD_CLIENT_ID, CONF_REFRESH_TOKEN

    theirs = "2008610800820324021200118017740000000000000000000000000000000040"
    entry = _entry(**{
        CONF_REFRESH_TOKEN: "2_RT",
        CONF_CLOUD_CLIENT_ID: "A1B2C3D4E5F6A1B2C3D4E5F6A1B2C3D4",
        CONF_PRODUCT_CODE: "AAC1UKZ01",   # this project's own, pre-filled by an old setup form
        CONF_UPLUS_ID: theirs,            # ...but the appliance reports a different family
        CONF_DEVICE_TYPE: "0201203a",
    })
    entry.add_to_hass(hass)
    listed = AsyncMock(return_value=[
        CloudDevice("A1B2C3D4E5F6", "x", "9999", theirs, True, prod_no="AAD47CZ00")
    ])
    with (
        patch("custom_components.haismart.coordinator.HaierCloud.refresh_token",
              new=AsyncMock(return_value=type("R", (), {"access_token": "2_F"})())),
        patch("custom_components.haismart.coordinator.HaierCloud.list_devices_v2", new=listed),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.data[CONF_PRODUCT_CODE] == "AAD47CZ00"
    assert entry.runtime_data.product_code == "AAD47CZ00"   # and in memory, not only on disk


async def test_a_disowned_code_is_left_alone_when_the_account_disagrees_too(
    hass: HomeAssistant, mock_uss
) -> None:
    """The list has to be answering about the same appliance for its answer to be a correction.

    What condemned the stored code was that it publishes a different uPlusId than the appliance
    reports. A reply that disagrees about the uPlusId as well is a second candidate, not a fix — so
    nothing is replaced and the warning stands.
    """
    from unittest.mock import AsyncMock, patch

    from haismart_extractor.cloud import CloudDevice

    from custom_components.haismart.const import CONF_CLOUD_CLIENT_ID, CONF_REFRESH_TOKEN

    entry = _entry(**{
        CONF_REFRESH_TOKEN: "2_RT",
        CONF_CLOUD_CLIENT_ID: "A1B2C3D4E5F6A1B2C3D4E5F6A1B2C3D4",
        CONF_PRODUCT_CODE: "AAC1UKZ01",
        CONF_UPLUS_ID: "2008610800820324021200118017740000000000000000000000000000000040",
        CONF_DEVICE_TYPE: "0201203a",
    })
    entry.add_to_hass(hass)
    listed = AsyncMock(return_value=[
        CloudDevice("A1B2C3D4E5F6", "x", "9999", "SOMETHING-ELSE", True, prod_no="AAD47CZ00")
    ])
    with (
        patch("custom_components.haismart.coordinator.HaierCloud.refresh_token",
              new=AsyncMock(return_value=type("R", (), {"access_token": "2_F"})())),
        patch("custom_components.haismart.coordinator.HaierCloud.list_devices_v2", new=listed),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.data[CONF_PRODUCT_CODE] == "AAC1UKZ01"


async def test_rules_from_a_disowned_product_code_are_not_applied(
    hass: HomeAssistant, mock_uss
) -> None:
    """A code the appliance contradicts must not supply this appliance's rulebook.

    The rules decide which controls lock, what a fault is called and which hardware a unit is
    credited with. Applying another product's was reported as fault names that did not match the
    unit (issue #6). What the whole family agrees on is correct without knowing the model, so that
    is what a disowned code falls back to.
    """
    from custom_components.haismart.const import CONF_DIGITAL_MODEL

    theirs = "2008610800820324021200118017740000000000000000000000000000000040"
    entry = _entry(**{
        CONF_PRODUCT_CODE: "AAC1UKZ01",
        CONF_UPLUS_ID: theirs,
        CONF_DIGITAL_MODEL: json.dumps({"attributes": [{"name": "operationMode"}]}),
    })
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    coord = entry.runtime_data
    assert coord.model_rules_agreement == "identity-mismatch"
    # the alarm names now come from the family the appliance says it belongs to, and its list is a
    # different length from the one the stored code publishes
    from haismart_hrdp import family_rules, rules_for_product

    assert coord.digital_model["alarms"] == family_rules(theirs)["alarms"]
    assert len(coord.digital_model["alarms"]) != len(rules_for_product("AAC1UKZ01")["alarms"])


async def test_a_product_code_the_bundle_never_heard_of_still_gets_its_family_s_rules(
    hass: HomeAssistant, mock_uss
) -> None:
    """A code absent from the catalogue is not a wrong code, and it should not cost the rules.

    The published catalogue is a snapshot of one region and appliances arrive carrying codes that
    are not in it -- the 209-byte reporter's own is one, and so is its model number. That entry was
    getting no fault names and no explanation for a greyed-out control, while the rules its family
    agrees on were sitting in the bundle unused. Its uPlusId reaches them, and the appliance
    announces that without a key.
    """
    from haismart_hrdp import family_rules, rules_for_product

    from custom_components.haismart.const import CONF_DIGITAL_MODEL

    theirs = "2008610800820324021200118017740000000000000000000000000000000040"
    # A code no bundle can know: the catalogue is a snapshot, so a product published after it was
    # taken looks exactly like this. (An earlier version of this test used a real code from another
    # region -- which the bundle now covers, the fixture's premise having been the bug.)
    unknown = "ZZNOSUCH00"
    assert rules_for_product(unknown) is None

    entry = _entry(**{
        CONF_PRODUCT_CODE: unknown,
        CONF_UPLUS_ID: theirs,
        CONF_DIGITAL_MODEL: json.dumps({"attributes": [{"name": "operationMode"}]}),
    })
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    model = entry.runtime_data.digital_model
    assert model["alarms"] == family_rules(theirs)["alarms"]
    # and no verdict is claimed about a code there is nothing to compare against
    assert entry.runtime_data.model_rules_agreement is None


async def test_an_offline_entry_on_a_still_connected_appliance_is_warned_early(
    hass: HomeAssistant, mock_uss
) -> None:
    """Two facts together are a countdown, so say so before the clock runs out.

    An appliance that can still reach the manufacturer is issued a new key several times a day. An
    entry added without an account cannot fetch the new one, so the next restart after a change
    abandons setup — the entities vanish and it reads as the integration losing its configuration,
    not as a key problem. Re-adding by hand lasts until the next change.

    Both remedies are things to do while everything still works, which is the whole reason for
    raising this before the failure rather than after it.
    """
    from homeassistant.helpers import issue_registry as ir

    from custom_components.haismart.const import ISSUE_KEY_WILL_ROTATE

    entry = _entry()                       # no account credentials
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    issues = ir.async_get(hass)
    assert issues.async_get_issue(
        DOMAIN, f"{ISSUE_KEY_WILL_ROTATE}_{entry.entry_id}"
    ), "an appliance still on the internet with no way to re-key must be flagged"


async def test_no_rotation_warning_once_either_remedy_is_in_place(
    hass: HomeAssistant, mock_uss
) -> None:
    """Blocking it freezes the key; an account lets us follow it. Either one ends this."""
    from haismart_hrdp.udiscovery import DeviceInfo
    from homeassistant.helpers import issue_registry as ir

    from custom_components.haismart.const import CONF_REFRESH_TOKEN, ISSUE_KEY_WILL_ROTATE

    # 1) blocked from the internet: the key can no longer change
    mock_uss.cloud.return_value = DeviceInfo(
        device_id="A1B2C3D4E5F6", host="192.168.1.50", cloud_state=1006
    )
    blocked = _entry()
    blocked.add_to_hass(hass)
    await hass.config_entries.async_setup(blocked.entry_id)
    await hass.async_block_till_done()
    assert not ir.async_get(hass).async_get_issue(
        DOMAIN, f"{ISSUE_KEY_WILL_ROTATE}_{blocked.entry_id}"
    ), "a blocked appliance's key is frozen, so there is nothing to warn about"

    # 2) still online, but an account is attached: rotations are fetched
    await hass.config_entries.async_unload(blocked.entry_id)
    mock_uss.cloud.return_value = DeviceInfo(
        device_id="B1B2C3D4E5F6", host="192.168.1.51", cloud_state=1000
    )
    signed_in = _entry(**{CONF_REFRESH_TOKEN: "2_RT"})
    signed_in.add_to_hass(hass)
    await hass.config_entries.async_setup(signed_in.entry_id)
    await hass.async_block_till_done()
    assert not ir.async_get(hass).async_get_issue(
        DOMAIN, f"{ISSUE_KEY_WILL_ROTATE}_{signed_in.entry_id}"
    )


async def test_a_failed_key_refresh_does_not_tell_you_to_add_an_account_you_have(
    hass: HomeAssistant, mock_uss
) -> None:
    """Two reasons a key had to be re-entered by hand, and opposite advice for each.

    Either there is no account to fetch with, or there is one and fetching failed anyway. One
    message cannot serve both: telling someone to add an account they already added reads as the
    integration being broken, and that is how a recurring key problem becomes a habit of deleting
    and re-adding the appliance instead of reporting it.
    """
    from unittest.mock import AsyncMock, patch

    from homeassistant.helpers import issue_registry as ir

    from custom_components.haismart.const import (
        CONF_REFRESH_TOKEN,
        ISSUE_KEY_REFRESH_FAILED,
        ISSUE_STALE_LOCALKEY,
    )

    async def _rotated(entry_kwargs, device_id):
        entry = _entry(**entry_kwargs)
        entry.add_to_hass(hass)
        with patch(
            "custom_components.haismart.coordinator.HaismartCoordinator"
            "._async_gateway_refresh",
            new=AsyncMock(return_value=False),          # the fetch was tried and failed
        ):
            coordinator = HaismartCoordinator(hass, entry)
            coordinator._raise_stale_localkey_issue(45, 46)
        return ir.async_get(hass), entry.entry_id

    from custom_components.haismart.coordinator import HaismartCoordinator

    # no account stored: the advice is to add one
    issues, eid = await _rotated({}, "A1B2C3D4E5F6")
    assert issues.async_get_issue(DOMAIN, f"{ISSUE_STALE_LOCALKEY}_{eid}")
    assert not issues.async_get_issue(DOMAIN, f"{ISSUE_KEY_REFRESH_FAILED}_{eid}")

    # account already stored: the advice must NOT be to add one
    issues, eid = await _rotated({CONF_REFRESH_TOKEN: "2_RT"}, "A1B2C3D4E5F6")
    assert issues.async_get_issue(DOMAIN, f"{ISSUE_KEY_REFRESH_FAILED}_{eid}")


async def test_a_slow_identity_lookup_does_not_hold_up_startup(
    hass: HomeAssistant, mock_uss
) -> None:
    """An improvement must never become a tax on every restart.

    The lookup is awaited because what it learns decides which rules are read moments later. But a
    lookup that cannot reach the network learns nothing, so the entry still needs it next time —
    without a bound, every single start would pay the full HTTP timeout for it, and the installs
    most likely to be offline are exactly the ones this integration is for.
    """
    import asyncio
    from unittest.mock import patch

    from custom_components.haismart.const import (
        CONF_CLOUD_CLIENT_ID,
        CONF_PRODUCT_CODE,
        CONF_REFRESH_TOKEN,
    )

    entry = _entry(**{
        CONF_REFRESH_TOKEN: "2_RT",
        CONF_CLOUD_CLIENT_ID: "A1B2C3D4E5F6A1B2C3D4E5F6A1B2C3D4",
        CONF_PRODUCT_CODE: None,
    })
    entry.add_to_hass(hass)

    async def _never_answers(*_a, **_k):
        await asyncio.sleep(3600)

    with patch(
        "custom_components.haismart.coordinator.HaismartCoordinator.async_topup_identity",
        new=_never_answers,
    ), patch("custom_components.haismart.IDENTITY_TOPUP_TIMEOUT", 0.05):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    # setup completed anyway, and the appliance works without what the lookup would have added
    assert entry.state is ConfigEntryState.LOADED
    assert [s for s in hass.states.async_all() if s.entity_id.startswith("climate.")], (
        "the appliance must still be usable when the lookup times out"
    )


async def test_a_command_does_not_blank_the_fault_sensor(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """Only a read cycle asks for the fault frame, so a command must not read as "unknown".

    A control session does not request it, and a command also pushes the next poll a full interval
    away — so every command blanked the problem sensor for a while. On a *problem* entity that reads
    as the check having stopped working, which is worse than briefly saying what it last saw.

    The reading is held for the same span as the telemetry, and for the same reason: past that it no
    longer speaks for the unit, and honest silence beats a stale answer.
    """
    from custom_components.haismart.const import TELEMETRY_MAX_AGE

    entry = await _setup(hass)
    coordinator = entry.runtime_data

    reading = {"alarm_codes": (), "fault": False}
    assert coordinator._held_alarms(reading) == reading      # a read cycle records it
    assert coordinator._held_alarms({}) == reading, (
        "a control session carries no alarm frame; the last reading must stand in"
    )

    freezer.tick(timedelta(seconds=TELEMETRY_MAX_AGE + 1))
    assert coordinator._held_alarms({}) == {}, "a stale fault reading must not persist"


async def test_a_command_leaves_every_sensor_reading_as_it_found_them(
    hass: HomeAssistant, mock_uss
) -> None:
    """Sending a command must not blank sensors that have nothing to do with it.

    The reply to a command is a status report and nothing else — no alarm frame — so publishing it
    unchanged dropped the fault sensor and the optional-feature sensors until the next poll, which
    the command itself had just pushed a full interval away. On a problem entity that reads as the
    check having stopped working.

    Regression guard for the whole class: whatever a poll publishes beyond the plain status, a
    command's echo has to publish too, either by re-reading it or by holding the last value.
    """
    entry = await _setup(hass)
    coordinator = entry.runtime_data

    polled = set(coordinator.data)
    await coordinator.async_send_control({"targetTemperature": 24 - 16})
    await hass.async_block_till_done()

    missing = polled - set(coordinator.data)
    assert not missing, f"a command dropped these readings: {sorted(missing)}"


async def test_diagnostics_says_whether_the_units_real_feature_set_is_known(
    hass: HomeAssistant, mock_uss
) -> None:
    """A generic model lists every attribute the product line might have and marks the ones this
    unit lacks `invisible`. That flag decides whether optional-feature entities can be offered at
    all, so a diagnostics file has to say whether it is known — and has to distinguish "known, and
    this unit lacks nothing" from "not known". Both would otherwise be an absent list.
    """
    from custom_components.haismart.diagnostics import _model_summary

    unknown = _model_summary({"attributes": [{"name": "onOffStatus"}]})
    assert unknown["feature_set_known"] is False
    assert unknown["invisible_attributes"] is None

    empty = _model_summary({"attributes": [{"name": "onOffStatus"}], "invisible_attributes": []})
    assert empty["feature_set_known"] is True
    assert empty["invisible_attributes"] == []

    known = _model_summary(
        {"attributes": [{"name": "onOffStatus"}], "invisible_attributes": ["freshAirStatus"]}
    )
    assert known["feature_set_known"] is True
    assert known["invisible_attributes"] == ["freshAirStatus"]


async def test_a_lock_rule_gains_the_reason_code_its_catalogue_twin_states() -> None:
    """Filling empty sections is not enough to explain a lock, and the reason is easy to miss.

    The sentences live in `invalid_reasons`, but the *code* choosing one lives on the rule itself.
    A signed-in install has rules, so that section is not empty, so nothing is filled — and the
    account copy states no code on any rule. The sentences arrive with nothing pointing at them,
    which is why controls greyed out correctly and could never say why.

    Rules are matched on their trigger, since that is what identifies a rule. Action lists are
    allowed to differ — they do — and nothing about them is copied, so this can never change what
    is locked.
    """
    from haismart_hrdp import lock_reasons

    from custom_components.haismart.coordinator import _fill_gaps

    fan_only = {"operator": "AND", "conditions": {"operationMode": ["6"]}}
    fetched = {
        "attributes": [{"name": "operationMode"}],
        # as a device's own account publishes them: no invalid_code anywhere
        "modifiers": [
            {"priority": 4, "trigger": fan_only,
             "actions": [{"name": "targetTemperature", "writable": False}]},
        ],
    }
    bundled = {
        "invalid_reasons": {"50009": "not available in fan-only mode"},
        "modifiers": [
            # the same rule, and it names more attributes than the account copy does
            {"priority": 4, "trigger": fan_only, "invalid_code": "50009",
             "actions": [{"name": "targetTemperature", "writable": False},
                         {"name": "generatorMode", "writable": False}]},
        ],
    }

    merged = _fill_gaps(fetched, bundled)
    rule = merged["modifiers"][0]
    assert rule["invalid_code"] == "50009"
    assert rule["actions"] == fetched["modifiers"][0]["actions"], (
        "only the code may be adopted — the actions decide what is locked"
    )

    # end to end: the lock can now say why, in the state that triggers it
    assert lock_reasons(merged, {"operationMode": "6"}) == {
        "targetTemperature": "not available in fan-only mode"
    }
    # and without the fix there is nothing to say
    assert lock_reasons(fetched, {"operationMode": "6"}) == {"targetTemperature": ""}


async def test_a_rule_that_states_its_own_reason_keeps_it() -> None:
    """Only a missing code is filled in; a rule that names one is left alone."""
    from custom_components.haismart.coordinator import _fill_gaps

    trigger = {"operator": "AND", "conditions": {"operationMode": ["6"]}}
    fetched = {"modifiers": [{"trigger": trigger, "invalid_code": "50001", "actions": []}]}
    bundled = {"modifiers": [{"trigger": trigger, "invalid_code": "50009", "actions": []}]}
    assert _fill_gaps(fetched, bundled)["modifiers"][0]["invalid_code"] == "50001"


async def test_an_unmatched_rule_is_left_without_a_reason_rather_than_given_a_wrong_one() -> None:
    """A trigger with no twin gets nothing. A wrong explanation is worse than none, and the lock
    itself does not depend on having one."""
    from custom_components.haismart.coordinator import _fill_gaps

    fetched = {"modifiers": [
        {"trigger": {"operator": "AND", "conditions": {"operationMode": ["2"]}}, "actions": []}
    ]}
    bundled = {"modifiers": [
        {"trigger": {"operator": "AND", "conditions": {"operationMode": ["6"]}},
         "invalid_code": "50009", "actions": []}
    ]}
    assert "invalid_code" not in _fill_gaps(fetched, bundled)["modifiers"][0]


async def test_diagnostics_carries_what_a_bug_report_needs_without_transcription(
    hass: HomeAssistant, mock_uss
) -> None:
    """Reporters were asked to write down the model number, the module and its firmware by hand.

    Two of the three the integration already knows, and the third it can look up. The model number
    is derivable from the stored product code via the shipped catalogue, and the module's firmware
    and SDK version arrive from the appliance's own discovery answer. They were reaching the device
    page and nothing else — and the device page is not in the file people attach to issues.
    """
    from custom_components.haismart.diagnostics import (
        _model_number,
        async_get_config_entry_diagnostics,
    )

    entry = await _setup(hass)
    coordinator = entry.runtime_data
    coordinator.firmware = "e_4.3.00 / R_6.0.01"
    coordinator.sdk_version = "2.18"

    diag = await async_get_config_entry_diagnostics(hass, entry)
    identity = diag["device_identity"]
    assert identity["module_firmware"] == "e_4.3.00 / R_6.0.01"
    assert identity["module_sdk_version"] == "2.18"
    # the readable number off the sticker, not the product code it was looked up from
    assert identity["product_code"] == "AAC1UKZ01"
    assert identity["model_number"] == "HSU-24VRRA03TF"

    # a product code the catalogue does not cover yields nothing rather than a guess
    assert _model_number("ZZZZZZZZZ") is None
    assert _model_number(None) is None


# --- a published model must be usable, not merely stored ----------------------------------------


def _catalogue_doc():
    """A published model exactly as the open catalogue spells it, trimmed to what matters here."""
    def attr(name, data_type, variants):
        return {"name": name, "dataType": data_type, "description": "d-" + name,
                "invisible": False, "readable": True, "writable": True, "writeType": "G",
                "standardType": "1", "variants": variants}
    return {"property": [
        attr("operationMode", "enum", {"enumList": [
            {"stdValue": "0", "description": "auto"}, {"stdValue": "1", "description": "cool"},
            {"stdValue": "2", "description": "dry"}, {"stdValue": "6", "description": "fan"}]}),
        attr("windSpeed", "enum", {"enumList": [
            {"stdValue": "1", "description": "high"}, {"stdValue": "2", "description": "mid"},
            {"stdValue": "3", "description": "low"}, {"stdValue": "5", "description": "auto"}]}),
        attr("targetTemperature", "double",
             {"doubleStep": {"minValue": 16, "maxValue": 30, "step": 1, "unit": "C"}}),
        attr("onOffStatus", "bool", {"boolList": [
            {"stdValue": "false", "description": "off"},
            {"stdValue": "true", "description": "on"}]}),
    ]}


def test_a_catalogue_model_builds_a_profile_and_bounds_a_write() -> None:
    """The offline install's whole point: its published model has to actually drive the entities.

    Before the catalogue's attribute spelling was adapted, this raised and the coordinator fell back
    to a hardcoded per-product profile -- fine for a product that has one, and a generic guess for
    any appliance that does not. The assertions are on the *contents*: the modes and speeds the
    model declared, and bounds that genuinely refuse a value outside them.
    """
    from haismart_extractor.cloud import normalize_public_config
    from haismart_hrdp.profiles import profile_from_device_config, validate_write

    cfg = normalize_public_config(_catalogue_doc())
    profile = profile_from_device_config(cfg)

    assert set(profile.mode_values.values()) >= {"cool", "dry", "fan_only"}
    assert set(profile.fan_values.values()) >= {"high", "medium", "low", "auto"}
    # keyed by the numeric STD codes the decoder actually emits, not by words
    assert profile.mode_values["1"] == "cool" and profile.fan_values["3"] == "low"
    # ...and the flag that separates a real profile from the generic STD fallback. This is the
    # crux: the fallback lists every code the protocol defines so decoding always works, and must
    # never be read as a capability list. An offline install used to get exactly that.
    assert profile.modes_authoritative

    assert validate_write(cfg, "targetTemperature", 24)[0]
    assert not validate_write(cfg, "targetTemperature", 44)[0]
    assert validate_write(cfg, "operationMode", 1)[0]
    assert not validate_write(cfg, "operationMode", 9)[0]
    assert validate_write(cfg, "onOffStatus", "true")[0]


def test_an_unbounded_attribute_is_refused_rather_than_waved_through() -> None:
    """An attribute whose range could not be read must cost a control, never gain a free one."""
    from haismart_extractor.cloud import normalize_public_config
    from haismart_hrdp.profiles import validate_write

    doc = _catalogue_doc()
    doc["property"].append({"name": "mystery", "dataType": "enum", "description": "?",
                            "invisible": False, "readable": True, "writable": True,
                            "variants": {"unknownKind": [{"stdValue": "1"}]}})
    cfg = normalize_public_config(doc)
    ok, why = validate_write(cfg, "mystery", "1")
    assert not ok and "unsupported valueRange" in why


def test_the_two_published_serialisations_agree_attribute_for_attribute() -> None:
    """The same model from the account and from the catalogue must reach consumers identically.

    This is the property the adapter exists to provide, so it is asserted directly rather than
    inferred from the pieces: adapt the catalogue spelling and compare against the account
    spelling of the same attributes, key for key.
    """
    from haismart_extractor.cloud import normalize_public_config

    account = {
        "name": "operationMode", "desc": "d-operationMode", "invisible": False,
        "readable": True, "writable": True, "operationType": "G", "standardType": "1",
        "dataType": "enum",
        "valueRange": {"type": "LIST", "dataList": [
            {"data": "0", "desc": "auto"}, {"data": "1", "desc": "cool"},
            {"data": "2", "desc": "dry"}, {"data": "6", "desc": "fan"}]},
    }
    adapted = normalize_public_config(_catalogue_doc())["attributes"][0]
    assert adapted == account


def test_the_published_model_states_which_features_a_unit_actually_has() -> None:
    """A generic model over-declares; the published one says what this unit is missing.

    The optional-feature entities refuse to appear unless that set is known, because guessing
    produces sensors for hardware that is not fitted -- so an offline install that stored the flags
    but never collected them got no such entities at all. On the reference product's published
    model 25 of 39 attributes are invisible, leaving the same 14 an account yields.
    """
    from haismart_hrdp import invisible_attributes

    model = {"attributes": [
        {"name": "onOffStatus", "invisible": False},
        {"name": "freshAirStatus", "invisible": True},
        {"name": "humidificationStatus", "invisible": True},
        {"name": "echoStatus", "invisible": False},
    ]}
    assert invisible_attributes(model) == frozenset({"freshAirStatus", "humidificationStatus"})
    # and the presence of the key is itself the signal, so an all-visible model records an EMPTY
    # list rather than nothing -- "we checked" and "we do not know" must stay distinguishable
    assert sorted(invisible_attributes({"attributes": [{"name": "a", "invisible": False}]})) == []


async def test_diagnostics_say_whether_the_telemetry_query_is_answered(
    hass: HomeAssistant, mock_uss
) -> None:
    """`last_raw_extended: null` has two causes that read identically, and only one is a bug.

    An appliance that does not carry the compressor and power sensors reports nothing, and so does
    one we asked three times and gave up on. Both leave those entities empty, and neither can be
    told from the other by looking at the bytes -- the point being that there are none. So the
    answer has to be stated outright, and a report of "the power sensors are empty" was
    unanswerable without it.
    """
    from custom_components.haismart.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    entry = await _setup(hass)
    diag = await async_get_config_entry_diagnostics(hass, entry)
    ext = diag["extended_status"]

    assert set(ext) == {
        "supported", "consecutive_misses", "misses_before_giving_up",
        "query_form", "query_forms_available",
    }
    # tri-state, and the third state is the one that matters: not yet known is not "no"
    assert ext["supported"] in (True, False, None)
    assert ext["misses_before_giving_up"] >= 1
    assert ext["query_forms_available"] >= 1
    assert 0 <= ext["consecutive_misses"] <= ext["misses_before_giving_up"]

    coordinator = entry.runtime_data
    coordinator.supports_extended = False
    coordinator._extended_misses = 3
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["extended_status"]["supported"] is False
    assert diag["extended_status"]["consecutive_misses"] == 3


async def test_a_rotated_key_re_keys_and_retries_instead_of_blaming_the_setting(
    hass: HomeAssistant, mock_uss
) -> None:
    """The one failure this integration can fix by itself, so it should — silently and once.

    The appliance states its key version in the handshake and encrypts everything after with it. A
    rotation used to be discovered a step later, as noise, and reported as "does not accept that
    setting" for a command the appliance never received.
    """
    from unittest.mock import AsyncMock, patch

    from haismart_hrdp import LocalKeyRotated

    entry = await _setup(hass)
    coordinator = entry.runtime_data
    calls = []

    async def send(*a, **kw):
        calls.append(kw.get("expect_localkey_version"))
        if len(calls) == 1:
            raise LocalKeyRotated(99, 4)
        return [b""]

    with patch("custom_components.haismart.coordinator.async_send_op", new=AsyncMock(
        side_effect=send)), patch.object(
            type(coordinator), "_async_gateway_refresh", new=AsyncMock(return_value=True)):
        await coordinator.async_send_control({"onOffStatus": 1})

    assert len(calls) == 2, "it must re-key and try again, exactly once"
    assert calls[0] is not None, "the held version has to be handed over, or nothing can detect it"


async def test_a_rotation_with_no_way_to_re_key_says_so_and_raises_the_repair(
    hass: HomeAssistant, mock_uss
) -> None:
    """No account, no self-heal — so it must name the key, not the setting, and offer the repair."""
    from unittest.mock import AsyncMock, patch

    from haismart_hrdp import LocalKeyRotated
    from homeassistant.exceptions import HomeAssistantError

    entry = await _setup(hass)
    coordinator = entry.runtime_data

    with patch("custom_components.haismart.coordinator.async_send_op", new=AsyncMock(
        side_effect=LocalKeyRotated(99, 4))), patch.object(
            type(coordinator), "_async_gateway_refresh", new=AsyncMock(return_value=False)):
        with pytest.raises(HomeAssistantError) as caught:
            await coordinator.async_send_control({"onOffStatus": 1})

    # "could not send", never "does not accept that setting"
    assert caught.value.translation_key == "control_failed"
    assert "rotated" in str(caught.value.translation_placeholders["error"])


async def test_diagnostics_capture_the_handshake_reply_without_decrypting_it(
    hass: HomeAssistant, mock_uss
) -> None:
    """The one frame nobody can ever supply is the one that decides whether a command can be sent.

    When it will not decrypt there is nothing to inspect, because the failure *is* the decryption —
    so the file has to carry it. Key-free, so it works precisely when the key does not.
    """
    from unittest.mock import patch

    from custom_components.haismart.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    entry = await _setup(hass)
    with patch("custom_components.haismart.diagnostics.probe_handshake_reply",
               return_value=(46, 0, bytes(range(53)))):
        diag = await async_get_config_entry_diagnostics(hass, entry)

    hs = diag["handshake_reply"]
    assert hs["localkey_version"] == 46
    assert hs["payload_len"] == 53
    assert hs["flag"] == 0          # every appliance reports 0 here, body encrypted regardless
    assert hs["head"].startswith("000102")
    # the two versions sit side by side, which is the comparison the file exists to allow
    assert diag["localkey_version_reported"] == 46
    assert "localkey_version" in diag


async def test_diagnostics_survive_an_appliance_that_will_not_answer(
    hass: HomeAssistant, mock_uss
) -> None:
    """A file taken because something is wrong must download even when everything is wrong."""
    from unittest.mock import patch

    from custom_components.haismart.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    entry = await _setup(hass)
    with patch("custom_components.haismart.diagnostics.probe_handshake_reply",
               side_effect=OSError("no route to host")):
        diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["handshake_reply"] is None
    assert diag["localkey_version_reported"] is None


async def test_a_rotation_is_recognised_on_the_read_too_not_only_on_a_command(
    hass: HomeAssistant, mock_uss
) -> None:
    """The appliance states its key version in the handshake. Both paths must act on it.

    Control has always passed the held version down, so a rotation surfaces as a rotation. The poll
    did not, so the same event presented as "nothing decoded" -- two more wasted cycles and then a
    third connection to ask a question the handshake had already answered. Appliances left on the
    cloud re-key roughly hourly; the ones here are firewalled and never do, so this is a path that
    testing against our own hardware cannot reach.
    """
    from haismart_hrdp import LocalKeyRotated

    entry = _entry(**{CONF_LOCALKEY_VERSION: 46})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data

    seen: list[int | None] = []
    outcomes = [LocalKeyRotated(device_version=47, held_version=46), [make_status_frame()]]

    async def read(*_a, expect_localkey_version=None, **_kw):
        seen.append(expect_localkey_version)
        got = outcomes.pop(0) if outcomes else [make_status_frame()]
        if isinstance(got, Exception):
            raise got
        return got

    async def refresh():
        coordinator.localkey_version = 47
        refresh.called = True
        return True

    refresh.called = False
    mock_uss.read.side_effect = read
    with (
        patch.object(coordinator, "_async_gateway_refresh", refresh),
        patch.object(coordinator, "_check_localkey_rotation", new=AsyncMock()) as probe,
    ):
        await coordinator.async_refresh()

    assert coordinator.last_update_success, "the cycle must recover, not report an unreachable unit"
    assert refresh.called, "the key must be re-fetched from the appliance's own statement"
    assert probe.await_count == 0, "no extra connection: the handshake already gave the version"
    assert seen[0] == 46, "the held version has to be handed down or nothing can notice"


#: The uPlusId the 209-byte reporter's appliance announces for itself.
EXT46_UPLUS_ID = "2008610800820324021200118017740000000000000000000000000000000040"


async def test_a_family_offers_the_swing_axis_it_can_move(
    hass: HomeAssistant, mock_uss
) -> None:
    """⚠️ A regression, and the shape of it matters more than the fix.

    A live 209-byte unit answered every swing press with "'windDirectionVertical' is not a writable
    field on extended46", so both the swing and the fan controls were withdrawn from it. Then its
    owner reported the loss (issue #6): the appliance moves its vane and its fan perfectly well,
    and now so do we -- both fields are placed, and both read back.

    What is asserted here is the part that was wrong independently of that. The gate dropped the
    swing control when EITHER axis was unplaceable, where `supported_features` had always dropped
    it only when NEITHER could move. This family has exactly one axis, so it lost a control it
    could work. ⓘ Since each axis now has its OWN control, the question does not arise the same
    way: this family gets the up-down control and is simply never offered the left-right one.

    ⚠️ Then the SAME family lost the SAME two controls a second time (v0.48.0, the same issue #6
    unit), and this test did not notice -- because its fixture carried no uPlusId, and the second
    withdrawal was keyed on exactly that: the bit-reuse gate refused `windSpeed` and
    `windDirectionVertical` by NAME for the twin-tower family, blind to this family's own map
    having moved both fields clear of the reused tower slots. The entry now announces the
    reporter's real uPlusId, so this test exercises the gate the way the appliance does.
    """
    from conftest import make_extended46_frame
    from homeassistant.components.climate import ClimateEntityFeature

    frame = make_extended46_frame(mode_code=1)
    mock_uss.read.return_value = [frame]
    mock_uss.send.baseline = frame
    await _setup_with_model(
        hass, _UNWRITABLE_CO_COMMAND_MODEL, **{CONF_UPLUS_ID: EXT46_UPLUS_ID}
    )

    state = hass.states.get(CLIMATE)
    features = ClimateEntityFeature(state.attributes["supported_features"])
    assert features & ClimateEntityFeature.SWING_MODE
    assert features & ClimateEntityFeature.FAN_MODE
    assert state.attributes["fan_modes"]
    # ...but only the axis it can place: no "both" and no "horizontal", since nothing in this
    # family's report reads that vane back.
    assert state.attributes["swing_modes"] == ["off", "on"]
    # ...and it is simply not offered the axis it cannot place, rather than losing both controls
    # or being handed one for a field the encoder would raise on.
    assert not features & ClimateEntityFeature.SWING_HORIZONTAL_MODE
    assert "swing_horizontal_modes" not in state.attributes

    # And the command sends only that axis -- handing the encoder the other one would raise and
    # take the whole group-set with it, which is the failure this family was already bitten by.
    await hass.services.async_call(
        "climate", "set_swing_mode", {"entity_id": CLIMATE, "swing_mode": "on"}, blocking=True
    )
    assert mock_uss.send.await_count == 1


async def test_a_family_that_can_move_neither_vane_does_not_offer_a_swing_control(
    hass: HomeAssistant, mock_uss
) -> None:
    """The gate still exists, and no shipped family reaches it -- so it is reached on purpose.

    A control whose field the family cannot place could only ever raise. Every registered family
    now places at least the up-down vane, which is exactly when a guard quietly stops being
    exercised and then stops working.
    """
    from homeassistant.components.climate import ClimateEntityFeature

    from custom_components.haismart.coordinator import HaismartCoordinator

    real = HaismartCoordinator.supports_field
    with patch.object(
        HaismartCoordinator,
        "supports_field",
        lambda self, name: False if name.startswith("windDirection") else real(self, name),
    ):
        await _setup(hass)
        features = ClimateEntityFeature(
            hass.states.get(CLIMATE).attributes["supported_features"]
        )
    assert not features & ClimateEntityFeature.SWING_MODE
    # what it CAN write is still offered, so this is a gate and not a retreat
    assert features & ClimateEntityFeature.TARGET_TEMPERATURE
    assert features & ClimateEntityFeature.FAN_MODE


async def test_the_classic_family_keeps_both_controls(hass: HomeAssistant, mock_uss) -> None:
    """The same gate, on a family that places every field: nothing is taken away."""
    from homeassistant.components.climate import ClimateEntityFeature

    await _setup(hass)
    features = ClimateEntityFeature(
        hass.states.get(CLIMATE).attributes["supported_features"]
    )
    assert features & ClimateEntityFeature.SWING_MODE
    assert features & ClimateEntityFeature.FAN_MODE


async def test_a_short_frame_never_becomes_the_control_baseline(
    hass: HomeAssistant, mock_uss
) -> None:
    """A frame too short to be a status report must not be cached as one.

    This is what broke control on the 209-byte unit that reported the swing error: the appliance
    names its own family, a uPlusId match beats the length, and so a 93-byte frame was claimed by
    extended-46, read nothing, and came back as a successful decode carrying only its layout
    markers. Any truthy decode is taken here as the full status report, so it replaced the cached
    blob -- and the next command seeded its group-set from 93 bytes and failed with "report too
    short (93) for extended46 baseline" until a later poll happened to overwrite the cache.
    """
    import json as _json

    import pytest
    from conftest import make_extended46_frame
    from homeassistant.helpers.update_coordinator import UpdateFailed

    from custom_components.haismart.const import CONF_DIGITAL_MODEL, CONF_UPLUS_ID

    frame = make_extended46_frame(mode_code=1)
    mock_uss.read.return_value = [frame]
    mock_uss.send.baseline = frame
    # The uPlusId is the whole point: a match on it beats the length in `WireModel.matches`, which
    # is deliberate -- the appliance names its own family on the discovery channel, key-free -- and
    # it is what let a frame of ANY length be claimed by this family.
    entry = _entry(**{
        CONF_DIGITAL_MODEL: _json.dumps(_UNWRITABLE_CO_COMMAND_MODEL),
        CONF_UPLUS_ID: EXT46_UPLUS_ID,
    })
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    assert coordinator.last_raw_status == frame

    # the appliance answers a command with its status echo AND something short; the echo is read
    # newest-first, so the short frame is the one that used to win
    short = frame[:93]
    mock_uss.send.return_value = [frame, short]
    await coordinator.async_send_control({"targetTemperature": 23 - 16})
    assert coordinator.last_raw_status == frame

    # and the command after it still works, which is the whole point
    await coordinator.async_send_control({"targetTemperature": 24 - 16})
    assert coordinator.data["target_temperature"] == 22.0   # from the echo, not the short frame

    # a cycle that yields ONLY the short frame is a failed cycle, not a decoded one (the poll
    # itself then holds the previous reading, which is the intended answer to a dropped packet --
    # what must not happen is the short frame being adopted as the state and the seed)
    mock_uss.read.return_value = [short]
    with pytest.raises(UpdateFailed, match="no decodable status"):
        await coordinator._async_read_cycle()
    assert coordinator.last_raw_status == frame


async def test_a_family_that_reuses_a_shared_bit_is_refused_that_control(
    hass: HomeAssistant,
) -> None:
    """A control must not be offered where this family keeps a DIFFERENT attribute at that bit.

    The group-set is packed by position and is otherwise identical across every published air
    conditioner -- so a field being placeable is not the same as it being the right field. On the
    twin-tower families the shared vane and fan positions belong to the LEFT TOWER, and the
    self-clean bit belongs to `sterilizationSwitch`. Sending the shared attribute there starts the
    wrong function rather than failing, which is the one failure mode a write gate exists to stop.
    """
    from types import SimpleNamespace

    from custom_components.haismart.coordinator import HaismartCoordinator

    twin = SimpleNamespace(
        uplus_id="2008610800820324021200118017740000000000000000000000000000000040",
        _wire_model=None,
    )
    plain = SimpleNamespace(
        uplus_id="2008610800820324021200118012560000000000000000000000000000000040",
        _wire_model=None,
    )
    supports = HaismartCoordinator.supports_field

    for field in ("windDirectionVertical", "windSpeed", "selfCleaningStatus"):
        assert supports(twin, field) is False, field
        assert supports(plain, field) is True, field

    for field in ("targetTemperature", "operationMode", "onOffStatus", "muteStatus"):
        assert supports(twin, field) is True, field


async def test_the_registered_twin_tower_family_keeps_its_retargeted_controls(
    hass: HomeAssistant,
) -> None:
    """The bit-reuse refusal is about a POSITION, and must not outlive a retarget away from it.

    extended-46's family is one of the twin-tower families above -- its shared vane/fan slots
    belong to the left tower -- but its own registered write map places the appliance's vane and
    fan in the append region (group-set words 6 and 7), clear of every reused bit. Refusing those
    fields by NAME is what v0.48.0 shipped, and it silently withdrew this family's fan and swing
    for the third time (issue #6, reported against v0.50.0) right after v0.47.0 had restored them.
    The refusal must key on the bits the family's own map would actually write.
    """
    from types import SimpleNamespace

    from haismart_hrdp.wire_models import EXTENDED46

    from custom_components.haismart.coordinator import HaismartCoordinator

    assert EXT46_UPLUS_ID in EXTENDED46.uplus_ids  # the reporter's appliance IS this family
    unit = SimpleNamespace(uplus_id=EXT46_UPLUS_ID, _wire_model=EXTENDED46)
    supports = HaismartCoordinator.supports_field

    # the retargeted fields are offered: their bits touch nothing the family reuses
    assert supports(unit, "windSpeed") is True
    assert supports(unit, "windDirectionVertical") is True
    # the reused self-clean bit stays refused -- the family's map carries no such field at all
    assert supports(unit, "selfCleaningStatus") is False


async def test_a_layout_resolved_from_a_relative_is_commanded_with_ITS_field_map(
    hass: HomeAssistant,
) -> None:
    """The model a related decode chose must be the one the controls are built from.

    A related layout decodes under a name (`related-19`) and nothing else; if the coordinator does
    not rebuild the model from that name it falls back to the CLASSIC field map, which is a
    different frame on every family but one — so the appliance would read correctly and then be
    written through the wrong map. This pins the rebuild, and that the appliance's own published
    group-set list is what decides which controls exist.
    """
    from types import SimpleNamespace

    from haismart_hrdp import related_model_named

    from custom_components.haismart.coordinator import HaismartCoordinator

    # In real wire order (word ascending, bit descending): mute (w3.b4) precedes on/off (w3.b0).
    # This fixture used to list them the other way round -- an order no product could publish --
    # and the order-consistency gate now (correctly) refuses controls from such a list.
    order = ("targetTemperature", "operationMode", "windSpeed", "muteStatus", "onOffStatus")
    model = related_model_named("related+0", 165, order=order)
    assert model is not None
    assert model.writable is True
    assert model.write_base_word == 20

    unit = SimpleNamespace(uplus_id=None, _wire_model=model)
    supports = HaismartCoordinator.supports_field
    for field in order:
        assert supports(unit, field) is True, field
    # a setting this appliance does not publish is not offered, even though the frame places it
    assert supports(unit, "windDirectionHorizontal") is False
    assert supports(unit, "selfCleaningStatus") is False

    # and an unrecognised layout name can never become writable
    assert related_model_named("unknown", 165, order=order) is None
    assert related_model_named("classic", 127, order=order) is None


async def test_panel_controls_are_offered_the_way_the_app_offers_them(
    hass: HomeAssistant, mock_uss
) -> None:
    """The panel control surface: a function the app renders a switch/select for, that this unit
    declares and does not mark invisible, becomes a control here too -- no capture apiece, the way
    the app itself decides. The load-bearing exclusions are checked in the same breath: an invisible
    attribute, and one the app shows no widget for (echoStatus), get no control.
    """
    model = heat_capable_digital_model()
    model["attributes"].extend([
        {"name": "electricHeatingStatus"},   # panel control, visible  -> switch
        {"name": "lightStatus"},             # panel control, visible  -> switch
        {"name": "energySavingStatus"},      # panel control, visible  -> switch (the bool, not eco)
        {"name": "freshAirStatus"},          # panel control, INVISIBLE -> no switch
        {"name": "echoStatus"},              # writable, but NO panel widget -> no switch
        {"name": "humanSensingStatus",       # enum panel control, visible -> select
         "valueRange": {"type": "LIST", "dataList": [
             {"data": "0", "desc": "关"}, {"data": "1", "desc": "避人"},
             {"data": "2", "desc": "迎人"}, {"data": "3", "desc": "开"}]}},
    ])
    model["invisible_attributes"] = ["freshAirStatus"]

    entry = await _setup_with_model(hass, model)
    assert entry.state is ConfigEntryState.LOADED

    # offered — declared, visible, a panel control the frame positions on this (classic) family
    assert hass.states.get("switch.downstairs_ac_electric_heating") is not None
    assert hass.states.get("switch.downstairs_ac_ambient_light") is not None
    assert hass.states.get("switch.downstairs_ac_energy_saving") is not None
    assert hass.states.get("select.downstairs_ac_presence_airflow") is not None
    # NOT offered
    assert hass.states.get("switch.downstairs_ac_fresh_air") is None        # invisible
    assert "echo" not in {e for e in hass.states.async_entity_ids("switch")}  # no widget
    # and not duplicated as a read-only sensor (promoted, not both)
    assert hass.states.get("binary_sensor.downstairs_ac_electric_heating") is None
    assert hass.states.get("sensor.downstairs_ac_presence_airflow") is None


async def test_air_quality_readings_become_sensors_for_units_that_declare_them(
    hass: HomeAssistant, mock_uss
) -> None:
    """The PM2.5/CO2/formaldehyde/VOC/humidity values a unit's own model declares become sensors,
    read from the status report at the published-map positions -- and only those units get them.
    Zero is a probe reading nothing (the entity stands at unknown, it does not report 0 ug/m3), and
    an attribute the model marks invisible is a probe this unit does not have (no entity at all).
    """
    # A 127-byte report carrying CO2 650 ppm and indoor PM2.5 23 ug/m3. On this layout the map
    # places co2Value at bytes 120-121 and indoorPM2p5Value at 112-113 -- one word PAST the flat
    # -19 placement, because this report keeps an extra word (targetRentTime) ahead of the sensors.
    frame = bytearray(make_status_frame())
    frame[120:122] = (650).to_bytes(2, "big")
    frame[112:114] = (23).to_bytes(2, "big")
    mock_uss.read.return_value = [bytes(frame)]

    model = heat_capable_digital_model()
    model["attributes"].extend([
        {"name": "co2Value"},
        {"name": "indoorPM2p5Value"},
        {"name": "vocValue"},              # declared, but its register reads 0 -> unknown
        {"name": "outdoorPM2p5Value"},     # declared but INVISIBLE -> no entity
    ])
    model["invisible_attributes"] = ["outdoorPM2p5Value"]
    await _setup_with_model(hass, model)

    registry = er.async_get(hass)

    def entity(slug: str) -> str | None:
        return registry.async_get_entity_id("sensor", DOMAIN, f"A1B2C3D4E5F6_{slug}")

    co2 = entity("co2")
    assert co2 is not None and hass.states.get(co2).state == "650"
    assert hass.states.get(co2).attributes["device_class"] == "carbon_dioxide"
    pm = entity("indoor_pm25")
    assert pm is not None and hass.states.get(pm).state == "23"
    assert hass.states.get(pm).attributes["device_class"] == "pm25"
    voc = entity("voc_level")
    assert voc is not None and hass.states.get(voc).state == "unknown"
    # invisible -> the unit does not carry the probe -> no phantom entity
    assert entity("outdoor_pm25") is None
    # and a unit that declares none of these (every other test's model) gets none: the reference
    # model in this very test declares no formaldehyde probe
    assert entity("formaldehyde") is None


async def test_ten_degree_keep_warm_is_read_only_not_a_switch(
    hass: HomeAssistant, mock_uss
) -> None:
    """The 10 C keep-warm is a status, not a control. It IS in the write frame (so it looks
    encodable) and a unit declares it, but the vendor panel renders no widget for it -- so, like
    echoStatus, it must be a read-only sensor and never a switch. Guards the withdrawal.
    """
    model = heat_capable_digital_model()
    model["attributes"].append({"name": "10degreeHeatingStatus"})
    model["invisible_attributes"] = []                     # declared and visible
    await _setup_with_model(hass, model)

    registry = er.async_get(hass)
    # read-only: it exists as a binary sensor (keyed keep_warm_10c), and there is NO switch for it
    assert registry.async_get_entity_id(
        "binary_sensor", DOMAIN, "A1B2C3D4E5F6_keep_warm_10c") is not None
    assert registry.async_get_entity_id(
        "switch", DOMAIN, "A1B2C3D4E5F6_keep_warm_10c") is None


async def test_compact_offers_panel_controls_via_single_parameter(
    hass: HomeAssistant, mock_uss
) -> None:
    """Compact-12 controls its optional toggles one parameter at a time, not through its group set.
    A compact unit that declares electric-heat / fresh air (not invisible) gets those switches — the
    app's control surface reaching this family too — and they read their state back."""
    import json as _json

    from custom_components.haismart.const import CONF_DIGITAL_MODEL

    model = {
        "attributes": [
            {"name": "electricHeatingStatus"},
            {"name": "freshAirStatus"},
            {"name": "healthMode"},
            {"name": "selfCleaningStatus"},
        ],
        "invisible_attributes": [],
    }
    mock_uss.read.return_value = [make_compact12_frame()]
    entry = _entry(**{CONF_DIGITAL_MODEL: _json.dumps(model)})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED

    coord = entry.runtime_data
    assert coord._wire_model is not None and coord._wire_model.family == "compact12"
    # offered as switches (declared, and the family can write them one parameter at a time)
    assert hass.states.get("switch.downstairs_ac_electric_heating") is not None
    assert hass.states.get("switch.downstairs_ac_fresh_air") is not None
    # ...and the hand-built health switch + self-clean button reach this family the same way
    assert hass.states.get("switch.downstairs_ac_health") is not None
    assert hass.states.get("button.downstairs_ac_start_self_clean") is not None
    # read state back from the toggle's own bit, and the write is the paired on/off command
    assert coord.current_field("electricHeatingStatus") in (0, 1)
    assert coord.current_field("healthMode") in (0, 1)
    from haismart_hrdp.wire_models import COMPACT12
    assert COMPACT12.single_param_fields["electricHeatingStatus"].command(1) == b"\x4d\x05"


async def test_compact_single_param_controls_are_gated_on_declaration(
    hass: HomeAssistant, mock_uss
) -> None:
    """A single-parameter control's table is family-wide while the function is per-product, so the
    unit's own declaration is what tells one product from another: a compact unit whose model does
    NOT declare health or self-clean gets neither control, even though the family can write both."""
    import json as _json

    from custom_components.haismart.const import CONF_DIGITAL_MODEL

    model = {
        "attributes": [{"name": "electricHeatingStatus"}],
        "invisible_attributes": [],
    }
    mock_uss.read.return_value = [make_compact12_frame()]
    entry = _entry(**{CONF_DIGITAL_MODEL: _json.dumps(model)})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    coord = entry.runtime_data
    assert coord.supports_field("electricHeatingStatus") is True     # declared
    assert coord.supports_field("healthMode") is False               # not declared -> not offered
    assert coord.supports_field("selfCleaningStatus") is False
    assert hass.states.get("switch.downstairs_ac_electric_heating") is not None
    assert hass.states.get("switch.downstairs_ac_health") is None
    assert hass.states.get("button.downstairs_ac_start_self_clean") is None


# --- issue #11: a window air conditioner, related to no published model ----------------------

_WINDOW_UPLUS_ID = "201c120024000810391286e28c62e450083e48910b475b0921da284d3b25e440"
#: The reporter's own capture: cool, 22 C, fan low. 109 bytes -- the published map's words 20..27
#: and the checksum, and nothing else.
_WINDOW_REPORT = bytes.fromhex(
    "00002715000000004e560100000302000004010000000000000000000000000000000000000000000000000000"
    "000000000000000000000000000000000000000000000000000000000000000000001dffff1a00000000000006"
    "6d010600233c000114000000380000800000c0"
)


def _window_model() -> dict:
    """HW-10VCQ33-W's published model: six real attributes, and three modes -- one of which is the
    window units' own ``节能模式(窗机)``, energy-saving, which has no HVACMode of its own."""
    return {
        "attributes": [
            {"name": "onOffStatus", "writable": True,
             "valueRange": {"type": "LIST", "dataList": [{"data": "true"}, {"data": "false"}]}},
            {"name": "targetTemperature", "writable": True,
             "valueRange": {"type": "STEP",
                            "dataStep": {"minValue": "16", "maxValue": "30", "step": "1"}}},
            {"name": "indoorTemperature",
             "valueRange": {"type": "STEP",
                            "dataStep": {"minValue": "0", "maxValue": "55", "step": "0.5"}}},
            {"name": "operationMode", "writable": True, "valueRange": {"type": "LIST", "dataList": [
                {"data": "1", "desc": "制冷"},
                {"data": "5", "desc": "节能模式(窗机)"},
                {"data": "6", "desc": "送风"},
            ]}},
            {"name": "windSpeed", "writable": True, "valueRange": {"type": "LIST", "dataList": [
                {"data": "1", "desc": "高风"}, {"data": "2", "desc": "中风"},
                {"data": "3", "desc": "低风"}, {"data": "5", "desc": "自动"},
            ]}},
            {"name": "muteStatus", "writable": True,
             "valueRange": {"type": "LIST", "dataList": [{"data": "true"}, {"data": "false"}]}},
        ],
        "groupCommands": [{"name": "grSetDAC", "attrNameList": [
            "targetTemperature", "windDirectionVertical", "operationMode", "specialMode",
            "windSpeed", "energySavePeriod", "energySave", "tempUnit", "pmvStatus",
            "intelligenceStatus", "halfDegreeSettingStatus", "screenDisplayStatus",
            "10degreeHeatingStatus", "echoStatus", "lockStatus", "silentSleepStatus", "muteStatus",
            "rapidMode", "electricHeatingStatus", "healthMode", "onOffStatus", "targetHumidity",
            "humanSensingStatus", "windDirectionHorizontal", "trdlSeting", "sabbathStatus",
            "energySavingStatus", "lightStatus", "selfCleaningStatus", "ch2oCleaningStatus",
            "pm2p5CleaningStatus", "humidificationStatus", "freshAirStatus",
        ]}],
    }


async def _setup_window(hass: HomeAssistant, mock_uss):
    mock_uss.read.return_value = [_WINDOW_REPORT]
    return await _setup_with_model(
        hass, _window_model(), **{CONF_UPLUS_ID: _WINDOW_UPLUS_ID, CONF_PRODUCT_CODE: "AD0P34E00"}
    )


async def test_a_window_unit_with_no_relative_gets_a_working_thermostat(
    hass: HomeAssistant, mock_uss
) -> None:
    """Issue #11. This appliance shares only sixteen characters with the nearest published model, so
    it had no relative to inherit a word offset from and reported "no decodable status". Its own
    published frame corroborates the offset the report then singles out."""
    await _setup_window(hass, mock_uss)

    climate = hass.states.get(CLIMATE)
    assert climate is not None
    assert climate.state == "cool"
    assert climate.attributes["temperature"] == 22.0          # the reporter's stated setpoint
    assert climate.attributes["current_temperature"] == 28.0
    assert climate.attributes["fan_mode"] == "low"            # 低风, as stated
    assert climate.attributes["fan_modes"] == ["high", "medium", "low", "auto"]
    # Three published modes, but only two have an HVACMode: energy-saving is a preset, below.
    assert climate.attributes["hvac_modes"] == ["off", "cool", "fan_only"]
    # It declares no outdoor probe at all and reports the sentinel zero for one. That must stay
    # unknown, not become the confident -64 C the raw formula would make of it.
    assert hass.states.get("sensor.downstairs_ac_outdoor_temperature").state == "unknown"


async def test_the_window_energy_saving_mode_is_reachable_as_the_eco_preset(
    hass: HomeAssistant, mock_uss
) -> None:
    """`节能模式(窗机)` is cooling with the compressor cycled, and HA has no eco HVAC mode. So it
    reads back as Cool, and is selected -- and cleared -- through the eco preset."""
    await _setup_window(hass, mock_uss)
    climate = hass.states.get(CLIMATE)
    assert "eco" in climate.attributes["preset_modes"]
    assert climate.attributes["preset_mode"] == "none"    # the report is in plain cool (code 1)

    mock_uss.send.baseline = _WINDOW_REPORT
    await hass.services.async_call(
        "climate", "set_preset_mode", {"entity_id": CLIMATE, "preset_mode": "eco"}, blocking=True
    )
    await hass.async_block_till_done()
    # the group-set now carries the unit's own energy-saving code, and preserves everything else
    assert _sent_field(mock_uss.send, "operationMode") == 5
    assert _sent_field(mock_uss.send, "onOffStatus") == 1
    assert _sent_field(mock_uss.send, "targetTemperature") == 22 - 16


async def test_a_unit_in_its_energy_saving_mode_still_reports_a_mode(
    hass: HomeAssistant, mock_uss
) -> None:
    """The code was absent from the wire map's set, so the reading was DROPPED -- and a dropped
    reading is indistinguishable from an appliance that reported nothing. The reporter's first
    capture is exactly that state."""
    report = bytearray(_WINDOW_REPORT)
    report[94] = (report[94] & 0x1F) | (5 << 5)          # operationMode := 5
    mock_uss.read.return_value = [bytes(report)]
    await _setup_with_model(
        hass, _window_model(), **{CONF_UPLUS_ID: _WINDOW_UPLUS_ID, CONF_PRODUCT_CODE: "AD0P34E00"}
    )
    climate = hass.states.get(CLIMATE)
    assert climate.state == "cool"                       # displayed as the cooling it is
    assert climate.attributes["preset_mode"] == "eco"


# ---------------------------------------------------------------------------
# Control for a device class whose firmware has no group set at all.
# ---------------------------------------------------------------------------

#: What a central cabinet of that class announces.
_CENTRAL_UPLUS_ID = "201c10c7088081000d1205464544850000009cd68e692c104e2a333eab95d140"

_CENTRAL_MODEL = {"attributes": [
    {"name": "onOffStatus", "writable": True, "valueRange": {
        "type": "LIST", "dataList": [{"data": "false"}, {"data": "true"}]}},
    {"name": "targetTemperature", "writable": True, "valueRange": {
        "type": "STEP", "dataStep": {"minValue": "16", "maxValue": "30", "step": "1"}}},
    {"name": "operationMode", "writable": True, "valueRange": {
        "type": "LIST", "dataList": [{"data": c} for c in ("0", "1", "2", "4", "6")]}},
    {"name": "windSpeed", "writable": True, "valueRange": {
        "type": "LIST", "dataList": [{"data": c} for c in ("1", "2", "3", "5")]}},
    # deliberately NOT declared: healthMode, muteStatus, rapidMode
]}


def _central_report() -> bytes:
    """A 133-byte report whose attribute area is one observed on an appliance of this class:
    28 C, cool, fan low, switched off."""
    body = bytes.fromhex("0C00230002001400000000000100000309032E3258")
    blob = bytearray(133)
    blob[92:92 + len(body)] = body
    return bytes(blob)


async def _central_coordinator(hass: HomeAssistant, mock_uss):
    """An entry driven onto the central-cabinet layout, with its own report as the baseline."""
    from haismart_hrdp.wire_models import related_wire_model

    entry = await _setup_with_model(hass, _CENTRAL_MODEL)
    coord = entry.runtime_data
    coord.uplus_id = _CENTRAL_UPLUS_ID
    coord._wire_model = related_wire_model(
        133, -19, order=None, uplus_id=_CENTRAL_UPLUS_ID
    )
    coord.read_only_layout = None
    coord.last_raw_status = _central_report()
    mock_uss.send.reset_mock()
    mock_uss.send.baseline = _central_report()
    # This appliance reports 133 bytes, so every later read must too -- otherwise the classic
    # default frame the fixture hands back would resolve the entry onto a different family
    # between two ops of the same command.
    mock_uss.send.return_value = [_central_report()]
    mock_uss.read.return_value = [_central_report()]

    # The fixture cannot resolve a synthetic 133-byte report the way a real appliance's own reports
    # are resolved each poll, so the layout is held across ops here rather than re-derived. In
    # production nothing pins it: a cabinet reports 133 bytes every cycle and the layout is
    # recomputed from that. What these tests exercise is the split, its order, the exact bytes each
    # op carries, the declaration gate and the read-back -- none of which the pin supplies.
    def _keep_layout(*args, **kwargs):
        coord._wire_model = wm
        coord.read_only_layout = None
        build = kwargs.get("build_frame")
        if build is not None:
            frames.append(build(mock_uss.send.baseline))
        return mock_uss.send.return_value

    wm = coord._wire_model
    frames: list[bytes] = []
    mock_uss.send.side_effect = _keep_layout
    coord.sent_frames = frames
    return coord


def _sent_frames(coord) -> list[bytes]:
    return coord.sent_frames


async def test_a_class_with_no_group_set_sends_one_op_per_setting(
    hass: HomeAssistant, mock_uss
) -> None:
    """A group set packs several settings into one op. A class that has none cannot, so each
    setting has to become its own command -- and each is separately accepted or refused, which is
    the point: a refusal then names the setting that was actually refused."""
    coord = await _central_coordinator(hass, mock_uss)
    await coord.async_send_control({"operationMode": 1, "onOffStatus": 1})

    assert mock_uss.send.await_count == 2
    frames = _sent_frames(coord)
    # Power leads when switching ON -- configure a running unit, not a stopped one.
    assert b"\x5d\x01\x00\x01" in frames[0]
    assert b"\x5d\x04\x00\x01" in frames[1]


async def test_power_off_is_sent_last(hass: HomeAssistant, mock_uss) -> None:
    """...and trails when switching OFF, so the other settings are applied before the unit stops.
    The order is a choice rather than a measurement, but it must be a STABLE one."""
    coord = await _central_coordinator(hass, mock_uss)
    await coord.async_send_control({"onOffStatus": 0, "windSpeed": 3})

    frames = _sent_frames(coord)
    assert mock_uss.send.await_count == 2
    assert b"\x5d\x05\x00\x03" in frames[0]
    assert b"\x5d\x01\x00\x00" in frames[1]


async def test_a_single_setting_still_sends_exactly_one_op(
    hass: HomeAssistant, mock_uss
) -> None:
    """The split must not turn an ordinary one-field change into extra connections."""
    coord = await _central_coordinator(hass, mock_uss)
    await coord.async_send_control({"targetTemperature": 25 - 16})

    assert mock_uss.send.await_count == 1
    assert b"\x5d\x02\x00\x09" in _sent_frames(coord)[0]


async def test_a_control_the_cabinet_does_not_declare_is_not_offered(
    hass: HomeAssistant, mock_uss
) -> None:
    """The parameter table is per device CLASS while the function is per product, so declaration is
    what tells one cabinet from another. A unit that never mentions a health module must not be
    offered health merely because its class defines an id for it."""
    coord = await _central_coordinator(hass, mock_uss)
    assert coord.supports_field("onOffStatus") is True
    assert coord.supports_field("operationMode") is True
    assert coord.supports_field("healthMode") is False
    assert coord.supports_field("rapidMode") is False


async def test_the_cabinet_reads_its_settings_back_from_its_own_report(
    hass: HomeAssistant, mock_uss
) -> None:
    """A control written one parameter at a time still shows real state."""
    coord = await _central_coordinator(hass, mock_uss)
    assert coord.current_field("targetTemperature") == 12   # 28 C
    assert coord.current_field("operationMode") == 1        # cool
    assert coord.current_field("windSpeed") == 3            # low
    assert coord.current_field("onOffStatus") == 0


async def test_diagnostics_carries_a_shadow_fetched_NOW_beside_the_raw_report(
    hass: HomeAssistant, mock_uss, monkeypatch
) -> None:
    """The cloud's current values must be dumped alongside the bytes, not the ones stored at setup.

    The cloud holds this appliance's byte map -- it was told the product at pairing -- and publishes
    every declared attribute's decoded value by name. A raw report is the same information as bytes.
    Together they place an attribute no byte map here carries: find the bits already equal to the
    known value. That only works if the two halves are contemporaneous, and the model stored at
    onboarding is not: one real attachment states `onOffStatus: false` beside a report that decodes
    the unit as running.
    """
    import json as _json

    from custom_components.haismart.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    stored_model = _json.dumps({
        "attributes": [
            {"name": "onOffStatus", "value": "false"},      # stale on purpose: the appliance is ON
            {"name": "cleanningMode", "value": "0"},
        ],
        "invisible_attributes": [],
    })
    entry = _entry(
        refresh_token="2_REFRESH", access_token="ACCESS",
        cloud_client_id="CLIENTID0123456789ABCDEF01234567",
        digital_model=stored_model,
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data

    async def _fresh(self):
        return {"cleanningMode": "3", "onOffStatus": "true"}

    monkeypatch.setattr(type(coordinator), "async_fresh_shadow", _fresh)
    diag = await async_get_config_entry_diagnostics(hass, entry)

    model = diag["digital_model"]
    assert model["reported_values_now"] == {"cleanningMode": "3", "onOffStatus": "true"}
    assert model["reported_values_now_available"] is True
    # ...and the frozen copy is still there, separately, because it is the one carrying the feature
    # set. Collapsing the two would lose the distinction that makes either usable -- note the stored
    # copy still says the unit is OFF while the fresh one says ON, which is the whole problem.
    assert model["reported_values"]["onOffStatus"] == "false"
    assert model["reported_values_now"]["onOffStatus"] == "true"
    # the bytes it has to be read against are in the same file
    assert diag["last_raw_status"] == mock_uss.frame.hex()
    assert "2_REFRESH" not in _json.dumps(diag)


async def test_a_shadow_refresh_that_fails_still_produces_diagnostics(
    hass: HomeAssistant, mock_uss
) -> None:
    """No credentials, or no network, must cost nothing.

    Diagnostics are downloaded most often when something is already wrong, which is exactly when the
    cloud may be unreachable. A refresh that cannot happen is reported as absent -- distinct from
    "fetched, and the appliance reports nothing" -- and the rest of the file is produced regardless.
    """
    from custom_components.haismart.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    entry = await _setup(hass)          # no cloud credentials at all
    assert await entry.runtime_data.async_fresh_shadow() is None

    diag = await async_get_config_entry_diagnostics(hass, entry)
    model = diag["digital_model"]
    # This entry stores no model either, so the whole section is absent -- which is the pre-existing
    # behaviour and stays that way. What must not happen is the refusal costing anything else.
    assert model is None or model["reported_values_now_available"] is False
    assert diag["last_raw_status"] == mock_uss.frame.hex()
    assert diag["state"]["mode"] == "cool"


async def test_a_shadow_refresh_never_touches_the_stored_model(
    hass: HomeAssistant, mock_uss
) -> None:
    """Read-only, and this is not a style preference.

    A shadow arrives with **no** modifiers, alarms, constraints or invisible flags -- that absence
    was mistaken for "the feature does not exist" for months. Merging one into the stored model
    would
    therefore delete this unit's known feature set and every conditional rule with it, turning a
    diagnostics download into a silent capability regression.
    """
    entry = await _setup(hass)
    coordinator = entry.runtime_data
    before_stored = dict(entry.data)
    before_model = coordinator.digital_model

    await coordinator.async_fresh_shadow()

    assert entry.data == before_stored
    assert coordinator.digital_model is before_model


async def test_the_maintenance_statuses_a_unit_declares_become_entities(
    hass: HomeAssistant, mock_uss
) -> None:
    """The filter reminder, control lock, quality ladders, occupancy and purifier hour meter.

    Every one is a status the vendor's own panel renders no control for, so they arrive as read-only
    entities under the same gate as the rest: the unit declares it, its model does not mark it
    invisible, and the published map places it. What is worth pinning here rather than in the
    library is the part a user sees -- the filter reminder is a PROBLEM, because it is a thing the
    owner has to act on, while the control lock deliberately carries no device class at all (Home
    Assistant's LOCK class reads `on` as *unlocked*, the opposite of this bit).
    """
    from haismart_hrdp.wire_models import _CLASSIC_PROBE

    values = {
        "localFilterChangeFlag": 1,       # the filter is due
        "lockStatus": 1,                  # panel locked
        "airQuality": 2,                  # 中 -> moderate
        "sensingResult": 2,               # 单人 -> one person
        "totalCleaningTime": 1200,        # hours on the purifier board
    }
    frame = bytearray(make_status_frame())
    for name, field in _CLASSIC_PROBE.model_fields(sorted(values), len(frame)).items():
        start = 92 + (field.word - 1) * 2
        word = int.from_bytes(frame[start:start + 2], "big")
        word &= ~(((1 << field.length) - 1) << field.bit)
        word |= values[name] << field.bit
        frame[start:start + 2] = word.to_bytes(2, "big")
    mock_uss.read.return_value = [bytes(frame)]

    model = heat_capable_digital_model()
    model["attributes"].extend([{"name": n} for n in values])
    model["attributes"].append({"name": "pm2p5CleaningStatus"})   # declared but INVISIBLE
    model["invisible_attributes"] = ["pm2p5CleaningStatus"]
    await _setup_with_model(hass, model)

    registry = er.async_get(hass)

    def state(platform: str, slug: str):
        entity_id = registry.async_get_entity_id(platform, DOMAIN, f"A1B2C3D4E5F6_{slug}")
        return hass.states.get(entity_id) if entity_id else None

    filter_change = state("binary_sensor", "filter_change")
    assert filter_change is not None and filter_change.state == "on"
    assert filter_change.attributes["device_class"] == "problem"

    lock = state("binary_sensor", "control_lock")
    assert lock is not None and lock.state == "on"
    assert "device_class" not in lock.attributes        # NOT `lock`, whose `on` means unlocked

    assert state("sensor", "air_quality").state == "moderate"
    assert state("sensor", "occupancy").state == "one_person"
    purifier = state("sensor", "purifier_hours")
    assert purifier.state == "1200" and purifier.attributes["unit_of_measurement"] == "h"

    # the one this unit says it does not have gets no entity at all -- never a permanent off
    assert state("binary_sensor", "pm25_purify") is None


async def test_the_central_cabinet_is_commanded_one_parameter_at_a_time(
    hass: HomeAssistant,
) -> None:
    """Issue #12, end to end: a 133-byte report resolves and its controls become available.

    This appliance is a `0d12` ceiling cabinet whose report carries four words the published map
    does not describe. Every flat offset failed on the one field those words had moved -- the room
    temperature -- so no wire model claimed the report, `_wire_model` stayed None, and control fell
    through to the classic group-set path, whose refusal is the message in the issue title.

    The chain pinned here is the whole fix: the layout name carries its inserted block, the
    coordinator rebuilds the model from that name, and the controls that appear are the ones this
    appliance declares -- each written by its own single-parameter command, because this class's
    firmware refuses the group set outright.
    """
    from types import SimpleNamespace

    from haismart_hrdp import related_model_named

    from custom_components.haismart.coordinator import HaismartCoordinator

    uplus = "201c10c7088081000d1205464544850000009cd68e692c104e2a333eab95d140"
    # What the decode reports its choice as, and what the coordinator must rebuild from it.
    model = related_model_named("related-19+4@25", 133, order=None, uplus_id=uplus)
    assert model is not None
    assert model.writable is True
    assert model.group_cmd is None, "this class's firmware refuses the group set"

    # The appliance declares nine attributes; `healthMode` is NOT among them, so the class table
    # offering an id for it must not turn into a control here.
    declared = {
        "attributes": [
            {"name": n}
            for n in (
                "onOffStatus", "targetTemperature", "operationMode", "windSpeed",
                "muteStatus", "rapidMode", "indoorTemperature",
                "windDirectionVertical", "windDirectionHorizontal",
            )
        ],
        # Present-but-empty: this unit's real feature set is KNOWN and it hides nothing. Without
        # the key the model is treated as "we do not know", and nothing is offered -- which is the
        # deliberate safe direction and worth exercising on the way past.
        "invisible_attributes": [],
    }
    unit = SimpleNamespace(
        uplus_id=uplus, _wire_model=model, digital_model=declared,
        # Nothing has been declined yet: the vane ids below are offered for the appliance to settle.
        unusable_params=frozenset(),
    )
    unit._class_carried_controls = lambda: HaismartCoordinator._class_carried_controls(unit)
    supports = HaismartCoordinator.supports_field
    for field in ("onOffStatus", "targetTemperature", "operationMode", "windSpeed",
                  "muteStatus", "rapidMode"):
        assert supports(unit, field) is True, field
    assert supports(unit, "healthMode") is False, "declared by the class, not by this appliance"

    # The two vane ids are offered for the appliance to settle: it has both axes, declares both,
    # and reports both back, so a write either takes or it does not and the answer is visible.
    for axis in ("windDirectionVertical", "windDirectionHorizontal"):
        assert supports(unit, axis) is True

    # Presence airflow is offered too, and NOT because this appliance declares it -- it does not,
    # the same way it does not declare its outdoor probe -- but because the class carries it. Its id
    # is inferred rather than seen accepted, so it is provisional and the write settles whether THIS
    # cabinet really has the sensor, exactly as the vane ids do.
    assert "humanSensingStatus" not in {a["name"] for a in declared["attributes"]}
    assert supports(unit, "humanSensingStatus") is True, "class-carried, offered to settle"

    # ...and once it has answered no, it is never asked again. That is what keeps offering a
    # derived id honest rather than hopeful.
    declined = SimpleNamespace(
        uplus_id=uplus, _wire_model=model, digital_model=declared,
        unusable_params=frozenset({"windDirectionHorizontal", "humanSensingStatus"}),
    )
    declined._class_carried_controls = lambda: HaismartCoordinator._class_carried_controls(declined)
    assert supports(declined, "humanSensingStatus") is False, "no sensor here, so withdrawn"
    assert supports(declined, "windDirectionHorizontal") is False
    assert supports(declined, "windDirectionVertical") is True, "one answer is about one control"
    assert supports(declined, "targetTemperature") is True, "and never about a settled one"

    # A name that lost its insert would rebuild the flat layout and command the appliance four
    # words out, so it must not parse at all.
    assert related_model_named("related-19+4", 133, uplus_id=uplus) is None


async def test_the_select_and_the_sensor_name_the_same_stop_identically(
    hass: HomeAssistant,
) -> None:
    """One vane, two entities, and they must never disagree about what a stop is called.

    They arrive at it from opposite directions: the select works in WIRE codes because that is what
    it has to send, and the position sensor works in the MODEL's because that is what it reads. The
    two spaces part company above the second up-down stop -- the vendor's second automatic sweep is
    wire 14 and model 9 -- so naming from the wire number ranked it as an ordinary position while
    the sensor named it correctly. Same stop, two names.

    Checked across every stop a ten-stop axis publishes, both axes, rather than on the one that
    happened to be noticed.
    """
    from haismart_hrdp import VANE_V_MODEL_TO_EPP, vane_position_name

    from custom_components.haismart.select import _VANES, HaismartVaneSelect

    for vane in _VANES:
        vertical = vane.field == "windDirectionVertical"
        model_codes = set(range(10)) if vertical else set(range(8))
        wire = {VANE_V_MODEL_TO_EPP[c] if vertical else c for c in model_codes}
        select = HaismartVaneSelect.__new__(HaismartVaneSelect)
        select._vane = vane
        for std in sorted(model_codes):
            # what the sensor calls it, from the model's own codes
            sensor_name = vane_position_name(
                std, model_codes, 0, 8 if vertical else 7, vane.field
            )
            # what the select calls it, having started from the wire code
            select_name = select._option(
                VANE_V_MODEL_TO_EPP[std] if vertical else std, frozenset(wire)
            )
            assert sensor_name == select_name, (vane.field, std, sensor_name, select_name)
        # ...and the naming is the vendor's, not a rank: its second automatic sweep is not a place
        # along the sweep, and its two health-airflow stops are not places along it either.
        if vertical:
            assert select._option(VANE_V_MODEL_TO_EPP[9], frozenset(wire)) == "auto_2"
            assert select._option(VANE_V_MODEL_TO_EPP[1], frozenset(wire)) == "health_up"
            assert select._option(VANE_V_MODEL_TO_EPP[3], frozenset(wire)) == "health_down"


async def test_a_vane_written_one_parameter_at_a_time_still_gets_a_select(
    hass: HomeAssistant,
) -> None:
    """The gap between "the coordinator would write it" and "an entity exists to ask".

    The choice of stops comes from `field_codes`, which took its width from the group-set word
    block -- and a cabinet written one named parameter at a time HAS no word block, so that lookup
    came back empty and no select was ever built. Every other gate said yes; the control simply did
    not appear. The bound for this channel is the width of the slot the value reads back into,
    which is the same reasoning the group-set path uses and is what makes the read-back check
    possible at all.
    """
    from types import SimpleNamespace

    from haismart_hrdp import related_model_named

    from custom_components.haismart.coordinator import HaismartCoordinator

    uplus = "201c10c7088081000d1205464544850000009cd68e692c104e2a333eab95d140"
    model = related_model_named("related-19+4@25", 133, order=None, uplus_id=uplus)
    assert dict(model.write_fields) == {}, "the premise: no group-set block to take a width from"

    # The stops this appliance's own model publishes: ten up-down, eight left-right.
    unit = SimpleNamespace(
        _wire_model=model,
        model_codes={"windDirectionVertical": frozenset(range(10)),
                     "windDirectionHorizontal": frozenset(range(8))},
    )
    codes = HaismartCoordinator.field_codes
    assert codes(unit, "windDirectionVertical") == frozenset(range(10))
    assert codes(unit, "windDirectionHorizontal") == frozenset(range(8))
    # Both offer stops beyond the two ends, which is what the select platform requires to build one.
    assert codes(unit, "windDirectionVertical") - {0, 8}
    assert codes(unit, "windDirectionHorizontal") - {0, 7}


async def test_a_derived_parameter_id_is_settled_by_the_appliance_and_then_left_alone(
    hass: HomeAssistant,
) -> None:
    """The gate that makes offering a worked-out id honest rather than hopeful.

    This channel names an attribute by NUMBER, so an id that means something else on this firmware
    would be accepted and would move that something else -- the reply frame cannot catch that,
    because the appliance really did accept the command. What catches it is the attribute's own
    read-back: ask for a stop, then look at where the vane says it is.

    Both directions are pinned. A value that took leaves the control alone and records nothing; a
    value that did not is recorded against the entry and the control is withdrawn for good, with the
    owner told rather than left pressing a button that quietly does nothing.
    """
    from dataclasses import replace
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from haismart_hrdp import related_model_named

    from custom_components.haismart.const import CONF_UNUSABLE_PARAMS
    from custom_components.haismart.coordinator import HaismartCoordinator

    uplus = "201c10c7088081000d1205464544850000009cd68e692c104e2a333eab95d140"
    model = related_model_named("related-19+4@25", 133, order=None, uplus_id=uplus)
    # ⚠️ Built here rather than taken from the shipped table, which is empty: its last two entries
    # were confirmed on an owner's hardware and graduated. A test that iterated the table would
    # have quietly become vacuous at that moment, passing while testing nothing. The mechanism is
    # what is under test, so the mechanism is what the fixture supplies.
    provisional = replace(model.value_param_fields["windDirectionVertical"], provisional=True)
    model = replace(model, value_param_fields={**model.value_param_fields,
                                               "windDirectionVertical": provisional})
    assert model.value_param_fields["windDirectionVertical"].provisional is True
    settle = HaismartCoordinator._async_settle_provisional

    def _unit(reads_back: dict[str, int]) -> SimpleNamespace:
        entry = MagicMock()
        entry.data = {}
        entry.title = "Cabinet"
        unit = SimpleNamespace(
            _wire_model=model, config_entry=entry, unusable_params=frozenset(),
            current_field=reads_back.get, hass=MagicMock(),
        )
        remember = HaismartCoordinator._remember_unusable_params
        unit._remember_unusable_params = lambda names: remember(unit, names)
        unit.last_control = None
        unit._note_withdrawn = lambda names: HaismartCoordinator._note_withdrawn(unit, names)
        return unit

    # It took: nothing is recorded and nothing is raised.
    took = _unit({"windDirectionVertical": 2})
    await settle(took, {"windDirectionVertical": 2})
    took.hass.config_entries.async_update_entry.assert_not_called()

    # It did not: the control is withdrawn, once, and the owner is told which one.
    ignored = _unit({"windDirectionVertical": 8})
    with pytest.raises(HomeAssistantError) as err:
        await settle(ignored, {"windDirectionVertical": 2})
    assert "windDirectionVertical" in err.value.translation_placeholders["error"]
    written = ignored.hass.config_entries.async_update_entry.call_args.kwargs["data"]
    assert written[CONF_UNUSABLE_PARAMS] == ["windDirectionVertical"]

    # A SETTLED id is never adjudicated -- it was observed, and a unit that happens to refuse a
    # setpoint in its current state must not lose the setpoint control for it.
    settled = _unit({"targetTemperature": 24})
    await settle(settled, {"targetTemperature": 25})
    settled.hass.config_entries.async_update_entry.assert_not_called()


async def test_a_vane_that_cannot_be_commanded_still_reports_where_it_points(
    hass: HomeAssistant,
) -> None:
    """The same cabinet, on the reading its climate entity throws away.

    Its vanes are position codes and it publishes ten up-down stops and eight left-right ones, but
    the swing control answers only "is it sweeping" — so a vane parked at a real stop reads exactly
    like one held closed. The commands stay withheld (nothing of this class has been seen to accept
    one), which is precisely why the *reading* has to be surfaced somewhere: it is the only account
    of the vanes this appliance will give.
    """
    from types import SimpleNamespace

    from haismart_hrdp import related_model_named, vane_code
    from haismart_hrdp.wire_models import vane_v_sweeping

    from custom_components.haismart.coordinator import HaismartCoordinator

    uplus = "201c10c7088081000d1205464544850000009cd68e692c104e2a333eab95d140"
    model = related_model_named("related-19+4@25", 133, order=None, uplus_id=uplus)

    def report(payload: str) -> bytes:
        body = bytes.fromhex(payload.replace(" ", ""))
        blob = bytearray(133)
        blob[2:4] = b"\x27\x15"
        blob[92:92 + len(body)] = body
        return bytes(blob)

    # Issue #12's own captures: up-down parked at its second stop with left-right sweeping, then
    # both closed. The boolean cannot separate the first from the second.
    parked = report("09 02 22 00 02 00 14 07 00 00 00 00 00 00 00 03 02 03 32 32 5F 80 00 03")
    closed = report("06 00 23 00 02 01 14 00 00 00 00 00 00 00 00 03 02 03 32 32 5F 80 00 03")
    assert vane_v_sweeping(vane_code(model, parked, "swing_vertical")) is False
    assert vane_v_sweeping(vane_code(model, closed, "swing_vertical")) is False

    declared = {
        "attributes": [
            {"name": "windDirectionVertical", "valueRange": {"type": "LIST", "dataList": [
                {"data": str(c)} for c in range(10)]}},
            {"name": "windDirectionHorizontal", "valueRange": {"type": "LIST", "dataList": [
                {"data": str(c)} for c in range(8)]}},
        ],
        "invisible_attributes": [],
    }
    class _ReadOnly(SimpleNamespace):
        def field_codes(self, name):       # withheld commands: nothing is writable here
            return frozenset()

    unit = _ReadOnly(
        uplus_id=uplus, _wire_model=model, digital_model=declared, last_raw_status=parked,
    )
    axes = dict(
        (key, codes) for key, _attr, codes in HaismartCoordinator.vane_position_axes(unit)
    )
    assert set(axes) == {"swing_vertical", "swing_horizontal"}, (
        "both axes are declared, placed and un-commandable — both are worth reporting"
    )
    assert axes["swing_vertical"] == frozenset(range(10))

    # And the position itself, in the code space this unit's own model publishes.
    code = HaismartCoordinator.vane_position_code(unit, "swing_vertical")
    assert code == 2, "the wire says 2 and the model numbers it 2 for the stops below auto"
    assert HaismartCoordinator.vane_position_code(unit, "swing_horizontal") == 7


async def test_a_vane_that_can_be_commanded_gets_no_second_entity(hass: HomeAssistant) -> None:
    """Where the axis is writable the select already shows the stop, so the read-only sensor must
    not appear as well — one axis, one entity."""
    from types import SimpleNamespace

    from custom_components.haismart.coordinator import HaismartCoordinator

    class _Writable(SimpleNamespace):
        def field_codes(self, name):           # what a writable family answers
            return frozenset({0, 2, 4, 6, 8, 12})

    uplus = "201c10c7088081000d1205464544850000009cd68e692c104e2a333eab95d140"
    from haismart_hrdp import related_model_named
    model = related_model_named("related-19+4@25", 133, order=None, uplus_id=uplus)
    declared = {
        "attributes": [{"name": "windDirectionVertical", "valueRange": {
            "type": "LIST", "dataList": [{"data": str(c)} for c in range(10)]}}],
        "invisible_attributes": [],
    }
    unit = _Writable(uplus_id=uplus, _wire_model=model, digital_model=declared,
                     last_raw_status=None)
    assert HaismartCoordinator.vane_position_axes(unit) == []


def test_presence_reaches_a_cabinet_whose_product_never_declares_it() -> None:
    """A `0d12` cabinet reports its presence mode on the wire and its product never declares it.

    The declaration gate is what stops phantom entities, so it is not loosened -- the exception is
    per class and carries its own evidence (`features.CLASS_CARRIED_ENUM_FEATURES`). The proof that
    under-declaration is systematic on this class, rather than a statement about the hardware, is
    `outdoorTemperature`: 0 of 187 products declare an outdoor probe and every cabinet observed has
    a working one, which this integration already ships.

    ⚠️ The two class keys are NOT interchangeable and mixing them silently matches nothing:
    `uplus_class` gives the four-character `0d12` every per-class table is keyed on, while
    `device_type_class` gives the five-character deviceType form `0d012`. Using the latter here made
    the feature read as absent with every other gate passing.
    """
    from haismart_hrdp import related_model_named, uplus_class
    from haismart_hrdp.features import read_enum_features
    from haismart_hrdp.wire_models import device_type_class

    uplus = "201c10c7088081000d1205464544850000009cd68e692c104e2a333eab95d140"
    assert uplus_class(uplus) == "0d12"
    assert device_type_class(uplus) == "0d012"        # the trap, pinned

    model = related_model_named("related-19+4@25", 133, order=None, uplus_id=uplus)
    declares_nothing = {"invisible_attributes": [], "attributes": {"onOffStatus": {}}}

    on = bytes.fromhex(STATUS_133_PRESENCE_ON)
    assert read_enum_features(model, declares_nothing, on, uplus_class(uplus)) == {
        "humanSensingStatus": "on"
    }
    # its sibling cabinet -- same model, same firmware -- reads 0 there, which on an inferred
    # feature cannot be told from "no sensor fitted", so it yields no reading and hence no entity.
    off = bytes.fromhex(STATUS_133_PRESENCE_OFF)
    assert read_enum_features(model, declares_nothing, off, uplus_class(uplus)) == {}


_PRESENCE_MODEL = {"attributes": [
    {"name": "onOffStatus", "writable": True, "valueRange": {
        "type": "LIST", "dataList": [{"data": "false"}, {"data": "true"}]}},
    {"name": "humanSensingStatus", "writable": True, "valueRange": {
        "type": "LIST", "dataList": [{"data": c} for c in ("0", "1", "2", "3")]}},
], "invisible_attributes": []}


async def test_a_presence_control_offers_only_the_codes_its_family_can_carry(
    hass: HomeAssistant, mock_uss
) -> None:
    """The attribute's vocabulary and the family's are not the same thing.

    `humanSensingStatus` has four states on the shared frame (off/avoid/follow/on, a two-bit slot).
    compact-12 gives it ONE bit and its own published group-command line names only the two ends
    (`20200H#2&9,12,1*00:00,03:01`), so avoid and follow cannot be carried there at all. Offering
    them would be two options on a control that refuse every time they are chosen -- which is the
    reason `freshWindSpeed` is withheld outright, arriving here on a family that CAN write the
    attribute rather than one that cannot.
    """
    from haismart_hrdp.wire_models import COMPACT12, related_wire_model

    entry = await _setup_with_model(hass, _PRESENCE_MODEL)
    coord = entry.runtime_data

    coord._wire_model = COMPACT12
    assert coord.panel_select_codes("humanSensingStatus") == frozenset({0, 3})

    # ...while a family whose slot is the full two bits keeps all four.
    coord.uplus_id = _CENTRAL_UPLUS_ID
    coord._wire_model = related_wire_model(
        133, -19, order=["humanSensingStatus"], uplus_id=_CENTRAL_UPLUS_ID
    )
    if coord._wire_model.write_fields.get("humanSensingStatus") is not None:
        assert coord.panel_select_codes("humanSensingStatus") == frozenset({0, 1, 2, 3})


async def test_the_presence_select_is_built_from_the_codes_the_family_can_carry(
    hass: HomeAssistant, mock_uss
) -> None:
    """...and the select entity takes its options from that, rather than from the attribute."""
    from haismart_hrdp.wire_models import COMPACT12

    from custom_components.haismart.select import HaismartPanelSelect

    entry = await _setup_with_model(hass, _PRESENCE_MODEL)
    coord = entry.runtime_data
    coord._wire_model = COMPACT12

    select = HaismartPanelSelect(coord, "humanSensingStatus")
    assert select.options == ["off", "on"]
    assert "avoid" not in select.options and "follow" not in select.options


_0D12_DISPLAY_AND_VANES_MODEL = {"attributes": [
    {"name": "onOffStatus", "writable": True, "valueRange": {
        "type": "LIST", "dataList": [{"data": "false"}, {"data": "true"}]}},
    # the display unit, declared: std 1 °C / 2 °F
    {"name": "tempUnit", "writable": True, "valueRange": {
        "type": "LIST", "dataList": [{"data": "1"}, {"data": "2"}]}},
    # the four louvres of a four-way cassette: fixed, positions 1-5, auto (6) and health-airflow (7)
    *[{"name": f"4SidesWindDirection{i}", "writable": True, "valueRange": {
        "type": "LIST", "dataList": [{"data": str(c)} for c in (0, 1, 2, 3, 4, 5, 6, 7)]}}
      for i in (1, 2, 3, 4)],
], "invisible_attributes": []}


async def test_0d12_display_unit_and_four_sided_louvres_are_offered_where_declared(
    hass: HomeAssistant, mock_uss
) -> None:
    """The config expansion, at the offering gate. A central cabinet that declares the display unit
    and the four-way louvres gets a select for each -- tempUnit settled (its read sits in the
    climate block), the four louvres provisional (their read sits in the report's inserted block,
    which no wire has shown populated). The keys, codes and options are the model's STD codes."""
    from haismart_hrdp import related_model_named

    from custom_components.haismart.select import HaismartPanelSelect

    entry = await _setup_with_model(hass, _0D12_DISPLAY_AND_VANES_MODEL)
    coord = entry.runtime_data
    coord.uplus_id = _CENTRAL_UPLUS_ID
    # exactly the model the coordinator rebuilds in production for a 133-byte report of this class
    coord._wire_model = related_model_named(
        "related-19+4@25", 133, order=None, uplus_id=_CENTRAL_UPLUS_ID
    )

    offered = coord.panel_select_fields()
    assert "tempUnit" in offered
    for i in (1, 2, 3, 4):
        assert f"4SidesWindDirection{i}" in offered

    # the codes each control can be sent are the model's declared STD codes
    assert coord.panel_select_codes("tempUnit") == frozenset({1, 2})
    assert coord.panel_select_codes("4SidesWindDirection1") == frozenset(range(8))  # incl. 7=health

    # tempUnit is settled; the louvres are provisional (the appliance settles their inserted-block
    # read on first use)
    vp = coord._wire_model.value_param_fields
    assert vp["tempUnit"].provisional is False
    assert vp["4SidesWindDirection1"].provisional is True

    # the select options are the localized tokens, in code order, incl. the health stop (std 7)
    select = HaismartPanelSelect(coord, "4SidesWindDirection1")
    assert select.options == [
        "fixed", "position_1", "position_2", "position_3", "position_4", "position_5", "auto",
        "health_airflow",
    ]
    assert HaismartPanelSelect(coord, "tempUnit").options == ["celsius", "fahrenheit"]


async def test_0d12_display_unit_and_louvres_are_not_phantoms_where_undeclared(
    hass: HomeAssistant, mock_uss
) -> None:
    """The other half of the gate: a central cabinet that declares NEITHER gets neither. The config
    byte-map has the ids for the whole class, but the declaration gate -- not the byte-map -- is
    what decides, so a cabinet like issue #12's (which declares only its climate basics) sees no
    display-unit or louvre control, exactly as the app shows none."""
    from haismart_hrdp import related_model_named

    entry = await _setup_with_model(
        hass, {"attributes": [{"name": "onOffStatus"}], "invisible_attributes": []}
    )
    coord = entry.runtime_data
    coord.uplus_id = _CENTRAL_UPLUS_ID
    coord._wire_model = related_model_named(
        "related-19+4@25", 133, order=None, uplus_id=_CENTRAL_UPLUS_ID
    )

    offered = coord.panel_select_fields()
    assert "tempUnit" not in offered
    assert not any(f"4SidesWindDirection{i}" in offered for i in (1, 2, 3, 4))


async def test_a_provisional_id_the_appliance_refuses_outright_is_withdrawn(
    hass: HomeAssistant, mock_uss
) -> None:
    """A derived command number can be wrong in two ways an accepted write cannot show.

    `_async_settle_provisional` catches the number that is ACCEPTED and moves nothing. But an
    appliance that recognises the command and has no such hardware answers with a refusal instead
    -- code 1, "this function is not supported", on this class -- and so does one that does not
    recognise the command at all (the protocol's own `0000`). Both say the number is not this
    appliance's, and both used to raise before the settling step ran, so the control stayed on
    offer and every press drew the same error. Withdrawn now, on the appliance's own word -- and
    the refusal is kept where diagnostics can show it.
    """
    from haismart_hrdp.uss import EPP_FRAME_TYPE_REFUSED, build_epp_frame

    coord = await _central_coordinator(hass, mock_uss)
    coord.digital_model = {
        **coord.digital_model,
        "invalid_reasons": {
            "1": "this function is not supported",
            "17": "not available in the unit's current state",
        },
    }
    assert coord._wire_model.value_param_fields["humanSensingStatus"].provisional
    assert coord.supports_field("humanSensingStatus") is True

    # "I know that command, and I have no such function" -- a cabinet without the sensor.
    mock_uss.send.return_value = [
        _central_report(), build_epp_frame(EPP_FRAME_TYPE_REFUSED, b"\x00\x01"),
    ]
    with pytest.raises(HomeAssistantError, match="not supported.*withdrawn"):
        await coord.async_send_control({"humanSensingStatus": 3})
    assert "humanSensingStatus" in coord.unusable_params
    assert coord.supports_field("humanSensingStatus") is False
    last = coord.last_control
    assert last["changes"] == {"humanSensingStatus": 3}
    assert last["refused"] is True and last["refusal_code"] == 1
    assert last["reason"] == "this function is not supported"
    assert last["provisional"] == ["humanSensingStatus"]
    assert last["withdrawn"] == ["humanSensingStatus"]
    assert last["reply_frame_types"][-1] == "0x03"


async def test_a_refusal_about_the_moment_does_not_retire_a_provisional_id(
    hass: HomeAssistant, mock_uss
) -> None:
    """"Not available while the unit is off" is about the unit, not the number.

    A derived number tried at the wrong moment must not be thrown away for it -- only "not
    supported" and a code the product does not publish (the protocol's "not recognised") are the
    appliance saying the command is not its own.
    """
    from haismart_hrdp.uss import EPP_FRAME_TYPE_REFUSED, build_epp_frame

    coord = await _central_coordinator(hass, mock_uss)
    coord.digital_model = {
        **coord.digital_model,
        "invalid_reasons": {
            "1": "this function is not supported",
            "10": "not available while the unit is off",
        },
    }
    mock_uss.send.return_value = [
        _central_report(), build_epp_frame(EPP_FRAME_TYPE_REFUSED, b"\x00\x0a"),
    ]
    with pytest.raises(HomeAssistantError, match="while the unit is off"):
        await coord.async_send_control({"humanSensingStatus": 3})
    assert "humanSensingStatus" not in coord.unusable_params
    assert coord.supports_field("humanSensingStatus") is True
    assert coord.last_control["withdrawn"] == []

    # ...whereas a code this product does not publish is the protocol's own "not recognised".
    mock_uss.send.return_value = [
        _central_report(), build_epp_frame(EPP_FRAME_TYPE_REFUSED, b"\x00\x00"),
    ]
    with pytest.raises(HomeAssistantError, match="did not recognise.*withdrawn"):
        await coord.async_send_control({"humanSensingStatus": 3})
    assert "humanSensingStatus" in coord.unusable_params
    assert coord.last_control["refusal_code"] == 0
    assert coord.last_control["withdrawn"] == ["humanSensingStatus"]


async def test_diagnostics_carry_the_command_numbers_and_the_last_answer(
    hass: HomeAssistant, mock_uss
) -> None:
    """The per-attribute command numbers are a per-board registry nothing publishes, and one of
    them is derived rather than observed; the appliance's answer to it is the finding a report
    has to carry, together with the gate that offered it."""
    from custom_components.haismart.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    coord = await _central_coordinator(hass, mock_uss)
    await coord.async_send_control({"onOffStatus": 1})
    controls = (await async_get_config_entry_diagnostics(hass, coord.config_entry))["controls"]
    assert controls["single_param_ids"]["onOffStatus"] == {
        "command": "0x5D01", "provisional": False,
    }
    assert controls["single_param_ids"]["humanSensingStatus"] == {
        "command": "0x5D23", "provisional": True,
    }
    assert controls["paired_commands"] == {}
    assert "humanSensingStatus" in controls["class_carried"]["offered"]
    assert controls["class_carried"]["blocked_by_declared"] == {}
    assert controls["unusable_params"] == []
    last = controls["last_control"]
    assert last["changes"] == {"onOffStatus": 1}
    assert last["refused"] is False and last["reason"] is None
    assert last["provisional"] == [] and last["withdrawn"] == []

    # A cassette that declares the four-sided vanes gives presence's bits to a vane, so the gate
    # drops it -- and the file says which declared attribute did the blocking.
    coord.digital_model = {
        **coord.digital_model,
        "attributes": [*coord.digital_model["attributes"], {"name": "4SidesWindDirection3"}],
    }
    controls = (await async_get_config_entry_diagnostics(hass, coord.config_entry))["controls"]
    assert "humanSensingStatus" not in controls["class_carried"]["offered"]
    assert controls["class_carried"]["blocked_by_declared"] == {
        "humanSensingStatus": ["4SidesWindDirection3"],
    }


async def test_diagnostics_keeps_every_lan_frame(hass: HomeAssistant, mock_uss) -> None:
    """A frame the integration does not decode reaches the diagnostics file: it is counted, keyed
    on frame type and command, and kept as hex, next to the frames that were recognised. That is
    how a module-side push nobody has decoded gets seen."""
    from haismart_hrdp.uss import build_epp_frame, frame_key

    from custom_components.haismart.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    stray = build_epp_frame(0x01, b"\xa0\x01", b"\x00\x01\x00\x2a\x00\x64")
    mock_uss.read.return_value = [mock_uss.frame, stray]
    entry = await _setup(hass)
    diag = await async_get_config_entry_diagnostics(hass, entry)

    frames = diag["lan_frames"]
    assert frames[frame_key(mock_uss.frame)]["role"] == "status report"
    kept = frames[frame_key(stray)]
    assert kept["role"] == "unparsed"
    assert kept["last_hex"] == stray.hex()
    assert kept["length"] == len(stray) and kept["count"] >= 1
    assert "poll" in kept["sessions"]
    assert diag["uss_messages"] == []          # the mocked read opens no socket
    assert isinstance(diag["feature_raw"], dict)


async def test_a_command_that_fails_at_the_connection_is_kept_for_diagnostics(
    hass: HomeAssistant, mock_uss
) -> None:
    """A command that never got an answer is the one an owner most needs to see in a diagnostics
    download, and it left no trace: the connection error was raised before the command was
    recorded. Kept now, with the error, the frame if one was built, and no reply -- before it was
    sent and after, since a dropped connection can come at either point."""
    entry = await _setup(hass)
    coordinator = entry.runtime_data

    mock_uss.send.side_effect = OSError("connection refused")
    with pytest.raises(HomeAssistantError):
        await coordinator.async_send_control({"onOffStatus": 0})

    def _drop_after_building(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        kwargs["build_frame"](mock_uss.send.baseline)
        raise OSError("connection reset by peer")

    mock_uss.send.side_effect = _drop_after_building
    with pytest.raises(HomeAssistantError):
        await coordinator.async_send_control({"onOffStatus": 0})

    before, after = list(coordinator.control_log)[-2:]
    for record in (before, after):
        assert record["changes"] == {"onOffStatus": 0}
        assert record["reply"] == [] and record["refused"] is False
    assert "connection refused" in before["error"] and before["frame"] is None
    assert "connection reset by peer" in after["error"] and after["frame"].startswith("ffff")


async def test_a_command_that_got_an_answer_records_no_error(
    hass: HomeAssistant, mock_uss
) -> None:
    """Every record has the same shape, so a reader can tell the two apart by the field."""
    entry = await _setup(hass)
    coordinator = entry.runtime_data
    await coordinator.async_send_control({"onOffStatus": 0})
    assert list(coordinator.control_log)[-1]["error"] is None


async def test_a_failed_command_s_record_does_not_carry_the_appliance_s_address(
    hass: HomeAssistant, mock_uss
) -> None:
    """A connection error names the address it dialled -- "Connect call failed ('192.168.1.50',
    56800)" -- and diagnostics redact the host everywhere else on purpose: a download attached to a
    public issue must not carry it here either."""
    entry = await _setup(hass)
    coordinator = entry.runtime_data
    host, device = entry.data["host"], entry.data["device_id"]
    mock_uss.send.side_effect = OSError(f"Connect call failed ('{host}', 56800) for {device}")
    with pytest.raises(HomeAssistantError):
        await coordinator.async_send_control({"onOffStatus": 0})
    error = list(coordinator.control_log)[-1]["error"]
    assert host not in error and device.lower() not in error.lower()
    assert "Connect call failed" in error and "REDACTED" in error


async def test_a_command_refused_before_it_is_sent_is_recorded_too(
    hass: HomeAssistant, mock_uss
) -> None:
    """Refusals raised while the frame is being built -- here, no status to seed it from -- end
    the command as surely as a dropped connection, and are kept the same way."""
    entry = await _setup(hass)
    coordinator = entry.runtime_data
    coordinator.last_raw_status = None
    mock_uss.send.baseline = None
    with pytest.raises(HomeAssistantError):
        await coordinator.async_send_control({"onOffStatus": 0})
    record = list(coordinator.control_log)[-1]
    assert record["changes"] == {"onOffStatus": 0} and "no_status" in record["error"]


async def test_a_repeated_failure_is_counted_rather_than_logged_again(
    hass: HomeAssistant, mock_uss
) -> None:
    """The log keeps the last few commands. An automation retrying an unreachable unit would
    otherwise fill it with one failure and push out the attempts worth reading."""
    entry = await _setup(hass)
    coordinator = entry.runtime_data
    await coordinator.async_send_control({"onOffStatus": 0})          # one that worked
    mock_uss.send.side_effect = OSError("host down")
    for _ in range(15):
        with pytest.raises(HomeAssistantError):
            await coordinator.async_send_control({"onOffStatus": 1})
    log = list(coordinator.control_log)
    assert log[-1]["repeats"] == 15 and log[-1]["error"].endswith("host down")
    assert log[-2]["error"] is None                                  # still there


async def test_gateway_refresh_follows_a_stored_retained_flag(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """Issue #22: a retained account (``identify`` not "1") re-keys against gw-sea whatever its
    region -- on gw-sgp every one of its appliances answers ``errNo=15``."""
    from unittest.mock import patch

    from haismart_extractor import LocalKey

    entry = _entry(
        cloud_client_id="A1B2C3D4E5F6A1B2C3D4E5F6A1B2C3D4",
        access_token="tok-abc",   # token direct -> gateway branch, no cloud refresh needed
        zone_info="60",
        identify="0",
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    mock_uss.read.return_value = []
    mock_uss.read.side_effect = None
    mock_uss.probe.return_value = 5

    seen: dict[str, str] = {}

    def _refresh(creds, _device_id, **_kw):
        seen["host"] = creds.host
        mock_uss.read.return_value = [mock_uss.frame]
        return LocalKey(key="ffeeddccbbaa99887766554433221100", version=5)

    with patch(
        "custom_components.haismart.coordinator.get_localkey_via_gateway", side_effect=_refresh
    ):
        await _tick(hass, freezer)
        await _tick(hass, freezer)
        await hass.async_block_till_done()

    assert seen.get("host") == "gw-sea.haieriot.net"


async def test_a_refresh_reply_that_reports_the_flag_is_followed_and_kept(
    hass: HomeAssistant, mock_uss, freezer
) -> None:
    """An entry that never stored the flag learns it from the token refresh (the app re-reads it
    there too): the key fetch that follows goes to the centre the reply names, and the flag is
    kept so the next refresh starts there."""
    import json
    from unittest.mock import patch

    from haismart_extractor import LocalKey
    from haismart_extractor.cloud import Response

    from custom_components.haismart.const import CONF_IDENTIFY

    entry = _entry(
        cloud_client_id="A1B2C3D4E5F6A1B2C3D4E5F6A1B2C3D4",
        refresh_token="2_RT",
        zone_info="60",
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    mock_uss.read.return_value = []
    mock_uss.read.side_effect = None
    mock_uss.probe.return_value = 5

    urls: list[str] = []

    async def transport(req):
        urls.append(req.url)
        return Response(200, json.dumps({"retCode": "00000", "data": {"tokenInfo": {
            "accountToken": "tok-new", "refreshToken": "2_RT", "identify": "0"}}}))

    seen: dict[str, str] = {}

    def _refresh(creds, _device_id, **_kw):
        seen["host"] = creds.host
        mock_uss.read.return_value = [mock_uss.frame]
        return LocalKey(key="ffeeddccbbaa99887766554433221100", version=5)

    with patch(
        "custom_components.haismart.coordinator.get_localkey_via_gateway", side_effect=_refresh
    ), patch(
        "custom_components.haismart.coordinator.async_cloud_transport", return_value=transport
    ):
        await _tick(hass, freezer)
        await _tick(hass, freezer)
        await hass.async_block_till_done()

    assert any(u.endswith("/accounts/v1/user/refreshToken") for u in urls), urls
    assert seen.get("host") == "gw-sea.haieriot.net"
    assert entry.data[CONF_IDENTIFY] == "0"
