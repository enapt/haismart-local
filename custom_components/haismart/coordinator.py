"""Polling coordinator built on the uSS read cycle.

Each refresh is one short-lived uSS session (hello handshake -> the AC pushes its status ->
close), exactly the flow verified live on the real ACs. Polling is the RIGHT fit, not a fallback:
the AC has a fixed ~17s session cap anchored to the handshake (not an idle timer — a keepalive
does not extend it), so it is built for short request/response sessions, not held-open ones. And a
write self-confirms — the AC returns its updated state on the op's own connection (the protocol
§2.1). So polling only exists to catch out-of-band changes (physical remote / the app).

A stale localKey is SILENT at the transport level — the handshake still succeeds and only the
biz-data MD5 check fails, so a read cycle just yields no decodable status. To tell rotation
apart from a transient miss, after consecutive empty cycles we probe the AC's current localKey
version (key-free) and compare it with the version recorded at config time; a mismatch raises
ConfigEntryAuthFailed so HA starts a reauth flow for the new key.
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from collections.abc import AsyncIterator, Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import timedelta
from functools import partial
from typing import Any, NoReturn

from .vendor.haismart_extractor import (
    GatewayConnectionError,
    GatewayCreds,
    GatewayError,
    HaierCloud,
    async_fetch_device_config,
    get_localkey_via_gateway,
)
from .vendor.haismart_extractor.cloud import (
    SEA_APP_CREDENTIALS,
    CloudError,
    Domains,
    cloud_unreachable,
    get_public_device_config,
)
from .vendor.haismart_hrdp import (
    EXTENDED_STATUS_FRAME_TYPES,
    GRSETDAC_ENUMS,
    GRSETDAC_FIELDS,
    GRSETDAC_MODEL_AUTHORIZED,
    PANEL_BOOL_CONTROLS,
    PANEL_ENUM_CONTROLS,
    STATUS_LAYOUTS,
    VANE_V_EPP_TO_MODEL,
    VANE_V_MODEL_TO_EPP,
    AttributeProfile,
    LocalKeyRotated,
    WireModel,
    alarm_names,
    async_read_status,
    async_send_op,
    build_epp_frame,
    constraint_commands,
    declared_attribute_names,
    declared_order,
    declared_panel_controls,
    describe_epp_frame,
    displaced_at,
    displaced_write_fields,
    extended_status_epp_frame,
    family_rules,
    getallproperty_epp_frame,
    grsetdac_baseline_from_status,
    grsetdac_op_frame,
    is_extended_status_frame,
    lock_reasons,
    locked_attributes,
    merge_rules,
    model_enum_codes,
    parse_alarm_frame,
    parse_extended_status,
    parse_full_status,
    positional_alarm_labels,
    probe_localkey_version,
    profile_for,
    profile_from_device_config,
    read_bool_features,
    read_enum_features,
    read_grsetdac_field,
    read_numeric_readings,
    refusal_code,
    refusal_reason,
    related_model_named,
    reply_refused,
    rules_for_product,
    select_wire_model,
    set_grsetdac_field,
    status_from_bigdata,
    udiscovery,
    uplus_class,
    validate_write,
    vane_model_code,
    with_rules,
)
from .vendor.haismart_hrdp import (
    declared_numeric_readings as numeric_reading_names,
)
from .vendor.haismart_hrdp.appliance import (
    ApplianceKind,
    answer_applies,
    class_of,
    controls_can_be_offered,
    heats_or_ignites,
    housekeeping,
    identified_not_air_conditioner,
    kind_for,
)
from .vendor.haismart_hrdp.device_model import (
    STATUS_ALL,
    STATUS_BIGDATA,
    DeviceModel,
    model_for,
    model_from_record,
    project_config,
)
from .vendor.haismart_hrdp.entity_spec import EntitySpec, specs_for
from .vendor.haismart_hrdp.laundry import (
    LAUNDRY_REFUSALS,
    LaundryAction,
    LaundryLayout,
    laundry_writable,
    layout_for,
)
from .vendor.haismart_hrdp.uss import epp_command, epp_frame_type, frame_key
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util.hass_dict import HassKey

from .cloud_transport import async_cloud_transport, key_service_lock
from .const import (
    BIGDATA_MAX_AGE,
    CONF_ABSENT_READINGS,
    CONF_ACCESS_TOKEN,
    CONF_APP_TYPE,
    CONF_APPLIANCE_CONTROLS,
    CONF_APPLIANCE_KIND,
    CONF_CLOUD_CLIENT_ID,
    CONF_DEVICE_ID,
    CONF_DEVICE_MAP,
    CONF_DEVICE_TYPE,
    CONF_DIGITAL_MODEL,
    CONF_GATEWAY_USERNAME,
    CONF_HEAT_SEEN,
    CONF_HOST,
    CONF_IDENTIFY,
    CONF_LAUNDRY_CONTROLS,
    CONF_LOCAL_KEY,
    CONF_LOCALKEY_VERSION,
    CONF_PRODUCT_CODE,
    CONF_REFRESH_TOKEN,
    CONF_SCAN_INTERVAL,
    CONF_UNUSABLE_PARAMS,
    CONF_UPLUS_ID,
    CONF_ZONE_INFO,
    CONTROL_LOG_SIZE,
    DEFAULT_PRODUCT_CODE,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    EXTENDED_MISSES,
    EXTENDED_READING_KEYS,
    HERO_ATTRIBUTES,
    ISSUE_KEY_REFRESH_FAILED,
    ISSUE_KEY_WILL_ROTATE,
    ISSUE_STALE_LOCALKEY,
    ISSUE_UNKNOWN_LAYOUT,
    KIND_LAUNDRY,
    KIND_NOT_AIR_CONDITIONER,
    LAUNDRY_GATE_MAX_AGE,
    OUTDOOR_TEMP_MAX_AGE,
    READ_TIMEOUT,
    REDISCOVER_COOLDOWN,
    ROTATION_OUTAGE_GRACE,
    STATUS_HOLD_MAX_AGE,
    STATUS_MISSES_HELD,
    TELEMETRY_MAX_AGE,
    UDISCOVERY_INTERVAL,
    UDISCOVERY_MISSES,
    UDISCOVERY_RETIRE_INTERVAL,
    UDISCOVERY_TIMEOUT,
    WRITE_TIMEOUT,
)
from .discovery import async_find_host

# Socket timeout for the cloud MQTT-gateway localKey fetch (TLS connect + one round-trip).
GATEWAY_TIMEOUT = 8.0

# Bound on the diagnostics shadow refresh: a token refresh plus one request. Diagnostics are most
# often asked for when something is wrong, which is exactly when the cloud may be unreachable, so
# this must fail fast and produce the rest of the report rather than hang the download.
_SHADOW_REFRESH_TIMEOUT = 10.0

_LOGGER = logging.getLogger(__name__)

#: ``operationMode``'s heat code, in the STD space every family decodes into
#: (``models.STD_OPERATION_MODE``).
_STD_HEAT = "4"

#: Distinct frame kinds kept per entry before further new kinds are only counted. Real sessions
#: carry a handful; the cap only guards the diagnostics file against a misbehaving stream.
_LAN_FRAME_KINDS = 64
#: EPP frame types that carry a status report: the reply to a status query (02) and the unsolicited
#: push (06). Both arrive from the 0504 laundry centre as `02/6d01`, `06/6d01` and `06/6d02`.
_STATUS_FRAME_TYPES = (0x02, 0x06)

type HaismartConfigEntry = ConfigEntry["HaismartCoordinator"]

# Empty read cycles tolerated before probing the AC's localKey version for rotation.
_MISSES_BEFORE_PROBE = 2

# Per entry: when its current run of unreachable key re-fetches began (see `_outage_since`).
_OUTAGE_CLOCKS: HassKey[dict[str, float]] = HassKey(f"{DOMAIN}_rotation_outage_since")

# Caps on the undecodable-frame debug log (the known reports are 125/127 bytes, so this keeps whole
# frames while bounding the damage if some other device pushes something large).
_LOG_FRAME_BYTES = 192
_LOG_FRAME_MAX = 3

# Distinct status reports kept while a layout is unrecognised, for the layout proposals in
# diagnostics. Three states is what it takes to tell candidate maps apart; more adds little.
_RECENT_REPORTS = 3


# A control op carries raw EPP values; the digital model describes each attribute in STD values.
# For fields that map 1:1 to a model attribute (same STD name), this converts the EPP value so
# ``validate_write`` can gate it against the model's ``valueRange``:
#   - temperature is absolute degC (EPP + 16), matched against the STEP range;
#   - enums are the STD code directly (grSetDAC uses the model's numeric codes: operationMode
#     ``0/1/2/6``, windSpeed ``1/2/3/5``), matched by string against the LIST codes;
#   - booleans map the grSetDAC bit 0/1 to the model's LIST codes ``'false'``/``'true'`` — the model
#     describes these as string enums, NOT 0/1, so a raw-int passthrough was rejected as e.g.
#     ``screenDisplayStatus='1' not in ['false','true']``.
#   - the up-down vane is translated rather than passed through: 0x0c on the wire is the model's 8
#     (see ``VANE_V_MODEL_TO_EPP``), so without that step the gate would test a value against a
#     range it is not expressed in and refuse what the unit accepts.
# ``ecoMode`` has no standard model attribute — this unit repurposes a 3-bit field — so it is absent
# here and stays gated by the encoder allowlist in ``set_grsetdac_field`` alone.
def _bool_code(epp: int) -> str:
    return "true" if epp else "false"


def _bool_epp(value: str) -> int:
    return 1 if str(value).lower() == "true" else 0


# The inverse of `_MODEL_VALUE_FROM_EPP`, for turning a co-command the model asks for back into the
# wire value the encoder wants. Only fields that map 1:1 appear; anything else is skipped rather
# than guessed, so an unmappable rule is dropped instead of sending a wrong value.
_EPP_FROM_MODEL_VALUE: dict[str, Callable[[str], int]] = {
    "targetTemperature": lambda v: round(float(v)) - 16,
    "operationMode": lambda v: int(float(v)),
    "windSpeed": lambda v: int(float(v)),
    "onOffStatus": _bool_epp,
    "healthMode": _bool_epp,
    "rapidMode": _bool_epp,
    "muteStatus": _bool_epp,
    "silentSleepStatus": _bool_epp,
    "screenDisplayStatus": _bool_epp,
    "windDirectionHorizontal": lambda v: int(float(v)),
    "windDirectionVertical": lambda v: VANE_V_MODEL_TO_EPP.get(int(float(v)), int(float(v))),
}

# The model calls the multi-level economy setting `generatorMode` and numbers its levels 1..3. The
# encoder knows it as `ecoMode` and takes the classic family's codes, 5/6/7, whatever the unit
# packs on the wire — a family that numbers them differently translates in its own map, so
# everything here stays in one representation. Only "off" appears in the rules, but map the levels
# too so a condition on them still matches.
_ECO_MODEL_NAME = "generatorMode"
_ECO_EPP_BY_MODEL = {"0": 0, "1": 5, "2": 6, "3": 7}
_ECO_MODEL_BY_EPP = {epp: model for model, epp in _ECO_EPP_BY_MODEL.items()}


_MODEL_VALUE_FROM_EPP: dict[str, Callable[[int], object]] = {
    "targetTemperature": lambda epp: epp + 16,
    "operationMode": lambda epp: epp,
    "windSpeed": lambda epp: epp,
    "onOffStatus": _bool_code,
    "healthMode": _bool_code,
    "rapidMode": _bool_code,
    "muteStatus": _bool_code,
    "silentSleepStatus": _bool_code,
    "screenDisplayStatus": _bool_code,
    # raw EPP value == the STD code the model lists (0 / 7), so the valueRange gate applies directly
    "windDirectionHorizontal": lambda epp: epp,
    # The up-down vane's EPP nibble is NOT its STD code — 0x0c on the wire is the model's 8 — so it
    # is translated back before the model sees it. Without that, every value would be checked
    # against a range it is not expressed in and the gate would reject what the unit accepts.
    "windDirectionVertical": lambda epp: VANE_V_EPP_TO_MODEL.get(epp, epp),
}


def _stored_digital_model(entry: HaismartConfigEntry) -> dict[str, Any] | None:
    """The model exactly as the entry stores it, with nothing filled in."""
    raw = entry.data.get(CONF_DIGITAL_MODEL)
    if not raw:
        return None
    try:
        model = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return model if isinstance(model, dict) and model.get("attributes") else None


def _load_digital_model(entry: HaismartConfigEntry) -> dict[str, Any] | None:
    """The cloud-fetched digital model (device constraints) as a dict, or None if absent/bad.

    The model a device hands out carries its attributes but, on every unit seen so far, none of the
    conditional rules that say which settings it ignores in which state — so where those rules are
    known for the model, they are filled in (`with_rules`). A model that states its own is left
    alone.
    """
    stored = _stored_digital_model(entry)
    if stored is None:
        if entry.data.get(CONF_DIGITAL_MODEL):
            _LOGGER.warning("stored digital model is unusable; model write-validation disabled")
        return None
    # Complete it from what ships here, at load, with no network involved. The copy a device's own
    # account returns leaves `invalid_reasons` null while the published catalogue carries all nine,
    # so an entry set up by signing in had controls greying out correctly and nothing to say why.
    # Doing this on load rather than during a rules refresh matters: an entry that already knows its
    # feature set never asks for a refresh, so it would otherwise never gain the missing sections.
    # Gaps only -- whatever the stored copy answers stands, being the device's own and current.
    filled = _fill_gaps(stored, _shipped_rules(entry))
    return with_rules(filled, entry.data.get(CONF_UPLUS_ID))


def _profile_code(entry: HaismartConfigEntry) -> str:
    """The product code that may choose this entry's built-in profile; ``""`` for the generic one.

    The code the entry STORES -- never `DEFAULT_PRODUCT_CODE` -- and not even that where the
    appliance's own identifier contradicts it, as it does for the codes early setups filled in on
    an appliance's behalf (`_shipped_rules` stops such a code choosing the rules for the same
    reason). The fallback is this project's own unit, which is cooling-only, so its profile has no
    name for the heat code: a heating unit read as no mode at all and could not be offered Heat.
    With no usable code the generic profile applies -- every mode the protocol defines, for
    decoding, with Heat offered only on the unit's own evidence (`climate.hvac_modes`).
    """
    if _contradicted_product_code(entry) is not None:
        return ""
    return entry.data.get(CONF_PRODUCT_CODE) or ""


def _contradicted_product_code(entry: HaismartConfigEntry) -> str | None:
    """The uPlusId the stored product code publishes, when the appliance reports a different one.

    ``None`` when they agree, or when either is unknown and there is nothing to check.
    """
    bundled = rules_for_product(entry.data.get(CONF_PRODUCT_CODE))
    want, got = (bundled or {}).get("uplus_id"), entry.data.get(CONF_UPLUS_ID)
    return want if want and got and want != got else None


def _shipped_rules(entry: HaismartConfigEntry) -> dict[str, Any] | None:
    """The published rules to complete this entry's model from.

    Normally the ones for its product code, which is what rules are keyed by. But the appliance
    announces its own uPlusId, and every product code publishes one, so the two can be checked
    against each other -- and where they disagree the appliance wins. It is the device; a stored
    code is a record of an answer given once, at setup, and until v0.34 it could be a *default*:
    onboarding pre-filled this project's own product code, so appliances that never declared one
    were labelled with hardware they are not.

    Using rules the device contradicts is not a cosmetic mislabelling. They decide which controls
    lock, what a fault is called, which settings the unit believes travel together -- one product's
    co-commands, applied to another, asked for a setting its layout cannot write and failed every
    mode change on a 209-byte unit outright (issue #6).

    So fall back to what the whole family agrees on, which is correct without knowing the model:
    nearly every fault name is common to all members of a family (99% of them), a rule some member
    disagrees about is simply not applied, and a missing rule locks nothing.

    The same fallback answers a case that has nothing to do with a wrong code: **a code this bundle
    has never heard of.** The catalogue it is built from covers one region, and appliances turn up
    carrying codes from another -- neither the code nor the model number of the first 209-byte
    appliance reported is in it. Such an entry was getting no rules at all, meaning no fault names
    and no explanation for a greyed-out control, while the rules its family agrees on sat here
    unused. Its uPlusId reaches them, and an appliance announces that without a key.

    Never persisted, which matters: the caller applies this to the model in memory on every load, so
    a bundle that later learns the code supersedes it with no migration. See the warning in
    ``_async_published_model`` about why the same fallback must not be stored.
    """
    code = entry.data.get(CONF_PRODUCT_CODE)
    uplus_id = entry.data.get(CONF_UPLUS_ID)
    if (want := _contradicted_product_code(entry)) is not None:
        family = family_rules(uplus_id)
        _LOGGER.warning(
            "product code %s publishes uPlusId %s but this appliance reports %s, so the stored "
            "code belongs to a different model: %s. Re-add the appliance to give it its own code "
            "(its model number is on the label) -- fault names and conditional availability are "
            "narrower until then",
            code, want, uplus_id,
            "using the rules its own family agrees on instead" if family
            else "ignoring them, as its family publishes none",
        )
        return family
    if (own := rules_for_product(code)) is not None:
        return own
    if (family := family_rules(uplus_id)) is not None:
        _LOGGER.debug(
            "no published rules for product code %r; using the %d rule(s) and %d fault name(s) its "
            "uPlusId family agrees on",
            code, len(family.get("modifiers") or ()), len(family.get("alarms") or ()),
        )
    return family


def _rule_agreement(entry: HaismartConfigEntry) -> str | None:
    """Whether the stored model and the shipped one describe the same product.

    Computed on load, beside the gap-filling, because that is the only moment both copies are in
    hand for every entry. Doing it during a rules refresh -- where it started -- meant it never ran
    for an install that already knows its feature set, which is to say for the installs that have
    been running longest.

    ``None`` when only one copy exists and there is nothing to compare.
    """
    stored = _stored_digital_model(entry)
    bundled = rules_for_product(entry.data.get(CONF_PRODUCT_CODE))
    if stored is None or bundled is None:
        return None
    # The mismatch is reported (and acted on) by `_shipped_rules`, which is the one place that
    # decides what to do about it; saying it twice in the log only makes it look like two faults.
    if _contradicted_product_code(entry) is not None:
        return "identity-mismatch"
    same = all(
        len(stored.get(k) or ()) == len(bundled.get(k) or ())
        for k in ("modifiers", "constraints", "alarms")
    )
    return "agree" if same else "differ"


def _model_authorized_codes(model: dict[str, Any] | None) -> dict[str, set[int]]:
    """Per-field raw codes this device's own digital model declares, for the enum fields the encoder
    lets the model authorize (``operationMode``/``windSpeed``).

    This is how a capability the reference unit doesn't have reaches the wire: heat mode is absent
    from the encoder's observed-value allowlist (our hardware is cooling-only), so a heat-pump AC's
    own published model is what authorizes its heat code — not a guessed constant. Empty when no
    model is stored (manual onboarding), which leaves the observed allowlist as the only authority.
    """
    if model is None:
        return {}
    codes = {name: model_enum_codes(model, name) for name in GRSETDAC_MODEL_AUTHORIZED}
    # The up-down vane is the one field whose model codes are not its wire values, and everything
    # downstream of here works in wire values. Translate once, here, rather than leaving each caller
    # to remember which axis needs it.
    if vertical := codes.get("windDirectionVertical"):
        codes["windDirectionVertical"] = {
            VANE_V_MODEL_TO_EPP[code] for code in vertical if code in VANE_V_MODEL_TO_EPP
        }
    return {name: values for name, values in codes.items() if values}


def _alarms_from(
    blobs: list[bytes], names: Sequence[str] | None = None, *, shared_table: bool = True
) -> dict[str, Any]:
    """Active faults out of a session's blobs, or ``{}`` if it carried no fault frame.

    The unit pushes one alongside every status report, so this needs no extra request. An all-clear
    frame yields a count of 0 -- distinct from "no frame seen", which must not clear a stale alarm.

    ``names`` is this appliance's own positional fault list, for the positions the shared table does
    not reach. A central cabinet publishes 72 fault positions where the shared table carries 51, so
    without it a real fault on such a unit reports as "Unknown fault 71".

    ⛔ ``shared_table`` must be False for anything that is not an air conditioner: that table IS an
    air conditioner's list. Prior art's washing machine reports fault 22, which its own model calls
    `doorLockFail` and the shared table calls "Indoor PM2.5 sensor failure".
    """
    for blob in blobs:
        if (alarms := parse_alarm_frame(blob, names, shared_table=shared_table)) is not None:
            return alarms
    return {}


def _telemetry_from(
    blobs: list[bytes], uplus_id: str | None = None
) -> tuple[dict[str, Any], bytes | None]:
    """The running-power/compressor figures out of a session's blobs, and the frame they came from.

    ``({}, None)`` when the session carried no extended report, which is usual for a control
    session since that does not query for one.

    The frame itself is returned so it can be kept for diagnostics. Only the status report was ever
    retained, which means every question about a *telemetry* offset has had to be answered from the
    decode rather than from the bytes -- and this frame carries the readings whose meaning is least
    settled, one of which has now been argued over twice.
    """
    extended_blob: bytes | None = None
    for blob in blobs:
        if is_extended_status_frame(blob):
            # The frame the query is answered by -- kept for diagnostics whether or not it
            # decodes, because a big-data frame from a model larger than any published layout is
            # exactly the thing a maintainer needs to add its map, and it must not vanish just
            # because this build cannot yet read it.
            extended_blob = blob
            if ext := parse_extended_status(blob, uplus_id=uplus_id):
                return ext, blob
    return {}, extended_blob


def _build_profile(
    entry: HaismartConfigEntry, product_code: str, model: dict[str, Any] | None
) -> AttributeProfile:
    """Prefer the cloud-fetched digital model (correct for ANY model); otherwise fall back to the
    hardcoded per-model profile keyed by product_code."""
    if model is not None:
        try:
            return profile_from_device_config(model)
        except (ValueError, KeyError, TypeError):
            _LOGGER.warning("stored digital model is unusable; using the hardcoded profile")
    return profile_for(product_code)


def _fill_gaps(
    fetched: dict[str, Any], bundled: dict[str, Any] | None
) -> dict[str, Any]:
    """The fetched model, with any section it leaves empty taken from the shipped one.

    These are two publications of the same product and neither is a superset. What a device's own
    account returns carries the group command -- the write-frame ordering -- and three command
    pseudo-attributes; what the open catalogue publishes carries ``invalid_reasons``, the sentences
    that say *why* a control is unavailable, which the account copy leaves null. Preferring one
    wholesale therefore throws away whatever only the other has, and for a signed-in install that
    meant losing every lock explanation: the controls greyed out correctly and could not say why.

    Only genuinely empty sections are filled. The fetched copy is current where the shipped one is a
    snapshot, so anything it actually answers stands -- this adds, and never overrides.
    """
    if not bundled:
        return fetched
    merged = dict(fetched)
    for section, value in bundled.items():
        if not merged.get(section) and value:
            merged[section] = value
    merged["modifiers"] = _with_invalid_codes(
        merged.get("modifiers"), bundled.get("modifiers")
    )
    return merged


def _with_invalid_codes(
    fetched: list[dict[str, Any]] | None, bundled: list[dict[str, Any]] | None
) -> list[dict[str, Any]] | None:
    """The fetched rules, each given the reason code its catalogue twin states.

    Filling whole empty sections is not enough for the lock explanations, and the reason is easy to
    miss: the sentences live in `invalid_reasons` but the *code* selecting one lives on the rule
    itself, and a signed-in install has rules -- so that section is not empty, nothing is filled,
    and the account copy states no code on any rule. The sentences arrive with nothing pointing at
    them. Controls then grey out correctly and can never say why, which is how this integration
    shipped for every signed-in install.

    Rules are matched on their **trigger**, which is what identifies one: the same condition on the
    same attributes is the same rule, whichever publication it came from. The action lists are
    allowed to differ -- they do, since the catalogue names attributes the account copy omits -- and
    nothing about them is copied. Only a missing code is added, so a rule that states its own keeps
    it.

    This cannot change what is locked. A code labels a rule that has already fired; locking is
    decided from `actions` and `trigger`, neither of which is touched here.
    """
    if not fetched or not bundled:
        return fetched
    by_trigger = {
        json.dumps(m.get("trigger"), sort_keys=True): m.get("invalid_code")
        for m in bundled
        if m.get("invalid_code")
    }
    out = []
    for rule in fetched:
        if not rule.get("invalid_code") and (
            code := by_trigger.get(json.dumps(rule.get("trigger"), sort_keys=True))
        ):
            rule = {**rule, "invalid_code": code}
        out.append(rule)
    return out


#: Each vane axis's two ends, in the code space a DEVICE'S MODEL publishes -- derived from the
#: encoder's own constants rather than written out again. The up-down axis needs the translation
#: (its wire auto is `0x0c`, its model's is `8`); the left-right axis is the same in both spaces.
#: The two vane axes, as (decode key, published attribute name).
_VANE_AXES = (
    ("swing_vertical", "windDirectionVertical"),
    ("swing_horizontal", "windDirectionHorizontal"),
)

_VANE_ENDS = {
    "swing_vertical": (
        VANE_V_EPP_TO_MODEL[GRSETDAC_ENUMS["windDirectionVertical"]["off"]],
        VANE_V_EPP_TO_MODEL[GRSETDAC_ENUMS["windDirectionVertical"]["on"]],
    ),
    "swing_horizontal": (
        GRSETDAC_ENUMS["windDirectionHorizontal"]["off"],
        GRSETDAC_ENUMS["windDirectionHorizontal"]["on"],
    ),
}


class HaismartCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Polls one AC over uSS and exposes the parsed full-status report."""

    config_entry: HaismartConfigEntry

    def __init__(self, hass: HomeAssistant, entry: HaismartConfigEntry) -> None:
        self.host: str = entry.data[CONF_HOST]
        self.device_id: str = entry.data[CONF_DEVICE_ID]
        self._local_key: str = entry.data[CONF_LOCAL_KEY]
        self.product_code: str = entry.data.get(CONF_PRODUCT_CODE) or DEFAULT_PRODUCT_CODE
        # uPlusId (device-list wifiType) — the precise wire-model key when the cloud onboarding
        # stored it; None for manual onboarding, where the decoder keys on report length instead.
        self.uplus_id: str | None = entry.data.get(CONF_UPLUS_ID) or None
        # The device's stated deviceType, when cloud onboarding captured it. Diagnostics only; a
        # class can be derived from the uPlusId but the variant cannot, and neither picks a decoder.
        self.device_type: str | None = entry.data.get(CONF_DEVICE_TYPE) or None
        # Cross-check verdict between the shipped rules and any fetched ones: None when only one
        # source answered, else 'agree' / 'differ' / 'identity-mismatch'. Diagnostics only.
        self.model_rules_agreement: str | None = _rule_agreement(entry)
        self.digital_model: dict[str, Any] | None = _load_digital_model(entry)
        #: The code that chose the built-in profile, ``""`` for the generic one -- see
        #: `_profile_code`. Diagnostics report it beside the profile, since `product_code` above
        #: can be a fallback that chose nothing.
        self.profile_code: str = _profile_code(entry)
        self.profile: AttributeProfile = _build_profile(
            entry, self.profile_code, self.digital_model
        )
        self.model_codes: dict[str, set[int]] = _model_authorized_codes(self.digital_model)
        self.localkey_version: int | None = entry.data.get(CONF_LOCALKEY_VERSION)
        self.last_raw_status: bytes | None = None
        # the most recent extended (telemetry) frame, kept for the same reason
        self.last_raw_extended: bytes | None = None
        #: What the most recent control op sent and what the appliance answered: the changes, the
        #: reply frame types, any refusal code with the product's own sentence for it, and which
        #: derived command numbers the answer settled. Diagnostics carry it, so "I pressed it and
        #: got an error" arrives with the appliance's actual answer rather than a paraphrase.
        self.last_control: dict[str, Any] | None = None
        # The last few commands, each with the exact frame sent -- `last_control` keeps only one.
        self.control_log: deque[dict[str, Any]] = deque(maxlen=CONTROL_LOG_SIZE)
        #: When a poll's status push and the same poll's extended report disagree about a setting,
        #: the appliance is asked directly (`_async_check_push`). How often that happened, the
        #: latest case -- both readings and the appliance's own answer -- and whether the check has
        #: been switched off for this unit, for diagnostics.
        self.status_checks: dict[str, Any] = {"count": 0, "last": None, "off": None}
        # Settings whose copy in the extended report the appliance itself has contradicted: its
        # direct answer sided with the push, so on this unit the two reports differ there by design.
        self._status_check_ignored: set[str] = set()
        self._status_check_unanswered = 0
        # True while the latest check found the push saying something the appliance's own answer
        # did not: a command seeded from that push would send the stale settings back (`_build`).
        self._push_is_stale = False
        # Whether this unit answers the extended-status query (running power / compressor figures).
        # None = not yet known; settled on the first cycle that produces a status report.
        self.supports_extended: bool | None = None
        self._ask_extended = True
        # Which published form of the extended query to send. A unit that stays silent
        # may not lack telemetry -- it may only be of the generation that asks for it
        # under a different frame type -- so the forms are tried in turn before the
        # capability is written off. See EXTENDED_STATUS_FRAME_TYPES.
        self._extended_form = 0
        # consecutive cycles that carried status but no extended report (see EXTENDED_MISSES)
        self._extended_misses = 0
        # consecutive cycles the unit ANSWERED the telemetry query with a big-data frame we
        # have no field map for (a model larger than any published layout). Kept apart from
        # `_extended_misses`, which counts SILENCE: an answered-but-unmapped frame is never a
        # miss -- the unit copes with the query, so it keeps being polled and captured -- but
        # its telemetry entities cannot populate, so they retire once this crosses the same
        # threshold, while polling continues.
        self._undecoded_extended = 0
        # The last extended reading actually reported, with when it arrived and the on/off state it
        # described. A cycle that carries no extended report re-publishes it (see
        # `_apply_telemetry`) so a control op does not blank the telemetry entities.
        self._telemetry: dict[str, Any] = {}
        self._telemetry_at = 0.0
        self._telemetry_power: bool | None = None
        # last fault reading, held across control sessions that never request the alarm frame
        self._alarms: dict[str, Any] = {}
        self._alarms_at = 0.0
        # The outdoor reading last seen, and when it was last known to speak for now (see
        # `_drop_stale_outdoor_temp`). Starting the clock at first sight rather than at zero means a
        # restart holds a possibly-parked reading for at most one `OUTDOOR_TEMP_MAX_AGE`, which is
        # better than blanking a sensor whose unit may have been off for two minutes.
        self._outdoor_temp: float | None = None
        self._outdoor_temp_fresh_at: float | None = None
        self._outdoor_temp_stale = False
        self._misses = 0
        # Consecutive failed cycles whose predecessor's reading is still being published, and when
        # that run of failures began (see `_held_status`). Cleared by any successful read.
        self._held_cycles = 0
        self._held_since = 0.0
        # Whether the last localKey re-fetch failed on the network rather than the account (see
        # `_raise_rotation_unhealed`).
        self._refresh_unreachable = False
        # When the current run of unreachable re-fetches began: see `_outage_since`, which keeps it
        # outside this object.
        # Cloud reachability, from the key-free UDISCOVERY query (see const.py). `None` = not known
        # (never answered, or the unit does not implement it) -- deliberately NOT False, so a device
        # that cannot tell us reads "unknown" rather than being reported as cut off.
        self.cloud_connected: bool | None = None
        self.cloud_state: int | None = None
        # Module firmware and uSDK version, reported by the same query. The firmware is the HA
        # device's software version so it shows on the device page; both are also reported in
        # diagnostics, because that is the file people attach to issues and the device page is not
        # in it. Which module a unit shipped with matters as much as the model on the sticker.
        self.firmware: str | None = None
        self.sdk_version: str | None = None
        # Where the AC says it is. Only used in diagnostics: if this stops matching the configured
        # host the unit has moved on DHCP, which is the commonest way a working setup breaks and
        # otherwise presents as an AC that simply stopped answering.
        self.reported_host: str | None = None
        self.reported_port: int | None = None
        # The protocol name the appliance announces in its discovery reply. Every one seen says
        # UWT, yet is driven with the uss_pro adapter successfully -- so this selects nothing and
        # is recorded only so that an appliance announcing something else stops being invisible.
        self.reported_protocol: str | None = None
        self._rediscover_next = 0.0
        # Snapshot of the options this coordinator was built with, so the entry's update listener
        # can tell an options change (reload) from the runtime data writes below (do not reload).
        # Only cores without `OptionsFlowWithReload` register that listener
        # (`const.OPTIONS_FLOW_RELOADS`); on the others nothing reads this.
        self.options: dict[str, Any] = dict(entry.options)
        # True when the last report was decoded from Haier's own byte map for this typeid (the
        # device_model path) rather than from a hand-written AC family. Suppresses the
        # unknown-layout repair -- see _note_unknown_layout.
        self.model_decoded: bool = False
        # A byte map fetched for this entry (see `device_model`), built once and kept.
        self._fetched_model: DeviceModel | None = None
        # The platforms this entry was forwarded, set by async_setup_entry and read by
        # async_unload_entry so the two cannot disagree (see __init__.py).
        self.platforms: list[Any] = []
        self.supports_udiscovery: bool | None = None
        self._udiscovery_next = 0.0
        self._udiscovery_misses = 0
        # length of a status report we could only partially decode, or None. Drives the repair.
        self.unknown_layout: int | None = None
        # distinct status reports kept while the layout is unrecognised (see _remember_report)
        self._recent_reports: list[bytes] = []
        # Every kind of frame this appliance has sent on the LAN, parsed or not, with the latest
        # bytes of each -- keyed on frame type and command. See _record_frames.
        self.lan_frames: dict[str, dict[str, Any]] = {}
        # The latest bytes of each STATUS report the byte map places fields in, and when they came,
        # keyed on its command ("6D01", "6D02", ...). An appliance may split its state across
        # several (see `_model_state`).
        self._status_frames: dict[str, tuple[bytes, float]] = {}
        # The uSS messages of the most recent read session, one record each, decrypted or not
        # (uss.collect_session_blobs). Diagnostics prints both.
        self.uss_trace: list[dict[str, Any]] = []
        # length of a report that decoded fully via a KNOWN non-classic wire model that is not yet
        # write-capable (read-only family), or None. Blocks control with a clear message — unlike
        # unknown_layout it raises no repair, because monitoring works.
        self.read_only_layout: int | None = None
        # the non-classic wire model in use (set on decode), or None for the classic family. Drives
        # the family-specific control encoder.
        self._wire_model: WireModel | None = None
        # These units accept ONE connection at a time (§2.1), and nothing in Home Assistant
        # serializes a command against a poll — or against another command: applying a scene fires
        # its entities concurrently, so one carrying the thermostat and a switch sends two ops at
        # once. Every uSS session therefore goes through this lock. It is not only about the refused
        # second connection: a control op seeds its group-set from the status the AC pushes on the
        # op's OWN connection, so two overlapping ops each seed from a baseline taken before the
        # other applied, and a group-set writes the WHOLE attribute vector — so the later reply
        # silently reverts the earlier change instead of half-applying it.
        self._session = asyncio.Lock()
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {self.device_id}",
            update_interval=timedelta(
                seconds=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            ),
        )

    async def _async_update_data(self) -> dict[str, Any]:
        """One poll cycle, with the previous reading standing in for a few failed ones.

        A failed cycle takes every entity of the appliance to `unavailable` together, which is the
        right answer for an air conditioner that has been switched off at the wall and the wrong one
        for a Wi-Fi network that dropped a packet. On a rough site the second is far commoner --
        these modules accept one session at a time and close it after about 17 seconds whatever
        happens -- and it presented as an integration that erred constantly (issue #6, where an
        unrelated device on the same subnet went quiet in the same windows).

        So a miss holds the last reading instead, for at most `STATUS_MISSES_HELD` cycles and
        `STATUS_HOLD_MAX_AGE` seconds. The same trade the telemetry and fault readings already make,
        for the same reason: a value from seconds ago beats a gap, and a unit that has genuinely
        stopped answering still ends up honestly unavailable rather than frozen on an old number.

        Nothing is suppressed. The miss counter, the localKey-rotation probe and the rediscovery
        sweep all still run in the cycle below -- only the moment the entities go unavailable moves.
        """
        try:
            state = await self._async_read_cycle()
        except UpdateFailed as err:
            if (held := self._held_status(err)) is not None:
                return held
            raise
        self._held_cycles = 0
        self._outage_since = None     # the key decrypted a report, so no rotation is unhealed
        self._remember_heat_seen(state)
        return state

    @callback
    def async_set_updated_data(self, data: dict[str, Any]) -> None:
        """Publish fresh state from outside a poll (a write's echo), ending any hold.

        Fresh data from the unit ends a failure run whichever path brought it. Left counting, the
        next miss would resume a run the echo had already broken and could drop the entities to
        unavailable a cycle early -- or measure its age from a failure long since healed.
        """
        self._held_cycles = 0
        self._held_since = 0.0
        # A command's answer is the unit's own report, so it is as good evidence as a poll's.
        self._remember_heat_seen(data)
        super().async_set_updated_data(data)

    def _held_status(self, err: UpdateFailed) -> dict[str, Any] | None:
        """The previous reading, while a failed cycle is still within the hold. Else ``None``.

        Two bounds, because either alone breaks at some poll interval: the count stops a fast poll
        holding a stale reading for many minutes, the clock stops a slow one doing it in two cycles.
        """
        if self.data is None:
            return None       # nothing to stand in for -- a first read has to fail honestly
        now = self.hass.loop.time()
        if not self._held_cycles:
            self._held_since = now
        self._held_cycles += 1
        if self._held_cycles > STATUS_MISSES_HELD or now - self._held_since > STATUS_HOLD_MAX_AGE:
            return None
        _LOGGER.debug(
            "%s: %s -- holding the previous reading (%d of %d, %.0fs)",
            self.device_id, err, self._held_cycles, STATUS_MISSES_HELD, now - self._held_since,
        )
        return self.data

    async def _async_read_cycle(self) -> dict[str, Any]:
        # One connection per cycle: these units accept a single session at a time, so the
        # extended-status query rides along inside the ordinary read rather than costing a second
        # connection or its own poll interval. `_ask_extended` latches off if a unit turns out not
        # to cope with it, so an unfamiliar model degrades to plain status instead of failing.
        try:
            blobs = await self._async_read()
        except LocalKeyRotated as err:
            # The appliance said so itself, in the handshake, before anything was decrypted. Fix it
            # in this cycle rather than reporting an unreachable appliance: the alternative is two
            # more failed polls and a probe that can only learn what we were just told.
            _LOGGER.info("%s while reading; re-keying and retrying this cycle", err)
            if not await self._async_gateway_refresh():
                # Decided from what the handshake said. Handing this to `_check_localkey_rotation`
                # used to probe for the same version and fetch a SECOND time, then demand a reauth
                # even when the key service was only unreachable.
                self._raise_rotation_unhealed(err.held_version, err.device_version, err)
            self.clear_stale_localkey_issue()
            try:
                blobs = await self._async_read()
            except (TimeoutError, OSError, RuntimeError, ValueError) as again:
                # Once. An appliance rotating faster than a key can be fetched must not turn every
                # poll into a pair of cloud requests.
                raise UpdateFailed(
                    f"uSS read from {self.host} failed after re-keying: {again}"
                ) from again
        except (TimeoutError, OSError, RuntimeError, ValueError) as err:
            # ValueError is uSS decoding (a short message, a failed MD5): a missed cycle like the
            # rest, so it goes through the hold and the miss accounting rather than escaping them.
            # Before giving up: the AC may simply have moved. Ask the LAN who is out there, and if
            # this unit answers from a new address, follow it and retry in the same cycle -- the
            # user sees nothing at all rather than an AC that went unavailable until they noticed.
            if not await self._async_rediscover_host():
                raise UpdateFailed(f"uSS read from {self.host} failed: {err}") from err
            try:
                blobs = await self._async_read()
            except (TimeoutError, OSError, RuntimeError, ValueError) as retry_err:
                raise UpdateFailed(
                    f"uSS read from {self.host} failed: {retry_err}"
                ) from retry_err

        # The read succeeded, so the unit is reachable: a silent UDISCOVERY query now means the
        # module does not implement it, not that the network is down. That distinction is why this
        # sits here rather than at the top of the cycle.
        await self._async_poll_cloud_state()

        telemetry, extended_blob = _telemetry_from(blobs, self.uplus_id)
        if extended_blob is not None:
            self.last_raw_extended = extended_blob
        alarms = self._held_alarms(
            _alarms_from(
                blobs, self._alarm_names(), shared_table=self.uses_curated_ac_entities
            )
        )
        self._record_frames(blobs, "poll")

        async for blob in self._status_candidates(blobs):
            if state := parse_full_status(
                blob,
                self.profile,
                self.digital_model,
                uplus_id=self.uplus_id,
                order=self.declared_group_order,
            ):
                # Only a REPORT is checked against the extended one: an `02` is the appliance's own
                # answer to the question the check would ask.
                if extended_blob is not None and epp_frame_type(blob) != 0x02 and (
                    checked := await self._async_check_push(blob, extended_blob)
                ) is not None:
                    blob, state = checked
                self._misses = 0
                self.last_raw_status = blob
                # Before the layout bookkeeping below: `_note_unknown_layout` reads `model_decoded`.
                self._attach_model_state(state, blob)
                if state.get("partial"):
                    # Decoded, but only the layout-independent fields: this model's report
                    # length has no confirmed layout. Keeping the blob matters -- it is exactly
                    # what a maintainer needs, and diagnostics used to report `null` for this case.
                    self._note_unknown_layout(blob)
                else:
                    self._clear_unknown_layout()
                # A known non-classic family decodes fully. Track its wire model (drives the
                # family-specific control encoder) and, if it has no confirmed write path, flag it
                # read-only so control returns a clear message instead of a wrong-family group-set.
                # A related layout is chosen by trying each published relative's offset and
                # keeping the one the report agreed with, and the decode reports that choice only
                # by name -- so rebuild the model from the name rather than repeating the search.
                # Without this the layout would decode fine and then be commanded through the
                # CLASSIC field map, which is a different frame on every family but one.
                self._wire_model = (
                    None if len(blob) in STATUS_LAYOUTS
                    else select_wire_model(len(blob), self.uplus_id)
                    or related_model_named(
                        str(state.get("layout") or ""),
                        len(blob),
                        order=self.declared_group_order,
                        uplus_id=self.uplus_id,
                    )
                )
                self.read_only_layout = (
                    len(blob) if state.get("writable") is False else None
                )
                # The readings the extended query answers that this family's own STATUS report
                # already supplies -- the 175-byte family reads live input power straight out of
                # its report, at word 41. Those are being answered every cycle, in the report
                # itself, so they must never hang on whether the telemetry question gets a reply.
                # Restoring them here also heals an entry that recorded one under the old rule,
                # which refused the whole key set at once: that took issue #8's power sensor away
                # from the one family with a measured wattage, because no telemetry answer was
                # decoded from that unit while it reported watts in every status frame. (Whether it
                # answered at all is not known: the decoder of that time read only 141-byte
                # reports, and this family's is 189.)
                in_status = [k for k in EXTENDED_READING_KEYS if k in state]
                if in_status:
                    self._async_reading_returned(in_status)
                if telemetry:
                    self.supports_extended = True
                    self._extended_misses = 0
                    self._undecoded_extended = 0
                    # An appliance that answers after we had written it off gets its entities back.
                    # A firmware update can add the extended report, and a refusal recorded before
                    # that must not be the last word -- otherwise the removal below would be a
                    # one-way door, which is exactly the objection the old "create everything
                    # unconditionally" rule was built to avoid. Only the keys THIS frame carries,
                    # though: a family that decodes telemetry but never reports power must not have
                    # its power entity restored every cycle only to be retired again (below).
                    self._async_reading_returned(
                        [k for k in EXTENDED_READING_KEYS if k in telemetry]
                    )
                    # A unit that decodes telemetry yet reports no power -- and no power in its
                    # status frame either -- does not measure the electrical quantities: the 0d012
                    # three-phase cabinets report the compressor drive frequency and the
                    # refrigeration temperatures, not watts or amps (the current field is pinned at
                    # a sentinel that never tracks load). Those two entities can never fill, so
                    # retire them rather than leave them unknown for the life of the install. The
                    # decode drops them identically whether the unit is idle or running, so this is
                    # stable; a family that carries power in its STATUS report (issue #8) keeps it,
                    # because `state` already holds it here.
                    if "power_w" not in telemetry and "power_w" not in state:
                        self._async_reading_refused(("power_w", "compressor_current_a"))
                    elif "compressor_current_a" not in telemetry:
                        # Power measured, current not: the field sits at its 51.1 A ceiling beside
                        # a real wattage (issue #21: 155 W, under one amp), and the decode drops it
                        # on every frame alike. Every telemetry map publishes the current, so it
                        # is missing only when the frame's own value was not a reading; a frame
                        # that later carries one gives the sensor back (above).
                        self._async_reading_refused(("compressor_current_a",))
                elif extended_blob is not None:
                    # The unit ANSWERED the telemetry query, with a big-data frame this build has no
                    # field map for -- a newer or larger model than any published layout. That is
                    # not silence and not a fault: the unit supports the query and copes with
                    # the extra frame, so keep asking -- that keeps the frame fresh in
                    # `last_raw_extended` and the lan-frame ledger for whoever adds its map. The
                    # telemetry ENTITIES
                    # cannot populate without that map, though, so they retire at the same threshold
                    # a silent unit's do -- the difference is only that polling does NOT stop, so a
                    # build that later learns the layout lights them straight back up.
                    self._extended_misses = 0
                    self._undecoded_extended += 1
                    if self._undecoded_extended == EXTENDED_MISSES:
                        _LOGGER.info(
                            "%s answers the telemetry query with a %d-byte big-data frame this "
                            "build has no field map for; still capturing it every poll, but its "
                            "power and compressor entities cannot be filled and are being removed",
                            self.host, len(extended_blob),
                        )
                        self._async_reading_refused(
                            k for k in EXTENDED_READING_KEYS if k not in state
                        )
                elif self.supports_extended is True and not self._ask_extended:
                    # The query was paused by an empty cycle (see below), and reads are working
                    # again — so ask for the extended report again rather than leaving a unit that
                    # has already answered one without its telemetry for the rest of the run.
                    self._ask_extended = True
                elif self._ask_extended and self.supports_extended is None:
                    # Status arrived but no extended report, which usually means this unit does not
                    # offer one -- so stop appending a frame it ignores on every poll from now on.
                    # But not on the first cycle: a single reply can simply be dropped, and writing
                    # the capability off costs the unit seven entities until the entry is reloaded.
                    # Same reasoning (and the same threshold) as UDISCOVERY_MISSES.
                    self._extended_misses += 1
                    if self._extended_misses >= EXTENDED_MISSES:
                        if self._extended_form + 1 < len(EXTENDED_STATUS_FRAME_TYPES):
                            # Silence may mean the query was asked in the form this generation does
                            # not publish. Try the next one from a clean count before deciding.
                            self._extended_form += 1
                            self._extended_misses = 0
                            _LOGGER.debug(
                                "%s did not answer the extended-status query in %d cycles; "
                                "retrying with frame type %#04x",
                                self.host, EXTENDED_MISSES,
                                EXTENDED_STATUS_FRAME_TYPES[self._extended_form],
                            )
                        else:
                            self.supports_extended = False
                            self._ask_extended = False
                            _LOGGER.debug(
                                "%s answered none of the %d published forms of the extended-status "
                                "query; removing the power and compressor entities for this unit",
                                self.host, len(EXTENDED_STATUS_FRAME_TYPES),
                            )
                            # A refusal, not a silence: the status report arrived on every one of
                            # these cycles and the extended one never did, in every published form
                            # of the question. This appliance does not measure these things, so its
                            # entities for them are removed and not offered again -- an entity that
                            # will read `unknown` for the life of the installation is worse than no
                            # entity at all. Except the readings the status report itself carries
                            # (`in_status`): those the appliance IS answering, just not via this
                            # query, and the refusal must not reach them.
                            self._async_reading_refused(
                                k for k in EXTENDED_READING_KEYS if k not in state
                            )
                self._attach_derived_state(state, blob, telemetry, alarms)
                return state

        # Connected fine but nothing decoded — either the AC pushed no full report this
        # cycle (transient) or every biz payload failed the MD5 check (stale localKey).
        # If we appended the extended query, stop asking for now so the next cycle retries with a
        # plain read: a unit that cannot cope with the extra frame must not lose its status over it.
        if self._ask_extended:
            self._ask_extended = False
            if self.supports_extended is True:
                # This unit HAS answered the extended query, so the extra frame is not what broke
                # this cycle — a stale key or a dropped push is. Pause it for one cycle to be sure,
                # then re-arm above once a status decodes again. Concluding "unsupported" here used
                # to be permanent, so one empty cycle took the telemetry entities out for good.
                _LOGGER.debug(
                    "no decodable status from %s; pausing the extended-status query for one cycle "
                    "(this unit has answered it before)", self.host,
                )
            else:
                self.supports_extended = False
                _LOGGER.debug(
                    "no decodable status from %s while asking for extended status; dropping the "
                    "extra query and retrying with a plain read", self.host,
                )
        self._log_undecodable(blobs)
        self._misses += 1
        # capture BEFORE the probe below resets it, or the message always reports 0
        misses = self._misses
        if self._misses >= _MISSES_BEFORE_PROBE:
            # probe once at the threshold; if the key still matches it's a transient miss, so
            # reset the counter rather than re-probe (an extra handshake) on every later cycle.
            await self._check_localkey_rotation()
            self._misses = 0
        raise UpdateFailed(
            f"no decodable status from {self.host} ({misses} consecutive misses)"
        )

    async def _status_candidates(self, blobs: list[bytes]) -> AsyncIterator[bytes]:
        """The frames that may hold this cycle's status report, best first, fetched only as needed.

        The read loop takes the first that decodes, so a later source is consulted only when every
        earlier one failed:

        1. What the session carried. Every unit met before issue #21 opens a session with its
           status report, and that is what this cycle used to depend on entirely.
        2. The status a big-data report carries, for a family whose byte map repeats the whole
           status report at its head (`status_from_bigdata`). Issue #21's unit often sends only
           that report -- twice per session, with no status and no alarm frame -- while its sibling
           with the same product id sends the status as usual.
        3. The appliance's answer to ``getAllProperty`` (``4D01``), in one extra read-only
           session: Haier's serial standard has every appliance answer it with its full status
           (``02``), and that answer is put first. Asked only when the session decrypted at all --
           an empty session means the key is wrong, and a second one would fail the same way.
        """
        for blob in blobs:
            yield blob
        for blob in blobs:
            if (carried := status_from_bigdata(blob, self.uplus_id)) is not None:
                _LOGGER.debug(
                    "%s sent no status report this session; reading the one its %d-byte big-data "
                    "report carries", self.host, len(blob),
                )
                yield carried
        if not blobs:
            return
        _LOGGER.debug(
            "%s sent no status report this session; asking for one (getAllProperty)", self.host
        )
        reply = await self._async_ask_status("status-query")
        for blob in sorted(reply, key=lambda b: epp_frame_type(b) != 0x02):
            yield blob

    async def _async_ask_status(self, session: str) -> list[bytes]:
        """One extra read-only session that asks for the appliance's status (``4D01``).

        Its decrypted frames, recorded for diagnostics under ``session``, or ``[]`` when the
        session failed. Never raises for a failed connection: the caller already has a cycle to
        report, and this was only ever a second chance at it.
        """
        try:
            async with self._session:
                reply = await async_read_status(
                    self.host, self.device_id, self._local_key, timeout=READ_TIMEOUT,
                    expect_localkey_version=self.localkey_version or None,
                    extra_request=getallproperty_epp_frame(),
                )
        except (LocalKeyRotated, TimeoutError, OSError, RuntimeError, ValueError) as err:
            _LOGGER.debug("%s: asking for its status failed: %s", self.host, err)
            return []
        self._record_frames(reply, session)
        return reply

    async def _async_read(self) -> list[bytes]:
        """One read cycle against the current host, holding the single-session lock."""
        trace: list[dict[str, Any]] = []
        async with self._session:
            blobs = await async_read_status(
                self.host, self.device_id, self._local_key, timeout=READ_TIMEOUT,
                # The same guard the control path has always had. Without it a rotation is not
                # recognised as one: every payload fails its checksum, the cycle reports "nothing
                # decoded", and only after two more misses does a THIRD connection go and ask the
                # appliance a question its handshake already answered. Appliances left on the
                # cloud re-key roughly hourly, so that is a recurring outage on exactly the
                # installs this code path can never be exercised against here -- ours are
                # firewalled and their key has not moved in weeks.
                expect_localkey_version=self.localkey_version or None,
                extra_request=(
                    extended_status_epp_frame(EXTENDED_STATUS_FRAME_TYPES[self._extended_form])
                    if self._ask_extended else None
                ),
                trace=trace,
            )
        # Kept whether or not anything decoded: a session whose messages all failed to decrypt, or
        # carried only short acks, is exactly what a bug report has to be able to show.
        self.uss_trace = trace
        return blobs

    def _contradicted_settings(
        self, push: bytes, extended: bytes
    ) -> dict[str, tuple[Any, Any]]:
        """Settings a poll's status push and the same poll's extended report give different values.

        ``{attribute: (pushed, reported)}`` over the settings this appliance's group set carries,
        read from each report with Haier's byte map for the Model ID. Empty when there is no map, no
        declared group set, or nothing disagrees -- as in every same-poll pair of reports on record
        but one.
        """
        model = self.device_model
        if model is None or self.status_checks["off"]:
            return {}
        settings = frozenset(self.declared_group_order) - self._status_check_ignored
        if not settings:
            return {}
        pushed = model.decode(push, only=settings)
        reported = model.decode(extended, status_cmd=STATUS_BIGDATA, only=settings)
        return {
            name: (pushed[name], reported[name])
            for name in sorted(pushed.keys() & reported.keys())
            if pushed[name] != reported[name]
        }

    async def _async_check_push(
        self, push: bytes, extended: bytes
    ) -> tuple[bytes, dict[str, Any]] | None:
        """Ask the appliance itself when a poll's two reports disagree about a setting.

        The status that opens every session is a REPORT the module passes on (frame type ``06``),
        not the appliance's answer to a question; the extended report is the answer to the one we
        ask in the same session. Haier's UART standard lets an appliance report a change either in
        full (``6D01``) or as only the parameters that changed (``6C01``), and in the one capture
        where the two disagreed (issue #19, an AQUA wall unit) the pushed status still said "on,
        19 C" while the extended report, Haier's cloud and the unit's owner all said "off, 20 C" --
        so Home Assistant showed the unit running when it was not. Everywhere else, including two
        polls straight after a command on a live unit, the two agree on every shared attribute.

        So a disagreement is not resolved by preferring either report. The appliance is asked with
        ``getAllProperty`` (``4D01``), the read-only query every published model declares, in one
        extra session, and its own answer (frame type ``02``) is the status this cycle uses. Bounded
        two ways: a setting the appliance's answer sides with the push on is a difference by design
        for this unit and is not checked again, and a unit that answers the query three times in a
        row with nothing usable stops being asked. Any failure leaves the push in place.
        """
        contradicted = self._contradicted_settings(push, extended)
        if not contradicted:
            self._push_is_stale = False
            return None
        from datetime import UTC, datetime

        from .vendor.haismart_hrdp.uss import epp_frame_type

        self.status_checks["count"] += 1
        record: dict[str, Any] = {
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "pushed": {name: pushed for name, (pushed, _) in contradicted.items()},
            "extended": {name: reported for name, (_, reported) in contradicted.items()},
            "answer": None,
        }
        self.status_checks["last"] = record
        if not (reply := await self._async_ask_status("check")):
            return None
        for blob in reversed(reply):
            if epp_frame_type(blob) != 0x02:
                continue      # the session's own push is the report in question, not an answer
            state = parse_full_status(
                blob, self.profile, self.digital_model,
                uplus_id=self.uplus_id, order=self.declared_group_order,
            )
            if not state:
                continue
            self._status_check_unanswered = 0
            model = self.device_model
            assert model is not None              # `_contradicted_settings` returned something
            answer = model.decode(blob, only=frozenset(contradicted))
            record["answer"] = answer
            by_design = {
                name for name, (pushed, _) in contradicted.items() if answer.get(name) == pushed
            }
            if by_design:
                self._status_check_ignored |= by_design
            self._push_is_stale = len(by_design) < len(contradicted)
            _LOGGER.debug(
                "%s: status push and extended report disagreed on %s; the appliance answered %s",
                self.host, sorted(contradicted), answer,
            )
            return blob, state
        self._status_check_unanswered += 1
        if self._status_check_unanswered >= EXTENDED_MISSES:
            self.status_checks["off"] = "the appliance did not answer the status query"
        return None

    def _record_frames(self, blobs: list[bytes], session: str) -> None:
        """Keep every frame the appliance sent this session, parsed or not, with its bytes.

        A session's blobs are sifted for the status report, the telemetry frame and the alarm
        frame; a push nothing here decodes would otherwise never reach a bug report. The vendor's
        own module has status frames of its own, one of which carries its presence sensor and the
        sensed person's distance; whether any of that reaches the LAN is a question the diagnostics
        file must be able to answer. Each frame kind is counted and its latest bytes kept, keyed on
        frame type and command.
        """
        # Both derive from the stored model on every access; once per session, not once per frame.
        names = self._alarm_names()
        order = self.declared_group_order
        for blob in blobs:
            # Every status report the byte map has a section for, by command -- before the overflow
            # guard below, which only limits what diagnostics keep. `_model_state` reads these.
            if (name := self._own_status_cmd(blob)) is not None:
                self._status_frames[name] = (blob, self.hass.loop.time())
            key = frame_key(blob)
            if key not in self.lan_frames and len(self.lan_frames) >= _LAN_FRAME_KINDS:
                self.lan_frames.setdefault("_overflow", {"count": 0})["count"] += 1
                continue
            if parse_alarm_frame(blob, names) is not None:
                role = "alarm"
            elif parse_extended_status(blob, uplus_id=self.uplus_id):
                role = "telemetry"
            elif parse_full_status(
                blob, self.profile, self.digital_model, uplus_id=self.uplus_id, order=order,
            ):
                role = "status report"
            else:
                role = describe_epp_frame(blob) or "unparsed"
            entry = self.lan_frames.setdefault(key, {"count": 0, "sessions": []})
            entry["count"] += 1
            entry.update(role=role, length=len(blob), last_hex=blob.hex())
            if session not in entry["sessions"]:
                entry["sessions"].append(session)
            if role == "unparsed" and entry["count"] == 1:
                _LOGGER.debug(
                    "%s sent a frame nothing here decodes (%s, %d bytes); kept for diagnostics",
                    self.host, key, len(blob),
                )

    async def _async_rediscover_host(self) -> bool:
        """Find this AC at a new address after a failed read. ``True`` if the host changed.

        These modules move on DHCP, and until now that presented as an AC that simply stopped
        responding -- indistinguishable from a dead unit or a stale key, and fixable only by hand.
        Since the deviceId is the module's MAC, an ARP/DHCP lookup recognises the unit wherever it
        landed and the entry is corrected without the user doing anything (see `discovery.py` for
        why that is preferred over the protocol's own broadcast).

        Never raises: this runs on a failure path and must not replace the real error.
        """
        now = self.hass.loop.time()
        if now < self._rediscover_next:
            return False
        self._rediscover_next = now + REDISCOVER_COOLDOWN
        host = await async_find_host(self.hass, self.device_id)
        if host is None or host == self.host:
            return False
        _LOGGER.info(
            "%s moved from %s to %s; updating the entry to follow it",
            self.device_id, self.host, host,
        )
        self.host = host
        self.hass.config_entries.async_update_entry(
            self.config_entry, data={**self.config_entry.data, CONF_HOST: host}
        )
        self._sync_device_registry()
        return True

    def _sync_device_registry(self) -> None:
        """Keep the HA device's firmware version and configuration link in step with what we learn.

        `entity.py` builds its DeviceInfo once per entity, so both values freeze at the moment the
        entities are created. Firmware that arrives on a later UDISCOVERY reply -- because the
        first query went unanswered, or the module was slow -- then never shows up at all, and
        after the AC moves on DHCP the configuration link still points at the address it left, on
        the very page someone opens to work out why it stopped answering.

        Never raises, and a no-op once both agree: this runs on every successful discovery query.
        """
        registry = dr.async_get(self.hass)
        identifier = (DOMAIN, self.device_id)
        # Home Assistant 2026.10 scopes identifiers to a config entry and deprecates the unscoped
        # lookup (removed in 2027.8); earlier releases have only the unscoped one.
        by_identifier = getattr(registry, "async_get_device_by_identifier", None)
        if by_identifier is not None:
            device = by_identifier(identifier, self.config_entry.entry_id)
        else:
            device = registry.async_get_device(identifiers={identifier})
        if device is None:
            return      # the first refresh runs before the platforms create the device
        updates: dict[str, Any] = {}
        if self.firmware and device.sw_version != self.firmware:
            updates["sw_version"] = self.firmware
        url = f"http://{self.host}"
        if device.configuration_url != url:
            updates["configuration_url"] = url
        if updates:
            registry.async_update_device(device.id, **updates)

    async def _async_poll_cloud_state(self) -> None:
        """Refresh whether the AC can reach Haier's cloud, on its own slow cadence.

        One UDP round trip on :7083, no localKey and no account involved -- which is the point: it
        lets someone who has firewalled their AC confirm the block holds without asking Haier
        anything. Never raises: this is a diagnostic signal and must not be able to fail a poll.

        A unit that stays silent is backed off to UDISCOVERY_RETIRE_INTERVAL rather than abandoned:
        the answer can come back (a firmware update, or simply an access point that stopped eating
        the datagrams), and one query an hour costs nothing against what giving up loses.
        """
        now = self.hass.loop.time()
        if now < self._udiscovery_next:
            return
        self._udiscovery_next = now + UDISCOVERY_INTERVAL
        try:
            info = await udiscovery.async_query(self.host, timeout=UDISCOVERY_TIMEOUT)
        except OSError as err:
            _LOGGER.debug("UDISCOVERY query to %s failed: %s", self.host, err)
            info = None
        if info is None:
            self.cloud_state = None
            self.cloud_connected = None
            self._udiscovery_misses += 1
            if self._udiscovery_misses >= UDISCOVERY_MISSES:
                self._udiscovery_next = now + UDISCOVERY_RETIRE_INTERVAL
                if self.supports_udiscovery is not False:
                    self.supports_udiscovery = False
                    _LOGGER.debug(
                        "%s does not answer the UDISCOVERY query; the cloud-connection sensor will "
                        "stay unavailable for this unit, and the query drops to one attempt every "
                        "%.0f s in case that changes", self.host, UDISCOVERY_RETIRE_INTERVAL,
                    )
            return
        self._udiscovery_misses = 0
        self.supports_udiscovery = True
        self._learn_identity(info)
        if info.cloud_connected is not self.cloud_connected:
            _LOGGER.debug(
                "%s cloud connectivity: %s (state %s)",
                self.host, info.cloud_connected, info.cloud_state,
            )
        self.cloud_state = info.cloud_state
        self.cloud_connected = info.cloud_connected
        # The appliance has just told us whether it can still re-key; that plus whether this entry
        # can fetch a new key is the whole condition, so decide it here rather than on a timer.
        self._sync_rotation_warning()

    def _learn_identity(self, info: udiscovery.DeviceInfo) -> None:
        """Record what the AC says about itself: firmware, and the uPlusId if we lack it.

        The uPlusId is the precise wire-model key. Until now it arrived only from the cloud device
        list, so a `manual` (fully offline) install had to fall back to keying the decoder on report
        length -- which is what makes an unfamiliar model decode partially or not at all. The AC
        hands it over for free, so an offline install can now be exactly as accurate as a cloud one.

        It is written into the config entry rather than kept in memory: entry data lives in
        `.storage`, so it rides along in Home Assistant backups the same way the localKey does, and
        survives a restart without re-querying.
        """
        if info.firmware:
            self.firmware = " / ".join(info.firmware)
        if info.sdk_version:
            self.sdk_version = info.sdk_version
        self.reported_host = info.host or None
        self.reported_port = info.port or None
        self.reported_protocol = getattr(info, "protocol_tag", "") or None
        self._sync_device_registry()
        uplus_id = info.uplus_id.strip("0")  # an all-zero field means "not reported"
        if not uplus_id or info.uplus_id == self.uplus_id:
            return
        if self.uplus_id:
            # Trust the cloud value we already have; a mismatch is worth knowing about but is not
            # ours to resolve silently.
            _LOGGER.debug(
                "%s reports uPlusId %s but the entry stores %s; keeping the stored one",
                self.device_id, info.uplus_id, self.uplus_id,
            )
            return
        self.uplus_id = info.uplus_id
        _LOGGER.info(
            "learned uPlusId %s for %s from the device itself; the report layout can now be "
            "selected without cloud credentials", info.uplus_id, self.device_id,
        )
        self.hass.config_entries.async_update_entry(
            self.config_entry,
            data={**self.config_entry.data, CONF_UPLUS_ID: info.uplus_id},
        )
        # The identifier can contradict the stored product code, which then stops choosing the
        # profile. At once, not at the next restart: this runs ahead of the first report's decode,
        # and that first reading is what the entities are built from.
        if (code := _profile_code(self.config_entry)) != self.profile_code:
            self.profile_code = code
            self.profile = _build_profile(self.config_entry, code, self.digital_model)

    @property
    def appliance_kind(self) -> ApplianceKind:
        """What kind of appliance this is — see :mod:`haismart_hrdp.appliance`.

        From the uPlusId's device-class field first (the appliance announces it on the key-free
        discovery channel, so it is known offline and before any poll) and the cloud's own category
        second. ``OTHER`` where neither settles it, and ``OTHER`` must never be read as "air
        conditioner": issue #13 is what that costs.

        The owner's answer (``CONF_APPLIANCE_KIND``) counts only where the class field leaves the
        question open (``answer_applies``): it can make an unrecognised appliance laundry, or
        overrule a cloud label that made it laundry, but never re-type a class the catalogue
        names -- an air conditioner stays one whatever an old answer says.
        """
        kind = kind_for(self.uplus_id, self.config_entry.data.get(CONF_APP_TYPE))
        answer = self._owner_answer
        if answer is not None and kind in (ApplianceKind.OTHER, ApplianceKind.LAUNDRY):
            return ApplianceKind.LAUNDRY if answer == KIND_LAUNDRY else ApplianceKind.OTHER
        return kind

    @property
    def _owner_answer(self) -> str | None:
        """The owner's answer where it can decide (not ``auto``, and no class settles it)."""
        answer = self.config_entry.options.get(CONF_APPLIANCE_KIND)
        if answer not in (KIND_LAUNDRY, KIND_NOT_AIR_CONDITIONER):
            return None
        return answer if answer_applies(self.uplus_id) else None

    @property
    def ruled_out_air_conditioner(self) -> bool:
        """Whether an unidentified (``OTHER``) appliance is known NOT to be an air conditioner.

        Either its class is one Haier names as something else, or its owner said so. Its report is
        then never read as an AC's: see ``identified_not_air_conditioner`` for the 165-byte dryer
        report that read as a thermostat. Every other kind already settles this: an AC is one, and
        a water heater or laundry appliance has its own platform set.
        """
        if self.appliance_kind is not ApplianceKind.OTHER:
            return False
        if self._owner_answer == KIND_NOT_AIR_CONDITIONER:
            return True
        return identified_not_air_conditioner(
            self.uplus_id, self.config_entry.data.get(CONF_APP_TYPE)
        )

    @property
    def known_not_air_conditioner(self) -> bool:
        """Whether this appliance is positively identified as something other than an AC.

        Any kind but ``AIR_CONDITIONER`` and an unidentified ``OTHER`` -- the one that keeps the AC
        paths while its report reads as an AC's, because some uncatalogued classes are working air
        conditioners. Such an appliance is written only through its own map's commands.
        """
        kind = self.appliance_kind
        if kind is ApplianceKind.AIR_CONDITIONER:
            return False
        return kind is not ApplianceKind.OTHER or self.ruled_out_air_conditioner

    @property
    def device_model(self) -> DeviceModel | None:
        """Haier's own byte map for this device's typeid.

        The shipped bundle first; then a map fetched for this entry, for a device class the bundle
        does not carry. ``None`` where we have neither, and the appliance then decodes by the
        air-conditioner path alone -- which is what every install did before any of this existed.
        """
        if (bundled := model_for(self.uplus_id)) is not None:
            return bundled
        record = self.config_entry.data.get(CONF_DEVICE_MAP)
        if not record or not self.uplus_id:
            return None
        # Keyed on the typeid, not merely cached: `uplus_id` can change under us. The appliance
        # announces it on the discovery channel and `_learn_identity` adopts it, so an entry added
        # without one picks it up on a later poll -- and a model built from the old id would then
        # be a different device's map, held for as long as the entry stays loaded.
        if self._fetched_model is None or self._fetched_model.typeid != self.uplus_id.lower():
            self._fetched_model = model_from_record(self.uplus_id, record)
        return self._fetched_model

    @property
    def needs_device_map(self) -> bool:
        """Whether this appliance's byte map is missing and worth fetching.

        Only where the appliance has told us its class and neither source has it -- so a fetch
        happens once per entry, never for a device the bundle covers, and never without a typeid to
        key it on.
        """
        return bool(
            self.uplus_id
            and model_for(self.uplus_id) is None
            and not self.config_entry.data.get(CONF_DEVICE_MAP)
        )

    async def async_fetch_device_map(self) -> bool:
        """Fetch and store this device class's byte map. Returns whether it landed.

        Unauthenticated and keyed by the typeid the appliance announces for itself, so it works on
        an entry with no account. Best effort: a vendor CDN that cannot be reached must not stop an
        appliance that is otherwise working, and the next start tries again.
        """
        typeid = self.uplus_id
        if not typeid:
            return False
        config = await async_fetch_device_config(
            typeid, transport=async_cloud_transport(self.hass)
        )
        record = project_config(config, typeid) if config else None
        if record is None:
            _LOGGER.debug("no published byte map for device class %s", typeid[16:20])
            return False
        self.hass.config_entries.async_update_entry(
            self.config_entry, data={**self.config_entry.data, CONF_DEVICE_MAP: record}
        )
        self._fetched_model = None
        _LOGGER.info(
            "fetched Haier's byte map for %s (class %s): %d fields",
            self.config_entry.title, typeid[16:20], len(record["fields"]),
        )
        return True

    @property
    def decodes_as_air_conditioner(self) -> bool:
        """Whether the last report really read as an air conditioner's.

        The no-regression clause behind :func:`~.const.platforms_for`. A device whose class we have
        never catalogued resolves to ``OTHER``, and some of those are working air conditioners
        today — a family added to the wire maps by capture without its class being named. This asks
        the report rather than the catalogue: a setpoint AND a mode, from a layout we recognise.

        Deliberately conservative in the direction of keeping the thermostat: it is consulted only
        for devices we could NOT identify, so a false positive preserves today's behaviour and a
        false negative would remove a working entity.
        """
        if self.unknown_layout is not None or self.ruled_out_air_conditioner:
            return False
        state = self.data or {}
        has_setpoint = state.get("target_temperature") is not None
        has_mode = state.get("mode") is not None or state.get("operation_mode") is not None
        return bool(has_setpoint and has_mode)

    @property
    def recent_reports(self) -> tuple[bytes, ...]:
        """Distinct status reports seen while the layout was unrecognised (diagnostics)."""
        return tuple(self._recent_reports)

    def _remember_report(self, blob: bytes) -> None:
        """Keep a few *distinct* status reports while the layout is unrecognised.

        Working out an unknown layout needs reports taken in different states — one report is mostly
        zeros, so many candidate maps explain it equally well, and only a change of state tells them
        apart. Identical reports are dropped so an idle unit cannot fill the store with copies of
        one state, and the store is cleared as soon as a layout is recognised.
        """
        if blob in self._recent_reports:
            return
        self._recent_reports.append(blob)
        del self._recent_reports[:-_RECENT_REPORTS]

    def model_write_fields(self) -> frozenset[str]:
        """Attributes this device's class publishes a single-parameter write id for.

        Empty unless the byte map is the decoder in use. A hand-written AC family keeps its own
        write path; this is for the appliances that have no such family.

        ⛔ Gated on ``uses_curated_ac_entities``, not merely on ``model_decoded`` -- issue #15, and
        the docstring above was already the intent. An air conditioner's byte map decodes too, so
        keying on ``model_decoded`` alone diverted its writes to a path that speaks a different
        REPRESENTATION (the model's published values, not raw EPP) and builds a different FRAME (a
        ``5Dxx`` single-parameter write, not the group set). 26 of the 28 air-conditioner families
        in the bundle mark ``onOffStatus`` writable, so ``climate.turn_off`` -- a single-field
        change -- was refused before it reached the appliance: ``onOffStatus='0' not in allowed
        ['false', 'true']``. Turn-on survived only where it travelled with ``operationMode``, which
        most of those families do not mark writable, so the whole change fell back by luck.

        ⚠️ This deliberately does NOT give air conditioners a new capability. A ``5Dxx`` write is
        unconfirmed on the classic families -- the owner's own unit refuses ``5D02`` (setpoint) and
        accepts only ``5D01``, probed live 2026-09-03 -- so the byte map is the decoder for reads
        and the hand-built families stay the authority for writes. This is the same condition
        ``entity_specs`` uses, so reads and writes cannot drift apart again.
        """
        model = self.device_model
        if model is None or self.uses_curated_ac_entities:
            return frozenset()
        kind = self.appliance_kind
        if kind is ApplianceKind.LAUNDRY:
            # Read-only unless the owner turned the controls on; then what the class publishes as
            # writable on its own, plus each drum's start/pause and cancel (the buttons).
            layout = self.laundry_layout
            if not self.laundry_controls_enabled or layout is None:
                return frozenset()
            return (
                self.laundry_settings
                | {drum.running_mode for drum in layout.drums.values()}
                | frozenset(layout.actions)
            )
        if kind is ApplianceKind.OTHER and not self.appliance_controls_enabled:
            # ⛔ Not one command to any of these classes has been observed being accepted, so
            # nothing is writable until the owner turns the controls on -- and a heat source
            # (`HEAT_SOURCE_CLASSES`) or a class nobody here can name never offers them at all.
            return frozenset()
        declared = frozenset(declared_attribute_names(self.digital_model))
        return frozenset(
            f.name for f in model.writable_fields()
            if (not declared or f.name in declared)
            # In this tier, nothing that lights, heats or cooks (a hood's heated self-clean), and
            # nothing that is housekeeping rather than a setting (firmware, credentials, pairing,
            # the clock). A water heater's own heating is what it is for, and is not filtered.
            and not (kind is ApplianceKind.OTHER and (
                heats_or_ignites(f.name) or housekeeping(f.name)
            ))
        )

    @property
    def uses_curated_ac_entities(self) -> bool:
        """Whether this device gets the hand-built air-conditioner entity set.

        Those entities are created unconditionally and read ``unknown`` on anything that is not an
        air conditioner: a water heater was given a compressor, a coil temperature, a swing preset
        and five AC mode switches, none of which it has. That is the phantom-entity problem the
        declaration gate exists to prevent, arriving from the other direction.

        ⚠️ The second clause is the no-regression clause, and it is why this is not simply
        ``kind is AIR_CONDITIONER``: a device whose class we cannot identify **and** whose report
        the byte map cannot decode keeps exactly what it has today. Only an appliance we can build
        entities for from its own model loses the curated set — and it loses nothing, because
        everything it really has arrives instead.

        ⛔ A laundry appliance never gets it, decoded or not. ``model_decoded`` is the LAST poll's
        verdict and the platforms read this once, at setup -- which on a fresh entry is before the
        byte map has been fetched, or after a follow-up refresh the one-session module refused. A
        0504 washer-dryer set up in that window got a thermostat and five AC switches for life.
        The same holds for an unidentified appliance that is ruled out as an AC (a named non-AC
        class, or the owner's answer): it has nothing the AC set describes.
        """
        kind = self.appliance_kind
        if kind is ApplianceKind.LAUNDRY or self.ruled_out_air_conditioner:
            return False
        return kind is ApplianceKind.AIR_CONDITIONER or not self.model_decoded

    @property
    def entity_specs(self) -> tuple[EntitySpec, ...]:
        """Entities this appliance should have, from its own declaration and the published map.

        ⛔ Empty for an air conditioner, deliberately. The AC entity set is hand-built and carries
        behaviour no generic rule reproduces -- vane positions, swing axes, presets, co-commands --
        and running both layers would give every AC a second, worse copy of its own controls.

        Also empty for any device the byte map did not decode, which is the safe direction: entities
        are created from what a report actually yielded, not from what a class could carry.

        A laundry appliance is the exception to that last gate, for the reason given on
        ``uses_curated_ac_entities``: its class is positively identified, ``specs_for`` still
        refuses without a byte map and a declaration, and every status frame its map places is
        covered -- the 0504 laundry centre reports its dryer in ``6D01`` and its washer in ``6D02``.
        """
        kind = self.appliance_kind
        if kind is ApplianceKind.AIR_CONDITIONER:
            return ()
        if kind is ApplianceKind.LAUNDRY:
            return specs_for(
                self.device_model,
                (self.digital_model or {}).get("attributes"),
                writable=self.laundry_settings if self.laundry_controls_enabled else frozenset(),
                exclude=HERO_ATTRIBUTES.get(kind, frozenset()),
                status_cmd=(STATUS_ALL, *self._extra_status_cmds(), STATUS_BIGDATA,
                            *self._extra_bigdata_cmds()),
            )
        if not self.model_decoded:
            return ()
        return specs_for(
            self.device_model,
            (self.digital_model or {}).get("attributes"),
            writable=self.model_write_fields(),
            exclude=HERO_ATTRIBUTES.get(kind, frozenset()),
        )

    def _extra_status_cmds(self) -> tuple[str, ...]:
        """Status frames this device's byte map places fields in besides ``6D01``, e.g. ``6D02``.

        Only ``6Dxx`` status reports: ``7Dxx`` is the big-data family and has its own query, and
        nothing else carries a status section. Sorted, so the entity order is stable.
        """
        model = self.device_model
        if model is None:
            return ()
        return tuple(sorted({
            f.status_cmd for f in model.fields
            if f.status_cmd and f.status_cmd.upper().startswith("6D")
            and f.status_cmd.upper() != STATUS_ALL
        }))

    def _extra_bigdata_cmds(self) -> tuple[str, ...]:
        """Big-data reports besides ``7D01`` that the map files fields under, e.g. ``7D02``.

        The 0504 laundry centre's map has one per drum -- ``7D01`` the dryer's, ``7D02`` the
        washer's -- and they alone carry each drum's current programme (``dryCycle`` /
        ``laundryCycle``), the dryer's energy totals and the motor and sensor readings.
        """
        model = self.device_model
        if model is None:
            return ()
        return tuple(sorted({
            f.status_cmd for f in model.fields
            if f.status_cmd and f.status_cmd.upper().startswith("7D")
            and f.status_cmd.upper() != STATUS_BIGDATA
        }))

    # --- laundry controls -------------------------------------------------------------------

    @property
    def laundry_layout(self) -> LaundryLayout | None:
        """This laundry appliance's drums and the reports and commands of each, by its class.

        ``None`` for anything that is not laundry, and for a laundry appliance whose class has no
        layout (an unnamed ``05xx``, or one that is laundry only by its label or its owner's
        answer): those stay read-only, because no gate could be built for them.
        """
        if self.appliance_kind is not ApplianceKind.LAUNDRY:
            return None
        return layout_for(class_of(self.uplus_id))

    @property
    def laundry_controls_available(self) -> bool:
        """Whether this appliance's controls CAN be turned on: laundry with a known layout, and a
        byte map that layout describes (:meth:`~haismart_hrdp.laundry.LaundryLayout.fits`) -- so a
        twin-drum unit of a class laid out for one drum stays read-only."""
        layout, model = self.laundry_layout, self.device_model
        return layout is not None and model is not None and layout.fits(model.fields)

    @property
    def laundry_controls_enabled(self) -> bool:
        """Whether the owner turned on control of this laundry appliance (off by default)."""
        return self.laundry_controls_available and bool(
            self.config_entry.options.get(CONF_LAUNDRY_CONTROLS)
        )

    @property
    def laundry_actions(self) -> Mapping[str, LaundryAction]:
        """This class's write-only commands (each drum's cancel), by attribute name."""
        layout = self.laundry_layout
        return layout.actions if layout is not None else {}

    @property
    def laundry_settings(self) -> frozenset[str]:
        """The settings a laundry appliance may be written one at a time -- the controls."""
        model = self.device_model
        if model is None:
            return frozenset()
        return laundry_writable(
            self.laundry_layout, model.fields, (self.digital_model or {}).get("attributes")
        )

    # --- controls of an appliance that is not an AC, a water heater or laundry ----------------

    @property
    def appliance_controls_available(self) -> bool:
        """Whether this appliance's controls CAN be turned on (see ``controls_can_be_offered``)."""
        return (
            self.appliance_kind is ApplianceKind.OTHER
            and not self.uses_curated_ac_entities
            and controls_can_be_offered(self.uplus_id)
        )

    @property
    def appliance_controls_enabled(self) -> bool:
        """Whether the owner turned this appliance's controls on (off by default)."""
        return self.appliance_controls_available and bool(
            self.config_entry.options.get(CONF_APPLIANCE_CONTROLS)
        )

    def _laundry_reports(self) -> dict[str, dict[str, Any] | None]:
        """Each drum's OWN latest status report, decoded -- or ``None`` where it is not fresh.

        ⛔ What the gates read, and deliberately not the merged ``model_state``: the big-data
        reports repeat both remote flags and running modes at the same positions, the extended
        report on hand can be hours old, and the merge lets either stand in once a drum's status
        report has aged out. A gate must never say yes on a reading like that.
        """
        model = self.device_model
        layout = self.laundry_layout
        declared = frozenset(declared_attribute_names(self.digital_model))
        now = self.hass.loop.time()
        reports: dict[str, dict[str, Any] | None] = {}
        for key, drum in (layout.drums if layout is not None else {}).items():
            held = self._status_frames.get(drum.report)
            if model is None or held is None or now - held[1] > LAUNDRY_GATE_MAX_AGE:
                reports[key] = None
                continue
            reports[key] = model.decode(held[0], status_cmd=drum.report, only=declared)
        return reports

    def _laundry_report_of(self, name: str) -> str | None:
        layout = self.laundry_layout
        if layout is None:
            return None
        if (action := layout.actions.get(name)) is not None:
            return layout.drums[action.drum].report
        for drum in layout.drums.values():
            if name == drum.running_mode:
                return drum.report
        model = self.device_model
        field = model.field(name) if model is not None else None
        return field.status_cmd if field is not None else None

    async def _async_check_laundry_write(self, changes: Mapping[str, Any]) -> None:
        """Refuse a laundry command the machine has not been opened to, or that is unsafe now.

        One read is made first, so the decision is on reports seconds old rather than a poll that
        may be minutes old -- or that predates the owner turning remote control on at the panel.
        Then, from each drum's own report only (:meth:`_laundry_reports`), and failing CLOSED where
        a report is missing or stale:

        * controls are on for this entry at all;
        * the remote-control flag of every drum the command touches is set -- one drum for its own
          settings, both for the machine-wide ones (power, buzzer, linkage);
        * the child lock is off. Haier's own app refuses every command while it is on, and the
          machine answers one with refusal 0009; it is read from the dryer's report (``6D01``),
          which files it, so that report must be fresh whichever drum the command is for;
        * the machine is not switched off unless both drums are known to be idle -- by PHASE
          (standby or finished), because the running mode reads the same paused mid-cycle as idle.

        ``_build`` checks the flag once more against the report the command's own session sees.
        """
        def refuse(reason: str) -> NoReturn:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="control_rejected",
                translation_placeholders={"name": self.config_entry.title, "error": reason},
            )

        layout = self.laundry_layout
        if not self.laundry_controls_enabled or layout is None:
            refuse("laundry controls are off for this appliance (Configure → enable controls)")
        await self.async_refresh()
        reports = self._laundry_reports()
        for name, value in changes.items():
            keys = layout.drums_for(name, self._laundry_report_of(name))
            if not keys:
                refuse(f"{name} is not a laundry control")
            for key in keys:
                report = reports[key]
                if report is None:
                    refuse(f"no fresh report from the {key}; try again in a moment")
                if report.get(layout.drums[key].remote_valid) is not True:
                    refuse(
                        f"remote control is not enabled for the {key} -- turn it on at the "
                        "machine's panel first"
                    )
            machine = reports[layout.lock_drum]
            if machine is None:
                refuse(
                    f"no fresh report from the {layout.lock_drum}, which carries the child lock; "
                    "try again"
                )
            if machine.get("childLockStatus") is True:
                refuse("the child lock is on -- unlock it at the machine first")
            # Anything but an explicit True is treated as switching off, so an unexpected value
            # takes the gated path rather than skipping it.
            if name == "onOffStatus" and value is not True and not all(
                self._laundry_drum_idle(layout, key, report) for key, report in reports.items()
            ):
                refuse("a drum has a cycle in progress or its state is unknown; cancel it first")

    @staticmethod
    def _laundry_drum_idle(
        layout: LaundryLayout, key: str, report: Mapping[str, Any] | None
    ) -> bool:
        """Whether a drum's own report says nothing is in progress: standby, or finished."""
        if report is None:
            return False
        drum = layout.drums[key]
        phase = report.get(drum.phase)
        return isinstance(phase, int) and phase in drum.idle_phases

    async def async_laundry_cancel(self, key: str) -> None:
        """Cancel a drum's cycle the way Haier's app does: pause a running drum, then standby.

        Returning to standby abandons the cycle. The app pauses a running drum before sending it,
        so this does the same; each of the two is a separate, separately gated command.
        """
        layout = self.laundry_layout
        assert layout is not None                   # the cancel button exists only with one
        drum = layout.drums[key]
        await self.async_refresh()
        report = self._laundry_reports().get(key)
        if report is not None and report.get(drum.running_mode) == 1:
            await self.async_send_control({drum.running_mode: 2})
        await self.async_send_control({drum.return_standby: 1})

    def _recheck_laundry_push(self, changes: Mapping[str, Any], push: bytes | None) -> None:
        """Refuse inside the command's own session if its fresh push shows remote control off."""
        layout = self.laundry_layout
        if push is None or layout is None:
            return
        report = self._own_status_cmd(push)
        model = self.device_model
        if report is None or model is None or not report.startswith("6D"):
            return
        key = layout.drum_of(report)
        if key is None or not any(
            key in layout.drums_for(name, self._laundry_report_of(name)) for name in changes
        ):
            return
        if model.decode(push, status_cmd=report).get(layout.drums[key].remote_valid) is not True:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="control_rejected",
                translation_placeholders={
                    "name": self.config_entry.title,
                    "error": f"remote control was switched off for the {key}; nothing was sent",
                },
            )

    def _own_status_cmd(self, blob: bytes) -> str | None:
        """The ``6Dxx`` status command ``blob`` answers, for a laundry appliance whose map files
        fields under it; ``None`` for anything else.

        ⛔ Laundry only. Every other kind keeps reading its one report under ``6D01`` exactly as it
        did, including the few maps that publish further ``6Dxx`` sections nobody has seen on the
        wire. And only a status reply or push: an alarm frame has no meaningful command bytes.
        """
        model = self.device_model
        if model is None or self.appliance_kind is not ApplianceKind.LAUNDRY:
            return None
        if epp_frame_type(blob) not in _STATUS_FRAME_TYPES:
            return None
        command = epp_command(blob)
        if command is None:
            return None
        name = command.hex().upper()
        # 6Dxx status reports, and the big-data reports (7Dxx) for each drum: each is read under
        # its own command, never under 6D01's positions.
        if not name.startswith(("6D", "7D")):
            return None
        return name if model.fields_for(name) else None

    def _status_cmd_of(self, blob: bytes) -> str:
        """The status command ``blob`` answers, where :meth:`_own_status_cmd` names one; else 6D01.

        Falling back to ``6D01`` keeps every appliance that decodes today decoding the same way.
        """
        return self._own_status_cmd(blob) or STATUS_ALL

    def model_attribute_range(self, name: str) -> tuple[float, float, float] | None:
        """``(min, max, step)`` for a numeric attribute, from the DEVICE's model first.

        ⚠️ Not :attr:`profile`. ``profile_from_device_config`` requires an ``operationMode`` enum
        and a water heater has none, so the profile falls back to the built-in AC defaults --
        16-30 C, which is exactly the wrong clamp issue #13 reported against a 35-75 C setpoint.

        Two sources, narrower first: the unit's own digital model (35-75 for the reporter's
        heater), then the class-wide byte map (30-80 for its whole class). The device's own is the
        one a user would recognise as their appliance's limits.
        """
        model = self.digital_model or {}
        for attribute in model.get("attributes", []):
            if attribute.get("name") != name:
                continue
            step = ((attribute.get("valueRange") or {}).get("dataStep")) or {}
            try:
                return float(step["minValue"]), float(step["maxValue"]), float(step.get("step", 1))
            except (KeyError, TypeError, ValueError):
                break
        device_model = self.device_model
        field = device_model.field(name) if device_model is not None else None
        bounds = field.bounds() if field is not None else None
        if bounds is None or field is None:
            return None
        step = 1.0
        if isinstance(field.variants, dict):
            step = float(field.variants.get("step", 1) or 1)
        return bounds[0], bounds[1], step

    def model_attribute_options(self, name: str) -> tuple[Any, ...]:
        """The values this DEVICE declares for an enum attribute, in the model's own order.

        The class map lists every value the platform defines -- 19 running modes for issue #13's
        class -- and the unit declares 8. Offering the class list would put controls on a device
        that discards them.
        """
        for attribute in (self.digital_model or {}).get("attributes", []):
            if attribute.get("name") != name:
                continue
            data_list = (attribute.get("valueRange") or {}).get("dataList") or []
            return tuple(entry.get("data") for entry in data_list if entry.get("data") is not None)
        return ()

    def _model_state(self, blob: bytes) -> dict[str, Any]:
        """Decode ``blob`` with Haier's own byte map for this typeid.

        This is what lets an appliance the integration has no hand-written family for decode
        anyway: the manufacturer publishes the position of every attribute per device class, and it
        is the same word array (base 92) the air-conditioner path reads. See
        :mod:`haismart_hrdp.device_model`.

        **Declaration-gated.** The class map lists every attribute the PLATFORM can carry; a device
        declares a subset, and building state from the map alone produces attributes no real unit
        has -- the phantom-entity trap the whole feature layer exists to avoid. Where the device
        has told us nothing (no digital model yet) this returns nothing rather than everything.
        """
        model = self.device_model
        if model is None:
            return {}
        declared = frozenset(declared_attribute_names(self.digital_model))
        if not declared:
            return {}
        # The extended/telemetry frame carries its own half of the map (Haier files those fields
        # under `Bigdata`, read from `7D01`). Merged in where the appliance sent one: an appliance
        # that never answers that query simply contributes nothing, which is why this needs no
        # capability flag of its own.
        #
        # ⚠️ Underneath the status report, never over it. 60 of the 92 bundled maps with a `7D01`
        # section place some status attributes there too, and a command's reply carries a status
        # report but no extended one -- so the extended report on hand is from the poll BEFORE the
        # command, and laid on top it put the old value back. Issue #19's diagnostics read "off,
        # 20 C" here beside a decode reading the reply's "on, 19 C".
        state: dict[str, Any] = {}
        laundry = self.appliance_kind is ApplianceKind.LAUNDRY
        # A laundry appliance's big-data reports come in through `_status_frames`, which ages them;
        # the extended report on hand here never ages, so it is not laid under a laundry state.
        if self.last_raw_extended and not laundry:
            state.update(
                model.decode(self.last_raw_extended, status_cmd=STATUS_BIGDATA, only=declared)
            )
        # A map can file its status attributes under more than one report. The 0504 laundry centre
        # pushes BOTH every session -- `6D01` (165 B, the dryer) then `6D02` (225 B, the washer) --
        # and the poll keeps only the first that parses, so the washer half was never read at all.
        # The other reports seen (see `_record_frames`) go underneath, for the same reason the
        # extended one does: the report in hand is the newest and must win any overlap.
        # One that has stopped arriving ages out like the telemetry does, so its half of the
        # appliance reads unknown instead of holding the last value it ever sent.
        # ⛔ For laundry, the report in hand counts only when it is one of its own reports by
        # command. A change report (6C01) or anything else read at 6D01's positions would overwrite
        # the dryer's real state -- and the gates' inputs with it.
        command = self._own_status_cmd(blob) if laundry else STATUS_ALL
        now = self.hass.loop.time()
        frames = {
            other: frame for other, (frame, seen_at) in self._status_frames.items()
            if other != command
            and now - seen_at <= (BIGDATA_MAX_AGE if other.startswith("7D") else TELEMETRY_MAX_AGE)
        }
        if command is not None:
            frames[command] = blob
        # ⚠️ Decoded under each frame's OWN command. Read as 6D01, a 6D02 report placed the dryer's
        # fields over the washer's words -- a confident wrong value on the polls where 6D02 came
        # first. Big-data (7Dxx) goes underneath every status report, since 81 of the washer's
        # 7D02 names repeat 6D02's and a status report is the fresher; the one in hand goes last
        # within its family.
        for other in sorted(frames, key=lambda c: (not c.startswith("7D"), c == command)):
            state.update(model.decode(frames[other], status_cmd=other, only=declared))
        return state

    def _note_unknown_layout(self, blob: bytes) -> None:
        """Record an unrecognised report length: log once, raise a repair, remember the blob.

        ⚠️ A report the manufacturer's own byte map decodes is NOT unknown to the user, and must
        raise no repair -- but its length is still unknown to the *group-set* encoder, which is a
        different question and the one ``unknown_layout`` guards. Both are true at once for a water
        heater, so the length is recorded either way and only the notification is withheld.
        """
        self._remember_report(blob)
        if self.model_decoded:
            self.unknown_layout = len(blob)
            # An appliance that used to be undecodable and now is not must LOSE the notification,
            # not merely stop getting new ones. The reporter of issue #13 is in exactly that state:
            # their entry raised this repair for days, and it would otherwise sit there for ever
            # telling them to send captures for a device that now works.
            ir.async_delete_issue(self.hass, DOMAIN, self._issue_id(ISSUE_UNKNOWN_LAYOUT))
            return
        if self.unknown_layout == len(blob):
            return      # already reported; do not repeat every poll
        self.unknown_layout = len(blob)
        _LOGGER.warning(
            "Unrecognised Haier status report from %s: %d bytes (known: %s). Power, setpoint, "
            "mode, fan and vertical swing were decoded; indoor/outdoor temperature and the "
            "secondary toggles are unavailable. product_code=%s. Please report this model so the "
            "layout can be added - see docs/new-model.md.",
            self.host, len(blob), ", ".join(str(n) for n in sorted(STATUS_LAYOUTS)),
            self.product_code,
        )
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self._issue_id(ISSUE_UNKNOWN_LAYOUT),
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_UNKNOWN_LAYOUT,
            translation_placeholders={
                "name": self.config_entry.title,
                "length": str(len(blob)),
                "product_code": self.product_code or "unknown",
            },
            learn_more_url=(
                "https://github.com/enapt/haismart-local/blob/main/docs/new-model.md"
            ),
        )

    def _clear_unknown_layout(self) -> None:
        self._recent_reports.clear()
        if self.unknown_layout is None:
            return
        self.unknown_layout = None
        ir.async_delete_issue(self.hass, DOMAIN, self._issue_id(ISSUE_UNKNOWN_LAYOUT))

    def _log_undecodable(self, blobs: list[bytes]) -> None:
        """Debug-log what the AC actually sent when no status decoded — the report discriminator.

        ``async_read_status`` returns only payloads that decrypted (a failed biz MD5 check is
        dropped silently), so the two cases look identical from the outside but mean opposite
        things:

        * **no payloads** — the AC pushed nothing this cycle, OR every payload failed the MD5 check,
          i.e. the localKey is wrong/stale (the consecutive-miss probe below checks for rotation);
        * **payloads present** — the localKey is GOOD and nothing the AC sent was a full-status
          report at all: a frame without the ``2715`` signature, or one too short for even the
          layout-independent fields.

        Note an unrecognised report *length* does NOT reach here: ``parse_full_status`` decodes
        those partially and :meth:`_note_unknown_layout` raises a repair, so a new model is already
        diagnosed by name. What lands here is whatever else the AC is pushing, hence logging the
        frames in full — they are the only way to identify it.

        Report bytes carry device state only, no key material (the same bytes diagnostics exports).
        """
        if not blobs:
            _LOGGER.debug(
                "%s: handshake OK but nothing decrypted this cycle (stored localKey v%s) — either "
                "the AC pushed no status, or every payload failed the biz MD5 check "
                "(wrong/stale key)",
                self.device_id,
                self.localkey_version,
            )
            return
        # Some of what arrives is a kind we know and deliberately do not read. Naming those keeps
        # the log about the frames nobody has identified, which is what an unfamiliar model looks
        # like and the only reason this message exists.
        # A big-data report is named by what decodes from it, as the frame ledger does: called one
        # "with no known field map" while its telemetry decoded, issue #21's log pointed at a
        # missing map when what was missing was the status report.
        known = [
            "a big-data report (7d01) whose telemetry decodes"
            if parse_extended_status(b, uplus_id=self.uplus_id) else d
            for b in blobs if (d := describe_epp_frame(b))
        ]
        _LOGGER.debug(
            "%s: localKey is good (%d payload(s) decrypted) but no full-status report decoded — "
            "unrecognised frame (no 2715 signature, or shorter than the attribute vector).%s "
            "Frames: %s",
            self.device_id,
            len(blobs),
            f" Recognised but not read: {', '.join(sorted(set(known)))}." if known else "",
            "; ".join(
                f"len={len(b)} {b[:_LOG_FRAME_BYTES].hex()}"
                f"{'…' if len(b) > _LOG_FRAME_BYTES else ''}"
                for b in blobs[:_LOG_FRAME_MAX]
            ),
        )

    async def async_send_control(
        self, changes: dict[str, Any], *, _already_expanded: bool = False
    ) -> None:
        """Apply ``{field_name: raw_epp_value}`` to the state and send it as one grSetDAC op.

        grSetDAC is a group-set: it must be seeded from the AC's TRUE current state so every
        attribute except the changed one(s) is preserved, then the requested fields flipped. We
        seed from the status the AC pushes on the op's OWN connection right after the handshake
        (``build_frame``) — no separate read connection (keeps control snappy, halves the AC load),
        and normally the freshest state on hand: seeding from a cached ``last_raw_status`` that lags
        an IR change or a prior command could re-send an old power/mode bit and silently turn the
        unit back off. ⚠️ That push is a report the module replays, though, and it can lag too
        (issue #19): while the last poll caught it contradicting the appliance's own answer, the
        answer is the baseline instead (:meth:`_async_check_push`). If the AC pushes nothing that
        session we fall back to the cached status. The library gates each field + value (confirmed
        only). WRITES to the AC.
        """
        # Per-model lockdown: gate every change against the device's digital model (valueRange)
        # BEFORE it is sent, on top of the library's confirmed allowlist — so the pulled
        # product constraints reject an out-of-range temperature or an unsupported enum. Only
        # fields mapping 1:1 to a model attribute are checked; device-specific ones (swing/eco) stay
        # gated by the encoder allowlist alone.
        # Decided first, because it changes what the values in ``changes`` MEAN. The air-conditioner
        # paths take raw EPP values; a byte-map write takes the attribute's PUBLISHED value (48 for
        # 48 C, std 19 for a named mode) and does its own scaling, because that is the
        # representation the device's own model states ranges and enums in. Mixing them is not
        # hypothetical: the AC validator converts `targetTemperature` as `epp + 16`, so a water
        # heater's 30 C would be range-checked as 46.
        model_writes = self.model_write_fields()
        writes_by_model = bool(changes) and all(n in model_writes for n in changes)

        if not _already_expanded and not writes_by_model:
            # Only on the way in. A change this method splits into several ops re-enters here, and
            # re-expanding an already-expanded set would keep producing the same several fields for
            # ever -- so the split below hands its parts back with the expansion already done.
            # ⛔ Skipped for byte-map writes: the co-command rules are the AC families' own.
            changes = self._with_required_co_commands(changes)
        if self.appliance_kind is ApplianceKind.LAUNDRY:
            # ⛔ A laundry appliance is written only by its own map's single-parameter commands.
            # Anything else would fall through to the group-set paths below, which read its report
            # as an air conditioner's word block.
            if not writes_by_model:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="control_rejected",
                    translation_placeholders={
                        "name": self.config_entry.title,
                        "error": f"not a laundry control: {', '.join(sorted(changes))}",
                    },
                )
            await self._async_check_laundry_write(changes)
        elif self.known_not_air_conditioner and not writes_by_model:
            # ⛔ The same for every appliance known not to be an air conditioner -- a water heater,
            # a named class, one its owner said is not an AC: only its own map's commands, and only
            # the ones `model_write_fields` offers. Nothing else here can describe it, and an AC
            # group set read off its report could carry anything.
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="control_rejected",
                translation_placeholders={
                    "name": self.config_entry.title,
                    "error": f"not a control of this appliance: {', '.join(sorted(changes))}",
                },
            )
        if writes_by_model:
            self._validate_model_write(changes)
        else:
            self._validate_against_model(changes)

        # A device class written one parameter at a time has no group set, so several changes
        # cannot be packed into one op: each attribute is its own command, separately accepted or
        # refused by the appliance. Send them in turn through this same method, so every one keeps
        # the session lock, the re-key retry and the acceptance check a single change gets -- and so
        # a refusal names the setting that was actually refused.
        #
        # ⚠️ The order is a CHOICE, not a measurement: power ON leads and power OFF trails, which is
        # the least surprising reading of "turn it on and set it to cool" and of "set it to cool and
        # turn it off". Everything else keeps insertion order.
        wm = self._wire_model
        if (
            len(changes) > 1
            and (
                writes_by_model
                or (wm is not None and all(n in wm.value_param_fields for n in changes))
            )
        ):
            rest = [n for n in changes if n != "onOffStatus"]
            power = changes.get("onOffStatus")
            names = rest if power is None else (
                ["onOffStatus", *rest] if power else [*rest, "onOffStatus"]
            )
            for name in names:
                await self.async_send_control({name: changes[name]}, _already_expanded=True)
            return

        if self.read_only_layout is not None:
            # A recognised family, but its wire model (word map + group-set command) isn't
            # capture-confirmed for writes yet. Reads work; control would use the wrong field map,
            # so refuse cleanly rather than send a malformed op.
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="control_rejected",
                translation_placeholders={
                    "name": self.config_entry.title,
                    "error": (
                        "this AC model is supported for monitoring only; control is not enabled "
                        "yet for its report layout"
                    ),
                },
            )

        if self.unknown_layout is not None and not writes_by_model:
            # Reads degrade gracefully on an unrecognised report; writes must not. The size of the
            # control-word block is exactly what could not be determined, so a group-set built from
            # it could send a read-only sensor byte back to the AC as a setting.
            #
            # ⚠️ Exactly why `writes_by_model` is allowed past: that danger is the GROUP-SET's. A
            # single-parameter write names its attribute in the command and carries the value in
            # the payload -- it seeds nothing from the report and packs no word block, so an
            # unknown block size cannot make it write to the wrong place. The appliance is still
            # the authority on whether it accepts the id, and the read-back still decides.
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="layout_unknown",
                translation_placeholders={
                    "name": self.config_entry.title,
                    "length": str(self.unknown_layout),
                },
            )

        def _build(baseline: bytes | None) -> bytes:
            if baseline is not None and self._push_is_stale and self.last_raw_status is not None:
                # The last poll caught this session's kind of push contradicting the appliance's
                # own answer (`_async_check_push`). Seeding from it would send those settings back
                # -- the unit switched off at the remote would be switched on again by a setpoint
                # change -- so the answer, at most one poll old, is the baseline instead.
                baseline = None
            base = baseline if baseline is not None else self.last_raw_status
            if base is None:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="no_status",
                    translation_placeholders={"name": self.config_entry.title},
                )
            if baseline is not None:  # refresh the cache from the in-session baseline
                self._misses = 0
                self.last_raw_status = baseline
            wm = self._wire_model
            # Single-parameter path: a family (compact-12) that writes a toggle one at a time by
            # command, not through the group-set. The command carries the value, so there is no
            # baseline to seed and no word block to pack — just the two-byte on/off command.
            if wm is not None and any(n in wm.single_param_fields for n in changes):
                if not all(n in wm.single_param_fields for n in changes):
                    raise HomeAssistantError(
                        translation_domain=DOMAIN, translation_key="control_rejected",
                        translation_placeholders={
                            "name": self.config_entry.title,
                            "error": "cannot mix single-parameter and group-set writes",
                        },
                    )
                if len(changes) != 1:
                    raise HomeAssistantError(
                        translation_domain=DOMAIN, translation_key="control_rejected",
                        translation_placeholders={
                            "name": self.config_entry.title,
                            "error": "single-parameter controls are written one at a time",
                        },
                    )
                (name, value), = changes.items()
                cmd = wm.single_param_fields[name].command(value)
                if cmd is None:                       # start-only trigger asked to turn off
                    raise HomeAssistantError(
                        translation_domain=DOMAIN, translation_key="control_rejected",
                        translation_placeholders={
                            "name": self.config_entry.title,
                            "error": f"{name} has no 'off' command (it is a start-only trigger)",
                        },
                    )
                return build_epp_frame(0x01, cmd, b"")
            # Value-carrying single parameter: one command per attribute, the value in the
            # payload. Used by a class whose firmware has no group set at all, so there is no word
            # block and nothing to seed -- the baseline above is still refreshed, because the reply
            # confirmation and the next command's state both read from it.
            if wm is not None and changes and all(n in wm.value_param_fields for n in changes):
                (name, value), = changes.items()
                cmd, payload = wm.encode_value_param(name, value)
                return build_epp_frame(0x01, cmd, payload)
            # Haier's own byte map, for an appliance with no hand-written family: one command
            # per attribute, the value in the payload. Placed BEFORE the group-set fallbacks
            # because those end in `grsetdac_baseline_from_status`, which would read this report
            # as an air conditioner's.
            if writes_by_model:
                model = self.device_model
                assert model is not None                # writes_by_model implies it
                (name, value), = changes.items()
                self._recheck_laundry_push(changes, baseline)
                if (action := self.laundry_actions.get(name)) is not None:
                    cmd, payload = action.frame_parts()     # write-only: no report position
                else:
                    cmd, payload = model.encode_write(name, value)
                return build_epp_frame(0x01, cmd, payload)
            if wm is not None and wm.group_cmd is not None:
                # Non-classic family: pack via its own wire model + group-set command. The encoder
                # translates the classic-shaped change values (STD codes / setpoint) to this
                # family's raw values and refuses anything unmapped.
                words = wm.encode_control(wm.baseline_words(base), changes)
                return build_epp_frame(0x01, wm.group_cmd, words)
            words = grsetdac_baseline_from_status(base)
            for name, value in changes.items():
                words = set_grsetdac_field(
                    words, name, value, model_values=self.model_codes.get(name)
                )
            return grsetdac_op_frame(words)

        built_frames: list[bytes] = []

        def _build_and_keep(baseline: bytes | None) -> bytes:
            frame = _build(baseline)
            built_frames.append(frame)
            return frame

        try:
            # One short session: the CAE counter starts at 1 and the biz sequence base is
            # auto-derived from HELLO_DONE_RESP (a wrong sn drops the connection). build_frame
            # seeds from the AC's in-session status push.
            # Under the session lock, so this op cannot overlap a poll or a second command: the
            # baseline `_build` seeds from must be the state left by whatever ran before it. Waiting
            # costs at most one read (READ_TIMEOUT), against an op that would otherwise be refused
            # by the AC or quietly undone by the other one.
            async with self._session:
                reply = await async_send_op(
                    self.host, self.device_id, self._local_key,
                    build_frame=_build_and_keep, counter=1, timeout=WRITE_TIMEOUT,
                    # So the appliance's own post-handshake push is recognised as this family's
                    # status report and seeds the group-set. Without it only the classic lengths
                    # are, and every other family quietly falls back to the cached blob -- the
                    # stale baseline this single-session read-modify-write exists to avoid.
                    uplus_id=self.uplus_id,
                    # The appliance states its current key version in the handshake, and
                    # everything after that -- the handshake reply included -- is encrypted with
                    # it. Handing over the version we hold makes a rotation say so, instead of
                    # being discovered as noise one step later and reported as a refused setting.
                    expect_localkey_version=self.localkey_version or None,
                )
        except HomeAssistantError as err:
            # Raised while the frame was being built -- nothing to seed it from, a laundry guard,
            # an encoding the attribute refuses: the command ended here, so it is kept like any.
            self._record_control_failure(changes, err, built_frames)
            raise
        except LocalKeyRotated as err:
            # Not a rejected setting and not a broken network: the key changed under us, which is
            # the one failure this integration can fix by itself. Re-key and send again, rather
            # than telling somebody their appliance would not accept something it never saw.
            _LOGGER.info("%s while sending; re-keying and retrying once", err)
            if await self._async_gateway_refresh():
                try:
                    async with self._session:
                        reply = await async_send_op(
                            self.host, self.device_id, self._local_key,
                            build_frame=_build_and_keep, counter=1, timeout=WRITE_TIMEOUT,
                            uplus_id=self.uplus_id,
                            expect_localkey_version=self.localkey_version or None,
                        )
                except (OSError, RuntimeError, TimeoutError, ValueError, KeyError) as again:
                    # Once, and only once. A second failure is not worth another key: it would
                    # loop against an appliance rotating faster than we can follow, and an
                    # exception raised from inside an `except` block escapes the clauses below --
                    # so it would leave this method by a route with no message for the owner.
                    self._record_control_failure(changes, again, built_frames)
                    raise HomeAssistantError(
                        translation_domain=DOMAIN,
                        translation_key="control_failed",
                        translation_placeholders={
                            "name": self.config_entry.title,
                            "error": f"{again} (after re-keying following {err})",
                        },
                    ) from again
            else:
                # No repair for a key service that has only just become unreachable: the next poll
                # re-fetches (see `_raise_rotation_unhealed`). Read-only: the poll owns the clock.
                if not self._outage_grace_holds():
                    self._raise_stale_localkey_issue(err.held_version, err.device_version)
                self._record_control_failure(changes, err, built_frames)
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="control_failed",
                    translation_placeholders={
                        "name": self.config_entry.title, "error": str(err),
                    },
                ) from err
        except (ValueError, KeyError) as err:
            self._record_control_failure(changes, err, built_frames)
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="control_rejected",
                translation_placeholders={"name": self.config_entry.title, "error": str(err)},
            ) from err
        except (OSError, RuntimeError, TimeoutError) as err:
            self._record_control_failure(changes, err, built_frames)
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="control_failed",
                translation_placeholders={"name": self.config_entry.title, "error": str(err)},
            ) from err
        # The AC echoes its UPDATED state on the op's own connection (the protocol), so confirm
        # from that reply directly — instant, one fewer connection. Fall back to a read cycle only
        # if the reply carried no decodable full-status report.
        # ⚠️ ORDER MATTERS, and it used to be the other way round. On every unit whose command
        # sessions have been seen, an op connection begins with
        # the unit's routine status push (frameType 0x06) and alarm push (0x04) before the answer to
        # *our* frame arrives (0x02 accepted / 0x03 refused). So a REFUSED command still carries a
        # perfectly decodable status blob -- the push -- and taking that as "the unit answered with
        # its updated state" reported a refusal as success, showing the pre-command state as though
        # it were the result. Verified on hardware 2026-08-25: a refused `5d0f` returns
        # [0x06 127 B, 0x04 101 B, 0x03 93 B] and the push decodes fine.
        # The refusal is therefore checked FIRST. `_state_from_reply` still runs, because refreshing
        # the seed baseline from a fresh push is worth having either way.
        state = self._state_from_reply(reply)
        provisional = self._provisional_in(changes)
        sent = built_frames[-1] if built_frames else None
        self._record_control(changes, reply, provisional, sent)
        if reply_refused(reply):
            # The unit answered, and what it answered was a refusal. Distinct from the silence
            # below on purpose: silence is a connection that missed and is worth retrying, a
            # refusal is the unit declining this setting in its current state and will keep
            # declining it. Saying so beats a poll that reports the value never changed.
            reason = self._refusal_reason(reply)
            if provisional and self._refusal_disqualifies(reply):
                # The appliance recognised the command and says it has no such function, or did
                # not recognise the command at all. Either way the derived number is not this
                # appliance's, and the control is retired exactly as an accepted-but-unmoved
                # write retires it (:meth:`_async_settle_provisional`). A refusal about the
                # MOMENT -- switched off, faulted, the wrong mode -- is not held against it.
                self._remember_unusable_params(provisional)
                self._note_withdrawn(provisional)
                reason = f"{reason}, so this control has been withdrawn"
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="control_rejected",
                translation_placeholders={
                    "name": self.config_entry.title,
                    "error": reason,
                },
            )
        if state is not None:
            self.async_set_updated_data(state)
        else:
            await self.async_request_refresh()
        await self._async_settle_provisional(changes)

    async def _async_settle_provisional(self, changes: Mapping[str, int]) -> None:
        """Let the appliance decide whether a derived parameter id is really its own.

        Some of this class's ids were worked out rather than watched being accepted, and a wrong one
        would not fail loudly: this channel names an attribute by number, so an id that means
        something else on this firmware would be accepted and would move that something else. What
        makes offering them honest is that the same attribute reads back from its own place in the
        report -- so the appliance answers the question the moment somebody uses the control.

        Answered once, and remembered. If the value took, the id is this appliance's and nothing
        more is checked. If it did not, the control is retired for good and the owner is told,
        rather than left pressing a button that quietly does nothing -- or something else.
        """
        wm = self._wire_model
        if wm is None:
            return
        unsettled = {
            name: value for name, value in changes.items()
            if (param := wm.value_param_fields.get(name)) is not None
            and param.provisional
            and name not in self.unusable_params
        }
        if not unsettled:
            return
        refused = sorted(n for n, v in unsettled.items() if self.current_field(n) != v)
        if not refused:
            return
        self._remember_unusable_params(refused)
        self._note_withdrawn(refused)
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="control_rejected",
            translation_placeholders={
                "name": self.config_entry.title,
                "error": (
                    "the air conditioner accepted the command but did not change "
                    f"{', '.join(refused)}, so this control has been withdrawn"
                ),
            },
        )

    @property
    def heat_seen(self) -> bool:
        """Whether this unit has reported heat mode. See :data:`CONF_HEAT_SEEN`."""
        return bool(self.config_entry.data.get(CONF_HEAT_SEEN))

    def _remember_heat_seen(self, state: Mapping[str, Any]) -> None:
        """Record that the unit reported heat mode. See :data:`CONF_HEAT_SEEN`.

        Not from a partial decode: that takes the mode from where the classic family keeps it, which
        on an unrecognised report can be any byte at all -- and this is recorded for good. Not where
        the report's own bit says the unit is cooling-only: that bit decides. Not where the profile
        is the device's own model: the model decides there, and Heat is selectable from here, so the
        record could otherwise be our own command. Recorded where the bit is clear as much as where
        there is none, because a clear bit is no evidence of heat (see `climate.hvac_modes`), so
        this is what offers Heat there too.
        """
        if (
            self.heat_seen
            or self.profile.modes_authoritative
            or state.get("operation_mode") != _STD_HEAT
            or state.get("heat_capable") is False
            or state.get("partial")
            or self.known_not_air_conditioner
        ):
            return
        _LOGGER.info(
            "%s reported heat mode, so Heat is offered from now on", self.config_entry.title,
        )
        self.hass.config_entries.async_update_entry(
            self.config_entry, data={**self.config_entry.data, CONF_HEAT_SEEN: True}
        )

    @property
    def unusable_params(self) -> frozenset[str]:
        """Controls this appliance answered no to. See :data:`CONF_UNUSABLE_PARAMS`."""
        return frozenset(self.config_entry.data.get(CONF_UNUSABLE_PARAMS) or ())

    def _remember_unusable_params(self, names: Iterable[str]) -> None:
        fresh = set(names) - self.unusable_params
        if not fresh:
            return
        self.hass.config_entries.async_update_entry(
            self.config_entry,
            data={
                **self.config_entry.data,
                CONF_UNUSABLE_PARAMS: sorted(self.unusable_params | fresh),
            },
        )

    def _provisional_in(self, changes: Mapping[str, int]) -> list[str]:
        """The names in ``changes`` written by a command number derived rather than observed."""
        wm = self._wire_model
        if wm is None:
            return []
        return sorted(
            n for n in changes
            if (p := wm.value_param_fields.get(n)) is not None and p.provisional
        )

    def _refusal_disqualifies(self, reply: list[bytes]) -> bool:
        """Whether a refusal is about the COMMAND rather than the moment.

        A refusal carries a reason code and the product's own table says what it means. Two
        answers say the command itself is not this appliance's -- a code the product does not
        publish (the protocol's own "not recognised"), and the product's "this function is not
        supported" -- and those retire a derived number. Every other published reason ("not
        available while the unit is off", a fault, the wrong mode) describes the state the unit is
        in, and a derived number must not be thrown away for having been tried at the wrong moment.
        """
        from .vendor.haismart_hrdp.profiles import REASON_NOT_SUPPORTED

        code = refusal_code(reply)
        if code is None:
            return False
        reason = refusal_reason(self.digital_model, code)
        return reason is None or reason == REASON_NOT_SUPPORTED

    def _record_control(
        self,
        changes: Mapping[str, int],
        reply: list[bytes],
        provisional: list[str],
        frame: bytes | None = None,
    ) -> None:
        """Keep what was sent and what came back, for diagnostics (:attr:`last_control`)."""
        from datetime import UTC, datetime

        from .vendor.haismart_hrdp.uss import epp_frame_type

        refused = reply_refused(reply)
        self.last_control = {
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "changes": dict(changes),
            "reply_frame_types": [
                None if t is None else f"0x{t:02x}" for t in map(epp_frame_type, reply)
            ],
            "refused": refused,
            "refusal_code": refusal_code(reply),
            "reason": self._refusal_reason(reply) if refused else None,
            "provisional": list(provisional),
            "withdrawn": [],
            # The exact EPP frame sent and every frame of the reply, so a refusal or an ignored
            # command can be read from diagnostics byte for byte.
            "frame": frame.hex() if frame is not None else None,
            "reply": [blob.hex() for blob in reply],
            "error": None,
        }
        self.control_log.append(self.last_control)

    def _record_control_failure(
        self, changes: Mapping[str, int], err: BaseException, built_frames: list[bytes]
    ) -> None:
        """Keep a command that ended without an answer -- a dropped connection, a key that would
        not refresh, a value the encoder refused -- in the same log, with the error.

        It is the command an owner most needs to see in a diagnostics download, and the path that
        records an answered one is never reached for it. ``frame`` is the frame if one was built
        before the failure (it may or may not have been sent); ``reply`` is empty.

        The error text is the exception's own, so a connection error names the address it dialled
        ("Connect call failed ('192.168.1.50', 56800)"): the host, the device ID and the key are
        replaced, because diagnostics redact those everywhere else and a download gets attached to
        public issues. And a failure that repeats the last one exactly -- an automation retrying an
        unreachable unit -- is counted on that record (``repeats``) rather than logged again, so it
        cannot push the attempts worth reading out of the short log.
        """
        import re
        from datetime import UTC, datetime

        # A Home Assistant error carries its translation key, which says which refusal it was in
        # any language; the message after it is what the owner was shown.
        key = getattr(err, "translation_key", None)
        error = f"{type(err).__name__}{f'[{key}]' if key else ''}: {err}"
        for secret in {self.host, self.device_id, self._local_key} - {None, ""}:
            error = re.sub(re.escape(str(secret)), "**REDACTED**", error, flags=re.IGNORECASE)
        now = datetime.now(UTC).isoformat(timespec="seconds")
        last = self.control_log[-1] if self.control_log else None
        if last is not None and last.get("error") == error and last.get("changes") == dict(changes):
            last["repeats"] = last.get("repeats", 1) + 1
            last["last_at"] = now
            self.last_control = last
            return
        self.last_control = {
            "at": now,
            "changes": dict(changes),
            "reply_frame_types": [],
            "refused": False,
            "refusal_code": None,
            "reason": None,
            "provisional": [],
            "withdrawn": [],
            "frame": built_frames[-1].hex() if built_frames else None,
            "reply": [],
            "error": error,
            "repeats": 1,
        }
        self.control_log.append(self.last_control)

    def _note_withdrawn(self, names: Iterable[str]) -> None:
        if self.last_control is not None:
            self.last_control["withdrawn"] = sorted(
                set(self.last_control["withdrawn"]) | set(names)
            )

    def _refusal_reason(self, reply: list[bytes]) -> str:
        """What the appliance said when it refused, in its own manufacturer's words where possible.

        A refusal carries a reason code, and the product's own model publishes what its codes
        mean -- the same sentences that explain why a control is greyed out. So "does not accept
        that setting" can say *which* rule was broken instead of the bare fact of the refusal.

        ⚠️ **Looked up against THIS appliance only.** The same number means different things on
        different products, so a code the model does not publish is reported as unrecognised rather
        than rendered with somebody else's sentence. A zero from an appliance that publishes no zero
        is the protocol's own "command not recognised", which is a useful thing to be told: it means
        the command itself is wrong, not the moment.
        """
        code = refusal_code(reply)
        if self.appliance_kind is ApplianceKind.LAUNDRY:
            # Not "not recognised": on a washer the likelier cause is the moment -- the door, no
            # programme chosen, the panel's own state -- and the code is what diagnoses it.
            if code is not None and (reason := refusal_reason(self.digital_model, code)):
                return reason
            if code is not None and (reason := LAUNDRY_REFUSALS.get(code)):
                return f"the machine refused it: {reason} (reason {code:04x})"
            return "the machine refused the command" + (
                f" (reason {code:04x})" if code is not None else ""
            )
        if code is None:
            return "the air conditioner refused the command"
        if (reason := refusal_reason(self.digital_model, code)) is not None:
            return reason
        if code == 0:
            return "the air conditioner did not recognise the command"
        return f"the air conditioner refused the command (reason {code})"

    def _state_from_reply(self, reply: list[bytes]) -> dict[str, Any] | None:
        """The newest decodable full-status report in a control op's reply blobs, or None if none
        decoded. The AC echoes updated state on the op connection (the protocol). Also updates
        the seed baseline + miss counter so the next op/poll starts from the confirmed state."""
        self._record_frames(reply, "control")
        telemetry, extended_blob = _telemetry_from(reply, self.uplus_id)
        if extended_blob is not None:
            self.last_raw_extended = extended_blob
        for blob in reversed(reply):
            if state := parse_full_status(
                blob,
                self.profile,
                self.digital_model,
                uplus_id=self.uplus_id,
                order=self.declared_group_order,
            ):
                self.last_raw_status = blob
                self._misses = 0
                # The echo is a status report and nothing else: it carries no alarm frame, so the
                # last fault reading stands in exactly as the telemetry does. Everything read from
                # the status words -- the byte-map decode, the optional features -- comes from the
                # echo itself, through the same helpers as the poll, so the two cannot drift: an
                # echo without `model_state` blanked every water-heater and generic entity after
                # each command, as one without the features blanked those sensors before it.
                self._attach_model_state(state, blob)
                self._attach_derived_state(state, blob, telemetry, self._held_alarms({}))
                return state
        return None

    def _attach_model_state(self, state: dict[str, Any], blob: bytes) -> None:
        """Haier's own byte-map decode of ``blob``, where we have one for this typeid.

        Added BESIDE the air-conditioner decode rather than instead of it, under its own key, so
        nothing downstream can confuse a manufacturer attribute name with a normalised AC one.
        """
        model_state = self._model_state(blob)
        self.model_decoded = bool(model_state)
        if model_state:
            state["model_state"] = model_state

    def _attach_derived_state(
        self,
        state: dict[str, Any],
        blob: bytes,
        telemetry: dict[str, Any],
        alarms: dict[str, Any],
    ) -> None:
        """Everything a published state carries beyond the core decode. Shared by poll and echo."""
        self._apply_telemetry(state, telemetry)
        self._drop_stale_outdoor_temp(state)
        state.update(alarms)
        state["features"] = self._feature_states(blob)
        state["features_enum"] = self._feature_enum_states(blob)
        state["readings"] = self._numeric_reading_states(blob)

    def _apply_telemetry(self, state: dict[str, Any], telemetry: dict[str, Any]) -> None:
        """Attach the running-power/compressor figures to a decoded state, standing in the previous
        reading when this cycle produced none.

        A control session collects the AC's own status echo but no extended report — that query
        belongs to a read cycle — so publishing the echo alone used to blank every telemetry entity:
        power, current, frequency, the coil/discharge temperatures and the compressor/fan sensors
        all went `unknown` after each command until the next poll (which a command also pushes a
        full interval away). The same gap opens on a read cycle whose extended reply simply does not
        arrive. These are slow-moving measurements, so the reading from moments ago stands in far
        better than a hole in the history, for up to `TELEMETRY_MAX_AGE`.

        It is dropped at once when the unit's on/off state changed, because that invalidates the
        figures outright — an AC that was drawing 800 W draws none once it is off — and a
        plausible-looking wrong number is worse than a gap.
        """
        if telemetry:
            state.update(telemetry)
            self._telemetry = telemetry
            self._telemetry_at = self.hass.loop.time()
            self._telemetry_power = state.get("power")
            return
        if not self._telemetry or self.supports_extended is not True:
            return
        if state.get("power") != self._telemetry_power:
            return
        if self.hass.loop.time() - self._telemetry_at > TELEMETRY_MAX_AGE:
            # Too old to speak for the unit any more: forget it, so the entities read unknown
            # instead of holding a stale number indefinitely.
            self._telemetry = {}
            return
        state.update(self._telemetry)

    def _drop_stale_outdoor_temp(self, state: dict[str, Any]) -> None:
        """Let the outdoor temperature read unknown once the unit has been off long enough that it
        is no longer a measurement.

        The probe is in the outdoor unit, which sleeps when the AC is off; the indoor board then
        keeps sending the last value it took. Nothing is cached here -- the AC is repeating itself,
        and it will do so indefinitely. Published as a MEASUREMENT, that parked number lands in
        long-term statistics as if it had been measured, so a unit off overnight quietly rewrites
        the day's minimum. Same judgement as `_apply_telemetry`'s age bound, for the same reason: a
        plausible-looking wrong number is worse than a gap.

        Whether it is parked is decided by WATCHING it, not by assuming: a unit that keeps
        refreshing the reading while off (nothing rules that out -- the staleness is documented
        behaviour, not a law) resets the clock by sending a different value, and never blanks. The
        needs the unit to be off AND the value to have sat unchanged past the bound. A reading that
        is genuinely current is never suppressed, which is the direction that matters: withholding a
        real measurement would hide exactly the decode faults absence is supposed to reveal.

        Deliberately quiet -- this is ordinary behaviour for a switched-off air conditioner, not a
        fault. It raises nothing and logs at debug, once per transition rather than per cycle.
        """
        value = state.get("outdoor_temperature")
        if value is None:
            return
        now = self.hass.loop.time()
        changed = value != self._outdoor_temp
        self._outdoor_temp = value
        # `power` unknown counts as running: never blank a reading on the strength of a state we
        # could not decode.
        if state.get("power") is not False or changed or self._outdoor_temp_fresh_at is None:
            self._outdoor_temp_fresh_at = now
            if self._outdoor_temp_stale:
                self._outdoor_temp_stale = False
                _LOGGER.debug(
                    "%s is reporting a fresh outdoor temperature again (%.1f C)", self.host, value,
                )
            return
        if now - self._outdoor_temp_fresh_at <= OUTDOOR_TEMP_MAX_AGE:
            return
        del state["outdoor_temperature"]
        if not self._outdoor_temp_stale:
            self._outdoor_temp_stale = True
            _LOGGER.debug(
                "%s has been off with its outdoor temperature parked at %.1f C for over %.0f s; "
                "reporting it as unknown rather than as a current measurement",
                self.host, value, OUTDOOR_TEMP_MAX_AGE,
            )

    def _held_alarms(self, alarms: dict[str, Any]) -> dict[str, Any]:
        """Carry the last fault reading across a cycle that did not ask for one.

        Only a read cycle requests the alarm frame; a control session does not, so every command
        blanked the fault sensor until the next poll -- and a command also pushes that poll a full
        interval away. A fault is not a fast-moving reading, and "unknown" on a problem sensor is
        worse than a stale "no fault": it reads as the check having stopped working.

        Same bound as the telemetry hold-over, and the same reasoning for having one: past that
        age the reading no longer speaks for the unit and honest silence is better.
        """
        if alarms:
            self._alarms = alarms
            self._alarms_at = self.hass.loop.time()
            return alarms
        if not self._alarms:
            return alarms
        if self.hass.loop.time() - self._alarms_at > TELEMETRY_MAX_AGE:
            self._alarms = {}
            return alarms
        return self._alarms

    def _with_required_co_commands(self, changes: dict[str, int]) -> dict[str, int]:
        """Add the settings the model requires alongside ``changes``.

        Some commands are dropped by the unit unless they travel with others -- selecting fan-only
        while the fan is on auto being the one users hit. The model states these rules per device,
        so honouring them generally beats hard-coding each case as it is reported. A no-op without a
        stored model, which is the manual onboarding path; the explicit fan-only handling in the
        climate entity stays as the fallback for that case.

        An attribute the caller set explicitly is never overridden, and a co-command that cannot be
        expressed as a wire value is skipped rather than guessed.

        Skipped too when the family cannot write the field at all -- not a detail. A rule is a
        property of the product; the write map is a property of the report layout, and they are
        published separately, so a rule can perfectly well ask for a setting its own family's
        group-set has no room for. The 209-byte family's frame reaches word 7, which carries its fan
        but not its economy setting (group-set word 11), while its rules ask for economy alongside
        dry, auto and fan-only.
        Passing those on raised out of the encoder and took the *whole* command with it, so a unit
        that would have accepted the mode change simply refused to change mode (issue #6). A
        co-command is an addition made on the model's behalf, not something the user asked for, so
        the failure to place one must cost nothing more than that co-command.
        """
        model = self.digital_model
        if not model:
            return changes
        pending: dict[str, str] = {}
        for name, epp in changes.items():
            if name == "ecoMode":
                pending[_ECO_MODEL_NAME] = _ECO_MODEL_BY_EPP.get(epp, str(epp))
            elif (to_model := _MODEL_VALUE_FROM_EPP.get(name)) is not None:
                pending[name] = str(to_model(epp)).lower()

        merged = dict(changes)
        for name, value in constraint_commands(model, pending).items():
            if name == _ECO_MODEL_NAME:
                field, epp = "ecoMode", _ECO_EPP_BY_MODEL.get(str(value))
            elif (to_epp := _EPP_FROM_MODEL_VALUE.get(name)) is not None:
                field = name
                try:
                    epp = to_epp(value)
                except (TypeError, ValueError):
                    epp = None
            else:
                continue
            if epp is None or field in merged:
                continue
            if not self.supports_field(field):
                _LOGGER.debug(
                    "model asks for %s=%s alongside %s, but this unit's report layout has no "
                    "writable %s -- sending the rest",
                    field, epp, sorted(changes), field,
                )
                continue
            _LOGGER.debug("model requires %s=%s alongside %s", field, epp, sorted(changes))
            merged[field] = epp
        return merged

    def _validate_model_write(self, changes: dict[str, Any]) -> None:
        """Gate a byte-map write against the device's OWN model, in published values.

        Two ranges exist and the narrower one is the device's. Issue #13's water heater is declared
        30-80 C by its class map and **35-75 by the unit's own model** -- so this check is not a
        duplicate of the encoder's, it is the tighter of the two, and it is the one a user would
        recognise as their appliance's limits.
        """
        model = self.digital_model
        if model is None:
            return
        described = {a.get("name") for a in model.get("attributes", [])}
        for name, value in changes.items():
            if name not in described:
                continue
            # The model spells booleans "true"/"false"; Python's bool stringifies to "True", which
            # this check would reject as an unsupported value -- refusing a legal write before the
            # appliance ever sees it, and reporting it as the appliance's refusal.
            checked = str(value).lower() if isinstance(value, bool) else value
            ok, reason = validate_write(model, name, checked, require_writable=False)
            if not ok:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="control_rejected",
                    translation_placeholders={
                        "name": self.config_entry.title,
                        "error": reason,
                    },
                )

    def _validate_against_model(self, changes: dict[str, int]) -> None:
        """Reject a control change the device's digital model forbids (out-of-range temperature, an
        enum the unit doesn't support, a non-writable attribute). No-op when no digital model is
        stored (e.g. the manual onboarding path) or for device-specific fields the model doesn't
        describe — those stay gated by the library's encoder allowlist. Raises HomeAssistantError.
        """
        model = self.digital_model
        if model is None:
            return
        described = {a.get("name") for a in model.get("attributes", [])}
        for name, epp in changes.items():
            to_model = _MODEL_VALUE_FROM_EPP.get(name)
            # skip device-specific fields, and fields the model doesn't describe (can't constrain
            # what it doesn't list — the encoder allowlist still gates those). Enforce the rest.
            if to_model is None or name not in described:
                continue
            # Gate the valueRange only. The model's own ``writable`` flag misclassifies several
            # confirmed grSetDAC fields (targetTemperature, rapidMode, muteStatus,
            # silentSleepStatus) as read-only; writability here is authorized by the capture
            # allowlist in ``set_grsetdac_field``, which is proven against real hardware.
            ok, reason = validate_write(model, name, to_model(epp), require_writable=False)
            if not ok:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="control_rejected",
                    translation_placeholders={
                        "name": self.config_entry.title,
                        "error": reason,
                    },
                )

    @property
    def withheld_readings(self) -> frozenset[str]:
        """Core readings this unit's family does not carry: not decoded, and no entity is made.

        A property of the family (``WireModel.withheld_readings``), so it is known as soon as the
        layout is: no poll has to fail first, and nothing is recorded on the entry.
        """
        wm = self._wire_model
        return wm.withheld_readings if wm is not None else frozenset()

    @property
    def absent_readings(self) -> frozenset[str]:
        """State keys this appliance has told us it does not produce.

        Read by the platforms at setup so the entities are never created again. Remembered on the
        entry rather than in memory: the verdict costs several polls to reach, and without it every
        restart would create the entities, show them blank for a minute or two, and take them away
        again.
        """
        return frozenset(self.config_entry.data.get(CONF_ABSENT_READINGS) or ())

    @callback
    def _async_reading_refused(self, keys: Iterable[str]) -> None:
        """Record that this appliance declines ``keys``, and take their entities away now.

        Two halves, and both are needed. Remembering it on the entry stops the entities coming back
        on the next restart; removing them from the registry means the owner does not have to
        restart to see them go. Removal is by unique id, which is how every platform here builds
        one -- ``<deviceId>_<key>`` -- so an entity a user has renamed or moved to a dashboard is
        still found.

        ⚠️ Only ever called where the appliance has ANSWERED. A reading that has merely not arrived
        yet must keep its entity: that distinction is the whole safety property here, and getting
        it wrong deletes a working sensor over a dropped packet.
        """
        already = self.absent_readings
        fresh = {k for k in keys if k not in already}
        if not fresh:
            return
        registry = er.async_get(self.hass)
        for key in sorted(fresh):
            entity_id = registry.async_get_entity_id(
                Platform.SENSOR, DOMAIN, f"{self.device_id}_{key}"
            ) or registry.async_get_entity_id(
                Platform.BINARY_SENSOR, DOMAIN, f"{self.device_id}_{key}"
            )
            if entity_id:
                registry.async_remove(entity_id)
        self.hass.config_entries.async_update_entry(
            self.config_entry,
            data={
                **self.config_entry.data,
                CONF_ABSENT_READINGS: sorted(already | fresh),
            },
        )
        _LOGGER.info(
            "%s does not report %s; their entities have been removed",
            self.device_id, ", ".join(sorted(fresh)),
        )

    @callback
    def _async_reading_returned(self, keys: Iterable[str]) -> None:
        """An appliance that had declined ``keys`` is producing them again: give the entities back.

        Reloads the entry, because a platform's entities are created once at setup and there is no
        supported way to add one afterwards from here. That costs a moment of unavailability and
        happens at most once in an installation's life -- after a firmware update, or after the
        appliance is replaced by one that measures more than the last did.
        """
        recorded = self.absent_readings
        if not recorded & frozenset(keys):
            return
        remaining = sorted(recorded - frozenset(keys))
        data = {**self.config_entry.data}
        if remaining:
            data[CONF_ABSENT_READINGS] = remaining
        else:
            data.pop(CONF_ABSENT_READINGS, None)
        self.hass.config_entries.async_update_entry(self.config_entry, data=data)
        _LOGGER.info(
            "%s is reporting readings it previously declined; restoring their entities",
            self.device_id,
        )
        # hass-level on purpose, not `config_entry.async_create_task`: an entry's own tasks are
        # awaited by its unload, and this task IS that unload -- it would wait on itself for the
        # full 10 s unload timeout and log that it "did not complete in time".
        self.hass.async_create_task(
            self.hass.config_entries.async_reload(self.config_entry.entry_id)
        )

    @property
    def declared_group_order(self) -> tuple[str, ...]:
        """The settings this appliance's group-set command carries, in wire order.

        Published per product and shipped in the rules bundle, so it needs no account. It is what
        lets a layout resolved from a published *relative* be commanded rather than only read: the
        frame is invariant, the base word follows from the displacement, and this says which of the
        frame's settings this particular appliance actually has. Empty for a unit whose model was
        never merged, which keeps that layout read-only.
        """
        return declared_order(self.digital_model)

    def _class_carried_controls(self) -> frozenset[str]:
        """Multi-state controls this appliance's device class carries UNDECLARED, minus any this
        product gives its bits to something else.

        The mirror of the read side (:func:`haismart_hrdp.features.declared_enum_features`): a
        ``0d12`` cabinet carries ``humanSensingStatus`` without listing it in its cloud model -- the
        same under-declaration that hides its outdoor probe -- so the presence *reading* is surfaced
        from a per-class fact rather than the model. The presence *control* is offered on the same
        fact, and the same block: where the four-sided vanes reuse presence's bits (item 42), the
        control is dropped as the reading is. What settles whether THIS cabinet actually has the
        sensor is not this gate but the write itself -- the id is provisional and reads back from
        w23.b6/2 (:func:`_async_settle_provisional`).
        """
        from .vendor.haismart_hrdp.features import CARRIED_BLOCKED_BY, CLASS_CARRIED_ENUM_FEATURES

        carried = CLASS_CARRIED_ENUM_FEATURES.get(uplus_class(self.uplus_id), frozenset())
        declared = declared_attribute_names(self.digital_model)
        return frozenset(
            n for n in carried if not (CARRIED_BLOCKED_BY.get(n, frozenset()) & declared)
        )

    def supports_field(self, name: str) -> bool:
        """Whether a control field can be written on the family this unit actually reports.

        The classic family's write map is :data:`GRSETDAC_FIELDS`; a non-classic family carries its
        own, which is generally smaller — compact-12 has none of the secondary toggles, and neither
        has this unit's multi-level ``ecoMode``. A control that advertises a field its family
        cannot place could only ever raise, so the entities that group several fields into one
        control ask here before offering themselves.

        ⚠️ **A field can be placeable and still be the wrong field.** The group-set frame is
        otherwise identical across every published air conditioner, but a few families keep a
        *different attribute* at one of its positions — a twin-tower cabinet's **left tower** vane
        and fan sit where a single-flow unit's appliance-level ones do, and some later models reuse
        the self-clean bit for **sterilization**. Packing by position would then start the wrong
        function rather than fail, so those positions are refused for the families that publish the
        departure. The refusal is keyed on the **position the write would land on, not the name**:
        a registered family whose own map has moved a field away from the reused slot (extended-46
        writes the appliance's vane and fan in its append region, past the towers) keeps that
        control — refusing by name there re-withdrew extended-46's fan and swing in v0.48.0, the
        regression issue #6 reported. See :func:`haismart_hrdp.displaced_at`.
        """
        if (wm := self._wire_model) is not None:
            if (wf := wm.write_fields.get(name)) is not None:
                return not displaced_at(self.uplus_id, name, wf.word, wf.bit, wf.length)
            # A single-parameter control (compact-12's paired on/off commands) is offered by
            # DECLARATION, the way the app decides: the unit's own model must carry the attribute
            # and not mark it invisible. The group-set fields above need no such check here because
            # membership in a family's write map is already per-family, hand-confirmed; a
            # single-parameter table is family-wide while the function (health, self-clean) is
            # per-product, so the declaration is what tells one product from another. A unit with
            # no model offers none of them, which is the safe direction.
            if name in wm.single_param_fields:
                return name in declared_attribute_names(self.digital_model)
            # A value-carrying single-parameter control, on a class that publishes no group command
            # at all. Same declaration gate and same reason: the parameter table is per device
            # CLASS while the function is per product, so a cabinet without a health module must not
            # be offered health merely because its class defines an id for it.
            if name in wm.value_param_fields:
                # ...and not one this appliance has already declined. A provisional id is offered
                # until the appliance answers; once it has answered no, it is not asked again.
                if name in self.unusable_params:
                    return False
                # Membership is the declaration, OR a control the class carries undeclared
                # (presence on 0d12): the cloud model omits it the way it omits the outdoor probe,
                # so the read is surfaced from a per-class fact and the control is offered on the
                # same one -- with the provisional read-back settling whether THIS cabinet has it.
                return (
                    name in declared_attribute_names(self.digital_model)
                    or name in self._class_carried_controls()
                )
            return False
        # The classic fallback and the frame both pack at the shared positions, so the name IS the
        # position there and the set-valued refusal still applies.
        if name in displaced_write_fields(self.uplus_id):
            return False
        return name in GRSETDAC_FIELDS

    def panel_switch_fields(self) -> list[str]:
        """The panel BOOLEAN controls this device offers, the app's own way: the device declares
        the attribute, it is not invisible, and the family can write its position. That is the
        app's gate for rendering a switch, without the per-attribute live-write this project used
        to require and the app never did. A field the family cannot write is not offered."""
        declared = declared_panel_controls(self.digital_model)
        return [a for a in PANEL_BOOL_CONTROLS if a in declared and self.supports_field(a)]

    def panel_select_fields(self) -> list[str]:
        """The panel MULTI-STATE controls this device offers; same gate as the switches above,
        plus the ones its class carries undeclared (presence on 0d12 -- see
        :meth:`_class_carried_controls`). The write gate ``supports_field`` still has the final say,
        so a carried control a cabinet cannot write, or has declined, is not offered."""
        declared = declared_panel_controls(self.digital_model) | self._class_carried_controls()
        return [a for a in PANEL_ENUM_CONTROLS if a in declared and self.supports_field(a)]

    def panel_select_codes(self, name: str) -> frozenset[int]:
        """The wire values of a panel multi-state control this appliance can actually be sent.

        The attribute's vocabulary and the family's are not the same thing. The shared frame gives
        ``humanSensingStatus`` a two-bit slot carrying off/avoid/follow/on; compact-12 gives it ONE
        bit and its own published map names only the two ends (STD 0 and STD 3), so ``avoid`` and
        ``follow`` cannot be expressed there at all. Offering the attribute's full vocabulary would
        put two options on the control that refuse every time they are chosen — the
        ``freshWindSpeed`` lesson, arriving on a family that CAN write the attribute rather
        than one that cannot.

        So the set is what the family's own write field can carry, narrowed by the codes this unit's
        model declares when it publishes any. Empty means "ask the attribute", which is what a
        caller with no wire model (the classic path) should do.
        """
        entry = PANEL_ENUM_CONTROLS.get(name)
        if entry is None:
            return frozenset()
        codes = set(entry[1])
        if (wm := self._wire_model) is not None and (wf := wm.write_fields.get(name)) is not None:
            if wf.kind == "std_enum":
                codes &= set(wf.std_to_epp or {})
            else:
                codes = {c for c in codes if c < (1 << wf.length)}
                if wf.max_epp is not None:
                    codes = {c for c in codes if c <= wf.max_epp}
        if self.digital_model and (declared := model_enum_codes(self.digital_model, name)):
            codes &= declared
        return frozenset(codes)

    def _alarm_names(self) -> tuple[str, ...]:
        """This appliance's own positional fault names, for positions past the shared table.

        Empty when no model is stored (the manual path), which leaves the shared table in charge --
        the behaviour every install had before, so nothing regresses without a model.

        For an appliance that is not an air conditioner the byte map's own alarm list is used
        instead, and it is the ONLY authority: the shared table is switched off for those, so a
        position this list does not name reports as "Unknown fault N" rather than as a fault
        belonging to a different kind of appliance.
        """
        if not self.uses_curated_ac_entities and (model := self.device_model) is not None:
            if names := model.alarm_names():
                return names
        return positional_alarm_labels(self.digital_model)

    def vane_position_axes(self) -> list[tuple[str, str, frozenset[int]]]:
        """The vane axes worth reporting a POSITION for, as (key, attribute, declared codes).

        A vane is a position code, and the climate entity reduces it to "is it sweeping" -- which is
        the right answer for a swing control and loses the stop. Where the axis is also *writable*
        the select already shows the stop, so this reports only the axes that are readable and not
        writable: an axis a family can read but not command still says where it points in every
        report, rather than having that reading thrown away by the swing control.

        Three gates, the same ones the rest of the optional readings use: the family places the
        axis,
        the device declares the attribute and does not mark it as hardware it lacks, and its model
        publishes more stops than the two ends -- a unit listing only fixed and auto is fully served
        by the climate entity's swing control.
        """
        model = self._wire_model
        if model is None or self.digital_model is None:
            return []
        declared = declared_attribute_names(self.digital_model)
        out: list[tuple[str, str, frozenset[int]]] = []
        for key, attr in _VANE_AXES:
            if key not in model.fields or attr not in declared:
                continue
            if self.field_codes(attr):
                continue                      # writable: the select already shows the position
            codes = model_enum_codes(self.digital_model, attr)
            if len(codes - {_VANE_ENDS[key][0], _VANE_ENDS[key][1]}) == 0:
                continue                      # only the two ends: the swing control says it all
            out.append((key, attr, frozenset(codes)))
        return out

    def vane_position_code(self, key: str) -> int | None:
        """Where one vane points, in the code space this device's own model publishes."""
        if self.last_raw_status is None or self._wire_model is None:
            return None
        return vane_model_code(self._wire_model, self.last_raw_status, key)

    def _feature_wire_model(self, length: int) -> WireModel | None:
        """The family map to read declared features with -- the classic probe for the lengths
        ``uss`` decodes inline, else the registry model. ``model_fields`` on it yields nothing
        unless the family has a confirmed displacement, which is the safety gate."""
        if length in STATUS_LAYOUTS:
            from .vendor.haismart_hrdp.wire_models import _CLASSIC_PROBE
            return _CLASSIC_PROBE
        return self._wire_model or select_wire_model(length, self.uplus_id)

    def _feature_states(self, blob: bytes) -> dict[str, bool]:
        """The declared optional boolean features read out of this report, or ``{}``.

        Membership is the device's own model, position is the published map, and the two are
        independent -- the same basis as the diagnostics ``model_declared_fields``, promoted here to
        read-only entities. Empty for a family whose map has no confirmed displacement (nothing is
        placed on a guess) or a unit with no model (the manual path).
        """
        wm = self._feature_wire_model(len(blob))
        if wm is None or not self.digital_model:
            return {}
        return read_bool_features(wm, self.digital_model, blob)

    def _feature_enum_states(self, blob: bytes) -> dict[str, str]:
        """The declared optional multi-state features read out of this report, labelled, or ``{}``.
        Same basis and gate as :meth:`_feature_states`."""
        wm = self._feature_wire_model(len(blob))
        if wm is None or not self.digital_model:
            return {}
        return read_enum_features(
            wm, self.digital_model, blob, uplus_class(self.uplus_id)
        )

    def _numeric_reading_states(self, blob: bytes) -> dict[str, int]:
        """The declared air-quality/humidity values read out of this report, or ``{}``.
        Same basis and gate as :meth:`_feature_states`; zero and out-of-range raws are absent."""
        wm = self._feature_wire_model(len(blob))
        if wm is None or not self.digital_model:
            return {}
        return read_numeric_readings(wm, self.digital_model, blob)

    @property
    def needs_invisible_topup(self) -> bool:
        """Whether the stored model predates carrying its ``invisible_attributes`` and a refresh
        token is on hand to fetch it. Used to decide whether the model top-up must finish before the
        optional-feature entities are created, so they are built for the real feature set."""
        stored = _stored_digital_model(self.config_entry)
        return bool(
            stored
            and "invisible_attributes" not in stored
            and self.config_entry.data.get(CONF_REFRESH_TOKEN)
        )

    @property
    def declared_features(self) -> frozenset[str]:
        """The optional boolean features to create read-only entities for: the ones this unit
        declares AND its family can actually place. Basing it on what reads a value (rather than the
        declaration alone) means a family with no confirmed displacement -- which reads nothing --
        creates no dead entities, and neither does a declared attribute the map cannot place."""
        blob = self.last_raw_status
        if not blob or not self.digital_model:
            return frozenset()
        wm = self._feature_wire_model(len(blob))
        return frozenset(read_bool_features(wm, self.digital_model, blob)) if wm else frozenset()

    @property
    def declared_enum_features(self) -> frozenset[str]:
        """The optional multi-state features to create enum sensors for -- same read-backed gate."""
        blob = self.last_raw_status
        if not blob or not self.digital_model:
            return frozenset()
        wm = self._feature_wire_model(len(blob))
        return (
            frozenset(
                read_enum_features(
                    wm, self.digital_model, blob, uplus_class(self.uplus_id)
                )
            )
            if wm
            else frozenset()
        )

    @property
    def declared_numeric_readings(self) -> frozenset[str]:
        """The air-quality/humidity readings to create sensors for: declared, not invisible, and
        placeable by the family map.

        Deliberately NOT read-backed like the feature gates above: zero means "absent" for these
        values, and clean air (or a paused probe) reads zero legitimately -- gating creation on a
        nonzero first poll would make the entity's existence depend on the weather. Declaration is
        the evidence the probe exists; the value's own absence handling covers the rest.
        """
        blob = self.last_raw_status
        if not blob or not self.digital_model:
            return frozenset()
        wm = self._feature_wire_model(len(blob))
        if wm is None:
            return frozenset()
        names = numeric_reading_names(self.digital_model)
        return frozenset(wm.model_fields(sorted(names), len(blob)))

    @property
    def supports_eco(self) -> bool:
        """Whether to offer the multi-level economy control on this unit.

        Two families place the setting, and they stand on different evidence. The classic family's
        was established from its own captures, in a field no shared map describes, so it needs
        nothing further. Every other family reaches it through the published map -- and there the
        upper of its two bits is one the map assigns to a neighbouring attribute, so a unit that
        does not have the economy setting would have something else written over instead.

        So off the classic family it is offered only where the device's own model declares the
        setting. A unit onboarded by hand has no model and gets no economy control there, which is
        the safe direction: the control it loses is one nothing was able to confirm it has.
        """
        if not self.supports_field("ecoMode"):
            return False
        if self._wire_model is None:
            return True
        return bool(self.digital_model
                    and model_enum_codes(self.digital_model, _ECO_MODEL_NAME))

    @property
    def locked_fields(self) -> frozenset[str]:
        """The control fields this unit is currently ignoring, for the entities to reflect."""
        return self._locked_fields(self.data or {})

    def locked_fields_excluding(self, ignore: Collection[str]) -> frozenset[str]:
        """The same, evaluated as if ``ignore`` were not set on the unit.

        For a control that clears those fields in the very command it sends. Sleep locks boost, so a
        boost switch is rightly unavailable while the unit is sleeping — but the preset control
        writes every comfort field at once, clearing sleep in the same group-set, so answering "you
        cannot pick boost" there would strand a user in the preset they chose last.
        """
        return self._locked_fields(self.data or {}, ignore=ignore)

    @property
    def locked_reasons(self) -> dict[str, str]:
        """The same locked fields, each with the reason its model gives — ``{field: reason}``.

        For display only: a control that has gone unavailable can say whether it is the unit's mode,
        a fault, or a cleaning cycle holding it. Availability is decided by :attr:`locked_fields`,
        which is the same computation, so a reason can never add or remove a lock.
        """
        return self._locked_fields(self.data or {}, reasons=True)  # type: ignore[return-value]

    def _locked_fields(
        self, state: dict[str, Any], ignore: Collection[str] = (), *, reasons: bool = False
    ) -> frozenset[str] | dict[str, str]:
        """Control fields this unit will discard right now, per its own model's rules.

        A model states these conditionally — a unit in fan-only ignores a setpoint, one in dry
        ignores boost, one reporting a fault ignores nearly everything — and they are the difference
        between a control that does nothing and a control that is not offered. Translated to the
        field names control uses, so entities can ask directly.

        ``onOffStatus`` is deliberately left out of the state handed to the rules. A model marks
        almost everything unwritable while the unit is off, including ``operationMode`` — and this
        integration turns a unit on by writing exactly that, which real hardware accepts. So that
        rule describes an app greying out its own buttons, not what the unit discards, and honouring
        it would take away the controls someone reaches for while setting up a unit that is off.
        The self-clean half of the same rule still applies: a cycle really does hold the unit.
        """
        model = self.digital_model
        if not model:
            return {} if reasons else frozenset()
        pending: dict[str, str] = {}
        for name, to_model in _MODEL_VALUE_FROM_EPP.items():
            if name == "onOffStatus" or name in ignore:
                continue
            if (epp := self.current_field(name)) is not None:
                pending[name] = str(to_model(epp)).lower()
        if "ecoMode" not in ignore and (eco := self.current_field("ecoMode")) is not None:
            pending[_ECO_MODEL_NAME] = _ECO_MODEL_BY_EPP.get(eco, str(eco))
        if state.get("self_cleaning"):
            pending["selfCleaningStatus"] = "true"
        alarms = alarm_names(model, state.get("alarm_codes") or ())
        # back to the names control uses: the model calls the multi-level economy setting
        # `generatorMode`, everything else shares its name
        def as_control(name: str) -> str:
            return "ecoMode" if name == _ECO_MODEL_NAME else name

        if reasons:
            return {as_control(n): why for n, why in lock_reasons(model, pending, alarms).items()}
        return frozenset(as_control(n) for n in locked_attributes(model, pending, alarms))

    def field_codes(self, name: str) -> frozenset[int]:
        """The wire values this unit's own digital model authorizes for ``name``, or empty.

        Only fields a model is allowed to widen have such a list — :data:`GRSETDAC_MODEL_AUTHORIZED`
        on the classic family, a single-parameter family's own value-carrying commands, and
        otherwise a non-classic family's ``position_fields``, which names the
        fields it packs as the multi-bit codes they are. A family that collapses a vane to a single
        bit is excluded there: a position packed into it would arrive as "sweep". Empty is also the
        answer with no stored model (the manual onboarding path) — nothing then authorizes more than
        the encoder's own values.

        An entity that offers a *choice* of values asks here for the list, rather than assuming the
        set one unit happens to have. A value too wide for the field it would be packed into is left
        out: the encoder refuses it, so offering it would only ever produce a control that fails.
        """
        if (wm := self._wire_model) is not None:
            if (param := wm.value_param_fields.get(name)) is not None:
                # A family written one named parameter at a time has no group-set word block, so
                # there is no write field to take a width from. The bound is the width of the slot
                # the value reads BACK into: a code too wide for it could be sent and could never
                # be seen to have arrived, which is the same reason the group-set path bounds by
                # its own field. The single-bit exclusion below applies here for the same reason
                # it applies there -- a position packed into one bit arrives as "sweep".
                return frozenset(
                    code for code in self.model_codes.get(name) or ()
                    if param.read.length > 1 and code < (1 << param.read.length)
                )
            if name not in wm.position_fields or (wf := wm.write_fields.get(name)) is None:
                return frozenset()
            width = wf.length
        elif name not in GRSETDAC_MODEL_AUTHORIZED:
            return frozenset()
        else:
            width = GRSETDAC_FIELDS[name][2]
        return frozenset(
            code for code in self.model_codes.get(name) or () if code < (1 << width)
        )

    def current_field(self, name: str) -> int | None:
        """The live raw EPP value of a grSetDAC field (for the toggle/select entities), or None.

        A non-classic family keeps its control block wherever its own wire model says, so the value
        is read back through that model — otherwise the classic reader would slice the wrong bytes,
        and a switch would show a state the AC never reported. ``None`` (state unknown) whenever the
        field isn't mapped on this family, which is how a monitoring-only model behaves.
        """
        if self.last_raw_status is None:
            return None
        if (wm := self._wire_model) is not None:
            if name in wm.single_param_fields:
                return wm.single_param_value(self.last_raw_status, name)
            if name in wm.value_param_fields:
                return wm.value_param_value(self.last_raw_status, name)
            return wm.current_write_value(self.last_raw_status, name)
        try:
            return read_grsetdac_field(self.last_raw_status, name)
        except (ValueError, KeyError):
            return None

    async def _check_localkey_rotation(self) -> None:
        """Probe the AC's current localKey version (key-free). On rotation, try to auto-refresh the
        localKey from the Haier cloud MQTT gateway; only fall back to a manual reauth flow if the
        gateway refresh isn't configured or fails."""
        if self.localkey_version is None:
            return      # nothing to compare the answer against, so not worth a session
        try:
            # Also a uSS session (a handshake, key-free), so it takes the same lock.
            async with self._session:
                current = await self.hass.async_add_executor_job(
                    partial(
                        probe_localkey_version, self.host, self.device_id, timeout=READ_TIMEOUT
                    )
                )
        except (OSError, RuntimeError) as err:
            raise UpdateFailed(f"localKey version probe failed: {err}") from err
        if self.localkey_version is None or current == self.localkey_version:
            return
        old = self.localkey_version
        if await self._async_gateway_refresh():
            _LOGGER.info(
                "localKey auto-refreshed via the cloud gateway (v%s -> v%s) for %s",
                old, self.localkey_version, self.device_id,
            )
            self.clear_stale_localkey_issue()  # healed itself — no manual step needed
            return
        self._raise_rotation_unhealed(old, current)

    def _raise_rotation_unhealed(
        self, old: int | None, current: int, cause: Exception | None = None
    ) -> NoReturn:
        """The key rotated and the re-fetch just failed: retry next cycle, or ask for a reauth.

        Which one turns on WHY it failed. An account whose key service was merely unreachable has
        nothing wrong with it -- a reauth flow there asks someone to sign in again because their
        internet blinked -- so that is an ordinary failed cycle, retried on the next poll. No
        account, or an account the service refused, genuinely needs a person: raise the repair
        (which says which of the two it was) and the reauth. So does an outage that outlasts
        `ROTATION_OUTAGE_GRACE`: by then it is a block the owner can fix, or a refusal in disguise.
        """
        if self._rotation_outage_excused():
            raise UpdateFailed(
                f"localKey rotated on the AC (v{old} -> v{current}) and the key service is "
                "unreachable; retrying next cycle"
            ) from cause
        self._raise_stale_localkey_issue(old, current)
        raise ConfigEntryAuthFailed(
            f"localKey rotated on the AC (v{old} -> v{current}) and no cloud auto-refresh "
            "succeeded; a fresh key is needed"
        ) from cause

    def _rotation_outage_excused(self) -> bool:
        """Whether the last failed re-fetch was the network, within the grace period of its run.

        Moves the run's clock: the first unreachable fetch starts it and a refusal ends it. Only the
        poll calls this, so the clock has one owner. A command's re-key asks
        `_outage_grace_holds`, which reads the clock without moving it.
        """
        if not self._refresh_unreachable:
            self._outage_since = None
            return False
        now = self.hass.loop.time()
        if self._outage_since is None:
            self._outage_since = now
        return now - self._outage_since < ROTATION_OUTAGE_GRACE

    def _outage_grace_holds(self) -> bool:
        """`_rotation_outage_excused`, read-only. For a command whose re-key just failed.

        A command must not move the clock. A refusal there would end the run, and the next
        unreachable poll would start a fresh grace period while the repair is already showing.
        """
        if not self._refresh_unreachable:
            return False
        since = self._outage_since
        return since is None or self.hass.loop.time() - since < ROTATION_OUTAGE_GRACE

    @property
    def _outage_since(self) -> float | None:
        """When this entry's current run of unreachable key re-fetches began (loop time).

        Kept in ``hass.data`` per entry, not on the coordinator. A rotation found by the FIRST
        refresh fails setup, and Home Assistant retries setup with a NEW coordinator. A clock kept
        on the coordinator restarted on every retry, so the grace period never ran out: a lasting
        DNS or firewall block left the entry retrying setup indefinitely, with no repair and no
        reauth. Cleared by a fetched key, a refusal, or any decoded read (a stale key cannot
        decrypt one), so a reauth or a re-added key ends the run too.
        """
        return self.hass.data.get(_OUTAGE_CLOCKS, {}).get(self.config_entry.entry_id)

    @_outage_since.setter
    def _outage_since(self, since: float | None) -> None:
        clocks = self.hass.data.setdefault(_OUTAGE_CLOCKS, {})
        if since is None:
            clocks.pop(self.config_entry.entry_id, None)
        else:
            clocks[self.config_entry.entry_id] = since

    def _issue_id(self, key: str) -> str:
        """A repair-issue id for this appliance, keyed on the config ENTRY, not the device id.

        The device id is the module's Wi-Fi MAC; it is redacted from the diagnostics ``data`` and
        must not leak back in through an issue id, because Home Assistant lists every one of an
        integration's issues in that same diagnostics download. The entry id is opaque, per-device,
        stable for the life of the entry, and already the diagnostics file's own name -- so it
        identifies the appliance for a repair without naming its hardware.
        """
        return f"{key}_{self.config_entry.entry_id}"

    def _migrate_legacy_issue_ids(self) -> None:
        """Delete any repair raised under the old device-id-keyed scheme.

        Earlier builds keyed these on the device id (the MAC). A still-open one would otherwise be
        orphaned -- the new code deletes by the entry-id name and never finds it -- so clear the
        legacy names once at setup. Anything still true is re-raised under the new id on the next
        poll, so this loses no warning, only the MAC in the id.
        """
        for key in (
            ISSUE_STALE_LOCALKEY, ISSUE_KEY_REFRESH_FAILED, ISSUE_KEY_WILL_ROTATE,
            ISSUE_UNKNOWN_LAYOUT,
        ):
            ir.async_delete_issue(self.hass, DOMAIN, f"{key}_{self.device_id}")

    def _raise_stale_localkey_issue(self, old: int | None, current: int) -> None:
        """Explain a re-key that had to be done by hand — and say which of the two reasons it was.

        There is no account to fetch with, or there is one and fetching failed anyway. The advice is
        opposite in each case, so one message cannot serve both: telling someone to add an account
        they already added reads as the integration being broken, and that is how a recurring key
        problem turns into repeatedly deleting and re-adding the appliance.
        """
        has_account = bool(self.config_entry.data.get(CONF_REFRESH_TOKEN))
        key = ISSUE_KEY_REFRESH_FAILED if has_account else ISSUE_STALE_LOCALKEY
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self._issue_id(key),
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=key,
            translation_placeholders={
                "name": self.config_entry.title,
                "old": str(old),
                "new": str(current),
            },
        )

    def _sync_rotation_warning(self) -> None:
        """Warn an offline entry whose appliance is still online, before its key moves.

        These two facts together are a countdown: the appliance re-keys server-side several times a
        day while it can reach the manufacturer, and an entry with no account credentials has no way
        to fetch the new key. The next restart after a rotation abandons setup, so the entities
        disappear and the entry shows an error -- which reads as the integration losing its
        configuration rather than as a key problem, and re-adding by hand only lasts until the next
        rotation.

        Both remedies are things to do while everything still works, which is why this is raised
        early rather than after the failure: attach an account so rotations are re-fetched, or block
        the appliance from the internet so its key stops changing at all. Clears itself as soon as
        either is true.
        """
        offline_entry = not self.config_entry.data.get(CONF_REFRESH_TOKEN)
        will_rotate = offline_entry and self.cloud_connected is True
        issue_id = self._issue_id(ISSUE_KEY_WILL_ROTATE)
        if not will_rotate:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_KEY_WILL_ROTATE,
            translation_placeholders={"name": self.config_entry.title},
        )

    def clear_stale_localkey_issue(self) -> None:
        """Delete the manual-re-key repair once rotation self-heals via the cloud gateway."""
        for key in (ISSUE_STALE_LOCALKEY, ISSUE_KEY_REFRESH_FAILED):
            ir.async_delete_issue(self.hass, DOMAIN, self._issue_id(key))

    async def async_fetch_model_rules(self) -> bool:
        """Top up a stored model that arrived without its rules, for an entry set up before those
        were fetched. Returns True when the entry was updated.

        A device's shadow carries attributes and values; the rules that say which settings it
        ignores in which state are published separately and are what entity availability reads.
        Onboarding fetches both now, so this is only for the entries that predate it — it runs once,
        needs the cloud credentials the entry already stores, and leaves everything alone on any
        failure.

        The decision is made on what the entry **stores**, not on the model in memory: recorded
        rules are merged into the latter for the models we hold them for, and reading that would
        mean a unit covered by the fallback never fetched its own — the fallback masking the real
        thing, which is the wrong way round.
        """
        data = self.config_entry.data
        stored = _stored_digital_model(self.config_entry)
        if not stored:
            return False
        # Re-fetch only while the model has never been topped up from a published one. The presence
        # of `invisible_attributes` is that signal: `merge_rules` records it -- even empty --
        # whenever a real published model is merged, and the optional-feature entities gate on it.
        #
        # ⚠️ Do not also require `modifiers` here. A model fetched from the open catalogue carries
        # the feature set but not the conditional rules, so an entry topped up from that source
        # would never satisfy a both-of test and would re-fetch on every single startup, forever.
        if "invisible_attributes" in stored:
            return False
        model = stored
        published = await self._async_published_model()
        if published is None:
            return False
        merged = merge_rules(model, published)
        if merged == model:
            return False
        self.digital_model = merged
        self.hass.config_entries.async_update_entry(
            self.config_entry,
            data={**data, CONF_DIGITAL_MODEL: json.dumps(merged)},
        )
        _LOGGER.info(
            "model rules for %s: %d rule(s), %d co-command constraint(s)", self.device_id,
            len(merged.get("modifiers") or ()), len(merged.get("constraints") or ()),
        )
        return True

    async def _async_published_model(self) -> dict[str, Any] | None:
        """A device's published model, from whichever source can answer for it.

        There are two, and an install may have access to only one. The account's resource service
        answers for the devices the signed-in account owns, and is preferred because it is what
        onboarding already uses. The other is a catalogue keyed on product code that needs no
        account at all -- the only one available to an entry set up by hand, which would otherwise
        never get rules, and so would never get conditional availability or the optional-feature
        entities that depend on knowing a unit's real feature set.

        Returns ``None`` when neither can answer, and the caller then leaves the stored model alone.
        No rules locks nothing, which is the safe direction.
        """
        data = self.config_entry.data
        # Offline first, deliberately. Everything below the localKey is now shipped, so a network
        # request is the fallback rather than the default -- an installation whose appliance is
        # firewalled (the configuration this integration exists for) should not have its rule layer
        # quietly depend on reaching the internet. The remote copy is still consulted, but to check
        # this one rather than to replace it.
        # `_shipped_rules`, not the raw lookup: a stored code the appliance's own uPlusId
        # contradicts is not about this appliance, and what is merged here is written back to the
        # entry -- so this is the one path where using it outlives the mistake.
        bundled = _shipped_rules(self.config_entry)
        if bundled is None:
            # No model known -- a hand-made entry whose owner skipped the question, or one added
            # before it was asked. The unit still announced its family, and the rules its family
            # agrees on hold whichever member it turns out to be. That is not a consolation prize:
            # every alarm and every lock explanation is common across a family, so fault names --
            # the part anyone actually sees -- arrive in full. Only the conditional-availability
            # rules thin out, and those fail safe, since a missing rule locks nothing.
            bundled = family_rules(self.uplus_id)
        if data.get(CONF_REFRESH_TOKEN) and data.get(CONF_CLOUD_CLIENT_ID):
            published = await self._async_account_published_model()
            if published is not None:
                # Cross-checked against the copy keyed by PRODUCT CODE -- deliberately not against
                # `bundled`, which on a contradicted code came from the family instead and therefore
                # carries the appliance's own uPlusId. Comparing those could only ever agree, and
                # catching a wrong identifier is the entire purpose of the comparison.
                self._note_rule_agreement(
                    rules_for_product(data.get(CONF_PRODUCT_CODE)), published
                )
                return _fill_gaps(published, bundled)
        # only a product code the entry actually stores will do. `self.product_code` falls back to
        # a built-in default, and a default is indistinguishable from a real code -- handing this
        # device another model's rules would make the wrong entities unavailable and name the wrong
        # faults, which is worse than having none at all. Nor one the appliance contradicts: this
        # fetch is matched on the code, so it would answer confidently about a different model, and
        # what comes back is merged into the entry and kept.
        product_code = data.get(CONF_PRODUCT_CODE)
        if not product_code or _contradicted_product_code(self.config_entry) is not None:
            return None
        try:
            return await get_public_device_config(
                product_code, transport=async_cloud_transport(self.hass)
            )
        except (CloudError, OSError, RuntimeError, TimeoutError, ValueError) as err:
            _LOGGER.debug("no published model for product code %s: %s", product_code, err)
        # last resort: the rules we ship. Reached when the catalogue is unreachable -- no internet,
        # or the unit is firewalled off along with everything else on its way out -- which is the
        # configuration this integration is meant to make workable, so the rule layer should not be
        # the one part of it that needs the cloud. Same product code, so the same caveat holds; a
        # code the bundle has never heard of returns None and the stored model is left alone.
        #
        # ⚠️ Deliberately NOT the family fallback computed above. What this function returns is
        # merged into the entry and kept, and a family's *agreed* rules are only what every member
        # has in common -- in our own 23-member family, no modifier at all. Returning those would
        # persist an empty rule set over the recorded fallback that `_load_digital_model` applies on
        # every load, which is a fallback masking what it stands in for. Gap-filling a fetched copy
        # with them is a different matter, and that is what the account path above does with it.
        bundled = rules_for_product(product_code)
        if bundled is not None:
            _LOGGER.debug("using shipped rules for product code %s", product_code)
        return bundled

    def _note_rule_agreement(
        self, bundled: dict[str, Any] | None, fetched: dict[str, Any] | None
    ) -> None:
        """Cross-check the shipped rules against the ones just fetched, and record the verdict.

        Two independent descriptions of the same product, so a disagreement means one of them is
        about a different device -- and that is a failure mode this project has already shipped
        once, when a resource listing that ignores its request body handed a two-model account one
        appliance's rulebook for the other. The stored identifier is what the fetch is matched on,
        so it cannot catch the case where the *identifier itself* is wrong; the bundle can, because
        it is keyed by product code and knows which identifier that product should carry.

        Nothing is overridden on a mismatch. The fetched copy is current where the bundle is a
        snapshot, so it still wins -- but a mismatch means the entry's product code is describing a
        different appliance than its uPlusId does, which makes every rule suspect and is worth
        saying out loud rather than resolving silently.
        """
        if bundled is None or fetched is None:
            self.model_rules_agreement = None
            return
        want, got = bundled.get("uplus_id"), fetched.get("uplus_id")
        if want and got and want != got:
            self.model_rules_agreement = "identity-mismatch"
            _LOGGER.warning(
                "%s: the fetched rules are for uPlusId %s but product code %s publishes %s. The "
                "stored product code probably belongs to a different model; fault names and "
                "availability rules may be wrong. Re-add the device to correct it.",
                self.device_id, got, self.product_code, want,
            )
            return
        counts = tuple(
            len(bundled.get(k) or ()) == len(fetched.get(k) or ())
            for k in ("modifiers", "constraints", "alarms")
        )
        self.model_rules_agreement = "agree" if all(counts) else "differ"
        if not all(counts):
            # Not an error: the bundle is a snapshot and a model can be revised. Worth seeing,
            # because it is also what a stale bundle looks like.
            _LOGGER.debug(
                "%s: shipped rules differ from the published ones for %s "
                "(modifiers %d/%d, constraints %d/%d, alarms %d/%d)",
                self.device_id, self.product_code,
                len(bundled.get("modifiers") or ()), len(fetched.get("modifiers") or ()),
                len(bundled.get("constraints") or ()), len(fetched.get("constraints") or ()),
                len(bundled.get("alarms") or ()), len(fetched.get("alarms") or ()),
            )

    @property
    def needs_identity_topup(self) -> bool:
        """Whether this entry is missing -- or holds a falsified -- identity the account knows."""
        data = self.config_entry.data
        if not (data.get(CONF_REFRESH_TOKEN) and data.get(CONF_CLOUD_CLIENT_ID)):
            return False
        if _contradicted_product_code(self.config_entry) is not None:
            return True
        return not all(
            data.get(k) for k in (CONF_PRODUCT_CODE, CONF_UPLUS_ID, CONF_DEVICE_TYPE)
        )

    async def async_fresh_shadow(self) -> dict[str, str] | None:
        """The values the CLOUD currently reports for this appliance, by attribute name.

        Why this exists, and it is the whole point: the cloud holds the byte map for an appliance --
        it was told which product this is at pairing -- and publishes every declared attribute's
        decoded value **by name**. A raw report is the same information as bytes. Put the two side
        by
        side and placing an attribute stops being a search and becomes arithmetic: find the bits
        that
        already equal this known value. That works for any family, needs no capture and asks the
        owner to do nothing.

        ⚠️ **The stored model cannot serve this.** It is fetched once, when the appliance is added,
        and never refreshed, so its values drift arbitrarily far from any report printed beside them
        -- one attachment states `onOffStatus: false` while the report in the same file decodes the
        unit as running. Diagnostics dumped that frozen copy next to a live report and the pair
        could
        never be used together, which is why the link went unnoticed rather than unavailable.

        Read-only on purpose. A shadow carries **no** ``modifiers``/``alarms``/``constraints``/
        ``invisible``, so merging one into the stored model would delete this unit's feature set and
        every conditional rule with it. The values are returned to the caller and nothing is
        written.

        ``None`` when the entry has no cloud credentials or the fetch fails -- diagnostics must
        still
        be produced offline, which is exactly when they are most often asked for.
        """
        data = self.config_entry.data
        usdk_client_id = data.get(CONF_CLOUD_CLIENT_ID)
        refresh = data.get(CONF_REFRESH_TOKEN)
        if not usdk_client_id or not refresh:
            return None
        try:
            cloud = HaierCloud(
                replace(SEA_APP_CREDENTIALS, client_id=usdk_client_id),
                data.get(CONF_ACCESS_TOKEN) or "",
                zone_info=data.get(CONF_ZONE_INFO, "0"),
                identify=data.get(CONF_IDENTIFY),
                transport=async_cloud_transport(self.hass),
            )
            async with asyncio.timeout(_SHADOW_REFRESH_TIMEOUT):
                async with key_service_lock(self.hass):
                    cloud.access_token = (await cloud.refresh_token(refresh)).access_token
                model = await cloud.get_digital_model(self.device_id)
        except (CloudError, KeyError, OSError, RuntimeError, TimeoutError, ValueError) as err:
            _LOGGER.debug("no fresh shadow for %s: %s", self.device_id, err)
            return None
        return {
            str(attr["name"]): str(attr["value"])
            for attr in (model or {}).get("attributes") or []
            if isinstance(attr, dict) and attr.get("name") and attr.get("value") is not None
        }

    async def async_topup_identity(self) -> bool:
        """Fill in identity the device list has always carried but this entry never kept.

        Not a correctness fix -- the paths where a wrong code would do damage already refuse to use
        a defaulted one. The profile comes from the device's own model whenever there is one, the
        rules lookup takes only a code the entry actually stores, and diagnostics says outright when
        the code is a fallback. What a missing code does cost is quieter: nothing can be looked up
        by it, so the sections the shipped copy would have completed stay empty, and a report names
        a model the unit may not be.

        Nobody is asked to do anything about it. The account is already signed in and its device
        list has always carried this, so an entry added before it was kept can simply be told.
        Runs once per start, only where something is actually missing, and never overwrites a value
        the entry already holds -- what is stored may have come from a source this one cannot see.

        One exception, and it is not a preference: a product code the appliance itself contradicts
        has been *falsified*, not merely bettered. Until v0.34 onboarding pre-filled this project's
        own code, so an appliance that never declared one was recorded as hardware it is not -- and
        that stored answer cannot be corrected by the source it came from, since there was none. The
        account's device list is where the real one has always been, so take it; a wrong identifier
        otherwise survives every restart and can only be cleared by deleting the appliance and
        adding it again.
        """
        data = self.config_entry.data
        usdk_client_id = data.get(CONF_CLOUD_CLIENT_ID)
        if not usdk_client_id:
            return False
        try:
            cloud = HaierCloud(
                replace(SEA_APP_CREDENTIALS, client_id=usdk_client_id),
                data.get(CONF_ACCESS_TOKEN) or "",
                zone_info=data.get(CONF_ZONE_INFO, "0"),
                identify=data.get(CONF_IDENTIFY),
                transport=async_cloud_transport(self.hass),
            )
            async with key_service_lock(self.hass):
                cloud.access_token = (
                    await cloud.refresh_token(data[CONF_REFRESH_TOKEN])
                ).access_token
            device = next(
                (d for d in await cloud.list_devices_v2()
                 if d.device_id.upper() == self.device_id.upper()), None
            )
        except (CloudError, KeyError, OSError, RuntimeError, TimeoutError, ValueError) as err:
            _LOGGER.debug("could not top up identity for %s: %s", self.device_id, err)
            return False
        if device is None:
            return False
        # A code the appliance has disowned counts as absent, whatever is stored (see above) -- but
        # only if the list is answering about the same appliance. The check that condemned the
        # stored code was "your code publishes a different uPlusId than this appliance reports", so
        # a reply that disagrees about the uPlusId as well is not a correction, it is a second
        # candidate. In that case leave everything alone and let the warning stand.
        stale = (
            {CONF_PRODUCT_CODE}
            if _contradicted_product_code(self.config_entry) is not None
            and (device.uplus_id or "").upper() == (data.get(CONF_UPLUS_ID) or "").upper()
            else set()
        )
        learned = {
            key: value
            for key, value in (
                (CONF_PRODUCT_CODE, device.prod_no),
                (CONF_UPLUS_ID, device.uplus_id),
                (CONF_DEVICE_TYPE, device.device_type),
            )
            if value and (key in stale or not data.get(key)) and value != data.get(key)
        }
        if not learned:
            return False
        _LOGGER.info(
            "learned %s for %s from the account's device list",
            ", ".join(sorted(learned)), self.device_id,
        )
        self.hass.config_entries.async_update_entry(
            self.config_entry, data={**data, **learned}
        )
        # Also apply it in memory. Writing to `entry.data` deliberately does not reload -- the
        # coordinator writes there routinely and reloading on its own changes would drop every
        # entity each time -- so without this the values just written would not be visible until
        # the next restart, and diagnostics would report them missing while the entry held them.
        # Whatever is *derived* from them still settles on that restart; this keeps the report
        # honest in the meantime.
        self.product_code = learned.get(CONF_PRODUCT_CODE, self.product_code)
        self.uplus_id = learned.get(CONF_UPLUS_ID, self.uplus_id)
        self.device_type = learned.get(CONF_DEVICE_TYPE, self.device_type)
        return True

    async def _async_account_published_model(self) -> dict[str, Any] | None:
        """The published model via the signed-in account's resource service, or ``None``."""
        data = self.config_entry.data
        usdk_client_id = data.get(CONF_CLOUD_CLIENT_ID)
        if not usdk_client_id:
            return None
        try:
            cloud = HaierCloud(
                replace(SEA_APP_CREDENTIALS, client_id=usdk_client_id),
                data.get(CONF_ACCESS_TOKEN) or "",
                zone_info=data.get(CONF_ZONE_INFO, "0"),
                identify=data.get(CONF_IDENTIFY),
                transport=async_cloud_transport(self.hass),
            )
            async with key_service_lock(self.hass):
                cloud.access_token = (
                    await cloud.refresh_token(data[CONF_REFRESH_TOKEN])
                ).access_token
            device = next(
                (d for d in await cloud.list_devices_v2()
                 if d.device_id.upper() == self.device_id.upper()), None
            )
            if device is None or not (device.model and device.uplus_id):
                return None
            return await cloud.get_device_config(
                device.model, device.uplus_id,
                prod_no=device.prod_no or "", device_type=device.device_type or "",
            )
        except (CloudError, OSError, RuntimeError, TimeoutError, ValueError) as err:
            _LOGGER.debug("could not fetch the model rules for %s: %s", self.device_id, err)
            return None

    async def _async_gateway_refresh(self) -> bool:
        """Re-fetch the localKey, one appliance at a time (see :func:`key_service_lock`)."""
        async with key_service_lock(self.hass):
            return await self._async_gateway_refresh_locked()

    async def _async_gateway_refresh_locked(self) -> bool:
        """Fetch the current localKey from the cloud MQTT gateway and update it in place.

        Returns ``True`` on success (key + version updated on ``self`` and persisted to the config
        entry, so the next read cycle uses it); ``False`` if the gateway credentials aren't
        configured or any step fails — the caller then falls back to a manual reauth flow. Every
        CONNECT credential is now DERIVED (nothing stored): the clientId from the stored uSDK
        CLIENTID, the accessToken minted from the reusable refreshToken, and the MQTT
        username/password by ``haismart_extractor.gateway.derive_gateway_auth`` — so the only
        per-entry input needed is the uSDK CLIENTID + a token. (``CONF_GATEWAY_USERNAME`` /
        ``CONF_GATEWAY_PASSWORD`` are honored if present, for pinning, but no longer required.)
        """
        # Set when this attempt failed because Haier could not be REACHED rather than because it
        # refused us -- the caller retries the former next cycle instead of demanding a reauth.
        self._refresh_unreachable = False
        data = self.config_entry.data
        usdk_client_id = data.get(CONF_CLOUD_CLIENT_ID)
        if not usdk_client_id:
            return False  # gateway auto-refresh not configured for this entry
        # Optional pin: if an explicit username was stored, reuse its body so the pair is
        # reproducible; otherwise a fresh valid pair is generated per refresh.
        pinned_username = data.get(CONF_GATEWAY_USERNAME)
        username_body = (
            pinned_username[2:]
            if pinned_username and pinned_username.startswith("01") and len(pinned_username) == 10
            else None
        )

        access_token = data.get(CONF_ACCESS_TOKEN)
        refresh_token = data.get(CONF_REFRESH_TOKEN)
        refresh_unreachable = False
        # The key lives in the account's own data centre: gw-sea for India (zone 91) and for a
        # retained account (identify not "1", issue #22), gw-sgp otherwise. A refresh reply that
        # reports the flag is followed -- and kept below -- as the app follows it.
        identify = data.get(CONF_IDENTIFY)
        gateway_host = Domains.for_account(data.get(CONF_ZONE_INFO, "0"), identify).gateway
        if refresh_token:
            # mint a fresh accessToken from the durable refreshToken (accessTokens expire ~daily)
            try:
                cloud = HaierCloud(
                    replace(SEA_APP_CREDENTIALS, client_id=usdk_client_id),
                    access_token or "",
                    zone_info=data.get(CONF_ZONE_INFO, "0"),
                    identify=identify,
                    # HA's shared httpx client: building one here would block the loop (CA bundle)
                    transport=async_cloud_transport(self.hass),
                )
                refreshed = await cloud.refresh_token(refresh_token)
                access_token = refreshed.access_token
                identify = getattr(refreshed, "identify", "") or identify
                gateway_host = Domains.for_account(data.get(CONF_ZONE_INFO, "0"), identify).gateway
            except (CloudError, OSError, RuntimeError) as err:
                _LOGGER.warning("token refresh failed (%s); trying the stored access token", err)
                # Carried through the gateway attempt below: the stored token it falls back on is
                # usually a day old and expired, so the broker's refusal of THAT says nothing about
                # the account -- the refresh that would have renewed it never reached Haier.
                # A connection that never completed, or Haier's server failing (HTTP 5xx).
                refresh_unreachable = cloud_unreachable(err)
        self._refresh_unreachable = refresh_unreachable
        if not access_token:
            return False

        creds = GatewayCreds.derive(
            usdk_client_id=usdk_client_id,
            access_token=access_token,
            username_body=username_body,
            host=gateway_host,
        )
        try:
            local_key = await self.hass.async_add_executor_job(
                partial(get_localkey_via_gateway, creds, self.device_id, timeout=GATEWAY_TIMEOUT)
            )
        except (GatewayError, OSError, RuntimeError) as err:
            _LOGGER.warning("gateway localKey refresh failed for %s: %s", self.device_id, err)
            # A socket-level failure (DNS, refused, timed out) or a broker that hung up says nothing
            # about the credentials; any other GatewayError is the broker answering -- a CONNACK
            # refusal, an errNo -- or staying silent about this device, which a reauth may fix.
            self._refresh_unreachable = refresh_unreachable or isinstance(
                err, (OSError, GatewayConnectionError)
            )
            return False

        self._local_key = local_key.key
        self.localkey_version = local_key.version
        self._refresh_unreachable = False
        self._outage_since = None
        updates: dict[str, Any] = {
            CONF_LOCAL_KEY: local_key.key,
            CONF_LOCALKEY_VERSION: local_key.version,
        }
        if access_token and access_token != data.get(CONF_ACCESS_TOKEN):
            updates[CONF_ACCESS_TOKEN] = access_token
        if identify and identify != data.get(CONF_IDENTIFY):
            updates[CONF_IDENTIFY] = identify
        self.hass.config_entries.async_update_entry(
            self.config_entry, data={**data, **updates}
        )
        return True
