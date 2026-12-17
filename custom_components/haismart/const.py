"""Constants for the Haismart local integration."""
from __future__ import annotations

from .vendor.haismart_hrdp.appliance import ApplianceKind
from homeassistant import config_entries
from homeassistant.const import Platform

DOMAIN = "haismart"

#: Whether this core's options flow reloads the entry itself when the options change (2025.8+).
#: Where it does, the entry registers no update listener. Home Assistant logs a report whenever a
#: config flow schedules its own reload of an entry that has a listener -- a discovery that moves
#: the host, a reauth, a reconfigure -- and marks it to stop working in 2026.12; the
#: subentry-reconfigure path already raises. The report is about the listener being there, not
#: about a second reload: ours reloads only when the options change, and those flows change the
#: data. Older cores have no self-reloading options flow, and a listener is how the options take
#: effect there; none of them has the raise either (it arrived in 2025.9).
OPTIONS_FLOW_RELOADS = hasattr(config_entries, "OptionsFlowWithReload")

# Every platform this integration has. Kept as the AIR CONDITIONER set below rather than used
# directly: forwarding CLIMATE for every entry is what put an AC thermostat -- cool / dry /
# fan_only, clamped 16-30 C -- on a heat-pump water heater whose real range is 35-75 (issue #13).
PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CLIMATE,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.SELECT,
]

# What each kind of appliance gets. The shared platforms (sensor, binary_sensor, switch, select,
# button) are model-driven already and carry whatever a device declares; the HERO platform is the
# one that differs, and getting it wrong is what a user sees first.
PLATFORMS_BY_KIND: dict[ApplianceKind, list[Platform]] = {
    ApplianceKind.AIR_CONDITIONER: PLATFORMS,
    ApplianceKind.WATER_HEATER: [
        Platform.BINARY_SENSOR,
        Platform.BUTTON,
        Platform.NUMBER,
        Platform.SENSOR,
        Platform.SWITCH,
        Platform.SELECT,
        Platform.WATER_HEATER,
    ],
    # Read-only on purpose: a washer's state is worth having in Home Assistant, but no 5Dxx write
    # has been confirmed on any laundry class, and starting or pausing a drum full of water from a
    # dashboard is the wrong place to find out. No climate either -- see `platforms_for`.
    ApplianceKind.LAUNDRY: [
        Platform.BINARY_SENSOR,
        Platform.SENSOR,
    ],
}

# What a laundry appliance adds when its owner turns its controls on: start / pause / cancel per
# drum (button) and the settings its class publishes as individually writable.
LAUNDRY_CONTROL_PLATFORMS: list[Platform] = [
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SWITCH,
]

# Attributes a HERO platform already owns, so the generic layer does not build a second control
# for the same setting beside it. A water heater's setpoint belongs to its `water_heater` entity.
HERO_ATTRIBUTES: dict[ApplianceKind, frozenset[str]] = {
    ApplianceKind.WATER_HEATER: frozenset(
        {"currentTemperature", "targetTemperature", "onOffStatus", "runningMode"}
    ),
}

# What a device we cannot identify gets. ⚠️ It is the full set MINUS climate, and the caller adds
# climate back when the device actually decodes as an air conditioner -- see `platforms_for`. An
# unidentified appliance still gets every model-driven platform, so nothing is lost by not knowing
# what it is; what is withheld is the one entity that would be a confident lie.
PLATFORMS_UNIDENTIFIED: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.SELECT,
]


def platforms_for(kind: ApplianceKind, *, decodes_as_air_conditioner: bool) -> list[Platform]:
    """The platforms to forward for one entry.

    ``decodes_as_air_conditioner`` is the no-regression clause and it matters more than it looks.
    A device of a class this integration has never catalogued resolves to ``OTHER``, and some of
    those are working air conditioners today -- a family added to the wire maps by capture without
    its class ever being named here. Withholding climate from them on the strength of "we have no
    row for this class" would break installs to fix a classification. So the rule is: an unknown
    device keeps its thermostat only while its report really decodes as one, and a device we have
    positively identified as something else never gets one at all.
    """
    if kind in PLATFORMS_BY_KIND:
        return list(PLATFORMS_BY_KIND[kind])
    platforms = list(PLATFORMS_UNIDENTIFIED)
    if decodes_as_air_conditioner:
        platforms.append(Platform.CLIMATE)
    return platforms

CONF_HOST = "host"
CONF_DEVICE_ID = "device_id"
CONF_LOCAL_KEY = "local_key"
CONF_NAME = "name"
# Cloud credential provisioned by the email/password Login onboarding path (the durable, reusable
# refreshToken + the account access token + per-install clientId + region). The coordinator uses
# these to auto-refresh a rotated localKey from the cloud gateway; the localKey itself stays local.
CONF_REFRESH_TOKEN = "refresh_token"
CONF_ACCESS_TOKEN = "access_token"
CONF_CLOUD_CLIENT_ID = "cloud_client_id"  # per-install uSDK CLIENTID (32-hex), the token's terminal
CONF_ZONE_INFO = "zone_info"
# The account's data-centre flag from its sign-in (and refresh) reply, `tokenInfo.identify`: "1" is
# an ordinary account, routed by its zone; any other value is a retained account the India centre
# holds whatever its zone (haismart_extractor.cloud.Domains.for_account). Absent on entries stored
# before it was kept -- the zone decides for those, which is where their appliances were found.
CONF_IDENTIFY = "identify"
# Optional MQTT-gateway CONNECT credentials. No longer required: the coordinator derives every
# gateway credential (`_async_gateway_refresh` + `haismart_extractor.gateway.derive_gateway_auth`) —
# clientId from CONF_CLOUD_CLIENT_ID, token from CONF_REFRESH_TOKEN, and the username/password from
# the derivation formula. These stay only to optionally PIN a username body; leave them blank.
CONF_GATEWAY_USERNAME = "gateway_username"
CONF_GATEWAY_PASSWORD = "gateway_password"
# The device's digital model (JSON string), fetched from the cloud during discovery. When present
# the coordinator self-builds the AttributeProfile from it (correct for ANY model); else it falls
# back to the hardcoded profile_for(product_code).
CONF_DIGITAL_MODEL = "digital_model"
# Cloud product_code/pid (e.g. AAC1UKZ01) — selects the AttributeProfile for status decode.
CONF_PRODUCT_CODE = "product_code"
# The device's uPlusId (cloud device-list `wifiType`) — the app's own key for a device's wire model.
# product_code is NOT a safe wire-model key (different AC families share one, e.g. AAC1UKZ01 covers
# both the 127-byte classic and the 117-byte compact-12 layout), so the decoder prefers this when
# known. Stored by the cloud onboarding paths; absent for manual onboarding (report length is the
# fallback key there).
CONF_UPLUS_ID = "uplus_id"
# The device's own deviceType from the cloud device list (e.g. "0201203a"): two class digits, a
# separator, then the variant. It is NOT a layout key — siblings that share a class can carry
# different attribute sets — but it names the exact variant, which the uPlusId only half answers
# (a class can be derived from the uPlusId, the variant cannot). Kept for diagnostics, so a report
# from unfamiliar hardware identifies itself precisely instead of by a derived class.
CONF_DEVICE_TYPE = "device_type"
# The cloud device list's `appTypeName` -- Haier's own category for the product ("Wall Mounted",
# "Electric Water Heater", "Pump"). A fallback for deciding what an appliance IS when its uPlusId
# class field is one we have no row for; never overrides the class field, which is what the
# appliance announces for itself. Absent for a device added without an account.
CONF_APP_TYPE = "app_type"
# The owner's answer to "what is this appliance?", asked only when neither the class field nor the
# cloud's label identifies it (`haismart_hrdp.appliance.asks_owner`). An OPTION, so it can be
# changed later; it never overrides a class the catalogue identifies.
CONF_APPLIANCE_KIND = "appliance_kind"
KIND_AUTO = "auto"  # decide from the reports, as an unidentified device always has
KIND_LAUNDRY = "laundry"  # a washer, dryer or washer-dryer: read-only sensors, every status frame
KIND_NOT_AIR_CONDITIONER = "not_air_conditioner"  # never a thermostat or the AC entity set
APPLIANCE_KIND_CHOICES = (KIND_AUTO, KIND_LAUNDRY, KIND_NOT_AIR_CONDITIONER)
# Control of a laundry appliance: off unless the owner turns it on in the entry's options. Every
# command is still gated on the drum's own panel-set remote-control flag (`haismart_hrdp.laundry`).
CONF_LAUNDRY_CONTROLS = "laundry_controls"
# Control of an appliance that is not an air conditioner, a water heater or laundry: off unless the
# owner turns it on, offered only for a class Haier names that is not a heat source, and never for
# an attribute that lights, heats or cooks (`haismart_hrdp.appliance.controls_can_be_offered`).
CONF_APPLIANCE_CONTROLS = "appliance_controls"
# Haier's byte map for this device's class, fetched once when the shipped bundle does not carry it
# and cached here so the appliance decodes offline afterwards. Stored as the same PROJECTION the
# bundle holds -- positions only -- not the quarter-megabyte configFile.
CONF_DEVICE_MAP = "device_map"
# Human-readable identity from the cloud device list's `extendedInfo` (prodNo/model/brand). Shown on
# the HA device page instead of the raw product code.
CONF_MODEL_NAME = "model_name"
CONF_BRAND = "brand"
# The AC's localKey version at config time (HELLO_RESP payload). The key rotates server-side;
# a version mismatch on a later probe means the cached key is stale -> reauth.
CONF_LOCALKEY_VERSION = "localkey_version"

# UDISCOVERY (UDP :7083) — the key-free query that reports whether the AC can reach Haier's cloud.
# Polled on its own slow cadence inside the read cycle: the flag moves on a ~4-minute timescale (an
# MQTT keepalive has to expire before a cut shows up), so polling it every status read would be pure
# waste. Give up on a unit that stays silent while demonstrably reachable — older modules may not
# implement it, and there is no point querying those forever.
UDISCOVERY_INTERVAL = 60.0   # seconds between cloud-state queries
UDISCOVERY_TIMEOUT = 2.0     # per-query socket timeout (a healthy unit answers in <50 ms)
UDISCOVERY_MISSES = 3        # consecutive silent queries (while reachable) before we back off
# ...and how long we then leave it before trying again. Not "never": three lost datagrams in a
# row is a thing a busy access point does, and a module can gain the capability in a firmware
# update — while giving up for good costs the cloud-connection sensor, the firmware version and
# the cloud-free uPlusId learning for the rest of the run. Hourly is cheap enough to be free.
UDISCOVERY_RETIRE_INTERVAL = 3600.0
# Rediscovery after a failed read: these units move on DHCP, and a moved unit is indistinguishable
# from a dead one until you go looking for it. Cooled down so a genuinely offline AC (powered off,
# off the network) doesn't trigger a network sweep on every poll.
REDISCOVER_COOLDOWN = 300.0  # seconds between attempts
# The extended report (running power / compressor figures) only arrives in a READ cycle, so a cycle
# that does not carry one — every control op, plus the occasional dropped reply — would otherwise
# blank all of that telemetry. The last reading stands in for up to this long instead; these are
# slow-moving measurements, so a value from seconds ago beats a gap, while a unit that has genuinely
# stopped reporting still ends up honestly unknown rather than frozen on an old number.
TELEMETRY_MAX_AGE = 120.0    # seconds a previous extended reading may stand in for a missing one
# A laundry drum's big-data report (7D01 dryer, 7D02 washer) is not answered on every poll: it is
# the appliance's own push, so it may be minutes between them. Held this long before that drum's
# big-data fields read unknown. ⚠️ Provisional: no capture yet shows how often the 0504 sends one.
BIGDATA_MAX_AGE = 900.0
# How old a drum's own status report may be when a laundry command is gated on it. The gate reads
# once first, so a working connection gives a report a few seconds old; this only fails it closed.
LAUNDRY_GATE_MAX_AGE = 60.0
CONTROL_LOG_SIZE = 10      # commands kept, with their frames, for diagnostics
# The outdoor probe sits in the OUTDOOR unit, which is dormant while the AC is off -- so the indoor
# board keeps reporting the last value it took rather than a current one. Documented behaviour of
# this protocol ("remains unchanged, reflecting the last measured value"), and confirmed on
# hardware: on a unit left off, the indoor reading kept moving while the outdoor one stood still.
#
# That reading is published as a MEASUREMENT, so a unit switched off overnight writes a value that
# was true at dusk into eight hours of long-term statistics and skews the daily minimum -- the same
# reasoning that makes an absent probe read absent rather than a confident -64 C. Past this age it
# reads unknown instead, exactly as stale telemetry does.
#
# Generous, because a recently-parked reading is still broadly true and short off-periods are the
# common case; it is the overnight one that invents history. Not a decode check: the value is
# correctly decoded and knowably unrefreshed, which is why it is bounded by age rather than by a
# plausibility band: a band on a confirmed field cannot prevent a decode error, only hide one.
OUTDOOR_TEMP_MAX_AGE = 1800.0  # seconds an outdoor reading may stand while the unit is off
# Consecutive cycles that carry status but no extended report before we conclude the unit does not
# answer that query and stop appending it. More than one, because a single reply can simply be
# dropped and the conclusion is expensive: it removes the power, current, frequency, coil,
# discharge, compressor and fan entities for the rest of the run. Same reasoning as
# UDISCOVERY_MISSES.
EXTENDED_MISSES = 3
# The readings an appliance has told us it does not produce, remembered on the entry so its
# entities are not created again on the next restart.
#
# An entity that will read `unknown` for the life of the installation is worse than no entity: it
# takes a row on the dashboard, it appears in every entity picker, and someone building an
# automation cannot tell it apart from a sensor that is merely waiting for its first value. So once
# an appliance has DECLINED a reading -- not "has not sent one yet", but declined -- the entities
# for it are removed and not offered again.
#
# ⚠️ The bar is a refusal, never an absence. Entities are still created unconditionally at setup
# and still stand at `unknown` while the answer is unknown, because gating creation on the first
# poll is how a sensor that was briefly missing came to never appear at all. What is new is only
# the end of the story: when the appliance has answered the question, the ones it answered "no" to
# go away.
CONF_ABSENT_READINGS = "absent_readings"
#: Controls whose single-parameter id the appliance did not honour. The id for these is derived
#: rather than observed, so it is offered once and settled by the appliance itself: write it, read
#: the attribute back, and record it here if it did not take. Recorded on the entry because the
#: answer is a fact about this appliance's firmware and does not change between restarts.
CONF_UNUSABLE_PARAMS = "unusable_params"
#: Whether this unit has reported that it is in heat mode. Without the device's own model, it is
#: the evidence Heat is offered on: the report's heat-capability bit only ever rules Heat OUT (a
#: cooling-only unit sets it; a clear bit is also what a report reads where nothing writes it, and
#: a cooling-only product reads it clear), and compact-12 and japan-wall carry no bit at all --
#: compact-12 being a mixed family (of its catalogued products with a model, 273 heat and 209 do
#: not). A unit reporting heat mode can heat. Recorded on the entry because it is a fact about the
#: hardware: Heat stays offered after the unit moves to another mode and after a restart, which is
#: what makes it selectable again from here. Cleared only by re-adding the appliance.
CONF_HEAT_SEEN = "heat_seen"
# The state keys carried by the extended-status report, i.e. everything that goes when an appliance
# answers none of the published forms of that query. Named here rather than in either platform
# because both a sensor and a binary sensor read from this same frame, and a list that lived in one
# of them would be half the answer.
EXTENDED_READING_KEYS: tuple[str, ...] = (
    "power_w",
    "compressor_current_a",
    "compressor_frequency_hz",
    "coil_temperature",
    "discharge_temperature",
    "compressor_running",
    "fan_running",
)
# A failed read cycle takes every entity of a unit to `unavailable` at once, and on a site with
# rough Wi-Fi that reads as an integration erroring constantly rather than as a dropped packet
# (issue #6: an AC and an unrelated Tuya device going quiet in the same windows). One miss is not
# news -- these modules hold a single session, drop it after ~17 s regardless, and a lost reply is
# ordinary -- so the previous reading stands in for a few cycles, the way a missing telemetry frame
# already does, before the unit is declared unavailable.
#
# Bounded twice, because either bound alone fails on some poll interval: a count keeps a fast poll
# from holding a stale reading for many minutes, and a clock keeps a slow one from doing the same in
# two cycles. Whichever comes first ends the hold, and it ends immediately on a successful read.
STATUS_MISSES_HELD = 2       # consecutive failed cycles the last reading may stand in for
STATUS_HOLD_MAX_AGE = 180.0  # ...and the longest it may stand in for, in seconds

# A localKey rotation whose re-fetch keeps failing for NETWORK reasons is retried quietly (a
# reauth would ask someone to sign in again because their internet blinked) -- but only for this
# long. A key service unreachable for half an hour is a DNS/firewall block the owner can fix, or a
# broker refusing by hanging up (MQTT 3.1.1 allows it); both need the repair and reauth after all.
ROTATION_OUTAGE_GRACE = 1800.0  # seconds

CONF_SCAN_INTERVAL = "scan_interval"
DEFAULT_SCAN_INTERVAL = 30  # seconds between read cycles (each is handshake+collect+close)
MIN_SCAN_INTERVAL = 10
DEFAULT_PRODUCT_CODE = "AAC1UKZ01"
READ_TIMEOUT = 4.0  # per-connection socket timeout used by the uSS read cycle
WRITE_TIMEOUT = 5.0  # per-connection socket timeout for a control (grSetDAC) op session

MANUFACTURER = "Haier"

# Haier's `deviceType` encodes the appliance class in its FIRST BYTE, as hex (from Haier's own uSDK
# device-type enum; e.g. 0201201d -> 0x02 = split AC, 21001001 -> 0x21 = air purifier). Used to warn
# when a picked device is not an air conditioner at all.
AC_DEVICE_CLASSES: dict[str, str] = {
    "02": "split AC",
    "03": "cabinet AC",
    "0d": "commercial AC",
    "39": "window AC",
}

# Repairs: raised when the localKey rotated but the entry has no cloud credentials to self-heal, so
# the user must reauth by hand. Advises adding account creds so rotation auto-refreshes in future.
ISSUE_STALE_LOCALKEY = "stale_localkey_manual_reauth"

# How long startup will wait on the one-off identity lookup before giving up for this run. It is
# awaited rather than backgrounded because what it learns decides which rules are read moments
# later -- but a lookup that cannot reach the network learns nothing, so the entry still needs it
# next time and would pay the full HTTP timeout on every single start. Bounded well under the ten
# seconds at which Home Assistant starts warning about slow setup; the entry simply tries again on
# the next restart, and nothing else depends on it having succeeded.
IDENTITY_TOPUP_TIMEOUT = 6.0

# How long setup will wait for this device class's byte map before carrying on without it. Awaited
# rather than backgrounded because what it fetches decides which entities exist, and bounded well
# under the ten seconds at which Home Assistant warns about a slow setup: the appliance is set up
# either way and tries again on the next start.
DEVICE_MAP_TIMEOUT = 8.0

# Repairs: the key rotated and the automatic re-fetch was TRIED and failed, on an entry that does
# have account credentials. Kept apart from the no-credentials case because the advice is opposite:
# telling someone to add an account they already have reads as the integration being broken, which
# is how a recurring key problem turns into repeated deleting and re-adding.
ISSUE_KEY_REFRESH_FAILED = "key_refresh_failed"

# Repairs: raised on an entry with no account credentials whose appliance is still talking to the
# manufacturer. Such an appliance re-keys several times a day, and an entry that cannot re-fetch
# will lose its connection at the next rotation -- which presents as the integration "losing its
# configuration" on restart, since setup is abandoned when the stored key no longer decrypts.
# Raised BEFORE that happens, because both remedies (attach an account, or block the appliance from
# the internet so its key stops changing) are things to do while everything still works.
ISSUE_KEY_WILL_ROTATE = "key_will_rotate"

# Repairs: the AC's status report is a length we have no confirmed layout for. Reads fall back
# to the layout-independent fields, so the thermostat still works, but temperatures are absent
# and control is refused rather than risking a sensor byte being written back as a control word.
ISSUE_UNKNOWN_LAYOUT = "unknown_report_layout"

# The appliance-maker's registered MAC prefixes, the same set the manifest's DHCP matchers
# use. Kept here as well so the offline path can find appliances on the network by itself:
# a device ID *is* one of these MACs, so a host whose MAC starts with one of them is worth
# asking whether it is an air conditioner. A test asserts the two lists stay identical.
HAIER_OUIS: tuple[str, ...] = (
    "0007A8",
    "00258D",
    "0439CB",
    "04C9DE",
    "04E229",
    "04FA83",
    "145790",
    "18A7F1",
    "24E8CE",
    "2C37C5",
    "3412DC",
    "3429EF",
    "3C1640",
    "4448FF",
    "540853",
    "5C241F",
    "60B02B",
    "68E478",
    "94224C",
    "A08222",
    "AC8226",
    "ACB722",
    "D8E23F",
    "DC330E",
    "E8EAFA",
)
