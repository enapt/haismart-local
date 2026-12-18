"""Diagnostics: a redacted snapshot for bug reports."""
from __future__ import annotations

import json
import logging
import re
from functools import partial
from typing import Any

from .vendor.haismart_hrdp import (
    STATUS_LAYOUTS,
    declared_attribute_names,
    declared_order,
    derive_status_layout,
    device_type_class,
    probe_handshake_reply,
    probe_layout,
    rules_for_product,
    select_wire_model,
    uplus_class,
)
from .vendor.haismart_hrdp.features import raw_enum_values
from .vendor.haismart_hrdp.udiscovery import CLOUD_STATES
from .vendor.haismart_hrdp.uss import EXTENDED_STATUS_FRAME_TYPES, parse_full_status
from homeassistant.components.diagnostics import REDACTED, async_redact_data
from homeassistant.core import HomeAssistant

from .const import (
    CONF_ACCESS_TOKEN,
    CONF_APP_TYPE,
    CONF_APPLIANCE_KIND,
    CONF_CLOUD_CLIENT_ID,
    CONF_DEVICE_ID,
    CONF_DIGITAL_MODEL,
    CONF_GATEWAY_PASSWORD,
    CONF_GATEWAY_USERNAME,
    CONF_HOST,
    CONF_LOCAL_KEY,
    CONF_PRODUCT_CODE,
    CONF_REFRESH_TOKEN,
    DEFAULT_PRODUCT_CODE,
    EXTENDED_MISSES,
    READ_TIMEOUT,
)
from .coordinator import HaismartConfigEntry

_LOGGER = logging.getLogger(__name__)

# Diagnostics is the artefact users are told to attach to GitHub issues, so this list has to cover
# EVERY credential in `entry.data`. It once redacted only the localKey and the deviceId while
# leaving the account tokens in the clear — and `refresh_token` is durable and reusable, so
# publishing one grants indefinite access to the whole Haier account and every AC on it.
# The deviceId stays redacted even though it is only the Wi-Fi MAC and not a credential: it is a
# stable device identifier, and nothing here needs it. ⚠️ Redacting the KEY is not enough: some
# modules carry the ID inside every frame they send (see `mask_device_id`), and the frames are kept
# as hex for offset work, so the finished file is masked by value as well.
# The host is where on the owner's LAN the unit sits: identifying, and no help with a decode.
# The digital model is NOT listed: it is the only copy in the file of the model's `alarms`,
# `invalid_reasons`, `constraints` and `modifiers` (`_model_summary` keeps only the value ranges),
# and refusals and faults on appliances nobody here owns are decoded from those tables. It is stored
# as a JSON STRING, which `async_redact_data` cannot walk into, so `_redacted_model` parses it and
# redacts `MODEL_TO_REDACT` inside. `device_map` is not listed: it is the class's published byte
# map, keyed on the typeid `report.uplus_id` already states.
TO_REDACT = {
    CONF_HOST,
    CONF_LOCAL_KEY,
    CONF_REFRESH_TOKEN,
    CONF_ACCESS_TOKEN,
    CONF_CLOUD_CLIENT_ID,
    CONF_GATEWAY_USERNAME,
    CONF_GATEWAY_PASSWORD,
    CONF_DEVICE_ID,
    "unique_id",
}

# Per-device identifiers a cloud model could carry. None of the models users have attached to
# issues carries one: the only identifier in them is the product's typeid (`uPlusId`), which is
# not per device. This guards the shape, not an observation.
MODEL_TO_REDACT = {"deviceId", "devId", "deviceMac", "mac", "macAddress", "sn", "serialNumber"}


def _redacted_model(raw: Any) -> Any:
    """The stored model JSON with any per-device identifier redacted inside it.

    Still a JSON string, as stored, so a tool reading the file parses it the same way. A string
    that does not parse is redacted whole: nothing inside it can be vouched for.
    """
    if not isinstance(raw, str):
        return raw
    try:
        model = json.loads(raw)
    except ValueError:
        return REDACTED
    return json.dumps(async_redact_data(model, MODEL_TO_REDACT))


#: A string the file holds as hex: every kept frame is one.
_HEX_STRING = re.compile(r"(?:[0-9a-fA-F]{2})+")
#: A decrypted frame opens with an 80-byte envelope: type `0x2714` (an op request) or `0x2715` (a
#: report), a header, a BE32 counter at bytes 72-75, a BE32 length at 76-79, then the frame. Some
#: modules carry an identifier as text inside the header. Issue #23's module puts the device ID as
#: ASCII in a 32-byte field at bytes 40-71, after 36 zero bytes (the op request's own layout), and
#: one of issue #12's captures does the same. Issue #21's module puts a 10-character id in a TLV
#: (`06 0a`) of the common `…4e56…` header. The header of our own units holds no text: its longest
#: printable run is `NV`.
_ENVELOPE_TYPES = (b"\x00\x00\x27\x14", b"\x00\x00\x27\x15")
_ENVELOPE_HEADER = range(4, 72)
#: Text in an envelope header: a run of printable bytes this long or longer is masked. The
#: identifiers seen there are 10 and 12 characters long.
_ENVELOPE_TEXT = re.compile(rb"[\x21-\x7e]{6,}")
#: What a masked byte becomes. Not zero: a masked field must not read as an empty one.
_MASK_BYTE = ord("X")
#: Shorter than this, a value could match frame bytes by coincidence. Every device ID seen is 12
#: characters or more (a MAC; 24 on the one television reported).
_MIN_ID_BYTES = 6


def _id_patterns(device_id: str | None) -> list[re.Pattern[bytes]]:
    """The device ID as it can appear inside a frame: its ASCII in any case, and its raw bytes."""
    if not device_id:
        return []
    patterns = []
    try:
        text = device_id.encode("ascii")
    except UnicodeEncodeError:
        return []
    if len(text) >= _MIN_ID_BYTES:
        patterns.append(re.compile(re.escape(text), re.IGNORECASE))
    if _HEX_STRING.fullmatch(device_id) and len(raw := bytes.fromhex(device_id)) >= _MIN_ID_BYTES:
        patterns.append(re.compile(re.escape(raw)))
    return patterns


def _mask_frame(blob: bytes, patterns: list[re.Pattern[bytes]]) -> bytes:
    """``blob`` with the device ID's bytes replaced, at their own length.

    Any text in the envelope header is masked whatever it says, so an identifier the entry does not
    hold -- issue #21's 10-character id, or a device ID stored differently from the module's own --
    is covered as well. Every offset in the frame is unchanged.
    """
    out = bytearray(blob)
    if bytes(out[:4]) in _ENVELOPE_TYPES:
        for match in _ENVELOPE_TEXT.finditer(blob, _ENVELOPE_HEADER.start, _ENVELOPE_HEADER.stop):
            out[match.start():match.end()] = bytes([_MASK_BYTE]) * (match.end() - match.start())
    for pattern in patterns:
        for match in pattern.finditer(blob):
            out[match.start():match.end()] = bytes([_MASK_BYTE]) * (match.end() - match.start())
    return bytes(out)


def mask_device_id(value: Any, device_id: str | None) -> Any:
    """``value`` -- the finished diagnostics -- with the device ID masked wherever it rides.

    A hex string (every kept frame) has the ID's bytes, and any text in an envelope header, replaced
    by ``X`` at their own length, case kept; any other string has the ID, or the hex of its ASCII,
    replaced by the redaction marker.
    Keys are masked like values. `async_redact_data` cannot do this: it redacts by key, and the
    frames carry the ID under keys like ``last_hex`` that also carry everything a report needs.
    """
    patterns = _id_patterns(device_id)

    def mask(item: Any) -> Any:
        if isinstance(item, dict):
            return {mask(k): mask(v) for k, v in item.items()}
        if isinstance(item, (list, tuple)):
            return [mask(v) for v in item]
        if not isinstance(item, str):
            return item
        if device_id and item.lower() == device_id.lower():
            return REDACTED
        if _HEX_STRING.fullmatch(item):
            blob = bytes.fromhex(item)
            masked = _mask_frame(blob, patterns)
            if masked == blob:
                return item
            return masked.hex().upper() if item == item.upper() else masked.hex()
        if device_id and len(device_id) >= _MIN_ID_BYTES:
            for form in (device_id, device_id.encode().hex()):
                item = re.sub(re.escape(form), REDACTED, item, flags=re.IGNORECASE)
        return item

    return mask(value)


async def _async_handshake_reply(hass: HomeAssistant, coordinator) -> dict[str, Any] | None:
    """The appliance's handshake reply, as it arrives, without decrypting it.

    The frame that decides whether a command can be sent, and the one nobody could ever supply when
    it went wrong: when it will not decrypt there is nothing to inspect, because the failure IS the
    decryption. Recording it here -- key-free, so it works precisely when the key does not -- means
    the file answers the question instead of somebody being asked to reproduce a fault with debug
    logging enabled.

    ``version`` is what the appliance says its key is; ``flag`` is its header flag, which reads 0 on
    every appliance seen even though the body is encrypted; ``head`` is the start of the payload, so
    a body that is NOT encrypted is recognisable on sight rather than by inference.
    """
    if not coordinator.host:
        return None
    try:
        version, flag, payload = await hass.async_add_executor_job(
            partial(probe_handshake_reply, coordinator.host, coordinator.device_id,
                    timeout=READ_TIMEOUT)
        )
    except Exception as err:  # noqa: BLE001 - diagnostics must never fail to download
        _LOGGER.debug("could not collect a handshake reply from %s: %s", coordinator.host, err)
        return None
    return {
        "localkey_version": version,
        "flag": flag,
        "payload_len": len(payload),
        "head": payload[:48].hex(),
    }


#: Fields the air-conditioner decoder produces that the integration reads for EVERY appliance, so
#: they stay in a non-air-conditioner's `state`: the layout bookkeeping reads the first three, and
#: the fault sensor shows `error_code`.
_DECODER_FIELDS_IN_USE = frozenset({"partial", "layout", "writable", "error_code"})


def _state(coordinator: Any) -> dict[str, Any] | None:
    """The coordinator's state, as diagnostics present it.

    Every status report also goes through the air-conditioner decoder. For an appliance known NOT
    to be an air conditioner, its climate readings are used by nothing -- the entities read the
    byte map (`model_state`) -- yet shown as `state` they read as the appliance's own: a water
    heater at a 63 C setpoint in auto with a high fan, beside its map's 51 C. So they are set aside
    under `air_conditioner_decoder_unused`; what the integration does read from the decode
    (`_DECODER_FIELDS_IN_USE`) stays. The coordinator's own data is not touched, and a re-decode
    that fails leaves the state as it is: a diagnostics download must never fail.
    """
    data = coordinator.data
    if not data or not coordinator.known_not_air_conditioner or not coordinator.last_raw_status:
        return data
    try:
        decoded = parse_full_status(
            coordinator.last_raw_status, coordinator.profile, coordinator.digital_model,
            uplus_id=coordinator.uplus_id, order=coordinator.declared_group_order,
        ) or {}
    except Exception:  # noqa: BLE001 - diagnostics must download whatever the decoder does
        _LOGGER.debug("re-decoding the last report for diagnostics failed", exc_info=True)
        return data
    out = dict(data)
    unused = {
        key: out.pop(key) for key in decoded if key in out and key not in _DECODER_FIELDS_IN_USE
    }
    if unused:
        out["air_conditioner_decoder_unused"] = unused
    return out


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: HaismartConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    profile = coordinator.profile
    layout = await _async_layout_summary(hass, coordinator)
    # The cloud's CURRENT decoded value for every declared attribute, fetched now rather than read
    # out of the model stored at onboarding. Paired with the raw report below it turns an unplaced
    # attribute into arithmetic -- find the bits already equal to this known value -- for any
    # family,
    # with nothing asked of the owner. Falls back to nothing when there are no credentials or the
    # cloud is unreachable, which must not stop the rest of the report being produced.
    fresh_shadow = await coordinator.async_fresh_shadow()
    # ⚠️ Under the coordinator's session lock. These appliances accept ONE connection at a time, so
    # a probe fired while a poll or a command is in flight makes one of them fail -- and a
    # diagnostics download taken *because* something is wrong must not manufacture a second fault
    # for the file to record.
    async with coordinator._session:  # noqa: SLF001 - no public accessor, and the lock is the point
        handshake = await _async_handshake_reply(hass, coordinator)
    # Masked last, over the whole file: the ID rides inside frames kept in several places, and a
    # field added later is covered without anyone remembering to.
    return mask_device_id(_diagnostics(
        coordinator, entry, profile, layout, fresh_shadow, handshake
    ), coordinator.device_id)


def _diagnostics(
    coordinator: Any,
    entry: HaismartConfigEntry,
    profile: Any,
    layout: dict[str, Any] | None,
    fresh_shadow: Any,
    handshake: dict[str, Any] | None,
) -> dict[str, Any]:
    """The diagnostics file before the device ID is masked out of it (`mask_device_id`)."""
    return {
        "entry": async_redact_data(
            {
                **entry.data,
                **(
                    {CONF_DIGITAL_MODEL: _redacted_model(entry.data[CONF_DIGITAL_MODEL])}
                    if CONF_DIGITAL_MODEL in entry.data
                    else {}
                ),
            },
            TO_REDACT,
        ),
        "options": dict(entry.options),
        # ⚠️ Two numbers, and the pair is the point. This one is the version of the key this entry
        # HOLDS; `localkey_version_reported` below is the version the appliance says it is using
        # right now. Everything the appliance sends is encrypted with the latter, so if they differ
        # the key is stale and nothing will decrypt -- a state that otherwise presents as a refused
        # command, an empty reading, or a protocol bug, depending on which path hits it first.
        # Reporting only the stored one made a bug report unable to answer its own first question.
        "localkey_version": coordinator.localkey_version,
        "localkey_version_reported": (handshake or {}).get("localkey_version"),
        "handshake_reply": handshake,
        "last_update_success": coordinator.last_update_success,
        "state": _state(coordinator),
        # raw report bytes (post-decrypt) -- no credential, invaluable for offset bugs; the device
        # ID some modules carry in the envelope is masked (`mask_device_id`)
        "last_raw_status": (
            coordinator.last_raw_status.hex() if coordinator.last_raw_status else None
        ),
        # The telemetry frame, for the same reason as the status one above: the compressor and
        # refrigeration readings are the least settled part of the map, and without the bytes a
        # disagreement about one of them cannot be checked from a report.
        "last_raw_extended": (
            coordinator.last_raw_extended.hex() if coordinator.last_raw_extended else None
        ),
        # Whether this unit answers the telemetry query at all, and how the answer was reached.
        # Without it, `last_raw_extended: null` has two very different causes that read alike: an
        # appliance that does not carry those sensors, and one we stopped asking. A report of
        # "the power and compressor sensors are empty" cannot be answered from the bytes, because
        # the point is that there are none -- so it has to be stated here.
        #   supported  true  -- it has answered, so the entities are real and the frame is simply
        #                       absent from the most recent session
        #              false -- written off after repeated silence; the entities will not appear
        #              null  -- still being tried, or nothing asked yet
        "extended_status": {
            "supported": coordinator.supports_extended,
            "consecutive_misses": coordinator._extended_misses,
            "misses_before_giving_up": EXTENDED_MISSES,
            "query_form": coordinator._extended_form,
            "query_forms_available": len(EXTENDED_STATUS_FRAME_TYPES),
        },
        # enum codes the device's OWN digital model authorizes for the write path — this is what
        # decides whether e.g. heat is usable on this unit (coordinator._model_authorized_codes)
        "model_authorized_codes": {
            name: sorted(codes) for name, codes in coordinator.model_codes.items()
        },
        # Settings the unit is ignoring in the state it is in, per its own model's rules — the
        # answer to "why is this switch unavailable", which otherwise reads as a broken integration.
        "locked_fields": sorted(coordinator.locked_fields),
        # each locked field with the reason its own model gives, so a report of "the control is
        # missing" carries why without another round trip
        "locked_reasons": dict(sorted(coordinator.locked_reasons.items())),
        # Which commands this appliance is written with, which of them are on trial, and what
        # the last one drew. See _controls_summary.
        "controls": _controls_summary(coordinator),
        # How often a poll's status push and its own extended report disagreed about a setting, the
        # latest case with the appliance's direct answer, and whether the check is off for this
        # unit. See coordinator._async_check_push.
        "status_checks": coordinator.status_checks,
        # Every kind of frame this appliance has sent on the LAN, parsed or not, with the latest
        # bytes of each. A frame nothing here decodes is counted, named where recognised, and kept
        # as hex -- which is what a maintainer needs to find out whether, say, the module's own
        # presence report ever reaches the LAN. `role` is what the integration made of it.
        "lan_frames": coordinator.lan_frames,
        # The uSS messages of the most recent read session, one record each: which arrived, how
        # long, whether it decrypted. Short control messages keep their payload (no secret rides
        # in one; the key never travels).
        "uss_messages": coordinator.uss_trace,
        # The optional multi-state readings as RAW wire values, including a value the state map
        # leaves out on purpose: `sensingResult` 0 reads unknown in the entity, and only the raw
        # value tells that apart from a field the layout could not place.
        "feature_raw": _feature_raw(coordinator),
        # What kind of appliance this is, and what the manufacturer's own byte map made of its
        # report. For anything that is not an air conditioner this IS the decode, so a report about
        # one is unreadable without it.
        "appliance": {
            "kind": str(coordinator.appliance_kind),
            "device_class": (coordinator.uplus_id or "")[16:20] or None,
            "app_type": coordinator.config_entry.data.get(CONF_APP_TYPE),
            # The owner's answer to "what is this?" where setup had to ask; absent where it did not
            "owner_answer": coordinator.config_entry.options.get(CONF_APPLIANCE_KIND),
            "ruled_out_air_conditioner": coordinator.ruled_out_air_conditioner,
            "byte_map": getattr(coordinator.device_model, "name", None),
            "decoded_by_byte_map": coordinator.model_decoded,
            "model_state": (coordinator.data or {}).get("model_state"),
            "writable_attributes": sorted(coordinator.model_write_fields()),
            "platforms": [str(p) for p in coordinator.platforms],
        },
        # Everything a maintainer needs to add a layout, without a second round-trip.
        "report": {
            "length": len(coordinator.last_raw_status or b"") or None,
            "unknown_layout": coordinator.unknown_layout,
            "read_only_layout": coordinator.read_only_layout,
            "known_lengths": sorted(STATUS_LAYOUTS),
            "uplus_id": coordinator.uplus_id,
            "layout": layout,
        },
        # Whether the AC itself can reach Haier's cloud (key-free UDISCOVERY query). Worth having
        # in a bug report: a unit that is cut off cannot be re-keyed, which explains a stale
        # localKey failure that would otherwise look like a protocol bug.
        "cloud": {
            "connected": coordinator.cloud_connected,
            "raw_state": coordinator.cloud_state,
            "state_name": CLOUD_STATES.get(coordinator.cloud_state or -1),
            "supported": coordinator.supports_udiscovery,
            # The protocol the appliance names in its discovery reply. The manufacturer's library
            # carries three local adapters -- uss_pro (implemented here), uwt and coap -- and this
            # is the only place an appliance names one at all. It selects nothing: every appliance
            # seen announces UWT and is driven with uss_pro regardless. Recorded so that one
            # announcing something different is visible instead of silently unusual.
            "reported_protocol": coordinator.reported_protocol,
            # Where the AC says it is, and whether that still agrees with the address this entry
            # uses. `host_matches: false` means the unit moved on DHCP and the entry is stale --
            # worth stating outright, because it presents as "the AC stopped responding" and is
            # otherwise indistinguishable from a dead unit or a bad key. The address itself is
            # redacted like the entry's host; the comparison is what a report needs.
            "reported_host": (
                None if coordinator.reported_host is None else REDACTED
            ),
            "reported_port": coordinator.reported_port,
            "host_matches": (
                None
                if coordinator.reported_host is None
                else coordinator.reported_host == coordinator.host
            ),
        },
        "digital_model": _model_summary(coordinator.digital_model, fresh_shadow),
        # Attributes this device declares that its family map does not carry, read off the published
        # map at the family's confirmed displacement. Every unit declares three or four times what
        # any hand-written map holds, so this is most of what a report actually says -- surfaced
        # here first, where a wrong value costs nothing, rather than straight into entities.
        "model_declared_fields": _declared_readings(coordinator),
        # What this particular device IS, kept apart from the profile chosen for it. A report is
        # only useful for adding a new model if it says which device it came from, and
        # `product_code` alone does not: an entry that never learned one falls back to a built-in
        # default, which then reads exactly like a device genuinely carrying that code. Saying
        # which it is separates a usable report from a misleading one.
        "device_identity": {
            "uplus_id": coordinator.uplus_id,
            "product_code": coordinator.product_code,
            "product_code_is_fallback": (
                not entry.data.get(CONF_PRODUCT_CODE)
                and coordinator.product_code == DEFAULT_PRODUCT_CODE
            ),
            # The product class the uPlusId encodes -- an identifier for lookup only. Devices in one
            # class are known to report in different wire families, so it never picks a decoder.
            "device_type_class": device_type_class(coordinator.uplus_id),
            # The device's own deviceType, when onboarding captured it: the same class plus the
            # variant digits, which cannot be derived from the uPlusId. Names unfamiliar hardware
            # exactly in a bug report. Also lookup only, for the same reason as the class above.
            "device_type": coordinator.device_type,
            # Whether the shipped rules and any fetched ones describe the same product.
            # "identity-mismatch" means the stored product code and uPlusId disagree.
            "model_rules_agreement": coordinator.model_rules_agreement,
            # The number printed on the unit, looked up from the product code in the shipped
            # catalogue. Reporters were being asked to transcribe this by hand; it is derivable
            # from something already stored, so ask the catalogue instead of the person.
            "model_number": _model_number(coordinator.product_code),
            # What the Wi-Fi module runs. Two units with the same model sticker behave differently
            # if one shipped with a newer module, so this belongs beside the model rather than only
            # on the device page -- which is NOT part of this file, the one people attach to issues.
            "module_firmware": coordinator.firmware,
            "module_sdk_version": coordinator.sdk_version,
        },
        "profile": {
            # The code that CHOSE this profile, or None for the generic one -- not `product_code`,
            # which can be a fallback that chose nothing (see `device_identity`).
            "product_code": coordinator.profile_code or None,
            # Whether `modes` is a capability list (the device's own model or a verified profile)
            # or only the decode table, which names every mode the protocol defines.
            "modes_authoritative": profile.modes_authoritative,
            "modes": dict(profile.mode_values),
            "fan_modes": dict(profile.fan_values),
            "min_temp": profile.min_temp,
            "max_temp": profile.max_temp,
            "temp_step": profile.temp_step,
        },
    }


async def _async_layout_summary(hass: HomeAssistant, coordinator) -> dict[str, Any] | None:
    """Which layout was used for the stored blob, and whether it was confirmed or derived."""
    blob = coordinator.last_raw_status
    if not blob:
        return None
    # A non-classic family decoded by the wire-model registry (e.g. compact-12) — report which one.
    if len(blob) not in STATUS_LAYOUTS:
        wm = select_wire_model(len(blob), coordinator.uplus_id)
        if wm is not None:
            return {"resolved": True, "family": wm.family, "writable": wm.writable}
    layout = derive_status_layout(blob, coordinator.digital_model)
    if layout is None:
        # No known layout claims this report. Rather than leaving a maintainer to work the word
        # array out by hand, propose the layouts that fit: every model met so far has been a known
        # family whose fields are displaced from some word onward, and the device's own reported
        # attribute values decide between the candidates. This makes a diagnostics download
        # self-sufficient for adding the model — no second round-trip to the reporter.
        return {
            "resolved": False,
            "candidates": await _async_layout_candidates(hass, coordinator),
        }
    return {
        "resolved": True,
        "verified": layout.verified,      # False == derived from the length, not a confirmed entry
        "words": layout.words,
        "indoor_temp_offset": layout.indoor_temp,
        "outdoor_temp_offset": layout.outdoor_temp,
    }


async def _async_layout_candidates(
    hass: HomeAssistant, coordinator
) -> list[dict[str, Any]]:
    """Ranked layout proposals for a report nothing recognises (see :func:`probe_layout`).

    Every report the coordinator has kept is offered, because a candidate has to explain all of them
    and the reports were captured in different states. The device's own attribute values from its
    digital model are passed as the tie-breaker, and so is the order its model declares its settings
    in -- which is what actually settles a pivot, where the device states one.

    The search itself runs in an executor: it builds and decodes on the order of a thousand
    candidate models per report, which is pure CPU and has no business on the event loop — least of
    all here, since this path only runs for the user whose model is not decoding properly yet.
    """
    reports: list[bytes] = []
    for blob in (coordinator.last_raw_status, *coordinator.recent_reports):
        if blob and blob not in reports:
            reports.append(blob)
    if not reports:
        return []
    shadow = _shadow_values(coordinator.digital_model)
    order = declared_order(coordinator.digital_model)
    return await hass.async_add_executor_job(
        partial(probe_layout, reports, shadow=shadow, order=order)
    )


def _declared_readings(coordinator) -> dict[str, Any] | None:
    """What this unit's own declared attributes read, beyond the fields its family map carries.

    ``None`` when there is no report, no model, or the family has no confirmed displacement -- the
    last of which is deliberate rather than a shortfall: placing attributes from the map onto a
    layout whose displacement is unconfirmed would be guesswork wearing a decode.
    """
    blob = coordinator.last_raw_status
    model = coordinator.digital_model
    if not blob or not model:
        return None
    wm = select_wire_model(len(blob), coordinator.uplus_id) or _classic_probe_for(len(blob))
    if wm is None:
        return None
    declared = [a.get("name") for a in model.get("attributes") or [] if a.get("name")]
    fields = wm.model_fields(declared, len(blob))
    if not fields:
        return None
    return {name: wf.read(blob) for name, wf in sorted(fields.items())}


def _feature_raw(coordinator) -> dict[str, int]:
    """The optional multi-state fields of the last report as raw wire values (see features)."""
    blob = coordinator.last_raw_status
    if not blob or not coordinator.digital_model:
        return {}
    wm = coordinator._feature_wire_model(len(blob))  # noqa: SLF001 - the gate itself is the fact
    if wm is None:
        return {}
    return raw_enum_values(wm, coordinator.digital_model, blob, uplus_class(coordinator.uplus_id))


def _controls_summary(coordinator) -> dict[str, Any]:
    """Which commands this appliance is written with, which are on trial, and what the last drew.

    The per-attribute command numbers are a per-board registry nothing publishes, so which numbers
    an appliance is being sent cannot be read off anything else in this file -- and one of them may
    be DERIVED rather than observed (``provisional``), in which case the appliance's own answer to
    it is the finding. ``last_control`` is that answer as it arrived: the reply frame types, the
    refusal code, the product's own sentence for it, and whether the control was withdrawn.
    ``class_carried`` is the read/control gate for attributes a device class carries without
    declaring them, with the declared attributes that blocked one where its bits belong to something
    else on this product.
    """
    from .vendor.haismart_hrdp.features import CARRIED_BLOCKED_BY, CLASS_CARRIED_ENUM_FEATURES

    wm = coordinator._wire_model  # noqa: SLF001 - no public accessor; the registry entry is the fact
    single = {
        name: {"command": f"0x{0x5D00 | p.param_id:04X}", "provisional": p.provisional}
        for name, p in sorted((wm.value_param_fields if wm is not None else {}).items())
    }
    paired = {
        name: {"on": p.on.hex(), "off": None if p.off is None else p.off.hex()}
        for name, p in sorted((wm.single_param_fields if wm is not None else {}).items())
    }
    carried = CLASS_CARRIED_ENUM_FEATURES.get(uplus_class(coordinator.uplus_id), frozenset())
    declared = declared_attribute_names(coordinator.digital_model)
    offered = coordinator._class_carried_controls()  # noqa: SLF001 - the gate itself is the fact
    blocked = {
        n: sorted(CARRIED_BLOCKED_BY.get(n, frozenset()) & declared)
        for n in sorted(carried - offered)
    }
    return {
        "single_param_ids": single,
        "paired_commands": paired,
        "class_carried": {"offered": sorted(offered), "blocked_by_declared": blocked},
        "unusable_params": sorted(coordinator.unusable_params),
        "last_control": coordinator.last_control,
        "recent_controls": list(coordinator.control_log),
    }


def _classic_probe_for(length: int):
    """The classic family's map, for the report lengths ``select_wire_model`` leaves to ``uss``."""
    from .vendor.haismart_hrdp.wire_models import _CLASSIC_PROBE

    return _CLASSIC_PROBE if length in STATUS_LAYOUTS else None


def _shadow_values(model: dict[str, Any] | None) -> dict[str, Any]:
    """The values the device itself publishes for its attributes, keyed by attribute name.

    This is the tie-breaker for a layout proposal: a candidate that reproduces values the device
    reported through a different channel is almost certainly right. It is dumped into diagnostics
    as well as passed to the prober, so that re-running the search over the attached files reaches
    the same ranking the file already carries -- otherwise the candidates in the file can only be
    taken on trust, and any variation tried by hand is scored on plausibility alone.
    """
    return {
        attr["name"]: attr["value"]
        for attr in (model or {}).get("attributes") or []
        if isinstance(attr, dict) and attr.get("name") and attr.get("value") is not None
    }


def _model_summary(
    model: dict[str, Any] | None, fresh_shadow: dict[str, str] | None = None
) -> dict[str, Any] | None:
    """The parts of the digital model that describe CAPABILITIES.

    The full model is large and contains device-identifying ids, so only the attribute value ranges,
    the values the device currently reports for them, and the grSetDAC attribute order are included
    -- which is all that is needed to work out a layout, and carries no credential. The reported
    values are the same settings the remote shows, alongside raw bytes that already say the same.

    Also which attributes this unit does NOT have. A generic model lists everything the product line
    might carry and marks the rest ``invisible``; that flag is what stops optional features being
    offered for hardware the unit lacks, so whether it is known decides whether those entities can
    be trusted. Summarising the model without it left that unanswerable from a diagnostics file --
    the only evidence was whether the resulting entities happened to look sane.
    """
    # ⚠️ A fresh shadow is worth reporting even when NO model is stored -- a hand-configured entry
    # has none, and that is precisely the install where the cloud's values are the only statement of
    # what this appliance's attributes currently read. Bailing on `not model` threw them away.
    if not model:
        if fresh_shadow is None:
            return None
        return {"reported_values_now": fresh_shadow, "reported_values_now_available": True}
    attributes = {
        a.get("name"): (a.get("valueRange") or {})
        for a in model.get("attributes", [])
        if a.get("name")
    }
    group_commands = {
        g.get("name"): g.get("attrNameList")
        for g in model.get("groupCommands", [])
        if g.get("name")
    }
    # Present-but-empty and absent mean different things and must not collapse to the same output:
    # empty is "we know, and this unit lacks nothing", absent is "we do not know, so nothing
    # optional is offered". Hence the separate flag rather than an empty list standing for both.
    known = "invisible_attributes" in model
    return {
        "attributes": attributes,
        "groupCommands": group_commands,
        # ⚠️ TWO sets of values, and the difference is load-bearing. `reported_values` is the model
        # STORED AT ONBOARDING and never refreshed since, so it may describe the appliance as it was
        # months ago -- one attachment states `onOffStatus: false` beside a report that decodes the
        # unit as running. `reported_values_now` was fetched while this file was written, so it is
        # the only one that may be compared against `last_raw_status`: pairing a value with the
        # bytes
        # printed next to it is what places an attribute no byte map carries.
        "reported_values": _shadow_values(model),
        "reported_values_now": fresh_shadow,
        "reported_values_now_available": fresh_shadow is not None,
        "feature_set_known": known,
        "invisible_attributes": list(model.get("invisible_attributes") or ()) if known else None,
    }


def _model_number(product_code: str | None) -> str | None:
    """The model number printed on the unit, for a product code the shipped catalogue covers.

    The two are different things and the difference matters in a bug report: `AAC1UKZ01` is the
    product code the integration keys its rules on, `HSU-24VRRA03TF` is what is on the sticker and
    what an owner recognises. The catalogue holds both for every published air conditioner, so a
    report can carry the readable one without anyone typing it.
    """
    if not product_code:
        return None
    rules = rules_for_product(product_code)
    return (rules or {}).get("model") or None
