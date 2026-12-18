# ha-haismart

Native Home Assistant integration for Haier appliances, built on
[`haismart-hrdp`](../haismart-hrdp). No MQTT, no YAML.

**Full local control.** The integration handshakes each appliance over uSS `:56800`, decrypts its
status pushes, and both reads AND controls it locally (`iot_class: local_polling`) — via the
grSetDAC group-set on most air conditioners, and one setting at a time on the central cabinets, the
compact family and every other appliance. No cloud at runtime.

**Platforms are per entry, not global.** `PLATFORMS_BY_KIND` forwards only what the appliance
actually is, so a water heater is set up with `water_heater` and gets no thermostat, a washer-dryer
gets sensors and binary sensors (plus buttons, selects, numbers and switches once its owner turns
its controls on), and an air conditioner gets the full air-conditioner platform list. An air
conditioner keeps its hand-built entity set; every other category has its entities generated from
`haismart_hrdp.entity_spec`, each carrying the attribute's raw value as `haier_value` beside its
label — see [`docs/appliances.md`](../../docs/appliances.md).

## What it provides

- **Config Flow** (`config_flow.py`): a menu offers two onboarding paths — **login** or **manual** — plus,
  once an account is stored, **use the account already added** first in the list (the next appliance
  costs no password and no key).
  - *Login* (**email/phone + password + region**): signs in with your Haismart account directly —
    `HaierCloud.login`, the SE-Asia H5 login (hybrid AES+RSA, `zoneInfo`=region code). This is the "just
    sign in like the app" path. **Google/Facebook/Apple accounts** have no password: create a throwaway
    email/password account, **share your AC(s) to it** in the app, and sign in with that account.
  - After sign-in the flow **lists your devices to pick from**, and for the picked AC it **fetches the
    `localKey` from the cloud gateway** (all CONNECT creds derived) — no key to paste — and **resolves the
    AC's LAN IP from HA's DHCP/ARP data** (`aiodiscover`), so typically nothing is entered at all. It asks
    for the IP only if HA hasn't seen the AC yet, and if the gateway fetch fails it offers a retry or
    the manual form, showing what the fetch returned. (Same "cloud fetches the key" model as
    LocalTuya's cloud-assisted onboarding.)
  - *Manual*: the fully offline path (no account). Haier appliances found on the network are listed;
    pick one and paste its `localKey`. The device ID is read from the unit and is typed only when it
    does not answer. A follow-up step asks which model it is, from a shortlist (skippable).
  - Every path validates by a **live uSS read** (handshake proves reachability, biz-data MD5 proves the key
    decrypts). **Discovery is by DHCP**: the deviceId **is** the AC's MAC, so a `dhcp`
    manifest matcher + `async_step_dhcp` surface each AC as a discovered device (host + device ID prefilled).
    (These units do **not** announce `_cae._udp` mDNS — so zeroconf discovery is
    kept only as a dormant future-proof.) The AC's `localKey` **version** is stored so the coordinator detects
    rotation and re-fetches the fresh key automatically. Unique-ID = MAC.
  - **"What kind of appliance is this?"** is asked only when the appliance identified itself and
    nothing recognised it (`haismart_hrdp.appliance.asks_owner`): laundry, not an air conditioner, or
    decide from its reports. A class the catalogue names is never re-typed by the answer.
  - The **options flow** sets the poll interval, that answer where it can still decide, and whether
    controls are offered (off by default): on a laundry appliance whose class has a layout
    (`haismart_hrdp.laundry.LAYOUTS` — `0501`, `0504`), and on any other appliance whose class Haier
    names and is not a heat source (`haismart_hrdp.appliance.controls_can_be_offered`). A gas hob, an
    oven or a sterilising cabinet is never offered controls. In that second tier no attribute that
    lights, heats or cooks (`heats_or_ignites`) or is upkeep — firmware, credentials, pairing, the
    clock (`housekeeping`) — becomes one; laundry's own options sit on its gated list instead.
- **Polling coordinator** (`coordinator.py`): one `DataUpdateCoordinator` per AC. Each refresh is one
  short-lived uSS session (`async_read_status`); control ops (`async_send_control`) are seeded from the
  latest status so a group-set preserves every unchanged attribute. A rotation is caught in the same
  read cycle when the handshake reports a key version other than the stored one; failing that,
  consecutive empty cycles trigger a key-free version probe. Either way the coordinator
  **auto-refreshes the localKey from the cloud MQTT gateway** (`_async_gateway_refresh` — mints a
  fresh token, derives the gateway clientId, fetches via
  `haismart_extractor.gateway.get_localkey_via_gateway`, updates the key in place) and retries. If
  Haier cannot be reached or answers with a server error (`haismart_extractor.cloud_unreachable`:
  a connection failure, an HTTP 5xx, or a 408/429), later polls retry quietly for up to `ROTATION_OUTAGE_GRACE` (30 min; the
  clock is kept per entry, so it runs out across setup retries). With no account, a refusal, or an
  outage past that, it raises `ConfigEntryAuthFailed` (→ reauth) **and a repair** that says which
  case it is.
- **Profile-based entities**, generated from the model's `AttributeProfile` (not hardcoded per model):
  - `climate` — target temperature, HVAC mode (off / auto / cool / dry / fan-only, plus **heat** where
    the unit reports it can), fan speed, swing on both axes, **presets** (eco / sleep / boost), on/off.
    A setting the unit's own model says it discards in the current state stays readable and refuses
    the command with the reason; the climate card hides the setpoint, fan and each swing axis while
    its field is locked, and lists only the presets the unit will act on. Reports what the unit is *doing* (`hvac_action`) from the
    compressor flag.
  - `switch` — **strong** (rapid), **quiet** (mute), **health**, **sleep**, **lamp** (front display),
    plus every other function the vendor's own control panel renders a switch for and this unit
    declares (fresh air, electric heating, ambient light, energy saving, mould prevention, dry-out,
    heatstroke prevention). Offered the way the app offers them — declaration, not a capture apiece.
  - `select` — **eco** (off / level 1..3), **up-down** / **left-right vane**, each offering the stops
    that unit's model publishes on the families that pack a vane as a position rather than a flag,
    the panel's multi-state controls (presence-based airflow), the display's **temperature unit** and
    the four-way cassette **louvres**, where a unit declares them.
  - `sensor` — indoor + outdoor temperature, and **who last changed it** (handset / panel / network).
  - `sensor` — **Energy** (kWh), on the units that keep a running total themselves. Most carry the
    register and never populate it; there it reads *unknown* rather than a permanent zero.
  - `sensor` ×5 + `binary_sensor` ×2 (diagnostic) — running **power**, compressor **current** and
    **frequency**, **coil** and **discharge** temperatures, and whether the **compressor** / indoor
    **fan** are running. From a second frame that only some units answer; absent on the rest.
  - `binary_sensor` — **Self-clean** (is a cycle running) and **Fault**, whose attributes name the
    active faults with the service code the unit displays. A `button` starts a self-clean cycle where
    the unit has one (a one-shot trigger, so a button rather than a switch), and a **Last self-clean**
    timestamp records when the last cycle finished.
  - `sensor` / `binary_sensor` (diagnostic) — the air-quality suite (indoor and outdoor **PM2.5**,
    **CO₂**, **formaldehyde**, a **VOC** index, indoor **humidity**) on units that carry the probes,
    and the read-only statuses a unit reports but the vendor's panel offers no control for: the
    **filter-change reminder**, the purifier's **hour meter**, the **air-quality** and **PM2.5**
    ratings, what the **presence sensor** sees, the **control-panel lock**, the purification
    functions and the remaining optional features. Membership comes from the device's own model,
    position from the published map; an attribute the model marks as hardware the unit lacks gets no
    entity at all, and a probe reading nothing reads *unknown* rather than a fabricated zero.
  - `sensor` — **Model ID** (diagnostic): the `uPlusId` that selects the report layout. Enabled by
    default: it is a model identifier, not a secret. The state is shortened
    (the identifier is 64 characters and overflows an entity row; HA has no string equivalent of
    `suggested_display_precision`), with the exact value on the `uplus_id` attribute.
  - `binary_sensor` — **Cloud connection**: whether the AC itself can still reach Haier, asked over a
    key-free local query (UDP `:7083`) that never contacts Haier. Verifies a firewall block; reads
    *unknown*, never a fabricated "disconnected", on a unit that doesn't answer it.
  - The **localKey is never an entity** (an entity's state is visible to every user and kept by the
    recorder). **Reconfigure → Show the local key** shows it to an administrator with everything the
    **manual** onboarding path needs (host + deviceId + version + `uPlusId`), changing nothing; it is
    current across key rotation, since the coordinator writes a fetched key into the entry. A
    `<deviceId>_local_key` sensor left in the entity registry is removed at setup and its recorded
    states purged (`sensor._async_retire_local_key_sensor`).
- **Finds a unit that moved**: these modules change address on DHCP, which otherwise looks exactly like
  an AC that died. After a failed read the coordinator looks the unit up by its deviceId (= MAC) via
  ARP/DHCP, falling back to a `:7083` broadcast, and updates the entry to follow it — normally within
  the same poll, so nothing goes unavailable.
- **Learns its own model ID**: the `uPlusId` that selects the report layout is read from the device, so
  a fully offline (manual) install decodes exactly as accurately as a cloud-onboarded one.
- **Write safety** (two gates): every field/value is gated by the library's confirmed encoder (it
  raises rather than send anything not in its allowlist), **and** the coordinator
  validates every change against the device's pulled **digital model** (`validate_write` — writable + temp
  range + allowed enums) before encoding. No path sends a guessed or out-of-spec frame. A laundry
  command is additionally refused before anything is sent unless a fresh read shows that drum's
  remote-control flag on and the child lock off, and power-off waits until both drums are idle by
  their cycle phase (`_async_check_laundry_write`); a refusal names its reason from Haier's laundry
  refusal table where the unit publishes none of its own.
- **Repairs** (`homeassistant.helpers.issue_registry`): a warning before a rotation, on an entry with no
  account whose unit is still online; a manual re-key notice when there is no account; a re-fetch
  failure when the stored account's fetch failed; and one for an unrecognised report layout. The key
  repairs clear once a gateway refresh or a reauth restores a working key.
- **Diagnostics** (`diagnostics.py`): redacted snapshot — keeps the decrypted status bytes for offset
  debugging, every LAN frame kind seen, the uSS message trace, the raw feature codes and a summary of
  the control channel — including the last ten commands, each with the exact frame sent and every
  reply frame; redacts the key, the device ID, the LAN address (the entry's host and the one
  the unit reports; `host_matches` is kept), the tokens, the cloud client ID and the gateway
  credentials. The stored digital model is kept, with any per-device identifier inside it redacted.
  The finished file is then masked by value (`mask_device_id`): any text in a frame's envelope
  header (bytes 4-71, where some modules carry the device ID or an id of their own), and the device
  ID in any case or as raw bytes anywhere else, become `X` at their own length, so every offset in a
  kept frame still holds.

## Install

The integration lives at `custom_components/haismart/` in this package and requires `haismart-hrdp`
and `haismart-extractor` (declared in `manifest.json` `requirements` — the extractor provides the cloud
login/token refresh + gateway localKey fetch). Neither is on PyPI yet, so they must be installed into
HA's Python env (HA can't auto-fetch them).

**One command:** from a repo checkout, [`scripts/install-dev.sh`](../../scripts/install-dev.sh) pip-installs
both libs into HA's env and copies the component — full guide + per-install-type notes in
[`INSTALL.md`](../../INSTALL.md):

```bash
scripts/install-dev.sh --config ~/.homeassistant --python /srv/homeassistant/bin/python
```

**Manual:** copy `custom_components/haismart/` into `config/custom_components/`, `pip install` **both**
`haismart-hrdp` and `haismart-extractor` into HA's Python env, restart HA, then add **Haismart (Haier
local)** from the UI.

**Marketplace / HACS:** the repository is in the HACS default catalog — search for **Haismart** in the
Marketplace (Home Assistant 2026.11 and later) or in HACS (earlier releases). Both install the
integration from the *repository root* (root-level `custom_components/` + `hacs.json`). This package
is the source of truth; the repo root carries a generated, ready-to-install copy with the helper
libraries vendored inside it (produced by [`scripts/build-hacs.sh`](../../scripts/build-hacs.sh) —
re-run it after changing anything here). Or use the manual copy above.

## Develop / test

```bash
pip install homeassistant pytest-homeassistant                   # Home Assistant 2026.11+
pip install homeassistant pytest-homeassistant-custom-component  # earlier cores
python -m pytest -q     # without either, no test runs: every one needs Home Assistant
```

Installing the HA plugin into the shared `.venv` also pulls in `pytest-socket`, which disables
sockets globally; the `haismart-hrdp` conftest re-enables loopback so all three suites still run in
one venv.
