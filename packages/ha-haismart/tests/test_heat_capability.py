"""Heat on a unit with no model of its own (issue #23).

Without the device's model -- an entry added with a hand-entered key whose model question was
skipped or did not resolve -- nothing vouched for Heat, so it was never offered, even while the
unit was heating. The report's heat-capability bit (`acType`) cannot fill the gap: it is evidence
in one direction only (set = cooling-only), and compact-12 and japan-wall carry none at all.
compact-12 is a mixed family (of its catalogued products with a model, 273 heat and 209 do not),
so a family-wide default is wrong for one group or the other.

What settles it is the unit itself: one that reports it is in heat mode can heat. That is recorded
on the entry, so Heat stays offered after the unit moves to another mode and after a restart.
"""
from __future__ import annotations

from conftest import make_compact12_frame
from ha_compat import MockConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.haismart.const import (
    CONF_DEVICE_ID,
    CONF_HOST,
    CONF_LOCAL_KEY,
    CONF_LOCALKEY_VERSION,
    CONF_PRODUCT_CODE,
    CONF_UPLUS_ID,
    DOMAIN,
)

CLIMATE = "climate.ducted_ac"
_HEAT_EPP = 2   # compact-12's own code for heat (its stdCode:eppValue table: STD 4 -> EPP 2)
_COOL_EPP = 1


def _entry(options: dict | None = None, **data) -> MockConfigEntry:
    # A hand-made entry: no account, no digital model, and a model number that resolved to no
    # product -- kept verbatim, which is what the config flow does with an unrecognised answer.
    return MockConfigEntry(
        domain=DOMAIN,
        options=options or {},
        title="Ducted AC",
        unique_id="A1B2C3D4E5F6",
        data={
            CONF_HOST: "192.168.1.50",
            CONF_DEVICE_ID: "A1B2C3D4E5F6",
            CONF_LOCAL_KEY: "00112233445566778899aabbccddeeff",
            CONF_LOCALKEY_VERSION: 4,
            **data,
        },
    )


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> MockConfigEntry:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _report(mode_epp: int) -> bytes:
    return make_compact12_frame(power=True, mode_epp=mode_epp)


async def test_a_unit_reporting_heat_is_offered_heat(hass: HomeAssistant, mock_uss) -> None:
    """The reporter's case: heating, and Heat missing from the modes it can be given."""
    mock_uss.read.return_value = [_report(_HEAT_EPP)]
    await _setup(hass, _entry(**{CONF_PRODUCT_CODE: "AD24"}))

    climate = hass.states.get(CLIMATE)
    assert climate.state == "heat"
    assert "heat" in climate.attributes["hvac_modes"]


async def test_heat_stays_offered_once_the_unit_moves_to_another_mode(
    hass: HomeAssistant, mock_uss
) -> None:
    """Offering Heat only while the unit is heating would take away the way back to it."""
    mock_uss.read.return_value = [_report(_HEAT_EPP)]
    entry = await _setup(hass, _entry(**{CONF_PRODUCT_CODE: "AD24"}))

    mock_uss.read.return_value = [_report(_COOL_EPP)]
    mock_uss.send.baseline = _report(_COOL_EPP)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    climate = hass.states.get(CLIMATE)
    assert climate.state == "cool"
    assert "heat" in climate.attributes["hvac_modes"]


async def test_heat_seen_once_is_remembered_across_a_restart(
    hass: HomeAssistant, mock_uss
) -> None:
    """It is a fact about the hardware, so it is kept on the entry rather than in memory."""
    mock_uss.read.return_value = [_report(_HEAT_EPP)]
    entry = await _setup(hass, _entry(**{CONF_PRODUCT_CODE: "AD24"}))

    mock_uss.read.return_value = [_report(_COOL_EPP)]
    mock_uss.send.baseline = _report(_COOL_EPP)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    climate = hass.states.get(CLIMATE)
    assert climate.state == "cool"
    assert "heat" in climate.attributes["hvac_modes"]


async def test_heat_can_then_be_selected_and_reaches_the_wire(
    hass: HomeAssistant, mock_uss
) -> None:
    """Offering the mode is only half of it: selecting it must send the family's heat code."""
    mock_uss.read.return_value = [_report(_HEAT_EPP)]
    entry = await _setup(hass, _entry(**{CONF_PRODUCT_CODE: "AD24"}))
    mock_uss.read.return_value = [_report(_COOL_EPP)]
    mock_uss.send.baseline = _report(_COOL_EPP)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    # Offered first: an older Home Assistant only warns about a mode the entity does not list, so
    # the call below would go through either way and would prove nothing on its own.
    assert "heat" in hass.states.get(CLIMATE).attributes["hvac_modes"]
    await hass.services.async_call(
        "climate", "set_hvac_mode", {"entity_id": CLIMATE, "hvac_mode": "heat"}, blocking=True
    )
    words = mock_uss.send.last_frame[12:-1]
    assert mock_uss.send.last_frame[10:12] == b"\x4d\x5f"
    assert int.from_bytes(words[(6 - 1) * 2:(6 - 1) * 2 + 2], "big") == _HEAT_EPP


async def test_a_unit_never_seen_heating_is_not_offered_heat(
    hass: HomeAssistant, mock_uss
) -> None:
    """209 of compact-12's catalogued products cannot heat: no evidence, no Heat button."""
    mock_uss.read.return_value = [_report(_COOL_EPP)]
    entry = await _setup(hass, _entry(**{CONF_PRODUCT_CODE: "AD24"}))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert "heat" not in hass.states.get(CLIMATE).attributes["hvac_modes"]


async def test_an_entry_with_no_product_code_still_reads_heat(
    hass: HomeAssistant, mock_uss
) -> None:
    """Skipping the model question leaves no product code at all.

    The entry then falls back to a built-in profile of a cooling-only unit, which has no name for
    the heat code -- so a heating unit read as no mode at all, as well as offering no Heat.
    """
    mock_uss.read.return_value = [_report(_HEAT_EPP)]
    await _setup(hass, _entry())

    climate = hass.states.get(CLIMATE)
    assert climate.state == "heat"
    assert "heat" in climate.attributes["hvac_modes"]


async def test_a_partial_decode_records_nothing(hass: HomeAssistant, mock_uss) -> None:
    """An unrecognised report is decoded from where the classic family keeps each field, which on
    that report can be any byte -- and a record is permanent, so it is not made from one."""
    from conftest import make_status_frame

    unrecognised = make_status_frame(mode_code=4) + b"\x00"
    mock_uss.read.return_value = [unrecognised]
    entry = await _setup(hass, _entry())

    state = entry.runtime_data.data
    assert state["partial"] is True and state["operation_mode"] == "4"
    assert not entry.runtime_data.heat_seen


async def test_the_unit_s_own_flag_decides_where_its_report_has_one(
    hass: HomeAssistant, mock_uss
) -> None:
    """A report that states the unit cannot heat is not overruled by its mode byte."""
    from conftest import make_status_frame
    from haismart_hrdp import STATUS_LAYOUTS

    frame = bytearray(make_status_frame(mode_code=4))
    frame[STATUS_LAYOUTS[len(frame)].outdoor_temp + 1] |= 0x80     # acType: cooling-only
    mock_uss.read.return_value = [bytes(frame)]
    entry = await _setup(hass, _entry())

    assert entry.runtime_data.data["heat_capable"] is False
    assert not entry.runtime_data.heat_seen
    assert "heat" not in hass.states.get(CLIMATE).attributes["hvac_modes"]


# A real compact-12 report (issue #4: an HSU-12HFMF cooling at 22 with the fan on low), one of the
# frames the family's read map was validated against. Only its mode word is changed below.
_ISSUE4_COOL = bytes.fromhex(
    "00002715000000004e5601000003020000040100000000000000000000000000000000000000000000000000"
    "000000000000000000000000000000000000000000000000000000000000000000000025ffff220000000000"
    "01066d01001b003c000f00000000000100030000000100000000000608"
)


def _in_heat(frame: bytes) -> bytes:
    patched = bytearray(frame)
    patched[92 + (6 - 1) * 2:92 + 6 * 2] = _HEAT_EPP.to_bytes(2, "big")    # word 6: operationMode
    return bytes(patched)


async def test_a_real_report_in_heat_is_offered_heat(hass: HomeAssistant, mock_uss) -> None:
    """The same path on a unit's own report rather than one built here: every other word is real,
    so a field that made the decode partial, or carried a capability flag, would show."""
    mock_uss.read.return_value = [_in_heat(_ISSUE4_COOL)]
    entry = await _setup(hass, _entry(**{CONF_PRODUCT_CODE: "AD24"}))

    state = entry.runtime_data.data
    assert state["layout"] == "compact12" and not state.get("partial")
    assert state.get("heat_capable") is None     # this family's report carries no flag
    assert entry.runtime_data.heat_seen
    climate = hass.states.get(CLIMATE)
    assert climate.state == "heat"
    assert "heat" in climate.attributes["hvac_modes"]


async def test_a_code_the_appliance_contradicts_does_not_choose_its_profile(
    hass: HomeAssistant, mock_uss
) -> None:
    """Early setups stored this project's own product code for appliances that declared none.

    Where the appliance's own identifier says it is something else, that code already stops choosing
    its rules; it must stop choosing its mode names too. Its profile is a cooling-only unit's, which
    has no name for heat, so a heating compact-12 unit read as no mode and was never offered Heat.
    """
    mock_uss.read.return_value = [_in_heat(_ISSUE4_COOL)]
    await _setup(hass, _entry(**{
        CONF_PRODUCT_CODE: "AAC1UKZ01",
        CONF_UPLUS_ID: "00000000000000008080000000041410",   # the compact-12 family's own id
    }))

    climate = hass.states.get(CLIMATE)
    assert climate.state == "heat"
    assert "heat" in climate.attributes["hvac_modes"]


async def test_an_identifier_learned_from_the_unit_also_retires_a_contradicted_code(
    hass: HomeAssistant, mock_uss
) -> None:
    """The same early setups stored no identifier either, so nothing could contradict the code --
    until the unit announces its own, which it does on the first poll. The profile has to follow
    that at once, not at the next restart: the first reading is the one the entity is built from."""
    from haismart_hrdp.udiscovery import DeviceInfo

    mock_uss.cloud.return_value = DeviceInfo(
        device_id="A1B2C3D4E5F6", host="192.168.1.50", port=56800,
        uplus_id="00000000000000008080000000041410",
    )
    mock_uss.read.return_value = [_in_heat(_ISSUE4_COOL)]
    entry = await _setup(hass, _entry(**{CONF_PRODUCT_CODE: "AAC1UKZ01"}))

    assert entry.data[CONF_UPLUS_ID] == "00000000000000008080000000041410"
    climate = hass.states.get(CLIMATE)
    assert climate.state == "heat"
    assert "heat" in climate.attributes["hvac_modes"]


# --- the heat-capability bit is evidence in ONE direction only ------------------------------------
# A cooling-only unit sets it; a heat pump leaves it clear -- and so does a unit whose report has
# the bit at a place nothing writes. Issue #5's and a Discord user's HSU-12KCROC(IN) (product
# AAD180E00) both read it clear, and that product's own model lists no heat. So a clear bit takes
# Heat away from nothing and adds it to nothing; what adds it, without a model, is the unit having
# been seen in heat mode.

async def test_a_clear_heat_bit_alone_does_not_offer_heat(hass: HomeAssistant, mock_uss) -> None:
    from conftest import make_extended36_frame

    mock_uss.read.return_value = [make_extended36_frame(mode_code=1)]
    entry = await _setup(hass, _entry(**{CONF_PRODUCT_CODE: "AD24"}))

    assert entry.runtime_data.data["heat_capable"] is True     # the bit is clear
    assert "heat" not in hass.states.get(CLIMATE).attributes["hvac_modes"]


async def test_a_unit_with_the_bit_clear_seen_in_heat_mode_is_offered_heat(
    hass: HomeAssistant, mock_uss
) -> None:
    from conftest import make_extended36_frame

    mock_uss.read.return_value = [make_extended36_frame(mode_code=4)]
    entry = await _setup(hass, _entry(**{CONF_PRODUCT_CODE: "AD24"}))

    assert entry.runtime_data.heat_seen
    climate = hass.states.get(CLIMATE)
    assert climate.state == "heat"
    assert "heat" in climate.attributes["hvac_modes"]


async def test_a_mode_the_entity_does_not_offer_is_refused_before_anything_is_sent(
    hass: HomeAssistant, mock_uss
) -> None:
    """Newer Home Assistant refuses it for us; an older one only warns and passes it on. Refused
    here on every version -- and that matters beyond tidiness: a unit seen in heat mode is the
    evidence Heat rests on, so Home Assistant's own command must never be what put it there."""
    import pytest
    from homeassistant.components.climate import HVACMode
    from homeassistant.exceptions import ServiceValidationError

    mock_uss.read.return_value = [_report(_COOL_EPP)]
    await _setup(hass, _entry(**{CONF_PRODUCT_CODE: "AD24"}))
    assert "heat" not in hass.states.get(CLIMATE).attributes["hvac_modes"]

    for service, data in (
        ("set_hvac_mode", {"hvac_mode": "heat"}),
        ("set_temperature", {"temperature": 24, "hvac_mode": "heat"}),
    ):
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                "climate", service, {"entity_id": CLIMATE, **data}, blocking=True
            )
    # A newer core refuses the service call itself, before the entity is reached -- so ask the
    # entity directly too: its own check is the one an older core relies on.
    entity = hass.data["climate"].get_entity(CLIMATE)
    with pytest.raises(ServiceValidationError):
        entity._hvac_mode_changes(HVACMode.HEAT)
    assert mock_uss.send.await_count == 0


async def test_heat_reported_in_a_command_s_echo_is_recorded(
    hass: HomeAssistant, mock_uss
) -> None:
    """The unit put into heat at its own remote, then given a setpoint from here before the next
    poll: the answer to that command is the unit's own report, and it says heat."""
    mock_uss.read.return_value = [_report(_COOL_EPP)]
    entry = await _setup(hass, _entry(**{CONF_PRODUCT_CODE: "AD24"}))
    assert not entry.runtime_data.heat_seen

    heating = _report(_HEAT_EPP)
    mock_uss.send.baseline = heating
    mock_uss.send.return_value = [heating]
    await hass.services.async_call(
        "climate", "set_temperature", {"entity_id": CLIMATE, "temperature": 23}, blocking=True
    )

    assert entry.runtime_data.heat_seen
    assert "heat" in hass.states.get(CLIMATE).attributes["hvac_modes"]


async def test_an_appliance_known_not_to_be_an_ac_records_nothing(
    hass: HomeAssistant, mock_uss
) -> None:
    """Its owner said it is not an air conditioner: whatever its report reads as, no AC
    capability is learned from it."""
    from custom_components.haismart.const import CONF_APPLIANCE_KIND, KIND_NOT_AIR_CONDITIONER

    mock_uss.read.return_value = [_report(_HEAT_EPP)]
    entry = await _setup(hass, _entry(
        options={CONF_APPLIANCE_KIND: KIND_NOT_AIR_CONDITIONER}, **{CONF_PRODUCT_CODE: "AD24"},
    ))

    assert entry.runtime_data.known_not_air_conditioner
    assert not entry.runtime_data.heat_seen


async def test_diagnostics_name_the_code_that_chose_the_profile(
    hass: HomeAssistant, mock_uss
) -> None:
    """A fallback code chose nothing, so it must not stand beside the profile as if it had --
    least of all beside a generic one listing a heat code that product does not have."""
    from custom_components.haismart.diagnostics import async_get_config_entry_diagnostics

    mock_uss.read.return_value = [_report(_COOL_EPP)]
    entry = await _setup(hass, _entry())
    diag = await async_get_config_entry_diagnostics(hass, entry)

    assert diag["profile"]["product_code"] is None
    assert diag["profile"]["modes_authoritative"] is False


async def test_the_reporter_s_own_entry_is_offered_heat_once_seen_in_heat(
    hass: HomeAssistant, mock_uss
) -> None:
    """The entry exactly as issue #23 describes it: the model number given at setup, no model, and
    the identifier the unit's discovery reply gave -- its module sends the family id as TEXT, so
    the hex of its bytes spells the id in ASCII (``30`` = "0") rather than being the id."""
    uplus_as_text_hex = b"00000000000000008080000000041410".hex()
    assert uplus_as_text_hex.startswith("3030") and uplus_as_text_hex.endswith("3130")

    mock_uss.read.return_value = [_in_heat(_ISSUE4_COOL)]
    entry = await _setup(hass, _entry(**{
        CONF_PRODUCT_CODE: "AD24", CONF_UPLUS_ID: uplus_as_text_hex,
    }))

    climate = hass.states.get(CLIMATE)
    assert climate.state == "heat"
    assert "heat" in climate.attributes["hvac_modes"]
    assert entry.runtime_data.heat_seen


async def test_heat_chosen_here_on_a_unit_whose_model_offers_it_records_nothing(
    hass: HomeAssistant, mock_uss
) -> None:
    """The model already vouches for Heat, so there is nothing to learn -- and Heat selected from
    Home Assistant must never become the evidence Heat is offered on without a model."""
    import json

    from conftest import heat_capable_digital_model, make_status_frame

    mock_uss.read.return_value = [make_status_frame(mode_code=1)]
    entry = await _setup(hass, _entry(**{
        CONF_PRODUCT_CODE: "AD24", "digital_model": json.dumps(heat_capable_digital_model()),
    }))
    assert "heat" in hass.states.get(CLIMATE).attributes["hvac_modes"]

    heating = make_status_frame(mode_code=4)
    mock_uss.send.baseline = heating
    mock_uss.send.return_value = [heating]
    await hass.services.async_call(
        "climate", "set_hvac_mode", {"entity_id": CLIMATE, "hvac_mode": "heat"}, blocking=True
    )

    assert hass.states.get(CLIMATE).state == "heat"
    assert not entry.runtime_data.heat_seen
