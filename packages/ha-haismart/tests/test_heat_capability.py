"""Heat on a unit whose report carries no heat-capability flag (issue #23).

Most report families state the unit's heat capability in every status frame (`acType`), and the
climate entity follows it. Two do not: compact-12 and japan-wall publish no such field. Without the
device's own model -- an entry added with a hand-entered key, whose model number did not resolve --
nothing said whether the unit can heat, so Heat was never offered, even while the unit was heating.

compact-12 is a mixed family (273 of its 482 catalogued products heat, 209 do not), so a family-wide
default is wrong for one or the other. What settles it is the unit itself: a unit that reports it is
in heat mode can heat. That is recorded on the entry, so Heat stays offered after the unit moves to
another mode and after a restart.
"""
from __future__ import annotations

from conftest import make_compact12_frame
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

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


def _entry(**data) -> MockConfigEntry:
    # A hand-made entry: no account, no digital model, and a model number that resolved to no
    # product -- kept verbatim, which is what the config flow does with an unrecognised answer.
    return MockConfigEntry(
        domain=DOMAIN,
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
