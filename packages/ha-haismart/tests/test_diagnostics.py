"""What the diagnostics file must NOT carry.

It is the artefact users are told to attach to public GitHub issues, so all of it is published.
The credentials are covered in test_init; these are the identifying values that slipped past them.
"""
from __future__ import annotations

import json

from ha_compat import MockConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.haismart.const import (
    CONF_DEVICE_ID,
    CONF_DIGITAL_MODEL,
    CONF_HOST,
    CONF_LOCAL_KEY,
    CONF_LOCALKEY_VERSION,
    CONF_PRODUCT_CODE,
    DOMAIN,
)
from custom_components.haismart.diagnostics import async_get_config_entry_diagnostics

HOST = "192.168.1.50"
# A marker planted inside the model JSON: `async_redact_data` walks dicts, not the strings the
# entry stores them in, so a key-based rule on the inner field could never have caught it.
MODEL_MARKER = "DEVICE-IDENTIFYING-0123456789"


def _model() -> dict:
    from conftest import heat_capable_digital_model

    return {**heat_capable_digital_model(), "deviceId": MODEL_MARKER}


async def _diag(hass: HomeAssistant, model_json: str | None = None) -> dict:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Downstairs AC",
        unique_id="A1B2C3D4E5F6",
        data={
            CONF_HOST: HOST,
            CONF_DEVICE_ID: "A1B2C3D4E5F6",
            CONF_LOCAL_KEY: "00112233445566778899aabbccddeeff",
            CONF_PRODUCT_CODE: "AAC1UKZ01",
            CONF_LOCALKEY_VERSION: 4,
            CONF_DIGITAL_MODEL: json.dumps(_model()) if model_json is None else model_json,
        },
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return await async_get_config_entry_diagnostics(hass, entry)


async def test_the_lan_address_is_redacted_everywhere(hass: HomeAssistant, mock_uss) -> None:
    """The entry's host and the address the AC reports for itself are the same fact: where on the
    owner's network the unit sits. Neither helps a maintainer; `host_matches` carries the only thing
    the reported one was there to show."""
    diag = await _diag(hass)
    assert diag["entry"][CONF_HOST] == "**REDACTED**"
    assert diag["cloud"]["reported_host"] == "**REDACTED**"
    assert diag["cloud"]["host_matches"] is True, "the comparison must survive the redaction"
    assert HOST not in json.dumps(diag)


async def test_a_moved_unit_is_still_flagged_after_redaction(
    hass: HomeAssistant, mock_uss
) -> None:
    from haismart_hrdp.udiscovery import DeviceInfo

    mock_uss.cloud.return_value = DeviceInfo(
        device_id="A1B2C3D4E5F6", host="192.168.1.77", port=56800, cloud_state=1000
    )
    diag = await _diag(hass)
    assert diag["cloud"]["host_matches"] is False
    assert "192.168.1.77" not in json.dumps(diag)


async def test_the_stored_model_keeps_its_tables_and_loses_device_ids(
    hass: HomeAssistant, mock_uss
) -> None:
    """The model's alarm, refusal-reason and constraint tables are the only copy in the file, and
    faults and refusals on appliances nobody here owns are decoded from them, so the model stays.
    A per-device id inside it is redacted. That needs the JSON string parsed:
    `async_redact_data` walks dicts, not the strings the entry stores them in."""
    diag = await _diag(hass)
    kept = json.loads(diag["entry"][CONF_DIGITAL_MODEL])
    assert kept.pop("deviceId") == "**REDACTED**"
    assert MODEL_MARKER not in json.dumps(diag)
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    stored = json.loads(entry.data[CONF_DIGITAL_MODEL])
    del stored["deviceId"]
    assert kept == stored, "everything but the identifier is kept, as stored"
    assert diag["digital_model"], "the summary is what maintainers read, and it must remain"


async def test_a_model_with_no_identifier_is_published_as_stored(
    hass: HomeAssistant, mock_uss
) -> None:
    """A maintainer tool reads this field with `json.loads`: it stays a string, byte for byte."""
    from conftest import heat_capable_digital_model

    diag = await _diag(hass, json.dumps(heat_capable_digital_model()))
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    assert diag["entry"][CONF_DIGITAL_MODEL] == entry.data[CONF_DIGITAL_MODEL]


async def test_a_model_that_does_not_parse_is_redacted_whole(
    hass: HomeAssistant, mock_uss
) -> None:
    diag = await _diag(hass, '{"deviceId": "' + MODEL_MARKER)
    assert diag["entry"][CONF_DIGITAL_MODEL] == "**REDACTED**"
    assert MODEL_MARKER not in json.dumps(diag)


# --- The device ID inside the frames -------------------------------------------------------------
# Some Wi-Fi modules put the device ID inside the report envelope itself, as ASCII in a 32-byte
# field at bytes 40-71 (`00002715`, 36 zero bytes, the ID, BE32 sequence, BE32 length, then the
# frame at byte 80) -- the layout of the outbound op request. Issue #23's module used it in all 8
# envelopes its diagnostics kept, and so did one of issue #12's captures. The frames are kept as hex
# for offset work, so redacting the entry's `device_id` key alone left the value readable in each.
DEVICE_ID = "A1B2C3D4E5F6"


def _with_device_id(frame: bytes, device_id: bytes = DEVICE_ID.encode()) -> bytes:
    """``frame`` with its envelope rewritten to the layout that carries the device ID."""
    out = bytearray(frame)
    assert not any(out[4:80]), "the synthetic report's envelope is zero past the type"
    out[40:40 + len(device_id)] = device_id
    return bytes(out)


def _identifying_forms(device_id: str) -> list[str]:
    """Every way the ID can read in a hex dump: its ASCII in either case, and its raw bytes."""
    return [
        device_id.encode().hex(),
        device_id.lower().encode().hex(),
        device_id.lower(),          # the raw six bytes of a MAC, hex-encoded
    ]


async def test_the_device_id_inside_the_frames_is_masked(hass: HomeAssistant, mock_uss) -> None:
    """Every frame the file keeps -- the report, the LAN frame table, a command's reply -- has the
    ID's bytes replaced, at its own length, so every offset a maintainer works from still holds."""
    from conftest import make_status_frame

    report = _with_device_id(make_status_frame())
    mock_uss.read.return_value = [report]
    mock_uss.send.return_value = [report]
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Downstairs AC",
        unique_id=DEVICE_ID,
        data={
            CONF_HOST: HOST,
            CONF_DEVICE_ID: DEVICE_ID,
            CONF_LOCAL_KEY: "00112233445566778899aabbccddeeff",
            CONF_PRODUCT_CODE: "AAC1UKZ01",
            CONF_LOCALKEY_VERSION: 4,
        },
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await hass.services.async_call(
        "climate", "set_temperature",
        {"entity_id": "climate.downstairs_ac", "temperature": 25}, blocking=True,
    )
    diag = await async_get_config_entry_diagnostics(hass, entry)

    dumped = json.dumps(diag).lower()
    for form in _identifying_forms(DEVICE_ID):
        assert form not in dumped, f"the device ID is readable in the file as {form}"
    masked = report[:40] + b"X" * len(DEVICE_ID) + report[40 + len(DEVICE_ID):]
    assert diag["last_raw_status"] == masked.hex(), "only the ID's bytes change"
    (kept,) = [f for f in diag["lan_frames"].values() if f.get("length") == len(report)]
    assert kept["last_hex"] == masked.hex()
    assert diag["controls"]["last_control"]["reply"] == [masked.hex()]
    assert diag["state"]["target_temperature"] == 24.0, "the decode itself is untouched"


async def test_the_owners_envelope_passes_through_byte_for_byte(
    hass: HomeAssistant, mock_uss
) -> None:
    """The envelope most modules send (`…4e56…`, our own units among them) holds no text; nothing in
    it is touched. Known case beside the masked one, so the mask cannot pass by blanking frames."""
    from conftest import make_status_frame
    from haismart_hrdp.uss import CAE_REPORT_PREFIX

    report = bytearray(make_status_frame())
    report[:78] = CAE_REPORT_PREFIX
    report[40:52] = b"\x01" * 12          # bytes, not text: nothing identifies itself here
    mock_uss.read.return_value = [bytes(report)]
    diag = await _diag(hass)
    assert diag["last_raw_status"] == bytes(report).hex()


def test_every_form_of_the_id_is_masked_wherever_it_rides() -> None:
    """The ID in any case, as raw bytes, in prose, and identifiers the entry does NOT hold sitting
    in an envelope header -- each masked; everything else as it was."""
    from haismart_hrdp.uss import CAE_REPORT_PREFIX

    from custom_components.haismart.diagnostics import mask_device_id

    lower = b"\x00" * 20 + DEVICE_ID.lower().encode() + b"\x00" * 4
    raw = b"\xab" * 8 + bytes.fromhex(DEVICE_ID) + b"\xab" * 8
    other = _with_device_id(b"\x00\x00\x27\x15" + bytes(123), b"0007A8000042")
    # Issue #21's module: a 10-character id in a TLV (`06 0a`) of the common `…4e56…` header.
    tlv = bytes.fromhex("00002715000000004e560100000302000005080000000000000000060a")
    # Text in the frame itself is the appliance's (a washer's programme name), not the module's.
    issue21 = (tlv + b"0A1B2C3D4E").ljust(80, b"\x00") + bytes.fromhex("ffff0a") + b"COTTON-40"
    # Issue #23's module sends its family id as text: kept, it is the same on every such unit.
    uplus = "3030303030303030303030303030303038303830303030303030303431343130"
    out = mask_device_id(
        {
            "a": [lower.hex(), raw.hex().upper()],
            "b": {"c": other.hex(), "n": 3, "none": None, "d": issue21.hex()},
            "error": f"OSError: device {DEVICE_ID.lower()} did not answer",
            "short": "4d09",
            "ours": CAE_REPORT_PREFIX.hex(),
            "uplus": uplus,
        },
        DEVICE_ID,
    )
    assert out["a"][0] == (b"\x00" * 20 + b"X" * 12 + b"\x00" * 4).hex()
    assert out["a"][1] == (b"\xab" * 8 + b"X" * 6 + b"\xab" * 8).hex().upper(), "case is kept"
    assert out["b"]["c"] == (b"\x00\x00\x27\x15" + bytes(36) + b"X" * 12 + bytes(75)).hex()
    assert out["b"]["d"] == (
        (tlv + b"X" * 10).ljust(80, b"\x00") + bytes.fromhex("ffff0a") + b"COTTON-40"
    ).hex(), "only the envelope header is searched for text"
    assert out["uplus"] == uplus, "text outside an envelope is not an identifier by itself"
    assert out["b"]["n"] == 3 and out["b"]["none"] is None
    assert out["error"] == "OSError: device **REDACTED** did not answer"
    assert out["short"] == "4d09"
    assert out["ours"] == CAE_REPORT_PREFIX.hex(), "our own units' header holds no text"
    assert mask_device_id({"x": "abc"}, None) == {"x": "abc"}, "no ID: nothing to mask by value"
