# Open items

Each is written to be picked up cold: what it is, why it is not done, and what would settle it.
Anything genuinely settled is collapsed to a line or two at the bottom, under **Settled** — kept so
that nobody re-opens it, and pointing at where the detail now lives (a doc, the code, or the git
history).

The numbers are **identifiers, not positions** — items refer to each other by number, so an item
keeps its own when it moves between the two sections. Expect the sequence to have gaps in both.

> **One finding frames several of the items below.** Where an item says a setting "cannot be placed"
> or "needs hardware that declares it", weigh it against this: **almost every product publishes the
> ordered attribute list of its group-set command, and that order is the wire order** — word
> ascending, then bit descending within a word. So a setting's position can often be *derived* by
> anchoring on the settings the shared map already places and fitting the unknowns between them. That
> does not place everything — a list is in wire order only up to a boundary, after which later
> additions are appended out of order — but it places some things once recorded as unplaceable, and
> brackets many more. Count coverage **per family** (compact / central-air / wall-floor describe
> themselves in different formats), never against the shared map alone, or the count understates the
> other families badly.

## Open items

### 86. Several appliances on one account take turns — a newer token ends the older one (measured); not yet seen on keys that rotate together

**2026-12-26, PR #24 (@waqaskhawaja).** With several air conditioners on one account, keys that rotated
at about the same time left some entries asking for a new sign-in, with `no localKey response within
8.0s` in the log. Each of those fetched its key at the first try when reloaded on its own.

**The cause, measured 2026-12-27 on two real units sharing one account.** Minting an access token ends
the one minted before it. A request that arrives with the older token is refused with `retCode D00003`
("the token does not exist, failed token validation"). Two lookups started at the same moment after a
quiet minute lost one of the two in 3 of 3 tries. A second later, with connections already open, none was
lost in 3 of 3, and none when they ran one after the other: the first request then arrives before the
second token exists.

**What ships.** One lock per Home Assistant is held from minting a token until everything asked with it
has been answered, and, after a sign-in, until the other entries hold the new credentials. Everything
that waited for it reads the entry's credentials afterwards, and writes into what the entry holds by
then. An appliance being added gets a token minted for it, and its model and key are fetched in the same
turn; with the token from its sign-in, the model was refused if another appliance had minted one since.

**Open.**
* **Whether the replaced token is also what silences a key fetch.** The refusal above is the web
  service's. The key comes over the MQTT gateway, where the symptom was silence. A second session may
  matter there too: Haier's app keeps one gateway session per install, and hands a refreshed token to
  it, while this integration opens one per fetch under the same client ID. The lock covers both.
* **A run against units whose keys rotate together.** For key fetches the fix has been tested against a
  model of the service only: the two units above are kept offline, so their keys do not rotate.
* **Waiting counts against the short limits at startup** (6 s for a missing identity, 10 s for missing
  model rules). An entry that needs one of those while others fetch keys may have to try again at the
  next start.
* **The lock covers every account, with no limit on the wait.** While Haier's service does not answer,
  each appliance ahead in the queue can add up to about 25 seconds.

### 84. Heat on a unit with no model of its own — offered once the unit has been seen in heat mode; never on the heat-capability bit alone; confirmed on the reporter's unit

**2026-12-16, issue #23.** A 7.1 kW ducted heat pump (`Conducto Wind AD24M-LM`, module `KZW-W001`, first
paired with SmartAir2) sends the 117-byte compact-12 report. It was added with a hand-entered key while
it had no internet access, and the model number given at setup (`AD24`) resolved to no product, so no
device model was stored. It read as Heat while heating, but Heat was not among the modes it could be
given. The reporter traced it and patched it locally.

**Why.** Without the device's model, only the report could vouch for Heat, and the reports answer only
part of it.

* **compact-12 and japan-wall carry no heat-capability bit at all.** compact-12's published description
  has 42 records, and its only capability flags (有无) are boost, quiet, display and energy saving.
  japan-wall's two configurations name 124 and 126 attributes, and none is a cooling type.
* **compact-12 is mixed.** It has 509 products in the catalogue. Of the 482 that carry a model, 273
  declare heat and 209 do not, so a family-wide default would be wrong for one group or the other. All
  30 japan-wall products declare heat.
* **Where the bit exists (`acType`), it is evidence in one direction only.** A cooling-only unit sets
  it. A clear bit is also what a report reads where nothing writes the bit, and one cooling-only
  product reads it clear. That product is `AAD180E00`, an HSU-12KCROC(IN): its own model lists no heat
  mode, and both reports on record (issue #5 and a second owner's) leave the bit clear. The earlier
  reading of issue #5 as a heat pump came from the generic decode table, not from the unit's model.

**What ships.**
* **On a unit with no model, Heat is offered once the unit has reported heat mode.** This applies
  whether its report has a clear bit or no bit. The fact is recorded on the entry (`heat_seen`), so Heat
  stays on offer across mode changes and restarts. Re-adding the appliance clears it.
* **A set bit always rules Heat out**, even against a model that lists it.
* **A clear bit alone offers nothing.**
* **Only full decodes count.** A partial decode of an unrecognised report records nothing, because
  the record is permanent. A command's answer counts like a poll, since both are the unit's own report.
* **Home Assistant refuses a mode the entity is not offering,** on every version, and nothing is
  recorded where the device's own model decides. Together those keep its own command from becoming
  the evidence.

**Found beside it.**
* **Entries with no product code.** An entry that stores no product code at all (the model question
  skipped) took its mode names from the built-in profile of this project's own unit, which is
  cooling-only. It had no name for the heat code, so any heating unit on such an entry read as no mode
  at all.
* **Contradicted product codes.** The same happened where the stored code is one the appliance's own
  identifier contradicts, which is what early setups stored for appliances that declared no code. Such
  a code already did not choose the rules, and it does not choose the profile either. That includes
  an identifier the unit announces on its first poll.
* **The fix.** Both cases use the generic profile: every mode the protocol defines, for decoding, with
  Heat offered only as above. Diagnostics name the code that chose the profile, and whether its mode
  list is a capability list.

**Tested** on reports built here and on a real compact-12 report (issue #4's, with its mode word set
to heat): it decodes by its own layout, carries no capability bit, is recorded, and offers Heat. Each
guard above has a test that fails without it.

**Confirmed on the reporter's unit (2026-12-18, issue #23).** After updating, the entry recorded
`heat_seen`, Heat was offered, and Heat set from Home Assistant was accepted: the unit started heating at
23 °C. Turning it off was accepted too. Its diagnostics show both commands answered with the
appliance's own `02` reply and a matching report, no refusal, and a 117-byte report that decodes in
full by the compact-12 layout (setpoint, room temperature, mode, fan, vanes, electric heating).

**Open.**
* **A unit with no model that has never been seen in heat mode is not offered Heat.** Setting heat
  once from its own remote settles it. A setting where the owner declares the unit a heat pump would
  remove that step. The issue suggested it and it was not taken: it would be the first capability taken
  on the owner's word alone, with neither the unit nor a model behind it.
* **The same applies to a heat pump with no model on a family that carries the bit.** It is offered
  Heat once seen in heat mode, not before.
* **A stored product code that nothing contradicts keeps that product's mode list,** even when the
  unit reports a mode the list lacks. That case is an early setup that filled in a code, on an entry
  that has never learned the unit's identifier because the unit does not answer discovery.
* **The model number cannot be changed after setup.** Re-adding the appliance is the only way to give
  an entry its model. Three `AD24` compact-12 products are catalogued (`AD24MH1EAA`, `AD24MH1ERT`,
  `AD24MH2ERT`), all declaring heat. Whether this unit is one of them is not known, and nothing here
  picks one on its behalf.
* **This module sends its identifier as text.** The discovery reply's identifier field holds the
  family id as ASCII characters, where the modules seen before hold it as packed digits. Stored as the
  hex of those bytes, it reads `3030…3130` and names no class. Nothing this unit uses depends on it:
  its 117-byte report selects compact-12 by length alone, and the family id itself names no appliance
  class either. Reading the field as text where it is text is not done yet. The same reply's port
  field reads 12334, which is `0x302E`, the characters `0.`. So that field holds text too, or the
  reply is laid out differently. Nothing uses it: sessions always dial 56800, and this unit answers
  there.
* **This module does not answer the telemetry query.** Both query forms drew a refusal (`03`), so
  after three tries the compressor, power and coil readings are written off, as designed. Whether a
  ducted unit on another module carries them is not known.

### 83. Televisions — a Haier Android TV makes itself known on the LAN but answers nothing on 56800; which local channel it offers, if any, is unseen

**2026-12-15, issue #22.** A Haier Android TV on the same account as a working AC: sign-in lists it and
its key is issued, but TCP 56800 refuses, so setup stops at "Could not reach the appliance on port
56800". The owner's `ss -tln` on the TV lists 56789, 56790, 5555, 6466/6467 and 8008/8009 (TCP only).

**Those ports match the TV's Android platform, not Haier's protocol.** Another TV maker's published
port sheet for a Google TV (Coocaa, MediaTek 9216) names 56789/56790 `dialserver` (DIAL, which launches
an app on the TV from a phone), 6465–6467 the Android TV remote service and 8008/8009 Cast; 5555 is
ADB. A scan of the Haier app's native libraries and bytecode found neither 56789 nor 56790, with 56800
found as the control. A port the app builds at runtime or reads from configuration would not show to
that scan.

**What Haier's own documents say a TV is.** The Haier side of a TV is an Android app built on Haier's
device SDK. The SDK connects out to Haier's gateway and is controlled through it. Haier's guide for
Android devices lists three ways such a device joins an account. The screen-QR self-bind that its TV
guide uses is the one documented as not discoverable on the LAN ("联网后uSDK不能发现设备"), and the
SDK's whole local channel is marked optional. Where the SDK does run one, it is mDNS with CoAP (UDP)
or Haier's UWT. A UDP listener does not show in `ss -tln`. Haier's documents give no port or service
name for it; the app itself browses `_cae._udp` (below).

**But this TV does make itself known.** Before the account could list it, the TV's device id (24
characters, the MAC written twice) reached a setup flow. Unless it was typed into the manual form, that
can only have come from two places in this integration: the mDNS `_cae._udp` matcher (the service
Haier's app browses for local devices) or a UDISCOVERY reply. DHCP discovery could not have produced
it: that step builds a 12-character id from one MAC. Which of the two it was, and what the TV sent,
is not yet seen.

**What would settle it,** all read-only from the reporter's side: the `_cae._udp` mDNS record (its TXT
carries the port, `pt`, and the protocol name), the raw UDISCOVERY reply (its port and protocol-name
fields), and `ss -uln` on the TV. A CoAP or UWT channel on another port would be a new transport here,
not a fix. No channel at all means the TV is cloud-only to Haier's app as well.

**Meanwhile the TV is reachable locally without Haier.** Home Assistant's own Android TV Remote
integration uses the 6466/6467 service this TV already runs: pairing by an on-screen code, no ADB. It
covers power, volume step and mute, playback, app links and any remote key, which is every control in
Haier's published TV model except an absolute volume level.

**The reporter's outcome (2026-12-17).** The reporter connected the TV through Home Assistant's Android
Debug Bridge route instead, on the ADB port 5555 that the TV also listed, and closed the issue with the
air conditioner working. The three read-only checks above were not run. Which local channel Haier's
side of a TV offers is still unseen, and no one with a Haier TV is testing it.

### 82. Retained accounts — routed to the India centre by the sign-in reply's `identify`, whatever their region; confirmed by outcome on one retained account, the flag's value not yet seen

**2026-12-14, issue #22 (a wall-split AC, `HSU-19VRA22` / `AAC1TRE01`, in Malaysia, zone 60).** Sign-in
succeeded, the device list from `uhome-sgp` came back empty with a success code, and `gw-sgp` answered
`errNo=15` for both appliances — the same signature as issue #18, from a region item 72's rule sends to
Singapore.

**The app's rule has two inputs, not one** (`haismart-5-5-0.apk`, read from the bytecode):

* `MultiDataCenterManager.isRetainedUser()` is `AuthData.identify != "1"`. `identify` arrives in the
  sign-in reply's `tokenInfo` (the sign-in page passes `tokenInfo.identify` and `zoneInfo` to the native
  user store) and again in every token-refresh reply.
* For a retained account `changeHost` rewrites every host on the directory's `indiaApi4RetainedUsers`
  list to the India centre's host for the same role. The list names **both** centres' `uhome`, `uws`,
  `gw`, `acadvance`, `utrace`, `iot-portal`, `mp-stp` and `ai` hosts, so a Singapore host is sent to
  India too. Paths on the directory's `ignore` list (the resource and version endpoints) are not
  rewritten.
* The SDK side (`getCurrentDataCenterForUSdk`, which supplies the key gateway) returns India for a
  retained account before it looks at the zone.
* Otherwise the zone decides: the REST hosts by the region chosen in the app (`sea_country_code`), the
  SDK by the sign-in reply's `zoneInfo`. On a password sign-in those are the same value.
* Every request after sign-in carries an `identify` header with the account's value.

**What the integration does:** `Domains.for_account(zone, identify)` is India for zone 91 or for any
`identify` other than `"1"`, Singapore otherwise. `HaierCloud` reads the flag from the sign-in and
every refresh reply, moves its own hosts when the flag says so (unless they were pinned), and sends
the header. The config entry keeps the flag (`identify`), so a client rebuilt for a key rotation
starts in the right centre, and the token refresh itself goes there. A refresh reply that reports a
different flag is followed and stored. The CLI's key fetch uses the same rule.

**One deliberate difference from the app:** an absent or empty `identify` leaves the zone to decide.
The app would treat an empty value as retained (`"1".equals("")` is false). Every entry stored before
the flag was kept has none, and those appliances were found where the zone put them.

**Measured here:** on our own zone-66 account, whose two appliances are on Singapore, the refresh
reply carries `identify: "1"` and `zoneInfo: "66"`. `uhome-sgp` lists both appliances and `uhome-sea`
lists none, with and without the `identify` header. So `"1"` is the ordinary value and the header
changes nothing for an ordinary account.

**Confirmed by outcome, 2026-12-15:** after updating, issue #22's reporter reports the AC working in
Home Assistant, and sign-in and key retrieval succeeding for a second appliance on the same account.
The only routing change between the failing and the working attempts is this rule, so the account is
retained and its appliances are on the India centre. **Still
not observed:** the `identify` value such an account's reply carries — the reporter did not post it,
and nothing here depends on more than "not `"1"`".

**Also from the app, and fixed in the same change:** the sign-in page offers Apple sign-in beside
Google and Facebook (`socialLoginFn`). An Apple sign-in has no password either, so the setup text and
the "no devices" message now name all three.

**Sought and not found:** a newer copy of the data-centre directory than the one bundled
(`configFile@MultiDataCenter@1.1.1.json`). The app asks for it as a `configFile` resource, but on
`uhome-sea` `resources/v1/list` and `v1/gray/list` refuse `configFile` (`10004`, allowed
`[h5,react,apicloud,mPaaS]`), and `v1/conf/list` and `v1/gray/conf/list` want a `typeId` (`10001`).
The app's other two resource sources are mainland-China hosts. Tried with and without `localCode`,
2026-12-14. The bundled copy is what this rule reproduces; the routing logic itself is code, not data.

### 80. Controls on appliances no command has been confirmed on — off until their owner turns them on; heat sources never

**2026-11-25 (the review of the HACS default-catalog submission, hacs/default#13895).** Only one
setting on an appliance that is not an air conditioner has been seen accepted: the `2001` heat-pump
water heater's setpoint (item 63). Everything else is generated from Haier's byte map, and the
generic layer used to build a control for every field the map publishes a write id for — on a gas
hob that is each burner's ignition, on an oven a bake temperature up to 300 °C. So:

* **Air conditioners and water heaters** keep their controls.
* **Laundry** — the `0504` and now the `0501` front loader, which is laundry by its class — is
  read-only until its owner turns its controls on, and every command is gated on the machine's own
  remote-control flag, the child lock and, for power-off, an idle phase (`laundry.LAYOUTS`). All 15
  bundled `0501` maps place `remoteCtrValid`, `runningMode` and `cyclePhase` at the same 6D01 word
  and bit, with start/pause on `5D21` and cancel `returnStandby` on `5D24`; the phase table has 20,
  25 or 27 entries, and its idle phases (0, 14, 18, 19) are the same in all of them. (Haier also
  publishes seven `0501` profiles in the V2 text format, which is not carried.) A map is used only
  if it fits its layout (`LaundryLayout.fits`): every write on a drum the layout knows, with that
  drum's `0x80` bit. A twin-drum `0501` — prior art drives one — fetched on demand would not, and
  stays read-only; laying out its second drum needs its map and one of its reports.
* **Every other class** is read-only until its owner turns on *Enable controls (unconfirmed)*, which
  is offered only for a class Haier names (`appliance.controls_can_be_offered`).
* **A heat source never gets a control** — `HEAT_SOURCE_CLASSES`: the `1d01` gas hob, the `1a01` and
  `3e01` steam ovens, the `0b11`/`0b12` sterilising cabinets. In the opt-in tier no attribute whose
  name says it lights, heats or cooks is offered (`appliance.heats_or_ignites`; on the shipped
  catalogue a cooker hood's heated self-clean and cooking reminder), nor upkeep — firmware,
  credentials, pairing, the clock (`appliance.housekeeping`; the voice assistant's `otaControl`,
  `token`, `clientId`, the hoods' clock and Wi-Fi binding). Laundry's options — a wash temperature,
  a steam wash, drying — are on its own gated list, and a water heater's heating is its job. The coordinator
  also refuses, before anything is sent, any command to an appliance known not to be an air
  conditioner that is not one of its own offered writes.

**What is open:** not one command to any of these classes has been seen accepted. The first owner
who turns the controls on is the test, per class: a refusal names its reason, and diagnostics keep
the last ten commands with the frame sent and every reply. For the `0501`, settle the steps in item
76's order — the single-command start from standby has no confirmed precedent on any Haier washer.

**On the side:** the name rule is a guard, not a classification — a false match leaves a setting
read-only and that is the intended direction of error. Water heaters still get every control their
map and model publish; only the `2001` setpoint is confirmed (item 63). The gas classes
`1812`–`1817` publish power, setpoints, flows and modes, and no ignition or flame attribute — but
power on a gas water heater does enable its burner, so this is the next place to look if the
controls on heat sources are questioned again. (The review that prompted this item approved it
2026-11-26: the integration is in the HACS default catalog.)

### 79. A wall unit whose sessions often carry no status report — read from the status its big-data report carries; the read and a command confirmed on the unit

**Found 2026-11-12 (issue #21).** An HS-18VRSA05 (Haier's SE-Asia 2024 family; the issue says -05W,
its cloud record -05S; Wi-Fi module `e_20.0.2`, SDK 2.00, a voice module) opened every
session in the issue's log with two identical copies of its big-data report (`06/7d01`, 189 bytes)
and nothing else: no status report and no fault frame, so no status decoded and setup failed on
every retry. (Later sessions sometimes carry a status report as well; see below.) Its
sibling HS-24VRRA05, the same product id for the same owner, works. Every other unit seen opens a
session with its status report and fault frame. Both copies carry the envelope counter of a
report, not of an answer to our query (45 answers and 121 reports in the stored captures, no
exception), so the unit did not answer the telemetry query within the session either. Haier's
serial standard makes `4DFE` a master-slave-mode query. Whether issue #8's unit of the same family
answers it is NOT known: its files recorded no answer, but the decoder of that time read only the
141-byte report, so a 189-byte answer would have gone unseen, and those files keep no frame
ledger.

**What is done.** The family's byte map repeats the whole status report at the head of its
big-data report — all 91 attributes at the same word and bit with the same value table, 41 of its
48 words — and the reporter's frame lines up with a real 175-byte status report of the family
(issue #8's) word for word where they should agree. So when a session carries no status report,
the status is read from the one its big-data report carries (`uss.status_from_bigdata`). The rule
comes from the map, not the identifier: 32 of the 93 vendor maps that publish a big-data report
have that shape, and on the only other one with captured pairs (japan-wall) the status read this
way equals the same session's push byte for byte. A session that carries no status in either form
asks `getAllProperty` (`4D01`) in one further session, which Haier's serial standard has every
appliance answer with its full status; that answer is taken first. Diagnostics record that
session's frames under `status-query`. The report's compressor current sits at its 51.1 A ceiling
(the maximum every one of Haier's maps publishes for it) beside a real 155 W, so it is not
published and its sensor is retired; the power, which the unit measures, stays.

**Confirmed on the unit (2026-11-13, the reporter's diagnostics on v0.75.1).** Set up and polling;
every poll carried only the two big-data reports, the status was read from them, and the `4D01`
session was never needed. Haier's map decode of the report agrees with Haier's cloud, read live in
the same download, on 46 of 48 shared attributes — power, mode, setpoint, fan, both vanes,
temperatures, energy. The two that differ are the voice assistant's own settings (microphone
on/off, voice language), which no entity shows. The current sensor was retired as intended.

**A command from Home Assistant, confirmed on the unit (2026-11-13, the reporter's next two
downloads, the same Home Assistant run).** A setpoint change from 26 to 29 °C went out as the
family's five-word group set (`6001`); the five words differed from the status in the download
before it only in the setpoint byte. The unit accepted it: its
answer (`02/6d01`) and the report after it (`06/6d01`) both carry exactly the five words sent, the
last poll in the download reads 29 °C, and Haier's cloud reads 29 °C. Power, mode, fan and the vanes go out in
the same five words but were not changed in this test. The setpoint before it, 24 → 26 °C from
Haier's app, was also read correctly by the next poll in the download, so neither change showed
the big-data copy lagging.

These downloads also show the unit sending a status report (`06/6d01`) in some sessions: none in
the first nine polls of this run, three in the fourteen polls after the change from Haier's app,
none in the two polls after Home Assistant's command. Each agreed with the same session's
big-data copy on every setting the group set carries, so the push check never asked `4D01`. Two
attributes differ between the reports: in the pushed status the voice assistant's settings
(microphone, language) match Haier's cloud, while the unit's answer to the command and its
big-data report carry other values. Neither reaches an entity. What makes the unit send a status
report in one session and not in another is not known; the read takes whichever the session
carries.

**Residue:**
* Whether this module answers `4D01` over the LAN is unknown (it is answered on `e_4.3.00`); the
  read does not depend on it.
* One command has been seen on this unit, a setpoint change; the other settings in the same
  group set have not been changed on it. A command that fails at the connection is recorded in
  diagnostics too (since 2026-11-27, `recent_controls` with an `error`, the frame if one was built,
  and an empty reply); before, it left no trace and needed the error Home Assistant showed.
* Reading the status out of a big-data report is this integration's step, not Haier's app's: the
  app asks `getAllProperty` every time it connects, repeating it until it has the attributes, and
  does not read a big-data report on the local channel. The step rests on the family's own map, on
  the one other such family with captured pairs, and on ESPHome's Haier component, which reads a
  `7D01` through the same handler and offsets as a `6D01`. Neither change seen so far showed the
  big-data copy lagging; if one does, the lever is to ask `4D01` first for this unit.
* Haier's developer documents say a big-data report should not repeat the user data and goes only
  to the cloud. The family's own map repeats it in full, and these modules relay the report to LAN
  clients (the owner's two units do so on every poll). The map and the wire were followed.
* Why this module replays its big-data report where issue #8's replays the status is not known.

**What would settle it:** a temperature change made from Home Assistant, with a diagnostics download
taken after the next poll (30 s later), and whether Home Assistant showed an error.

### 76. The 0504 washer-dryer's controls — nothing yet seen accepted; settle the start first

**Found 2026-11-08** (kucau0901's fork, brought in). The twin washer + dryer reads correctly from
both of its status reports — every field against Haier's cloud, 44/44 and 111/111 — and its
controls are an opt-in: start / pause / cancel per drum and 42 options written one at a time, each
gated on that drum's panel remote-control flag, the child lock and, for power-off, both drums idle
by phase. **None of them has been seen accepted by the machine.**

**What to settle, in order:**

1. **Start from standby with the single start command** (`5DA1`/`5D21` = 1). Haier documents it
   and its app has a single-command start, but every washer start seen on the wire — another
   project's twin-drum unit, and the washing-machine board traffic in item 64 — was ONE group
   command carrying the programme and its parameters. If the single start is refused (`0001` "no
   programme selected", or nothing moves), the route is that group command: the dryer's
   `grCommonDry` (0x60/0001) mostly mirrors its own status report and can be filled from it; the
   washer's `grOnlineWash` (0x60/8006) carries forty motor and water parameters no report holds, so
   it cannot be filled from a report and stays out of reach.
2. **Pause and resume** (the same command, 2 / 1) — the likeliest to work.
3. **Cancel** — pause, then `ReturnStandby`, as Haier's app does; `ReturnStandby` is also how
   Haier's European app stops a cycle on its dryers.
4. **An option** (spin speed, temperature) on a drum in standby.

Each refusal now names its reason from Haier's laundry refusal table, and diagnostics keep the last
ten commands with the frame sent and every reply, so one owner's first attempt answers each step.

**Open on the side:** the gates read each drum's own report up to 60 s old, and on the air
conditioners the report that opens a session was found to be a replayed copy that can lag (item
75). If the laundry board's does too, a remote-control flag that lapsed at the end of a cycle could
still read on for one command; the machine enforces the flag itself, so the cost is a refusal, not
an unwanted start. Asking the board directly (`4D01`) before a command would close it, once a
laundry capture shows whether its opening report lags. The second remote flag pair (`remoteCtrEnabled` / `dryerRemoteCtrEnabled`,
远程控制设置使能 — "remote control setting enabled") beside the gated `…RemoteCtrValid` has no stated
meaning anywhere we looked; both were false in the capture. And how often the machine pushes its
per-drum big data (`7D01`/`7D02`) is unknown — no laundry configuration publishes the query, so it
is held up to 15 minutes if it ever arrives (`BIGDATA_MAX_AGE`, provisional).

### 75. The status that opens a session can lag a change made outside Home Assistant — checked and corrected where the extended report carries the settings

**Found 2026-10-11 (issue #19, item 38).** In one poll of an AQUA wall unit, the status push said on,
19 °C, while the extended report from the same session, Haier's cloud and the owner all said off,
20 °C. Home Assistant showed the push.

**What is done.** Each poll compares the push with its own extended report on the settings the
appliance's group set carries, read with Haier's byte map. All 28 air-conditioner maps the
integration carries repeat power, setpoint and mode in `7D01`, and 26 repeat the fan speed. On a
disagreement the appliance is asked `getAllProperty` (`4D01`) in one extra read-only session, and its
`02` answer is the status for that cycle. While the push is known to be behind, a command is seeded
from that answer instead of from its own session's push, which would have sent the stale settings
back. Bounded: a setting where the answer sides with the push is a by-design difference and is not
checked again, and three unanswered checks switch the check off for that unit. Diagnostics show the
count, the latest case (both readings and the answer) and whether the check is off. The `4D01`
session was measured live on `e_4.3.00`: push, alarm, then the `02` answer, the same layout as the
push.

**Residue:**
* A unit that does not answer the extended query, or whose map has no `7D01` copy of a setting,
  cannot be checked this way. Its push is still taken as it comes.
* Why the push was behind is not established. Haier's module↔device flow document has the module
  ask `4D01` once at power-on and the appliance report changes itself after that, so the push is the
  module's copy assembled from those reports. A change reported as `6C01` (only the changed
  attributes, which Haier's developer docs allow) and not folded into that copy is one candidate.
  No `6C01` has ever been seen on the LAN, because sessions are short polls.
* Within one cycle, the check runs after the poll. A change made between the poll and a command
  still meets whatever push that command's session carries, as before.

**What would settle the mechanism:** a diagnostics download from a unit changed with its remote
while Home Assistant polls, showing `status_checks` and the frames around it.


### 72. India-region (zone 91) hosts are desk-derived — confirm token refresh, the digital model and key rotation on a real `-sea` account

**2026-10-06, issue #18 (reporter `akashdubeyx`, a wall-split AC in India).** Sign-in succeeded but
the integration reported the account had no devices. The SE-Asia app ships a two-centre directory
(`assets/PresetResPkg/configFile@MultiDataCenter@1.1.1.json`) and routes an account to one of them by
its region: `MultiDataCenterManager.getCurrentDataCenterByCountry` sends `zoneInfo` `"91"` (India) to
the **India** centre (`-sea` hosts) and every other zone to **Singapore** (`-sgp`). The old defaults
read the device list, digital model and localKey from `-sgp` for everyone, so an India account's
devices — which live on `-sea` — were invisible, while **login** worked because the account endpoint
is on `uhome-sea` for both centres.

Fixed by computing the hosts from the account's zone (`Domains.for_zone`), so the device list, token
refresh, digital model and the localKey gateway all follow the account's own data centre.

**Verified:** the device list on `-sea` and the key on `gw-sea` are what the reporter measured live
with this repo's own client; the selection rule is read from the app binary. **Not verified on
hardware here** (no India account): token refresh against `uhome-sea/uplussea/accounts/v1/user/refreshToken`
and the digital model on `uws-sea`. The reporter can confirm by signing in through the integration
(not the manual-key workaround) and checking a key rotation self-heals. Both calls are the same paths
that already work on `-sgp`, on the centre whose login the account already completes, so the risk is low.

**The second input to the centre, retained accounts, is item 82** (issue #22): the zone is not the
whole rule — an account whose sign-in reply carries `identify` other than `"1"` is routed to India
from every region. An account read from the wrong centre still gets an EMPTY device list with a
success code, so a failed key fetch treats an empty list as no answer: the re-authentication form
says Haier could not be reached, not that the appliance belongs to a different account.


### 63. Issue #13 — a heat-pump water heater, decoded and commanded through Haier's byte map; three declared controls never exercised

**Reported 2026-09-09 (issue #13), and it is the best-controlled report this project has had from a
user.** A Haier heat-pump water heater in Taiwan, `product_code GK0GXZE0J`,
`uplus_id 201c120000118674**2001**00418007574800000000000000000000000000000040`. Four diagnostics
downloads with **one variable changed per capture** and ~2 min to settle, plus the reporter's own byte
diff of `last_raw_status`.

**What the report showed:** the unit decoded as a `climate` entity with cool / dry / fan_only, fan
and swing modes, a 16–30 °C clamp against a real 35–75 °C setpoint range, `current_temperature` null,
and **writes disabled** — the 167-byte report matched no known air-conditioner length.

**What stays open:** the appliance gets a `water_heater` entity and generic entities from Haier's
byte map, and one command is confirmed on the hardware (`targetTemperature` over `5D01`, below). The
other declared controls, `onOffStatus` (`5D00`), `runningMode` (`5D04`) and `dualHeaterMode`
(`5D05`), are offered and have never been exercised on a unit.

**The reporter's mapping** (0-indexed into the 167-byte frame), each value cross-checked against the
cloud's `reported_values_now` in the same capture:

| byte | meaning | evidence |
|---|---|---|
| 92 | current water temperature, raw °C | 49,49,49,50 ↔ `currentTemperature` |
| 93 | **target temperature − 30** | 18,25,32,18 → 48,55,62,48 ↔ `targetTemperature` |
| 97 | heat mode: 3 = eco, 4 = dual-source/instant | tracks `oddHotWater` / `dualHeaterMode` |
| 108, 111 | reserve / off-peak temps `resn1`/`resn2`, also (°C − 30) | 0x14→50, 0x2d→75 |
| 95 | clock minutes | 11/18/21/23 |
| 128 | slowly drifting (RSSI?) | — |
| 166 | checksum | varies with everything |

✅ `workStatus` (1 = keep-warm/idle, 2 = heating) is at **word 36 bit 7** — see below. The earlier
line here read *"its byte is not pinned"*; Haier's own map pins it, and it decodes 1/2/2/1 across the
four captures, matching the app.

#### ⛔⛔ CORRECTED 2026-09-13 — THE FETCH HAD ALREADY HAPPENED. WE HELD THE MAP ALL ALONG.

This section read: *"⛔ **We do not hold this one** — `catalogue/configfiles/` has 193 files, all
`201c1200…**0612**…` and friends; the reporter's class field is **`2001`**, a category we have never
fetched."* **That is wrong in both halves.** `catalogue/configfiles/` **and** `catalogue/funcmodels/`
each carry `201c120000118674200100418007574800000000000000000000000000000040` — the reporter's exact
typeid — fetched **2026-09-01** in the same sweep as everything else (211 KB and 81 KB).

⚠️ **The file's mtime no longer shows 2026-09-01 and that is not evidence against this** (checked
2026-09-13, after it briefly looked like one): the configFile was **re-fetched on 2026-09-13**, which
reset it. ★ **The control is the funcModel** — `catalogue/funcmodels/<same typeid>.json` is dated
**2026-09-03** (the funcModel sweep) and has *not* been re-fetched, so the reporter's exact typeid was
in our enumeration **six days before the issue was filed**. The configFile sweep enumerated the same
**194 catalogue typeids** (`catalogue/configfiles/README.md`), and both `2001` typeids came back.
⇒ Do not re-derive this from timestamps alone.

⚠️ **What made it wrong is worth more than the fact:** the claim was a guess at a filename pattern
that nobody enumerated (`METHOD.md` Rule 2 — enumerate a file's keys, never grep for the name you
expect). A class histogram over the directory takes one line and gives **~44 device classes**, not
"`0612` and friends": refrigerators (`0121`–`0128`), air conditioners (`0211`/`0212`/`0214`/`0312`/
`0d12`/`0d21`/`3912`), washers (`0501`), electric water heaters (`0612`/`0616`/`0618`/`0619`/`061a`,
76 files), gas water heaters (`1812`–`1817`), hoods (`0901`/`0902`), sterilisers (`0b11`/`0b12`),
hobs (`1d01`), a TV (`0f01`), an oven (`3e01`), an air purifier (`2101`), a scale (`150e`) — and
**heat-pump water heaters (`2001`, 2 files)**.

**The endpoint is also still live** (re-fetched 2026-09-13, 210,675 B), so on-demand fetch per
typeid remains available and the bundled catalogue is a floor, not a ceiling.

#### ✅ AND HAIER'S MAP DECODES THE CAPTURES — 26/26 PER CAPTURE, INCLUDING THE FIELD THE REPORTER COULD NOT PIN

A generic decoder that reads only `startWord`/`startBit`/`length`/`variants` from the configFile, at
the **same `_ATTR_BASE = 92` word geometry the AC path already uses**, reproduces **every attribute
the cloud mirror reports** — all 26 of them, on each of the four captures. Checkable:
`tools/re/configfile_decode.py --selftest` (parent tree). A sample:

| attribute | config position | capture 1–4 | cloud `reported_values_now` |
|---|---|---|---|
| `currentTemperature` | w1 b8 len8, k=1 c=0 | 49 / 49 / 49 / 50 | ✓ |
| `targetTemperature` | w1 b0 len8, k=1 **c=30** | 48 / 55 / 62 / 48 | ✓ |
| ★ `workStatus` | **w36 b7 len1** | 1 / 2 / 2 / 1 | ✓ |
| `dualHeaterMode` | w36 b6 len1 | false / false / false / **true** | ✓ |
| `oddHotWater` | w3 b0 len16 | 3 / 3 / 3 / 4 | ✓ |
| `resn1Temperature` | w9 b8 len8, c=30 | 50 / 50 / 50 / 75 | ✓ |
| `resn2Temperature` | w10 b0 len8, c=30 | 50 / 50 / 50 / 75 | ✓ |
| `onOffStatus` | w36 b0 len1 | true ×4 | ✓ |
| `runningMode` | w36 b1 len5 | 2 ×4 | ✓ |

★ The reporter's byte numbers fall straight out of the same arithmetic (`byte = 92 + 2×(w−1)`,
`+0` for bit≥8 and `+1` below): w1 b8 → 92, w1 b0 → 93, w3 → 96–97, w9 b8 → 108, w10 b0 → 111 —
the 92/93/97/108/111 of the table above. **Four captures could not establish a frame layout; the
manufacturer's map does, and the captures confirm it.**

⚠️ Scope: **one** unit of **one** `2001` family, cross-checked against the cloud mirror in the same
capture. It does not test the ~230 Properties the cloud was silent on, the `Bigdata`/`7D01` frame
(never captured from this unit), the second `2001` family, or any write.

⚠️ **And the check caught a real bug that a hand-check had passed.** Comparing nine chosen
attributes succeeded; comparing **all** the cloud reports failed on `time`, because for `caeType`
3/4/5 the `variants` list is a **composite part descriptor** (`[{startWord,startBit,length}, …]`),
not an `eppValue` table — read as an enum it silently yields `None`. ★ `caeType` is the
discriminator, and enumerating it over all **22,667** Property+Bigdata fields of the 164 V3
configFiles gives **seven rows with no residue**: 1 and 6 = `raw*k + c` · 2 = enum · 3 = time
`HH:MM` · 4 = time `HH:MM:SS` · 5 = date · 13 = opaque string. ⛔ Only caeType 3 is confirmed
against ground truth (the cloud's `"22:11"` beside parts 22 and 11); 4 and 5 are rendered the same
way by construction and **no capture in the corpus carries one with a cloud value beside it**.

#### ★★★ AND THE SAME DECODER REPRODUCES THE SHIPPED AC DECODER — FOUR CLASSES, FIVE LENGTHS

This is the finding that outgrows item 63. The identical config-driven decoder was run against the
stored AC captures with no per-family code at all:

| capture | class | length | result |
|---|---|---|---|
| discord `AAD180E00` | `0212` ext-36 | 165 B | indoor 24.5 · target 24.0 · mode cool · fan high · power on · both vanes · `opSrc` network — **matches the shipped decode field for field** |
| issue #12 ×7 | `0d12` cabinet | 133 B | power / target / mode (cool, dry, fan\_only) / fan (low, medium, high) / indoor — **7/7 captures** |
| issue #13 ×5 | `2001` heat pump | 167 B | the table above — **a class the integration had never decoded**, and the fifth capture carries **our own accepted write** |
| issue #11 ×3 | `3912` window | 109 B | target / mode / fan / power / indoor, against the values the thread states for each report — **5/5 per capture** |
| issue #19 ×2 | `0212` japan-wall | 111 B | every attribute the cloud reported for the same unit in the same minute — **35/35** on each of two units, on a frame the shared map does not describe (item 38) |

**255/255 attribute comparisons, 18 captures, 4 device classes, 5 report lengths.** The second
issue #19 capture is a second unit, taken right after a command of ours that it accepted.

⇒ the `canonical_displacement` / `canonical_insert` / `length_inserts` machinery is a hand-derived
restatement of what these files state outright. The 125-vs-127 split, derived here as "one inserted
word", is simply **two different configFiles**: `挂机通用_V2D18S_0D02` puts `indoorTemperature` at
byte 102, `共享空调_V2D18S_0D07` (the rental SKU) at byte 104 — both hardware-confirmed numbers.
⚠️ Scope: four classes, five report lengths, seventeen captures — **not** the 125-byte classic
(no stored capture carries one) and not any `Bigdata`/`7D01` frame. It is not a claim that every
configFile is correct for every unit, and the absent-probe rule (`outdoorTemperature` raw 0 →
−64 °C) has to be applied on top: `device_model.absent_probe` applies `uss._sensor_temp`'s rule to
the byte-map decode.

**The larger ask:** #13 request 3 was *"support heat-pump water heaters, not only air
conditioners."* That is a **new platform** (`water_heater`), not a new layout, and the first
appliance category outside AC this integration carries. It shipped (below), on the same uSS/`:56800`
path and the same localKey.

#### ✅ SHIPPED 2026-09-13 — and it grew into support for every appliance category

⇒ **The full account is `docs/MULTI_DEVICE_PLAN_2026-09-13.md` in the development tree.** Beyond the
`water_heater` platform below, what shipped is a generic layer that gives **any** appliance its
entities from its own declaration and Haier's published byte map: 165 product types across 36 device classes bundled, any
other fetched on demand, and every field classified into a switch / select / number / sensor /
binary sensor with the units, ranges, options and English name the manufacturer's data supports.
Validated on a washing machine from prior art that nobody here owns, and swept across all 36 classes
with `tools/re/simulate_appliances.py`.

⛔ **Not shipped, deliberately — each is its own open item below: group-command writes (64) and the
V2 text profile (66).**

#### ✅ SWEPT 2026-09-13 — and the sweep found four defects nobody could have reported

Checked against Home Assistant's own `DEVICE_CLASS_UNITS` and `DEVICE_CLASS_STATE_CLASSES` rather
than a table copied out of them, and then by setting up a real config entry for **every one of the
36 classes** and reading what came out:

* **203 sensors** paired `device_class: volume` with `state_class: measurement`, which Home
  Assistant refuses at write time — `volume` is a meter total and a tank's contents is
  `volume_storage`. The two are now derived together, as a pair, valid by construction.
* The **same attribute carries `ug/m³` on some classes and `ug/m3` on others** (96 fields against
  52). The unit decides the device class, so the spelling silently cost **17 classes** their
  air-quality classes. Units are normalised once, before anything is classified.
* **Ambiguous units were read as semantics**: a formaldehyde probe was labelled "PM2.5" and a
  carbon-monoxide probe "CO₂", because `µg/m³` and `ppm` each cover several gases. The name now
  disambiguates, and where it cannot the reading keeps its unit and gets no class.
* **`resnMode` publishes a single value** and had become a switch — an off position `encode_write`
  refuses, i.e. a control that fails the first time it is used.

All four are now permanent tests: every spec of every class against Home Assistant's constants,
every control checked for a usable range or option set, every writable spec round-tripped through
the encoder at both ends of its range, and a real entry per class asserting no log complaints, a
serialisable diagnostics download and a clean unload/reload.

#### ✅ the `water_heater` platform itself

`water_heater.py`, plus the two layers under it that were the real work:

* **`haismart_hrdp.device_model`** — Haier's published byte map for 165 typeids across 36 device
  classes, bundled at **133 KiB gzipped**, generated by `tools/re/gen_device_models.py`. Decoding an
  appliance stops being a hand-transcription job.
* **`haismart_hrdp.appliance`** — what KIND a device is, from its typeid's class field first and the
  cloud's `appTypeName` second, and `OTHER` where neither settles it. Platforms are now forwarded
  **per entry**, so a water heater gets no thermostat.
  ⚠️ With a no-regression clause that matters: a device of an unknown class whose report really
  *does* decode as an air conditioner keeps its climate entity, because some working installs are in
  exactly that state.
* Writes go out on the `5Dxx` single-parameter channel, validated against the unit's own model
  (35–75, not the class-wide 30–80) and refused before the wire for anything the map does not name.
* The unknown-layout repair is no longer raised for an appliance the byte map decodes, and its
  wording is no longer air-conditioner-specific.

⛔ ~~**Not confirmed on hardware: any write.**~~ ✅✅ **CONFIRMED 2026-09-14 — see the CONFIRMED
block at the end of this item.** The reporter set the setpoint +1 °C from Home Assistant and the
appliance **accepted it**: `reply_frame_types ["0x02", "0x06"]`, `refused false`, and **51 °C on the
wire**. This is the project's **first confirmed write to a non-air-conditioner**.

#### ✅ BUILT AND PROVEN END TO END ON REAL HAOS (2026-09-13) — branch `feat/every-appliance-category`

All three blockers are closed: ~~(1) the configFile + funcModel~~ ✅ held and validated (above);
~~(2) the `water_heater` platform decision~~ ✅ **built**; ~~(3) a `workStatus` byte~~ ✅ **w36 b7**.

★★ **The decode is cross-checked against Haier's OWN cloud, not against our decoder.** Each of the
reporter's four downloads also carries `reported_values_now` — the live device shadow fetched from
`uws-sgp.haieriot.net/shadow/v1/devdigitalmodels` while the file was written, independent of our byte
map. **26 of 26 attributes agree on all five captures — 130/130, zero disagreements, zero unplaced**
(104/104 over the original four, plus 26/26 on the 2026-09-14 write capture).
⚠️ Compare against `reported_values_now`, **never `reported_values`**: the latter is the model stored
at onboarding and is identical across all four files (it reads `targetTemperature 48` and
`time 21:59` even in the capture where the setpoint is 62) — using it scores a spurious 91/104.

**⟦LIVE⟧ Verified on the owner's HAOS box** by serving the reporter's own captured report back over
uSS to a fake entry: **27 entities**, `water_heater.…` = `Instant heat`, min 35.0 / max 75.0,
current 49.0, target 48.0, the 8 declared modes + off; `workStatus` = `Keep warm`;
`hot_water_remaining` = 3 L (`volume_storage`); `dual_heater_mode` switch = off. Box then restored to
its 54-entity baseline.

**The entity set this unit actually generates** — ⛔ **corrected 2026-09-13; an earlier draft of this
item predicted switches and numbers for the reservation fields and that is wrong.** The declaration
gate leaves only **5** attributes writable (below), so the reservation fields are read-only:

* `water_heater` (hero) — `currentTemperature`, `targetTemperature` (**35–75 °C from the device's own
  declaration**, not the configFile's class-wide 30–80), `onOffStatus`, `runningMode` as the
  operation list: 8 of the class's 19 modes (即热 · 动态夜电 · 预约1 / 预约2 / 预约1+2 · 中温保温 ·
  Eco除菌 · 随温而动).
* **1 switch** — `dualHeaterMode` (the only writable non-hero attribute).
* **15 sensors** — `workStatus` (保温/加热), `oddHotWater` (L, `volume_storage`), `resn1`/`resn2Temperature`
  (°C), the reservation and valley-period times, `heatModeMaxTemp`, `pumpModeMaxTemp`, `time`.
* **6 binary sensors** — `resn1`/`resn2` running, cycle and result flags.
* 32 alarms from the configFile, named from the device's own model.

**Writes are single-parameter `5Dxx`** — the mechanism `0d12` already ships. ★ **The class map
publishes 16 ids, but this unit declares only 5:** `onOffStatus 5D00` · `targetTemperature 5D01` ·
`time 5D02` (composite ⇒ stays read-only) · `runningMode 5D04` · `dualHeaterMode 5D05`. The other
eleven (`holidayLength 5D03`, `3dSetting 5D06`, `sterilizationMode 5D07`, `maxFluxMode 5D08`,
`zeroColdWaterBookMode 5D09`, `tankWaterLevel 5D0A`, `sparklingWaterStatus 5D0B`,
`smartPressurizeStatus 5D0C`, `quickWash3D 5D0D`, `zcwTimingCycleStatus 5D0E`, `fcMode 5D0F`) are
features this model does not declare and are **not offered**. ⛔ An earlier line here listed
`sterilizationMode`/`maxFluxMode` as if they applied to this unit — they do not.

⛔ ~~**Still unverified on hardware: any write.**~~ ✅✅ **CONFIRMED 2026-09-14 — `targetTemperature`
(`5D01`) only.** ⚠️ The other four declared ids (`onOffStatus 5D00`, `runningMode 5D04`,
`dualHeaterMode 5D05`; `time 5D02` is composite and stays read-only) are **still unexercised** — one
attribute proven is not the register proven.

▶ **Reported to the reporter 2026-09-13** — issue #13 comment `5651939563`: what was found, the byte
positions including `workStatus`, the 104/104 cross-check, the 35–75 range, the four control ids, and
the explicit ask for a read-back on their first setpoint write. ⛔ The group-written reservation
**times** are called out there as deliberately read-only (see item 64).

#### ✅✅✅ CONFIRMED ON HARDWARE 2026-09-14 — THE FIRST WRITE THIS PROJECT HAS LANDED ON A NON-AC APPLIANCE

The reporter updated (HACS gave them **v0.71.0**, not the v0.70.0 their comment names), restarted,
confirmed the `water_heater` entity at 35–75 °C and the repair cleared, then **changed the setpoint
by 1 °C and it stuck**. Capture: `captures/issue13/diag-5-firstwrite-v0.71.0.json`.

⇒ **Verified from the file, not taken on report** — three independent legs:

1. **The appliance ACCEPTED it.** `controls.last_control` = `{targetTemperature: 51.0}`,
   `reply_frame_types` **`["0x02", "0x06"]`**, `refused false`, `refusal_code null`. `0x02` is the
   accept half of the published `0x01`→`0x02`/`0x03` oracle — **the board's own ACK**.
2. **The value reached the wire.** `last_raw_status` byte **93 = 21 ⇒ +30 = 51 °C**; `lan_frames`
   gains `02/6d01` in the **control** session for the first time.
3. **Haier's cloud agrees.** `reported_values_now` vs the byte-map decode: **26/26**.

✅ `unusable_params: []` — **no control retired**, so the self-withdrawing machinery had nothing to
withdraw. `issues: []`, `locked_fields: []`.

⚠️ **Scope, stated rather than implied.** This proves **one attribute on one unit of one `2001`
family**: `targetTemperature` via `5D01`. It does **not** prove the other four declared ids, the
other eleven class ids (which this model does not declare), the group-written reservation times
(item 64, deliberately withheld), or any other appliance category. What it does settle is the
**mechanism**: a `5Dxx` single-parameter write derived from Haier's published map, on an appliance
class nobody here owns, is accepted by real hardware.

★ **A by-product worth keeping — the two-form extended-status rotation is exercised on real hardware
for the first time.** This unit **refuses** the `4DFE` telemetry query rather than ignoring it:
`03/0006` ×6 = **3 per form**, both published forms tried, then correctly written off
(`extended_status.supported false`). The frame checksum-validates (`0x0A+0x03+0x06 = 0x13`, Rule 67).
⚠️ Reason code `0x0006` is **unexplained** — this product publishes **no `invalid_reasons` table at
all**, so the code is the board's and is in no catalogue we hold.

✅ **Diagnostic residue — settled 2026-11-27.** `data.state` carried the hand-derived AC decoder's
speculative reading of the 167-byte frame (`target_temperature 63.0` where the real setpoint is 51,
plus `mode: auto` / `fan_mode: high`), under `layout: "unknown", partial: true`. It **could not reach
an entity** — `water_heater.py` reads `model_state` exclusively and `climate` is not in this
appliance kind's platform list — but a reader diffing two diagnostics files would chase a
twelve-degree discrepancy that does not exist. For an appliance known not to be an air conditioner,
diagnostics now set those fields aside under `state.air_conditioner_decoder_unused`
(`diagnostics._state`; the coordinator's own data is unchanged). Maintainer tools: only
`settle_ext46_vane.py` reads `state`, and only for an air-conditioner family.


### 64. Group-command writes are decoded but not offered — one capture of one exists, none sent from here

A water heater's reservation times, a washing machine's programme settings and a fridge's zone
setpoints are not written one parameter at a time. Haier publishes them as an `Operation`: a frame
type, an EPP command and a list of `(name, startWord, startBit, length)` making up that op's own
word array — `grSetResn1` on issue #13's heater, and seven more group sets on it alone.

Everything needed to build one is in Haier's map, and the integration reads those attributes today.
The shipped bundle keeps only each operation's name, frame type and command, so offering one would
also need the bundle to carry its word layout. It does not offer them as controls, and that is a
decision rather than an omission.

**Why.** The two write mechanisms are not equally forgiving. A single-parameter write names its
attribute in the command and carries the value in the payload: a wrong id is refused with a NACK we
can see, and nothing else moves. A group set packs a whole word block and the appliance acts on all
of it — so a layout that is wrong by one word sets several settings at once, silently, and the unit
has no way to tell us. On a gas water heater or a washing machine that is not a trivial mistake.

⛔ **And there is little validation available.** ⚠️ Corrected 2026-11-08: the washing-machine
capture is NOT write-free. Besides its `4d01` status queries it carries **one group op**,
`60 / 0006` (the class's `grOnlineWash`), length and checksum valid, after which the board's very
next report shows programme 56 running — the app starting a cycle in one command, with the
programme and its parameters in it. That is one capture of the shape, from another project's unit;
no group op has been sent to a non-air-conditioner from this integration, and the air conditioners'
`grSetDAC`, confirmed on hardware, is still the only group write verified here. Item 76 is where a
laundry group start would be needed first.

**What closes it:** a group op built from Haier's map, sent to a non-air-conditioner and accepted —
checked against the appliance's next report. The washing-machine capture shows the shape a laundry
start takes; a diagnostics download taken right after setting a reservation in the Haismart app
would show a water heater's, since it would leave the op in `lan_frames`.

### 65. A unit can un-provision ITSELF on its mainboard's orders — `FD` 清除用户信息

**2026-09-13, from the vendor's UART specification and prior-art captures.**

In **master-slave mode** — which is almost certainly what the maintainer's units and the `0d12`
cabinets run (three independent lines of evidence agree) — the Wi-Fi module **polls its
own appliance mainboard** for management instructions, roughly once per cycle: frame **`FC`** out
(no payload), frame **`FD`** back (6 bytes). One of those bytes is **清除用户信息**, and the value
**`0x02`** means *"清除模块中用户配置的WIFI信息等"* — **clear the user-configured Wi-Fi settings.**
A sibling byte, **解除绑定状态 = `0x01`**, unbinds the appliance from its account, and **模式切换**
can push the module into softAP / smartlink / WPS setup.

⇒ **What this means for the integration:** an appliance can leave the network *without anything on
the network doing anything wrong*. From Home Assistant's side the failure looks like a unit that
simply **vanishes** — no error, no key rotation, no cloud event, no reachability at
`192.168.x.x:56800` — because the module has discarded its Wi-Fi credentials and gone looking for a
provisioner. A user would report it as "the integration stopped working"; the cause is on the other
side of the module, in appliance firmware we have never held.

**Why it is filed rather than fixed:** nothing here is actionable in code today.
* ⛔ **Never observed in the wild.** In every prior-art capture the field is `0x00`: a `0212` cabinet
  answers `00 00 00 00 00 00` and a `0d12` cabinet `00 00 00 01 00 00` (that `1` is 强制进设置, which
  the spec says is **ignored** unless 模式切换 selects a config mode). **93 polls, 93 answers, not one
  requesting anything.**
* ⛔ **We cannot see it happen.** It is board↔module UART traffic; it never crosses `:56800`, and this
  project has never taken a UART capture.
* ⛔ **And we could not prevent it if we did** — it is the appliance obeying its own mainboard.

**What would make it actionable, cheapest first:**
1. **A user report matching the signature** — a unit that disappears from the LAN and, on inspection,
   is back in pairing mode (Wi-Fi LED flashing rather than solid) with **no** router/DHCP change and
   **no** power event. That distinguishes it from the ordinary causes (DHCP lease moved, AP band
   steering, the unit unplugged).
2. If it ever recurs on one unit: the diagnostic is the **Wi-Fi LED** — solid = paired and connected,
   flashing = config mode — which needs no tooling at all.

**What to do with it now:** nothing in the user-facing docs. If a user reports a unit that vanished
and came back needing re-pairing, this is a documented mechanism, not necessarily something they or
we did wrong. ⚠️ Do **not** add it to `TROUBLESHOOTING.md` as a likely cause — it has never been
observed, and the ordinary explanations are overwhelmingly more common.

### 66. Ten device classes are published only in the older V2 text profile

`catalogue/configfiles/` holds 192 vendor maps, of which 27 are not JSON but Haier's older text profile:

    [冷藏显示温度]^601001#1&1,-38@!&!,!#6d01,1,8,8$

It carries the identical four numbers — statusCmd, word, bit, length — plus the scaling, so decoding
is not the problem. **Naming is.** The format keys its fields by a Chinese label and a base-36
attribute id (`601001`), while the declaration gate speaks the digital model's English attribute
names (`refrigeratorTemperatureC`), and this project holds no bridge between the two. `ATTR_IDS` is
a different id space and was checked: none of those ids appears in it.

⚠️ Ten classes have **only** V2 members — `0101 0102 0104 0202 0401 0502 0601 0602 0903 1801` — plus
a minority of `0121` (fridges), `0501` (washers) and `0612` (water heaters). A device of one of
those gets no byte map and falls back to exactly the behaviour it had before any of this existed.

ⓘ It is probably smaller than it looks: those typeids are the 2019-era ones bundled in the app, and
the on-demand fetcher asks for V3 first, so a current device of the same category would most likely
be served a V3 map under its own typeid.

**What closes it:** a label→name mapping (the panel resources may carry one), or one live device of
those classes whose typeid does serve V3 — which would show the whole question is historical.

### 62. A local tool for fully offline owners

A command-line or web tool that does what the vendor's technician app does on the local network —
discovery, a device inventory and firmware versions — for owners who never connect their appliances
to the cloud. The design notes and the discovery tools are kept with the maintainer's research
rather than here, because they map the module's Bluetooth surface, which is not something this
repository publishes.

### 58. The end-anchored telemetry decode assumes a tail block — twelve published families put words after it; guarded, the layout waits on a capture

`parse_extended_status` has two paths. A frame whose word count matches a family in `BIGDATA_MAPS`
(20, 21, 23, 43 words) is read from the manufacturer's own field map. **Anything else at least 141
bytes long is read END-ANCHORED**: the engineering block is assumed to sit at the tail, and every
offset is derived from the frame's own length (`shift = len - 141`).

That assumption is well-evidenced for everything it has met — the classic 141-byte wall units and
the `0d012` cabinets at 147 bytes carry the identical block six bytes further along, confirmed
across three captures on the issue #12 cabinet. The comment in the code says exactly that, and it is
true of every family **confirmed on hardware**.

The manufacturer's own byte map now supplies counter-examples. Five families place telemetry
**after** the engineering block:

| family | engineering block ends | frame runs to | words after the block |
|---|---|---|---|
| `…0212…1330…` 挂机通用 0D16 光伏 海外 | word 64 | 77 | **13** |
| `…0212…1774…` 挂机通用 0D16 光伏 | word 64 | 77 | **13** |
| `…0312…204042…` 柜机通用 0D17 光伏 | word 75 | 88 | **13** |
| `…0d21…189448…` 柜嵌通用 0D14 光伏 | word 61 | 74 | **13** |
| `…0212…1597…` 南亚光伏挂式空调2022 | word 23 | 30 | **7** |

What sits after it is photovoltaic telemetry — `accumulatedUseMainsPower`,
`accumulatedPhotovoltaicPower`, `pvInput`, `realTimeTotalPower`, `realTimeTotalPowerStorage` — all
carrying `statusCmd 7D01`, so they are part of the same big-data frame. For comparison, both
families the generator was built from end their engineering block one word before the frame ends
(42 of 43, 22 of 23): genuinely at the tail.

#### The declaring set is EIGHT families, not five — and the three extra ones are SAFE (swept 2026-09-08)

The five above were found by reading the families already suspected. A sweep of **all 191
configFiles** for PV/solar field names (`pv[A-Z]`, `photov`, `solar`, `光伏`, enumerated over
`Property`/`Bigdata`/`changeParas`/`Alarm`/`Event` rather than grepped for an expected name) finds
**eleven** families mentioning PV at all: eight declaring PV **telemetry**, plus the unobserved 商空
`0d12` family (`…0d122151860b57…`) which declares PV **alarms only**, and two `1d01` families whose
only hit is `pValveErr` — a proportional-valve fault, a false positive on the pattern.

The three newly-found telemetry families do **not** extend the risk set, because each ends its
`Bigdata` map **on** `expansionValveOpenDegree` and puts its PV words *before* the engineering block:

| family | `expansionValveOpenDegree` at word | last Bigdata word | words after the block |
|---|---|---|---|
| `…0212…1675…` | 29 | 29 | **0** — safe |
| `…0d21…1916…` | 31 | 31 | **0** — safe |
| `…0212…1890…` | 48 | 48 | **0** — safe |

⇒ ~~**the at-risk set stays exactly the five in the table above**, now positively confirmed rather than
assumed complete.~~ ⛔ **Withdrawn 2026-11-27: the set is TWELVE.** This sweep enumerated field
NAMES (`pv…`, `光伏`), so it could only find families whose extra words are photovoltaic. Measured by
structure instead — over every shipped map, the families whose `7D01` fields run past
`expansionValveOpenDegree` — it is twelve: the five above, the two `0D15` cabinet families
(`…0312…1737…`, `…0d21…064847…`, twelve words after the block), two window-unit families and one
split (two to eight words), and the two `japan-wall` families (two words; read from their own map
first). `tests/test_uss.py::BLOCK_NOT_AT_THE_TAIL` holds the list. The 商空 `0d12` family is also safe on this axis (block ends at word 27 of 27),
though it remains divergent for the reasons in item 13.

⚠️ Scope: this is a statement about **what the configFiles declare**, not about hardware. It cannot
say whether any such unit exists in the field or would return its full declared block.

**The risk, stated no more strongly than the evidence supports.** If one of these units returns a
big-data frame carrying its full declared block, its word count is not a `BIGDATA_MAPS` key and its
length is well over 141, so it takes the end-anchored path — and `shift` would be 13 words (26
bytes) too large. Power and current have plausibility ceilings that would reject some of the
resulting nonsense, but **`compressor_frequency_hz` has no such veto** and would report whatever
byte lands there. That is the failure this decoder is otherwise careful to avoid: not missing data,
but confident wrong data.

**It is not known to fire.** No unit of these families has ever given us an extended report. There
is one capture from `…1774…` (issue #6), but it predates the frame-keeping diagnostics and carries
no `7d01`. So this is a latent risk with a named test, not an observed defect.

**What would settle it:** one diagnostics download from any 光伏 model with the compressor running —
`lan_frames["06/7d01"]` present. If its payload is 78 words, the end-anchored path is wrong for it;
if the unit sends a short block instead, the convention holds and this item closes.

**✅ The guard, shipped 2026-11-27 (owner's choice):** `uss.telemetry_follows_the_block(uplus_id)` —
true where the product's own map places `7D01` words after `expansionValveOpenDegree` — and
`parse_extended_status` does not take the end-anchored path for those products: they yield no
telemetry rather than numbers read up to twelve words off. Consulted per product, not by length, so
every other family decodes exactly as before (a test pins the classic family; the decoder-equivalence
A/B over the 44 stored air-conditioner captures is unchanged apart from item 13's fan). ⚠️ Only the
map's STRUCTURE is used, never a word number: map words are not frame positions in general — this
project's own box family's map ends its block at word 24, while its units send 64-word frames. The
cost, stated: a unit of one of these families that sends a short, classic-shaped block would have
been read correctly from its end and now shows no telemetry. No such unit has reported.

⚠️ Note also that the PV telemetry itself is **not shipped and should not be shipped blind**: the
one real unit of these families whose model we hold (issue #6) declares 82 attributes and **none of
the PV names are among them**, so entities built from the byte map alone would be phantom — the same
trap the declaration gate exists to prevent.

### 57. Half-degree setpoints — the register is known, what asserting it MEANS is not

Reported by the owner of a `0d12` roof cabinet: the unit's remote sets 24.0, 24.5, 25.0, while the
integration steps in whole degrees. The step comes from the appliance's own model
(`targetTemperature` `dataStep.step`), but the climate entity advertises a step of at least 1 °C
and rounds a requested temperature to a whole degree before encoding it.

**There are two half-degree mechanisms, and the manufacturer's byte map says which product uses
which.** Either the setpoint field itself counts halves (`k = 0.5, c = 0`, i.e. °C × 2 — the encoding
of the 209-byte family and of the `japan-wall` family), or the setpoint stays whole degrees
(`k = 1, c = 16`) and a separate flag,
`halfDegreeSettingStatus`, carries the half. No product declares both. The `0d12` cabinets and the
classic families are the second kind.

**On `0d12` the flag has its own single-parameter command.** The manufacturer's configuration for
both `0d12` families gives `halfDegreeSettingStatus` word 3 bit 10, `eppCmd 5D08`, writable — and the
funcModel makes it `writeType: I`. That is unusual and worth stating precisely: of the 19 device
families whose funcModel carries this attribute at all, **only the two `0d12` families make it
individually settable; the other 17 are group-only**. `0d12` is the class whose firmware refuses the
group set, so the individual channel is the only one a control could use there.

The position is agreed by four independent sources — the configuration, the vendor's own `0D012`
UART document (its 附录D command table puts it at Byte5:Bit2, which is word 3 bit 10), the public
`0D012` template, and prior art's byte map, whose eight bits of that word match the configuration
8 of 8. The same UART document enumerates `targetTemperature` as fifteen whole-degree codes
(16 °C … 30 °C) while enumerating halves elsewhere (`indoorTemperature` steps 0.5 °C), so on this
class the flag is the only place a half degree can live.

**What the wire shows.** Across every hON status report in the prior-art corpus — 598 frames — the
flag is set in 7, all from one cabinet, and that cabinet is a `0d12`. The other 591, from the
residential families, read 0. Every report this project holds reads 0. And the class splits: a
second `0d12` cabinet refuses `5D08` outright, which its board reports as a command its control
handler will not accept — that cabinet will not do halves whatever the flag means.

⛔ **The blocker is semantic, not mechanical.** Every manufacturer surface documents this attribute
as on/off and nothing more. The only statement anywhere of what asserting it does is prior art's
implementation, which treats it as the setpoint's fraction: write the whole degrees and set the flag
when the remainder is half, read the setpoint back as `value + 16 + 0.5 × flag`. If instead the flag
merely enables a half-degree mode on the panel, the half never reaches the wire and no honest 0.5
setpoint is possible on this class. The provisional-control mechanism does not close that gap: it
retires an id on a refusal or an unmoved read-back, but under the mode-enable reading the flag reads
back set and the integration would show 24.5 for a unit sitting at 24. A wrong setpoint is not
something to ship.

**What settles it — one report, no code.** Set a half degree on the unit's remote, leave it, then
download diagnostics: the status frame is kept whole, and word 3 bit 10 is the answer. The flag set
while the setpoint byte still reads the whole degree is the fraction reading, and confirms that
cabinet has the function. The flag clear while the unit's own display shows the half means the half
lives in the controller. Worth asking what the unit's display shows, since a two-character display
rounds it away either way.

#### ▶ THE REPORT ARRIVED 2026-09-08 — and the test did not register. Item stays OPEN.

@nutkkc sent three diagnostics downloads from his `0d12` cabinet (`AE2C52Q00` / `HCFI-38XTR32F`,
module `e_4.6.21 / R_6.0.01`), named `24.5` / `25` / `25.5`, taken on v0.69.1. He set the values
**on the remote**, which offers 0.5 steps. They are in the parent tree as `24.5.json`, `25.json`,
`25.5.json`.

**What the wire says — the flag never moved, and neither did the setpoint.**

| download | setpoint code (w1.b8) | `halfDegreeSettingStatus` (w3.b10) | decoded |
|---|---|---|---|
| `24.5` | 9 | 0 | 25.0 °C |
| `25` | 9 | 0 | 25.0 °C |
| `25.5` | 9 | 0 | 25.0 °C |

A bit-level diff of **all four frame kinds** across the three captures shows only outdoor
temperature (100 → 99 → 99, i.e. 36 → 35 °C), two outdoor probes in the `7d01`, and the checksums.
`04/0f5a` and `02/6d01` are byte-identical. The captures are live and fresh — poll counts advance by
three between files and outdoor temperature moved — so a change that had landed would be visible.

**This is not "the half was dropped".** Under the mechanism above, 24.5 is code **8** + flag 1 and
25.5 is code 9 + flag **1**. Neither the code nor the flag moved, and no rounding rule sends 25 for
both 24.5 and 25.5 (24.5 truncates to 24; 25.5 rounds to 26). The board's setpoint simply did not
change during the exercise.

**Controls, so the conclusion is not just "nothing happened".**

* No integration write occurred: `02/6d01` (the control-session reply) sits at **35 in all three**,
  and `controls.last_control` is an earlier HA write of `targetTemperature: 9` at 06:51:56 UTC.
* He could not have used Home Assistant anyway — his resolved profile is **`temp_step: 1.0`**.
* He could not have used the app either: the app-facing model in his own diagnostics carries 12
  attributes, `targetTemperature` is `STEP {min 16, max 30, step "1"}`, and
  **`halfDegreeSettingStatus` is absent from it entirely**. (Note `indoorTemperature` *is* `step 0.5`
  there — the app shows halves for the *reading*, which is a plausible source of confusion.)
* Independent third witness: the cloud's own live mirror, `digital_model.reported_values_now`
  (a fresh fetch — it differs from the cached `reported_values` on `windDirectionHorizontal`), reads
  `targetTemperature: "25"` in all three.

⇒ three independent paths — LAN status frame, LAN telemetry frame, cloud REST mirror — agree the
unit sat at 25.0 throughout.

**Two readings survive, and this capture cannot separate them.**

1. **The handset's .5 is display-local** — it transmits only on whole-degree crossings, so stepping
   25 → 24.5 → 25 → 25.5 sends the board nothing it acts on.
2. **The remote was not registering on the board at all** during those windows.

`opSrc` reads **3 = network** in all three (`{0: other, 1: remote, 2: panel, 3: network}`), i.e. the
last change the board *recorded* was HA's earlier write. That **rules out a wall panel having set it
and the board accepting it** (that latches 2), but it does not separate 1 from 2: `opSrc` only moves
when a change is accepted, so a handset command treated as a no-op leaves it at 3 either way.

**Corroborating scope — the flag has never been observed set on this hardware.** A sweep of every
stored diagnostics file found **21 `0d12` captures** (133-byte frames, all `AE2C52Q00`), spanning
months and setpoints 20/21/22/24/25 °C: `halfDegreeSettingStatus` reads **0 in every one**. Word 3
itself is populated in those frames (`0x0201` — `screenDisplayStatus` 1, `onOffStatus` 1), so that is
a real zero in a live word, not an unread region. ⚠️ **Bounded:** one product code, one module build.
And the sweep's word origin (`byte 112 = outdoorTemperature`, hence word 0 at `len − 43`) is valid
**only for the 133-byte `0d12` frames** — it self-validates there because the decoded setpoint matches
each capture's filename, but applying it to the 117/165/175/209-byte families in the same corpus
produces garbage, and any `half=1` printed for those is a wrong-offset artefact, not evidence.

**⛔ Do not write down "the half never reaches the wire."** That is a negative stated past its
evidence: it requires the whole-degree part to have been dropped too, which nothing here explains.

**What settles it — one more download, and it is cheaper than the first.** Ask him to set a plainly
whole-degree change on the remote, **25 → 28**, wait a minute, download again.

* Code 9 → 12 ⇒ the remote does reach the board ⇒ reading 1 is confirmed, the half never leaves the
  handset, and the 0.5 step must not ship on this class.
* Code still 9 ⇒ the remote is not registering at all, and the half-degree test has to be re-run.

Worth asking alongside, since either could settle it without another download: **what is he actually
holding** — a wired wall controller, an IR handset, or both — and does the **indoor unit's own
display** show the .5, or only the handset? If only the handset shows it, that is reading 1 outright.

**If it confirms**, every piece is already positioned: the flag has a read position on the shared
frame and a write position in the published group-set order (559 of 1,451 products carry it there,
528 of them the classic wall splits, though 554 of the 559 mark it invisible), and on `0d12` the
coordinator already splits a multi-attribute change into separate single-parameter commands. The
step would become a property rather than a fixed attribute, 0.5 only where the flag is usable — and
it must fall back to whole degrees when a provisional control retires, or a user is left with a
half-degree dial whose halves round away silently.

#### ⚠️ The products whose setpoint field counts halves

33 catalogued products declare `targetTemperature` `step: 0.5`: the 30 `japan-wall` products (item
38) and three `0d21` products. The `japan-wall` setpoint field counts halves, and the 209-byte
family's does too although its products declare whole-degree steps. The report decode reads the
half (`k = 0.5`), so a half degree set on the handset shows as one. The write does not carry it:
`climate.py` rounds the requested value to a whole degree and the encoder rounds again
(`WireModel.current_write_value` and the `celsius` write kind). So the climate entity advertises a
step of at least 1 °C and a minimum of at least 16 °C whatever the model declares, and offers
nothing the encoder cannot send. What stays open is writing the half on the families whose field
counts halves: encode `value × 2` without rounding, and advertise the model's own step. On
`japan-wall` the frame is confirmed on hardware (item 38); writing the half is what remains.

### 56. The single-parameter register is CLASS-WIDE — the funcModel is the per-family witness

The 2026-09-03 funcModel sweep (`catalogue/funcmodels/`, 164 families, 36 classes) showed the
single-parameter write mechanism the project ships on `0d12` — `CONTROL + 0x5D00|id` — is **not a
`0d12` special case**. Almost every AC class declares `writeType: I` attributes with an `eppCmd`, and
**every class's ids sit on the same `5D` command page** (checked across all configFiles). So the
addressable single-parameter surface spans most families; today we exploit it only on `0d12`.

**What is witnessed vs what is not.** Haier's funcModel states, per family (per uPlusId), which
attributes are single-parameter writable (`writeType` containing `I`). It is a **declaration, an
INPUT** (METHOD Rule 40), not a hardware outcome. Support is per-uPlusId: within one class some
families are `I`-rich and some are **G-only** (group-set only).

★★ **Live probe (2026-09-03) — CONFIRMED board-predictive PER ATTRIBUTE.** The three-way split
matters: across the 26 AC families, **12 are I-capable** (a full single-param register), **12 mark ONLY
`onOffStatus` `I&G`** (single-param power, everything else `G`), and **2 are truly G-only** (the window
units). The owner's family (`…02120011801256…`, 共空 0D07) is in the middle group: every attribute `G`
**except `onOffStatus` (`I&G`)**. TWO live no-op probes of it, on the OFF Upstairs unit, settled it
cleanly:
* `0x5D02` (**setpoint — funcModel `G`**) → **REFUSED, frame `0x03`, code `0x0000`**.
* `0x5D01` (**onOffStatus — funcModel `I&G`**, value 0=off, its current state) → **ACCEPTED, frame
  `0x02` + a status report, no refusal**; unit stayed off.
⇒ The board implements the `5D` page **SELECTIVELY, exactly as the funcModel `writeType` says**: it
accepts the `I&G` attribute and refuses the `G` one, ON THE SAME UNIT. So `writeType` predicts board
behaviour **per attribute**, not merely per family — the strongest validation yet for offering
single-param strictly by the funcModel. (The `0x0000` on `5D02` meant "no single-param for THIS
attribute", NOT "no `5D` page" — an earlier reading, now corrected.) Unit left off/23, unchanged.
⚠️ Practical caveat: the 12 middle-tier families already control power via the **group-set**, so
`5D01` single-param power is redundant THERE; the finding's value is the validated `writeType`→board
link, which raises confidence for the 12 **I-capable** families whose `I` attributes have no group-set
alternative. (Probe pattern: `async_send_op` a `build_epp_frame(0x01, 0x5D00|id, value)`, read
`epp_frame_type` — accept `0x02` vs refuse `0x03`.)

**Why not shipped for other families.** (1) ⛔ ~~`writeType: I` is unconfirmed on hardware for every
non-`0d12` family~~ — **CORRECTED 2026-09-14: it is now confirmed on one other class.** A
`writeType: I` single-parameter write (`targetTemperature`/`5D01`) was accepted by a **`2001`
heat-pump water heater** (issue #13), so the mechanism is no longer `0d12`-only. ⚠️ It remains
unconfirmed on every **AC** family other than `0d12`, which is what this item is about, and one
attribute on one `2001` unit does not generalise to the other 34 classes. (2) Read-back /
self-settling needs each family's report layout worked out, which is done for only a few families.
(3) The owner's units are classic G-only and cannot exercise it. Shipping unverified single-param
writes wholesale across dozens of families would violate Rule 8 ("the unit is the only authority on
writes").

**What would settle it, per target family:** a live single-param probe (tooling exists) on a unit of
that family, OR a reporter's capture of the vendor module's own single-param traffic (the issue
tracker is the capture corpus), then ship provisionally + self-settling exactly the way the
four-sided louvres do on `0d12`. Tooling: `tools/re/fetch_funcmodel.py`, `sweep_funcmodels.py`, `funcmodel_coverage.py`;
standing gate `tools/re/validate_configfile_register.py` check 6 (shipped ids must be `writeType: I`;
a declared+writable+positioned attribute left unshipped FAILS). For `0d12` itself the register is
COMPLETE against declarations — no gap but the already-deferred `ampereControl` (item unchanged).

### 1. Vane positions on a unit whose model understates it

Both axes offer their positions as `select` entities beside the swing controls, built from the stops
a unit's own model publishes.

The up-down axis needs a translation, because a model numbers its stops differently from the wire.
That table is **read from the published map**, which carries the vendor's own code table for this
attribute, rather than written out by hand — so it covers every stop the vendor defines, including
the health-airflow positions and the second auto that a wall unit does not have but a cabinet does.
The stops one unit was stepped through on hardware, capture by capture, are kept beside it and the
suite checks the map still agrees with them: taking a table from a generated source is only safe
while that source agrees with an observation.

⚠️ **Why it is read rather than written:** every consumer of this table filters against its keys, so
a stop the table omits is not written wrongly — it disappears, from the authorized set and from the
select's options alike. A hand-written copy that covered one unit's stops silently cost **86
products** the three positions their models declare and it does not.

What is left is only the case where **a model publishes less than the hardware has.** The reference
units are exactly that: their handsets step the up-down vane through six stops, but their model lists
only `0` (fixed) and `8` (auto), so nothing authorises the six, and they get no up-down select. No
map can settle this — it is not a question of where the field is or what its values mean (both
known), but of what a *particular* unit accepts, which only that unit answers: a recorded command
carrying a position on hardware whose model does not list it.

### 2. Health writes one bit where the vendor app writes three

Toggling Health moves three bits together — its own flag plus the two purification-status bits — and
they have never been observed apart. Our encoder maps `healthMode` to its own bit alone. A unit
commanded from its handset sets the other two itself, so a single-bit write most likely suffices.
That is an assumption. One write from our side, with the report watched, settles it.

### 3. ✅ SETTLED — Self-clean reporting on the 209-byte family: the family has no such flag

**Settled 2026-11-27, from the product's own byte map** (the configFile for its typeid, shipped in
the bundle). It pins the insert point — w24 carries `lightStatus` / `freshAirStatus` at their
shared-map positions and w25 the vane, so the ten words begin at w25 — and it declares **no
`selfCleaningStatus` at all**: only `selfCleaning56Status` (w22.b15), which all 44 products of the
family mark invisible. None of the 44 declares `selfCleaningStatus`. So there is no flag to report
here. ⛔ Withdrawn: "the insert point is not pinned" and "the flag has two candidate homes" (below,
kept as the record).

Shipped on the classic, 165/175-byte and 117-byte families; it was held open on the 209-byte family
alone, because that family's ten-word insert point was not pinned and the flag had two candidate
homes.

What its captures confirm: w20/w21/w22 (setpoint, mode, power) unmoved; w35/w36 (indoor, outdoor)
+10; w25 a vane and w26.b8 the fan (the product's own map; item 13), both inside the inserted block. So the block starts after w22 and
at or before w25 — and w23, w24 or w25 place canonical w24 at report w24 or w34, disagreeing. Indoor
temperature cannot separate them (all three predict canonical w25 → report w35) and every capture
reads w23/w24/w33/w34 as zero, because nothing was switched on.

**What settles it is cheaper than catching a self-clean cycle.** Any capture from that family with
*any* w24-block feature on — Health, ambient light, fresh air — pins the insert point, because
exactly one of w24 / w34 will be non-zero, placing the whole flag block at once.

### 5. A timer, on units that publish one

Some units declare `timingPowerOn` / `timingPowerOff` (minute counts, 0–1440) and a `timingStatus`
of cancel / set / keep; **161 products declare all three.** So the attributes are common and a
reporter carrying them is likely rather than hypothetical — a timer entity would be the first in this
ecosystem.

What is missing is their **position**, and the published order does not supply it: on every model
that declares them they sit in the appended tail of the group-set list, past the point where the
list stops being wire order. A single report from a unit with a timer set, against one with it clear,
places all three at once. (The 175-byte family was checked — issue #8 — and declares no timer at all;
its app timer is server-side scheduling, and two captures differ only in the live power/energy words.
So that family cannot get a timer entity, and this waits on hardware that declares the attributes.)

★ **Checked properly 2026-08-25, and the negative is real — with two things worth knowing.** No
`timing*` attribute of any spelling appears in **any** of the eight bundled air-conditioner
descriptions (searched whole-file, not just the sections a map is generated from), so the position
cannot be inherited from a relative either.
⚠️ **The two corpora spell it differently**, which is exactly how a search like this returns a false
negative: the product catalogue says `timingPowerOn` / `timingPowerOff` (minute counts), while the
descriptions that *do* carry a timer — none of them air conditioners — say
**`timingPowerOnHH` / `timingPowerOnMM`**, hours and minutes as **separate one-byte fields**.
★ So the prediction for the first air conditioner that reports one is **two bytes, not a minute
count**. Anyone testing this should look for the pair before concluding the attribute is absent.

★ **2026-11-27 — the 209-byte family's own byte map places all three.** The "eight bundled
descriptions" above are the app's profiles; the configFile bundle (166 typeids) is another source,
and for that family it gives `timingPowerOn` / `timingPowerOff` at report w28 / w29 (16 bits,
minutes 0–1440) and group-set w9 / w10, and `timingStatus` at group-set w8.b0 (2 bits, not in the
report) — the write↔read relation holds. All 44 products of the family mark all three invisible,
and every capture, like the one fresh cloud record, reads 0. Published and consistent, never seen
set: a timer entity there still needs one report with a timer running.

### 6. The energy total on the classic family — one unit's magnitude is unchecked

The cumulative register counts **watt-hours**, settled on the 165/175-byte family against an owner's
own app (one 15-minute interval added 347 against ~1390 Wh measured; a whole day added 7516 against
the app's 7.52 kWh). The 209-byte family's register is settled as watt-hours too, by two readings of
one unit five days apart: 25,449 units is 5.1 kWh a day as watt-hours, and as hundredths of a
kilowatt-hour it would need 46 hours of running in every 24. Both families ship an Energy sensor.
The classic family's register is published on the same reasoning (it *is* the map 19 words earlier,
checked field for field), and reads zero — reported as absent — on every classic unit met so far but
one.

**That one classic unit keeps a total, and its magnitude is unchecked** — it reads ≈ 3,139 kWh, and
no reading off that owner's app has ever been compared against it. This shipped on *weaker* evidence
than the 165/175-byte sensor. **Asked for on issue #1; if the answer disagrees, withdraw the sensor
rather than defend it** — a wrong total is not recoverable once it is in someone's history.

One reading off the owner's app, beside a diagnostics download, settles it — the same way the
165/175-byte sensor was settled.

### 7. The fault decode has not met a real fault

The bitmap decode follows the vendor's own parser and the labels match the published fault list, but
no unit here has reported a fault. `errCode` gives a free cross-check when one occurs: it names a
single fault where the frame carries the set, so the bit that is set must be `errCode - 1`. Nothing
to do but keep the diagnostic in place and check the first report that arrives.

★ **The table itself is not in question.** Every published air-conditioner model declares **the
same 51 faults at positions 0–50**, with **zero** disagreements about a name, so the one shared table
this integration applies to every air conditioner is justified by measurement rather than
assumption. Past position 50 the published lists diverge, and the unit's own model names the fault;
an appliance that is not an air conditioner is named from its own model throughout.

★★ **The bit ordering has a second source too.** It was the one part of this item
resting on our own reading: which byte carries positions 0..7, and which way the bits run inside it.
An independent implementation of the same protocol decodes those frames too, and it was compared
against ours frame by frame — 8 bitmap bytes read **last byte first**, least-significant bit first
within each byte. Over every single-bit fault frame the two agree on **64 of 64 positions**, and its
fault list is **51 entries matching ours position for position**. So both halves of the decode now
have a second source.

What is left is only that no unit here has ever reported a fault, so the decode has never run on a
real one. That is a confirmation waiting to happen rather than an open question, and the first
faulted report still settles it for good.

### 8. The declared attributes that are still unreachable

A unit declares three or four times the attributes any family map carries, and every one sits where
the published map already says — so the extra readings are decoded into diagnostics
(`model_declared_fields`), membership from the device's own model, position from the map. The
user-facing ones are entities: the optional-feature sensors (item 4's gate),
the panel controls (item 36), and the air-quality suite (item 37). So have the maintenance and status
readings the vendor's own panel renders **no** control for, which is its way of saying they are a
status rather than a switch — the filter-change reminder (197 products declare it), the control-panel
lock, the two four-step air-quality ratings, what the presence sensor currently sees, the two
purification functions and the purifier's hour meter. Each takes the same three gates as the rest:
the unit declares it, its model does not mark it as hardware it lacks, and its family's relationship
to the published map is confirmed.

What is **still** unreachable is the residue with no derivable position — attributes in the appended
tail of the group-set list, which is unordered, so nothing places them. Where a run of unknowns fits
*exactly* between two placed attributes it can be laid out (five were placed that way, unanimous
across every model that declares them, and it re-derived positions already known from hardware — the
check that it works); where the fit is not exact the run is left unplaced rather than guessed, since a
wrong position decodes silently rather than failing. The remaining genuine controls (the append-region
bools and the dual-airflow read-back) are item 36's residue; everything else here reaches diagnostics
and waits on a capture of a unit with the feature switched on.

### 9. Eco, on the 209-byte family

The Eco ladder is `generatorMode`, a current limit that descends with the level (higher = more
restrictive). Two families ship it: the classic family (three level bits, established from its own
captures, at w4.b3–5) and the 165/175-byte family (two level bits at w23.b3–4, settled from issue #8
— off/L1/L2/L3 measured at 1969/1951/1798/1205 W). Both are written and read in the classic
representation so nothing above the family map knows which it is.

★ **2026-11-27 — placed, and the read confirmed against ground truth.** The 209-byte family's own
byte map gives `generatorMode` at report **w30.b8** (3 bits, codes 0–3) and group-set w11.b8, and the
one report from that family with a fresh cloud record — the file that settled its vane and fan
(`STATUS_209_RUNNING`) — reads **1 at w30.b8 where that record says `generatorMode` 1**. All 44
products declare it visible. Not shipped yet: the levels' meaning on this family is unmeasured
beyond 0/1, and writing it needs the group set to reach word 11 (the frame stops at word 7), on a
family where no write has been seen accepted. The bracket below (w4 in the shared order, report w23)
does not apply to this family.

It was open on the 209-byte family because **the shared map carries no `generatorMode` at all** and
cannot place it. The published order *brackets* it — declared by 566 products, it falls between two placed
attributes, narrowing it to w4.b1–5, which contains the classic family's measured w4.b3–5 without
having been told it — but a bracket with spare bits is not a placement. Four captures (Eco off, then
each level, one download per state) settle it. (⚠️ Off and L1 were only 18 W apart on the 165/175
capture; worth one more reading before anyone describes what L1 *does*, though it does not affect
where the field is.)

### 13. The four-sided cassette vanes — shipped provisional, awaiting one wire confirmation

The four independent louvres of a four-way cassette (52 products declare them) ship as four selects,
offered on any cabinet that declares them and written one setting at a time: `5D0F`/`0E`/`11`/`10`,
each std stop `0..6` mapped to the config's non-linear epp code. Both halves come from the
manufacturer's own device configuration (the master byte map): the write ids sit
in the same per-attribute `eppCmd` column as the nine confirmed climate ids, and the read positions
are the config's **word 6** — four nibbles filling that word, inside the report's inserted block.

⚠️ **Provisional, for one specific reason.** The write ids are as solid as the nine, but their read
position has never been seen *populated* on the wire: the one `0d12` cabinet captured is a
single-flow cassette that leaves word 6 at zero. So each is written by id and settled by its own
read-back — a cabinet that actually moves its louvre confirms the position on first use, and one that
does not retires the control. **One report from a four-way cabinet with the louvres in four different
positions confirms all four at once**, and that is the only thing still worth asking for.

★ **Where the louvres sit.** Haier's config puts them at word 6, independent of
`windDirectionHorizontal` at word 4; the two coexist in the byte map rather than sharing bits. The
presence read-guard (item 42) rests on a separate fact: four-way cabinets do not declare presence.

**Residue, recorded not parked** (all watched by the register oracle in the maintainer's tooling, which
checks every id, read position, **value encoding** and big-data word against both config families and
that every config id is accounted for):

* **The unobserved second (商空) family diverges, and nobody has captured one.** The `…2151860b57…`
  family (23 products) numbers a few controls differently in its config — its `windSpeed` is
  non-identity (`std 6→epp 7`, `std 9→epp 6`; the shipped class-wide identity map would set the
  wrong fan speed on it), and it numbers the health-airflow louvre stop `std 10` where the observed
  candy family uses `std 7`. Its report also carries ~18 more status words than candy's, so the
  `(length−125)/2` insert heuristic would miscount on it. None of this touches the observed candy
  family that ships to real units; it is fenced off because the 商空 family is a **capture target**,
  not a shipping target. The oracle WARNs on the encoding divergence rather than failing.
* **`ampereControl`** (`5D32`, second family, ~4 products) — a compressor-current limit like the ECO
  ladder, now that the config gives it a number. Held for a focused follow-up; its value semantics
  are not yet worked out. Tracked in the maintainer's oracle as declared and not yet shipped.
* **The `0d21` cassette is a SEPARATE class, not this one.** ~20 products spell the louvres
  `fourSidesWindDirection*` in their own declarations — those are class `0d21` (uPlusId `…0d21…`), a
  distinct device class with no single-parameter support here at all. Adding it is its own item (a
  `0d21` capture, its own decode), not a spelling alias on `0d12`. ⚠️ An earlier note here wrongly
  filed those 20 as a `0d12` 商空 spelling gap; they are a different class.
* **Not louvre-related but surfaced in the same sweep — ✅ settled 2026-11-27:** the ext-46 family
  read and wrote its inserted `windSpeed` at `w26.b9` with an identity enum, where its config puts it
  at `w26.b8` with high 2 / medium 4 / low 6 / auto 0, and `b9`'s span reaches the bit of
  `oxgyenSupplyMode` (the vendor's spelling). It now reads and writes the config's field. ⛔
  **Withdrawn: "the config's `w26.b8` and its fan codes are not what this family's units answer
  with."** Every capture fits `b8` exactly as well as `b9` — the only speeds ever captured were high
  and low, and their `b9` values 1 and 3 are `b8`'s 2 and 6 — so the captures could not choose; the
  config can, and it reads a running, cooling unit's 0 as auto, the default all 44 products of the
  family declare. The `b9` write sent auto as 5: by the config, fan high with `oxgyenSupplyMode`
  switched on. The 108-product twin-tower family whose 209-byte reports select extended-46 by length
  read and wrote the same; the one 231-byte product of item 39 wrote the same through the tail
  positions. Still no write to this family has been seen accepted (item 29's residue).

### 19. The still-unpositioned settings — counted per lineage, and classified by *why*

⚠️ **Count per lineage, never against one map.** Positions do not transfer between lineages, and the
compact family names its fields by Chinese label rather than by the catalogue's English name — so an
English-name membership test is structurally blind to it and reports its whole attribute set as
missing. That mistake has been made repeatedly; it is what the per-lineage table below exists to
prevent.

| lineage | products | attribute slots placed |
|---|---|---|
| compact-12 | 482 | **95.9 %** — 27 of the 28 attributes its products declare |
| shared frame (wall/floor) | 754 | 80.0 % |
| central `0d12` | 187 | 87.4 % |
| central `0d21` | 20 | 81.1 % |
| window / media | 8 | ~91 % |
| **total** | **1,451** | **83.9 %** |

⚠️ **"Placed" here means "carried by the layout this integration ships", not "position unknown".**
The two are not the same, and the gap between them is measured: of the residue, **6 attributes across
837 product-slots have a position that has been worked out and is deliberately not shipped** — three
are capability flags no product makes visible, one is contested against an attribute already placed
at those bits, one belongs to the two `japan-wall` families, which publish a frame of their own and
are read through it (item 38), and one is unanimous over four products.
Each is stored with the reason, and the test suite re-derives that reason from the shipped data, so
the day one becomes shippable the suite says so. Counting only what nothing anywhere can place, the
residue is **98 attributes over 7,118 slots**.

⚠️ **It is also a slot count across all products, and it must not be read as "any given unit is 84 %
mapped".** Most of the 1,451 are ordinary wall units declaring around twenty attributes, and they
pull the figure up. A feature-rich appliance is much further from complete: the twin-tower cabinet
this project holds diagnostics for declares **79 real attributes and 40 are positioned** — its own
description lists what the *product* supports, while the layouts published for it predate several of
those functions. That shortfall is a gap in what the manufacturer published, not one in what this
integration reads.

**The raw slot count is not the missing-control gap.** Classified, what remains is:

| why it is missing | slots | note |
|---|---|---|
| **past the last anchor** — no ordering information exists | 4,112 | only a capture places these |
| **bracketed, but the run does not close** | ~1,350 | see below — not solvable from published data |
| **derived, withheld with a stated reason** | 833 | five positions, run closed with no free parameter; each withheld on a measurement — see item 36 |
| **not in any write order** | 574 | read-only or cloud-side by construction |
| **compact-12 `echoStatus`** | 456 | its profile carries no record at all |

Much of the "not in any write order" bucket is **not a wire field in the first place**: the
manufacturer's own AC service holds per-appliance cloud records for self-learning, filter runtime,
sleep curves, countdown timers and power history. A feature computed and stored in the cloud cannot
appear in a byte map, and its absence from one is not a gap.

⚠️ **`echoStatus` is corroborated absent, not merely unfound**: the compact profile has no record for
it, the hardware silently discards a write to it on the classic family, and the vendor's own control
panel renders no widget for it anywhere. Three independent sources agree.

What settles any single one of the rest is unchanged: a report from a unit that actually has the
feature, taken with the feature in a known state — the layout prober scores against written-down
states. Nothing is waiting on this and nothing can go wrong because of it: none is surfaced, so none
can be mis-read, and a unit missing one is otherwise fully supported.

### 31. The compact family's three unproven registers

That family's 117-byte report is **decoded in full** — thirty-eight positioned fields, every one
exactly where the published description says, and **27 of the 28 attributes its products declare are
placed** (the 28th is `echoStatus`, for which the description carries no record at all).

★ **The three registers below are precisely the ones the catalogue names nothing for.** Every other
position in that description pairs with a declared attribute; these three do not, so their meaning
cannot be read off the models and has to come from a reading. They are held in the decode (visible in
diagnostics) rather than promoted to entities, checked against the three real reports from the issue
#4 unit:

* **input power** (word 3, low + high byte) — live (0 off, 15 cooling, 0 fan-only), but 15 is not
  watts while cooling, so the unit cannot be taken at face value. One reporter reading their meter or
  app beside a capture settles the scale.
* **the word-2 low byte** — an **outdoor-unit** temperature (reads ~60 cooling, stale ~59 off), *not*
  ambient outdoor air, so it is `w2_low_raw` in diagnostics rather than an "outdoor temperature"
  sensor a user would misread.
* **the word-9/10 toggles and flags** — positions published, but every capture reads them 0, so there
  is no positive confirmation of a bit until a capture exercises one.

⚠️ **Prior art does not answer these.** The independent
description of this same protocol carries **no power field at all** for this family, so it cannot
settle the scale; and its label for the word-2 byte is the *source* of the humidity-vs-temperature
disagreement recorded above, not evidence about it. Both still need one reading from a unit.

The humidity registers (word 11) read 0 — no probe — so they decode as absent and appear only on a
unit that has the sensor. No new user-facing entity ships for the 509 products this round; the
promotion bar (a reading proven and a meaning a user won't misread) is intact.

### 36. The panel control surface — the blocked residue

The panel control surface **shipped** across every group-set family, and across the compact family
via its per-attribute commands. What remains open is the residue that no source places on the
shared frame (four of the five are read on `japan-wall` units through that family's own frame):

* **five append-region booleans** — `constDehumidificationStatus`, `preventSupercooling`,
  `pvPowerSavingMode`, `uvSterilizationSwitch`, `windAvoidance`.

  ✅ **`constDehumidificationStatus` is derived with no free parameter**, along with the four
  neighbours that share its run, at the same positions on all **159** products that publish it. The
  run is bounded by a confirmed position at each end and exactly one tiling fits it.

  The width is measured rather than inferred. The catalogue publishes only each
  setting's *standard* codes, while the wire carries the manufacturer's *internal* codes, and the
  bundled descriptions publish both — so the relationship between them can be counted rather than
  assumed. Counted: a code set beginning at zero keeps its codes in **1,082 of 1,082** cases, and of
  every setting whose codes are the pair `{1,2}`, **235 of 249 occupy one bit**. The neighbour in
  question publishes exactly that pair, so its width is settled by a population rather than by
  analogy to a single other field.

  ⛔ **All five are nevertheless withheld — and the reason is a measurement rather than caution.**
  Each was checked against the shipped model bundle, one at a time:

  | derived position | why it is not surfaced |
  |---|---|
  | balanced-wind and humidity-control capability flags, display mode | **159 products declare them and every one marks them as hardware the unit lacks.** There is no unit to show them on. Both flags are `有无` — "does this model have the function" — which is a statement about the product, not a state the appliance reports |
  | the left tower's horizontal vane | **contested**: 161 of the 165 products declaring it also declare the ordinary horizontal vane, which the shared map places at exactly those bits. A placement under this name would be reading the other setting's bits on almost every unit that has it |
  | constant dehumidification | the only **30** products that show it are the two families of item 38 — the ones whose published order refutes the shared frame. A position derived from an order that contradicts the frame cannot be trusted against that frame; on those units it is read from their own published frame instead (`japan-wall`) |

  Those reasons are kept as data next to the positions themselves and re-measured by the suite, not
  written down and forgotten: if a catalogue re-sweep ever makes one of them visible, or moves a
  product off a read-only family, the test says so instead of the position staying withheld for a
  reason that quietly stopped being true.

  The other three stay unplaced, with a stated reason each: two sit **past the last setting the frame
  pins**, so nothing bounds them from above and no ordering information ever will; one sits in a run
  with spare bits the order cannot locate. Those need a capture, not more analysis.

  ⚠️ **Their positions are REUSED between product families** — one family keeps mould-proof, drying
  and heatstroke-prevention where another keeps humidity-control, display-mode and balanced-wind.
  Exactly one product declares both sets, and there the published order separates them and every one
  is marked as hardware the unit lacks, so nothing is mis-offered today. Anything shipped here must be
  family-gated the way the existing bit-reuse guard is.
* **dual-airflow** (`windDirectionVerticalL/R`, `windSpeedL/R`) — the twin-tower write positions are
  known (ext46, w1/w2), but **no report we hold reads a tower back**, so they would be write-only
  controls. Blocked on one capture with a tower vane parked non-zero (the same capture item 3 wants).

⚠️ **The per-attribute write channel does NOT rescue any of this, and that is measured rather
than assumed.** Item 42 writes central cabinets one setting at a time without needing a
position, so the obvious question is whether the same channel reaches these. It does not: across all
174 bundled device descriptions — 5,054 per-attribute command declarations, 596 distinct attribute
names — **no air-conditioner class publishes a per-attribute command for any climate attribute**. The
plain AC descriptions publish exactly one, `onOffStatus`; the two richest add twenty, all of them
voice-box functions. Every `targetTemperature`/`operationMode` per-attribute command in the corpus
belongs to a **different appliance category** (water heaters, sterilizer cabinets, steam ovens), at
different numbers. The attrID list the models publish alongside it does not cover these attributes
either. ⇒ For the wall/floor families a position is still required, and a capture is still the way
to get one.
* **`freshWindSpeed`** — read out of the published models, every product that declares it marks it
  **`writeType: G`** — group-written — and publishes **four** values, in two variants. Of the **16** products whose raw published model we hold: **3** publish
  `0 无 · 1 低 · 2 高 · 3 额定`, which **fits the frame's 2-bit slot exactly**; **13** publish
  `0 无 · 1 低 · 2 高 · 4 中`, and **code 4 does not fit two bits**. So the blocker is narrower than
  recorded — it is not the attribute that cannot be carried, it is *that one value on that one
  variant*. ⓘ **195 products declare the attribute**; the enum above is read from the 16 whose raw
  model we hold, so the remaining 179 are unmeasured, not known to agree. Settling it needs the value
  sets for those, or a report placing the field's real width.

  ★ **Measured 2026-11-27 — all 195 raw models are now on disk** (`published_models_raw.json`):
  **152** publish `{0,1,2,4}`, **41** `{0,1,2,3}`, one `{0,1,2}` and one `{1,2,4,5}`; **194 of 195**
  mark the attribute invisible. And ⛔ **"code 4 does not fit two bits" is withdrawn where a byte map
  speaks for the product:** every one of the ten shipped configFiles that carries `freshWindSpeed`
  gives it **2 bits**, and they ENCODE rather than copy — seven identity, the two `0D16`
  photovoltaic wall families std 4 → wire 3, the `0D17` photovoltaic cabinet std 5 → wire 0. So the
  published std code is not the wire value, and the slot holds every one of them. Still not
  offerable: invisible on 194 of 195, and no write of it has been seen accepted.

### 38. The AQUA/JAA wall units publish a frame of their own — read and commanded through it; power confirmed on hardware both ways, on two units; the residue is below (30 products)

A catalogue-wide audit — every product's published group-set order checked against the shared
frame's positions — found two families (12 + 18 products, the **AQUA `AQA-AX*` and `JAA-MX*` wall
units**, Haier's `日本挂2024` and `日本挂2025` device types) whose order has essentially **zero
rank-correlation with the frame** (τ ≈ 0.06, against 1.0 for every confirmed family).

✅ **Why, and what they are instead.** They do not use the shared frame at any displacement. The
manufacturer's byte map for each of the two Model IDs states a frame of its own: four settable words
(setpoint and both vanes in w1; power, mode and the boolean block in w2; fan, boost, quiet and
display in w4), sensors at w8–w9, a 111-byte report. Its report map and its write frame
(`Operation[grSetDAC].variants`, command `6001`) state the **same word, bit and width for all 30
settable attributes**, so the group set is report words 1–4 lifted out. That is the `japan-wall`
family in `wire_models.py`, keyed on the two Model IDs, never on the length.

✅ **Read side — checked against ground truth it was not built from.** The first report from any of
these units (issue #19, a `JAA-MX225AK`) decodes in agreement with the manufacturer's own cloud
record of the same unit, taken in the same minute, on **all 35 attributes the cloud reported** —
and the hand-built family reproduces the byte map field for field on it. Three encodings differ from
the shared frame and each was a silent wrong value before: the setpoint is half degrees from zero
(the classic fallback read the reporter's 20 °C as 56 °C, shown as 133 °F), the fan code is not the
standard one (auto is wire 0), and the left-right vane numbers its stops its own way.

✅ **The write frame is confirmed on hardware** (issue #19, a second `JAA-MX` unit on the
`日本挂2024` Model ID, a different unit from the first report). A `climate.turn_off` from Home
Assistant went out as this family's four-word group set (`6001`) — the family has no
single-parameter commands, so no other path exists — and the appliance **accepted it**: reply frame
types `0x04`, `0x02`, `0x06`, not refused. The status report in the `0x02` reply reads power off
(w2 bit 13 = 0), as does the latest report in the file, and Haier's own cloud record of the unit, fetched while the file was
written, agrees on every attribute it reports that the decode places (29, none disagreeing) —
setpoint, mode and fan included, so the rest of the four words went out as the unit holds them. The
file keeps no report from before the command. The owner reports power on and off both work. So the
group-set length rule (the op is the published span) holds on hardware for a third layout.

✅ **And the other direction, on the first unit** (issue #19's original reporter, the unit the family
was built from). Three commands from Home Assistant, each answered `0x02` (accepted), none refused.
The file keeps the last: cool from off, i.e. power on and mode cool, plus the up-down vane at
position 2, which this model's own published rules attach to cool (`constraints`: `operationMode` 1
⇒ `windDirectionVertical` 2; dry also ⇒ 2, heat ⇒ 7). The status report in the reply reads power on,
cool, vane wire 2, setpoint 19.0 °C. The owner reports that setting the temperature and switching on
and off from Home Assistant all work. ⚠️ What the file cannot show: only the last command is kept, so
the setpoint command itself is not in it. The 19.0 °C the unit reported when that last command was
built is a value no earlier record of the unit holds (20.0 °C in the cloud record at setup, in the
cloud record at download and in the unit's last extended report) — consistent with the owner's
account, not a self-verifying record of it. Mode was written but not changed (the unit was already
in cool); fan has not been changed.

✅ **That file disagreed with itself, and the disagreement was real: Home Assistant showed the unit
running while it was off.** The owner wrote that it was taken after switching the unit off. Home
Assistant's state and the status report said on, 19 °C, vane wire 2. Haier's cloud record, fetched
while the file was written, and the unit's extended report (`7d01`) said off, 20 °C, vane wire 8
(published 6). Those two agree on 34 of the 35 attributes the cloud reports (humidity 57 against 58).
The status report differs from the cloud in exactly the three settings the commands wrote, plus room
temperature and humidity. An off at 20 °C and vane 6 is also not what a turn-off from Home Assistant
sends: that frame is built from the unit's own report, 19 °C and vane 2.

Settled in two steps, with measurements rather than preference:

* **The status report came from a poll after the last command, in the same session as that
  extended report.** On a live unit with the same module firmware (`e_4.3.00`), a command's session
  ends with a status report content-identical to its accepted reply. That held twice out of twice,
  and the `0d12` cabinets show the same on another module. Each poll asks the extended query
  together with the status. This file's latest status report differs from the last command's reply
  (room 22.0 °C against 19.5 °C), so it is not that command's report. The reading that the file was
  saved before the next poll is ruled out.
* **In that one poll, the two reports disagreed.** In every other same-poll pair on record they agree
  on every attribute both carry: two live polls straight after a command (55 of 55), and eight other
  captures from three families (this one, the classic wall units, the `0d12` cabinets) on two module
  firmwares (`e_4.3.00`, `e_4.6.21`). Captures whose extended report was asked only on early polls
  are excluded, because theirs is not from the same poll. The status that opens a session is a **report** the module
  passes on (frame type `06`). Haier's UART standard (§6.6) lets the appliance report a change in
  full (`6D01`) or as only the changed parameters (`6C01`). The extended report and `getAllProperty`
  (`4D01`) are **answers** (§6.1–6.2). Which mechanism left this unit's report behind is not
  established; that it was behind is.

Fixed by asking: when a poll's push and its extended report disagree about a setting, the appliance is
asked `4D01` in one extra session and its own answer (frame type `02`) is the status, and the next
command is built from that answer rather than from the push (item 75). The byte-map state's merge of
the two reports was a separate fault and is fixed as well (item 74).

⚠️ Scope: power both ways on one Model ID (`日本挂2024`), on two units; a setpoint change reported by
an owner; the up-down vane moved by the model's own cool rule (wire 8 in every earlier record, wire 2
in the reply that wrote it). `日本挂2025` has not been seen.

Two readings settled from the same file:

* ✅ **"Last changed by" is not offered on this family**, because these products do not carry the
  field. The family's byte map places `opSrc` (控制命令来源) at w5 bits 0–1, with the funcModel's codes
  0 其他 · 1 遥控器 · 2 按键 · 3 网络, the same as every family. But **none of the 30 products declares
  `opSrc`** (the catalogue's per-product models, and both units' own models, 38 attributes each),
  Haier's cloud record of the unit does not report it, and both units read 0 there, one of them in
  the report that followed our own command — so the sensor would have shown "Other" for a change
  Home Assistant made. The family lists it in `withheld_readings`: not decoded, the entity not
  created, and one left by an earlier build removed.
* ✅ **The family's telemetry report (`7d01`) is decoded from the map of its own Model ID.** These
  units answer the extended-status query with an 18-word report, which no span-keyed map in
  `BIGDATA_MAPS` describes and the family's byte map does (56 fields). The published power,
  compressor, coil and air temperature, expansion-valve and actuator readings are read at the map's
  positions with the map's own scaling (the indoor coil counts half degrees from −20 °C, unlike the
  span-keyed families), keyed on the Model ID and only for a frame exactly as long as the map. ⚠️
  Both frames seen were taken with the unit off — the second just after it had stopped (discharge
  60 °C against 28 °C outdoors, indoor coil 18 °C against a 21 °C room). The temperatures are
  populated and power and the compressor read zero, so whether the firmware fills those while
  running is not known yet. A diagnostics download from a unit that has been cooling for some
  minutes settles it. What both frames do check: the map packs the report as a byte stream, so its
  16-bit values straddle words (power is the low byte of w9 then the high byte of w10), and the
  reader's convention gets that right. The expansion valve, another straddling field, reads 480 on
  both units, a typical rest opening, where the opposite convention would give 57,384. The effective
  setpoint beside it reads each unit's own setpoint. Unexplained: the outdoor coil reads 19 °C
  against 28 °C outdoor air on the unit that had just stopped cooling.

Residue, each a refusal or an absence rather than a wrong value:

* **Left-right stops are not offered** — only fixed and sweeping, the two codes this family shares
  with every other. Its stops are read (a read-only position sensor names them from the family's own
  table); offering them needs the vane select to translate per family.
* **The up-down half-range sweeps (12, 13) are not offered** — the vane select translates through
  the shared table, which agrees with this family on every other stop and has no code for those two.
* **"Swing off" on the climate card is refused on these units**: none of the 30 published models
  declares a fixed up-down position, so the model's own list rejects code 0. The up-down vane select
  stops a sweep at a position.
* The setpoint is natively half-degree; a half degree set from Home Assistant is rounded on the way
  out (item 57).
* The cumulative energy register (w6–w7) is published but not read from the status report; both
  reports seen hold zero there. The telemetry report carries it too (above).

### 39. The appended-tail settings on the other twin-tower families

The same audit showed extended-46's structure is not unique to it: **every twin-tower family** (six
families, 161 products) lists the appliance's own `windDirectionVertical`, `windDirectionHorizontal`
and `windSpeed` in the appended tail of its order, past the words the shared frame reaches. For
extended-46 the packing arithmetic plus capture-confirmed read-back settled the vane and fan at
group-set words 6/7 (item 29).

✅ **Mostly resolved — 109 of those products now have swing and fan speed.** Two of the families
publish an order that is **byte-identical to extended-46's through both anchor positions**, and every
attribute preceding them in the tail publishes an identical value set, so the packing that puts the
anchors on those bits is *the same packing*. The positions are therefore extended-46's own, copied
rather than re-derived, and they are carried in a family-keyed table
(`family_write.TAIL_POSITIONS`). Measured over the whole catalogue: **109 products gain exactly two
controls, none loses one and no position moves.**

⚠️ **Which products the table actually governs — measured 2026-11-27** (an independent review caught
this record saying "all 109"): the 108-product family (`…133000…`) reports **209 bytes**, so its
reports select **extended-46 itself** by length, and its reads and writes are extended-46's
(`test_append_region.py::test_which_listed_family_actually_uses_the_tail_positions`). Only the one
**231-byte** product (`…204042…`) decodes as a related layout, where these positions apply. Each
family's own byte map gives `windSpeed` at report word 26 bit 8 with high 2 / medium 4 / low 6 /
auto 0 — extended-46's — so since 2026-11-27 both are right: the 108 through extended-46's own
fields (item 13), the one because a tail field is written with extended-46's `WriteField`. Before,
that tail field took its codes from the shared frame's identity table, which sent auto as 5 one bit
up — high, with `oxgyenSupplyMode` on.

⚠️ Three things this did **not** fix, and all are honest residue:

* **The 231-byte product's reads.** It decodes as a related layout, which reads `wind_speed` at the
  shared map's word 21 bit 8 while its own map puts the fan at word 26 bit 8 — and its indoor
  temperature at word 45, a twenty-word insert the related layouts do not model, so its readings
  past word 24 are unconfirmed generally. One product, no report from it; not moved blind. (⛔ This
  bullet first said all 109 products read the fan at word 21: the 108 read it through extended-46,
  at word 26 bit 8, where they write it.)

* **`windDirectionHorizontal` is still absent on all of them** — but no longer for want of a
  position. ⛔ **Withdrawn 2026-11-27: "underivable … a 4-bit run … five bits into four … published
  data cannot tell those apart."** The run was counted from the fan at bit 9; the fan is at bit 8
  (item 13), which leaves bits 11–15 — five bits — exactly `oxgyenSupplyMode` (11–12) and
  `windDirectionHorizontal` (13–15), where every one of these families' own maps puts them (report
  w26.b13, group-set w7.b13). On extended-46 the fresh cloud record's `windDirectionHorizontal` 6
  reads 6 at w26.b13 (item 9's file). On extended-46 it can now be offered on the same terms as
  the vane and fan (read back where written, the write unconfirmed) and has not been yet; on the
  tail families it also lacks a read (they read at the shared positions, below).
* **8 products still lose all three controls.** One family inserts `waterWindSpeed` before the
  anchors so its positions shift by that field's width, and two `0d21` families diverge earlier
  still. Each needs its own solve or one report.

⚠️ Rule 8 residue: no unit of the two newly-reached families has been commanded. The evidence is
published order agreement plus a *sibling's* capture, which is stronger than what shipped for
related layouts — but it is not this family's own hardware.
⚠️ **Checked 2026-08-25:** those same public trackers carry no report from a twin-tower cabinet
either. Worth re-checking whenever one of those projects gains a dual-airflow user — that is exactly
how item 42 was settled.

### 41. The fan speeds — named from the vendor's own wording; Boost alone is withheld

Issue #11 exposed the shape of a defect worth stating once: the wire map's mode and fan **code sets
are the identity** — on every family that is the published map at a displacement, the wire value *is*
the standard code — so their only job is to say which codes exist, and a code missing from one does
not decode wrong, it **vanishes**. Downstream that reads as "the appliance did not report a fan
speed", not as "we do not know this code", which is why nobody noticed.

Both enums are complete against the published catalogue, and — this is the part that took the
longest to get right — **named by the manufacturer, not by us.** Its app ships an offline language
bundle whose `seasia_home.AC_*` keys are exactly this vocabulary in 18 locales, so the English for
each Chinese description is the vendor's own word. See **[`VENDOR_LABELS.md`](VENDOR_LABELS.md)**.

| code | description | vendor English | our token |
|---|---|---|---|
| 4 | 微风 | Breeze | `breeze` |
| 6 | 静音风 · 快速风 | Silent · Quick | `silent` · `quick` |
| 7 | 中高风 · 快速风 | Mid-high · Quick | `mid_high` · `quick` |
| 8 | 中低风 | Mid-low | `mid_low` |
| 3 (mode) | 健康除湿 | Healthy Dry | `health_dry` |

★ **Naming them fixed three silent collisions**, which is the half that mattered: `中高风` and `高风`
both resolved to `high` on **51 products**; `中低风` and `中风` both to `medium` on **31**; and
`健康除湿` and `除湿` both to `dry` on **20**. Two codes on one token means the reverse lookup a write
resolves through returns whichever the model happened to list first.

⚠️ **Codes 6 and 7 each carry two different meanings across products**, so the code never determines
the speed — the description does, which is how `_enum_from_datalist` already worked. Nothing here is
a code table.

**What is deliberately still out, and why each:**

* ⛔ **超强风 / "Boost" (code 0, 23 products).** Its wire value is 0, and a 0 in a fan field cannot
  be told apart from "no speed reported" without a report from a unit set to it. (⛔ The reason first
  given here — "0 is what the fan field reads on a real 209-byte report from a unit that is switched
  off" — does not hold: on that family a 0 is auto, by its own byte map, and a running unit reads it
  too; item 13.) No report from any Boost-declaring product exists to separate them.
  Withheld in **both** layers (no wire code, no keyword), because offering a speed in one layer and
  not the other is the actual hazard. **What settles it:** one report from a unit declaring 超强风,
  taken while it is running at that speed.
* **中低风 (8) and 静音风 (9) do not fit** the frame's 3-bit `windSpeed` field. They are named, so a
  unit reporting one shows it wherever the field is wide enough; the frame simply cannot carry them.
  Every product declaring either is already refused `windSpeed` control on other grounds, so nothing
  reachable is lost.
* **`medium` stays `medium`** although the vendor says "Mid" — it is in users' automations.
* **`健康除湿` is display-only**, like the window units' ECO: it shows as Dry and is not separately
  selectable, because Home Assistant has no mode for it. Reported correctly, which it was not before.

### 42. The `0d12` central cabinets — controlled, vanes included

**187 products** publish **no group command at all**. Every attribute is marked individually
settable, and their firmware **refuses the group-set frame outright** — so the group set is not
merely undeclared for these cabinets, it is unavailable. Each setting is its own command, with the
value in the payload.

**What ships:** power, setpoint, mode, fan speed, health, quiet, boost, both vane axes and the
display unit (°C/°F) — offered where the cabinet's own model declares the attribute, and each read
back from its own position in the report so it shows real state rather than an echo of the request —
plus presence-based airflow and the four-way cassette louvres, on the provisional terms described at
the end of this item and in item 13. All fifteen single-parameter ids are Haier's own, taken from
its device configuration and checked by the register oracle in the maintainer's tooling.

★ **A vane is read even where it cannot be commanded.** A vane is a position, not a switch,
and the climate entity's swing control answers only "is it sweeping" — so a vane parked at a real
stop reads exactly like one held closed. These cabinets publish as many as ten up-down stops and
eight left-right ones and report both axes in every status frame, so where an axis is readable and
not writable its position is surfaced as a reading of its own, named for the stop the unit's own
model publishes. Where the axis *is* writable the existing control already shows the stop, and the
reading is not duplicated.

⚠️ **All of that is gated on the report resolving to a layout**, which for these cabinets is not
automatic: one of them reports a block of words between its settings and its sensors that no
published description mentions, so every ordinary offset is rejected on the room temperature alone
and the appliance decodes almost nothing. That case is handled (see the 133-byte section of
[`report-layouts.md`](report-layouts.md)): the size of the report settles how big the block is, so a
cabinet resolves whether or not it can heat. ★ That last part matters — the heat-capability flag alone
answers only for a **cooling-only** unit, and two of the three such cabinets on record are heat
pumps, so the report's size is what settles the block. A cabinet reporting some *other* length with the
same shape would still need its own measurement before the same arithmetic could be trusted for it.

* **The command bytes** are the ones these appliances are observed to exchange, and the values need
  no translation: mode `0/1/2/4/6`, fan `1/2/3/5`, setpoint `°C − 16`, booleans `0`/`1` — the same
  encodings every other family here uses.
* **Several settings become several commands.** There is no word block to pack, so a change that
  touches three settings sends three ops, each separately accepted or refused by the appliance —
  which also means a refusal names the setting that was actually refused. Power leads when switching
  on and trails when switching off, so a unit is configured while it runs and stopped only after the
  rest has been applied. ⚠️ That order is a choice, not a measurement; it is fixed so it is at least
  predictable.
* **Reads are corroborated** against reports from an appliance of this exact identifier: setpoint,
  mode, fan and power all land where the published map puts them. Wrong sensor values on one of
  these means an old version — update.

★ **The two vane commands were offered on terms the appliance itself settles — and it settled them.**
This generation defines a command for each axis, and for a long time neither had been watched being
*accepted*: the reference table's other eleven were read off a real appliance's traffic while these
two were added without any capture behind them, and the one cabinet whose traffic was captured has no
vane. So they were resolved a different way, and the mechanism is worth keeping because presence
(below) uses it now.

**The up-down command is bracketed**: in the published wire order that attribute is the only one
these cabinets declare between two commands that *were* observed, and only one command number is
free in that gap — so the number is forced, and it is the number the reference table guessed. And
**both axes read back**. This channel names one attribute at a time, and the report says where each
vane is pointing, so the appliance can answer the question the moment somebody uses the control: ask
for a stop, then look at where the vane says it is.

⇒ **A provisional control is written, checked once against the appliance's own reading, and then
trusted.** If the value took, nothing more is checked. If it did not, that control is withdrawn for
good and the failure is reported, rather than leaving somebody pressing a button that quietly does
nothing. An owner then moved **both** axes on real hardware — the adjudication passed on the up-down
command it bracketed and on the left-right command that rested on the reference table alone — so
both are plain confirmed controls now, and the provisional machinery stays in place for the next
derived command.

**143 of the 187 cabinets declare an up-down vane and 91 a left-right one.**

⚠️ **One thing about these command numbers is worth stating plainly: they were watched on one
appliance kind and are sent to two.** This class covers **187 appliances in two families** — 162 of
one, which is the family every captured number came from, and **25 of another** that publishes two
and a half times as many functions. All 187 are individually written and the two families agree on
the 87 functions that matter here, so sending the same numbers to both is a reasonable expectation —
but nobody has watched the second family answer. A command is still only ever sent for a function the
appliance itself declares, and a control that does not take is withdrawn permanently, so the exposure
is one command; the point is that it is an expectation rather than an observation.

★ **That also names the most valuable single capture anyone could contribute here:** traffic from one
of those 25 appliances would place far more commands than the recording this integration was built
from, and would settle the question above at the same time.

⚠️ **`invisible` is not used as the gate** — see item 43. Membership is the attribute being declared
at all, because the parameter table is per device class while the function is per product: a cabinet
with no health module must not be offered health merely because its class defines a command for it.

#### Presence-based airflow on these cabinets — offered provisionally, on the vane terms above

One of these cabinets reports its presence mode as *on* where three identical siblings report *off*,
so the hardware is real and the reading ships. The **control** is offered too, as a select (off /
avoid / follow / on), and how it is offered matters because its command has not yet been watched
being accepted.

**Where the number comes from.** The command number is the manufacturer's own: its device
configuration for both central-cabinet families gives `humanSensingStatus` the write command
`5D23`, the same per-attribute column the nine confirmed climate ids come from. It is provisional
only because the write has not yet been exercised on a cabinet, not because the number is a guess.

**Why it is safe to offer anyway.** It is offered exactly as the vane commands were: the appliance
reports the setting's own position in every status frame, so the first use writes the command and
reads the setting back. If it took, the control is trusted from then on. If the appliance refused it
or the setting did not move, the control is **withdrawn for good** and the failure is reported — the
cost of a wrong number is one command that changes nothing. A cabinet without the sensor withdraws it
the first time anyone tries, which is the right outcome for that cabinet.

**Who gets it.** Membership is the class: every `0d12` cabinet carries the setting undeclared — the
same under-declaration that hides its outdoor probe — so the control is offered on every one except
a cabinet whose own description gives those bits to the four-way louvres (a presence control there
would be writing a vane). Whether a given cabinet has the sensor is settled by the write itself.

⚠️ **Two things are called "presence" and they are not interchangeable.** The airflow *mode* — what a
user changes — is an ordinary attribute of the main board, and that is what is commanded here. The
sensor's own enable and installation parameters are a separate conversation between the module and a
sub-board that never reaches the network, and are not something a user sets. Conflating the two once
produced the wrong conclusion that presence could not be controlled at all.

**What would settle it outright:** one use on a cabinet that has the sensor. The adjudication above
runs automatically, so nothing is asked of anyone beyond trying the control.

### 45. A multi-attribute write command exists on paper — and this generation refuses it

Item 42 sends one op per setting, because the class it serves has no group-set command. The protocol
documents a **third** shape between the two: a *set-parameters* command carrying a list of
`parameter id + value` pairs in one frame — the same per-attribute addressing item 42 uses, but
several at a time, with no packed word block and so none of the group set's whole-block hazard.
A cabinet that took it would apply "turn on, cool, fan low" in one op instead of three.

**Tested here on 2026-08-25, and refused.** Both halves were sent to a wall unit as no-ops — the
*get* form carries attribute ids and no values at all, and the *set* form carried an attribute's own
current value — and the appliance **refused both**. In between, the per-attribute command it does
publish was sent identically and **accepted**. Nothing moved on any of the three.

**Why the bracketing matters.** A refusal on its own says only that the unit declined *something*.
A refusal either side of an acceptance, from the same state, over the same connection, minutes
apart, says it declined **that command** — the difference between an appliance that is fussy today
and a command this firmware does not implement.

**The unit says the same thing out loud.** These appliances chirp when they accept a command. Re-run
as a listening test with someone standing beside it, three commands inside twenty seconds: both
refused forms were **silent** and the one it implements **beeped**. That is a second signal, owing
nothing to how we decode a reply, and it agrees.

**And the refusal of the *get* form is the one that settles it.** That form carries no value, so it
cannot be explained away by the value's width, its encoding, or which of the two number spaces a
value travels in — the three loose ends a set-only test would have left. It was refused anyway.

⚠️ **What it does not settle.** One appliance, of the wall generation — **not** the central cabinets
that item 42 actually serves, which are the ones sending several ops. They have answered nothing.
The evidence against is strong (nothing in any of the 174 published device descriptions declares
either half, the reference implementation documents the pair without using it, and hardware of a
neighbouring generation refuses both), so this is not worth a reporter's time on its own — but if a
central cabinet is ever on the other end of a probe, the same two commands cost ten seconds.

**Not a blocker for item 42.** Several ops is correct behaviour, just not the tidiest.

### 47. The lock explanations — restored and translated, with one residue

When a rule makes a control unavailable, the integration shows the reason the device's own published
model gives for it. Two faults meant most owners never saw one.

**A published model spells that record two ways**, one per serialisation — `code`/`description` on
1,423 products and **`name`/`desc`** on the 28 that arrive in the other shape. Only the first was
read, so **21 products shipped with no explanations at all** (189 sentences), and 96 more were
missing some of theirs. Twenty of the twenty-one are the compact central cabinets — `HCFI-*`,
`HCSI-*`. **477 sentences restored.**

**And 52% of the sentences that did ship were in the source language.** The English wording only ever
covered one of the two reason-code spaces, so the 700 products whose codes live in the other one
showed their owners text they could not read — worse than showing nothing, because it looks like a
fault in the integration rather than a message from the appliance. **7,261 sentences translated;
31 published wordings collapse to 20.**

Both are guarded now: a test refuses any shipped reason left in the source language, and a second
pins the fact that **a reason code is not a global key** — code `1` means "not allowed in the current
state" on 509 products and "this function is not supported" on 300, so nothing may carry a sentence
between products on the code alone.

⚠️ **What is left.** The wording is **ours**, not the manufacturer's: its own language bundle has no
text for any of these (see `VENDOR_LABELS.md`), so unlike mode and fan-speed names — which arrive in
18 locales — these twenty are English wherever they appear. They surface as free-text entity
attributes rather than through Home Assistant's string catalogue, so localising them is hand work.
**7 products still show none**, correctly: their published models declare no reasons.

### 48. The rules that locked what they only limited — fixed, and the operator with it

**Every published rule was re-read against the vendor's own bytes, and two faults came out of it.**
Both had been shipping since the rules engine existed, and both were invisible to the tests because
every fixture was written from the same understanding as the code.

**A rule that limits a setting's VALUES was making it unavailable.** A rule's action names which of
the attribute's fields it rewrites — `W` its writability, `V` its permitted values, `WV` both — and a
`V` action carries no writability at all. Read as a lock, it withdrew the control: **611 products**,
almost all of them on the up-down vane or the fan speed, triggered by an ordinary running mode. The
worst of them made **the swing control unavailable while the unit was simply cooling**, with the
explanation "not available in the unit's current state" — a sentence the model never said. The other
serialisation of the same model states the answer outright: there a `WV` action is *writable* **and**
carries the narrowed set. **1,451 attribute-state locks removed, 0 added.**

**And a rule's conditions were being combined with the wrong operator.** A trigger holds two groups —
what the write asks for, and what the unit currently reports — each with its own relation, and the
relation on the trigger combines the *groups*. It was being read as the operator over the conditions.
Calibrated against the account-scoped copy of one product's ten rules, which states the operator
plainly: it matches the inner relation on all ten and the outer on one.

**Then the engine ignored the operator anyway.** Two functions in one file evaluate a rule's trigger;
one honoured `OR` and the other, thirty lines above it, ANDed everything. An `OR` rule ANDed fires
only when both its settings travel in one command, which is to say never: **495 rules across 488
products** were parsed, valid and permanently inert — this project's own appliance among them, whose
model says switching on quiet or sleep also clears boost, and which did not.

The shipped rule bundle was built from the adapted output, so it was re-derived from the published
models for all 1,451 products; re-running that repair is a no-op. A test over the whole bundle
refuses any rule that locks a setting it only narrows, and asserts there are more than 500 such rules
to get wrong — a guard over an empty set proves nothing.

⚠️ **What is still not read, and is not a defect.** A trigger's *reported-state* term is dropped, as
the vendor's own account serialisation drops it: two rules that differ only by it arrive
indistinguishable there too, and the integration already handles the one case that matters (it
substitutes a fan speed when fan-only is selected on auto) more precisely than the rule would. And
**four products** publish two rules that set the same attribute to different values under the same
condition (`windAvoidance` and the vane positions); the model orders them by a priority nothing here
reads, so one of the two wins by list order. One report from such a unit would settle which.

### 50. The central cabinets may be several indoor units behind one address

The protocol treats a group of appliances on a shared bus behind one communication module as a
single addressable system: every frame carries a source and destination address, the module is
always address zero, and sub-units are numbered from one. There is a command to ask a system for
**how many sub-units it has and what their addresses are**, and another the appliance sends when
that set changes.

This integration sends the destination address as zero in every frame, which is correct for a
single-board appliance and is what the residential units are. For a central cabinet it may mean we
are only ever talking to the first indoor unit of a system that has several — which would explain
why a multi-unit installation appears as one device.

Nothing here can test it: it needs a central installation with more than one indoor unit on one
module. The enumeration command changes nothing if the appliance does not implement it — it is a
question, and an appliance that does not understand it simply refuses.

### 53. Presence is a MODULE-side sensor with its own pipeline — and it reports distance

The vendor's generated protocol document for `0D012`
carries a second presence pipeline beside the board's 2-bit `sensingResult`: the **Wi-Fi module's
own status frames** (§6.41 reply, §6.44 push — every 10 s in 人感模式, at once on change) include a
**`0xA0` 人感 block** — bit0 `0 无人 / 1 有人`, bit1 start/stop, bit2 antenna status, plus **the
sensed person's distance band, lower and upper bound in centimetres**. The board enables and
configures it with system-interaction frames (`0x100A` enable · `0x100B` disable · `0x100C`
parameters, sent after every handshake · `0x1011` query · `0x100F` "module asks the board to disable
its own presence logic"). `humanSensingModuleErr` on 187/187 `0d12` products is that module's fault.

Consequences:

* The board's `sensingResult` reads `0` on every `0d12` report on file — **including the issue #12
  cabinet whose presence MODE reads 3 (on) in the same reports, taken with nobody under the
  cassette.** `0` is therefore *unknown*, not "no sensor"; the state map leaves it out and the raw
  value is in diagnostics (`feature_raw`). ⛔ Do not gate anything on `sensingResult == 0`.
* Every LAN frame kind is kept with its bytes (`lan_frames`) and every uSS message of the last
  session is traced (`uss_messages`), so whether the module's `0xA0` block ever reaches `:56800`
  is answerable from a diagnostics file.
* **The experiment:** on a cabinet with presence mode on, capture with someone under it, then with
  the room empty. If the board field follows (`1`/`2`/`3` vs `0`) the vocabulary is settled; if a
  frame with the `0xA0` block appears in `lan_frames`, the module's own report — with the
  distance — is on the LAN and a presence/distance sensor can ship.
* **Outcome on the issue #12 cabinet (2026-09-01):** the reporter states the unit **has no PIR
  sensor**, and that the app's "Detecting" screen is fault detection (as read from the panel).
  Their diagnostics with the frame-keeping build: `feature_raw` `humanSensingStatus 3` (on) with
  `sensingResult 0`; `lan_frames` holds four kinds only — the 4-byte session blob, `06/6d01` 133 B,
  `04/0f5a` 103 B, `06/7d01` 147 B (item 52) — no `0xA0` block. So this cabinet cannot register the
  experiment, and it shows that the board's presence MODE field reads "on" on a unit without the
  sensor. The control was offered by the CLASS gate (`CLASS_CARRIED_ENUM_FEATURES["0d12"]`,
  `_class_carried_controls`) — the product's constraintfile lists 9 attributes and no presence,
  while the panel-embedded model fetched for this very product (the per-product panel's embedded model for `AE2C52Q00`, 39 attributes keyed by name) DOES declare `humanSensingStatus` (感人模式, writable, marked not readable). **The manufacturer's own per-model witness** (a Haier Thailand brochure the
  reporter supplied): "HUMAN SENSOR
  … *only on HCFI-36ETR32, HCFI-40ESR32, HCFI-40ETR32, HCFI-48ESR32 and HCFI-48ETR32*" — five
  models, all on the C/E-series family (`…00041410…`, shared-frame presence), none of them `0d12`;
  `HCFI-38XTR32F` is not on it. The brochure also refutes the constraintfile the other way: every
  C/E HCFI product declares `humanSensingStatus` (13CSR, 18CSR, 25ESR, 30CSR, …) while the brochure
  names five. So neither published model is a per-unit or even per-model witness for the sensor,
  and a per-product gate built from the panel would offer presence on exactly this reporter's
  cabinet. The provisional `5D23` write — the id Haier's own device configuration gives
  `humanSensingStatus` (`5D08` is `halfDegreeSettingStatus`) — offered, not yet tried on this unit —
  remains the only
  adjudicator on `0d12` (a `0001` "not supported" refusal withdraws the control); on the C/E family
  the five brochure names are the only allow-list held, scoped to one market's brochure. The
  experiment still needs a cabinet whose owner confirms the sensor is fitted — one of those five
  models is the place to ask.

### 54. Left-right vane on `0d12` — control confirmed on hardware, and the code→position map

The issue #12 reporter drove `windDirectionHorizontal` from the integration on their `AE2C52Q00`
cabinet and watched the louvre: **the `5D0C` single-parameter control works** (the vane moved), and
of the eight codes the model authorises (`0..7`), **codes 1 and 2 do nothing** while **3 = far left,
4 = near-centre left, 5 = near-centre right, 6 = far right** — four discrete stops sweeping the room
left→right. `0` and `7` were not reported (by analogy with the vertical vane, `0` fixed / `7` auto).
So the control and its adjudication (`5D0C`, per the diagnostics `single_param_ids`) are confirmed
live on a real `0d12` cabinet, and the enum's *usable* range is the middle four codes, not all eight.
This is a per-hardware observation, not a model change; it is the ground truth to check the shipped
`windDirectionHorizontal` labels against, and the first confirmation that a `0d12` L-R vane command
moves the actual louvre (the four-sided cassette sweep, item 13, is still unobserved).

### 55. What the unit is doing (`hvac_action`) is undecidable in auto on a heat pump while the compressor runs

The climate entity reports what the unit is *doing* -- cooling / idle / drying / heating / fan / off
-- from the extended report's compressor flag; Home Assistant badges the tile-card icon with it and
prints it under the temperature in the thermostat card. Two gaps, both left as honest unknowns
rather than guesses:

- **Auto on a unit that can heat, compressor running.** Nothing decoded says which way the
  compressor is pumping. The extended report carries a reversing-valve field
  (`four_way_valve_status`), but every capture to hand reads it as "not reported" (2), and its
  polarity -- whether 1 means heating -- has never been observed. So the action reads unknown
  there; idle, and the explicit modes, are still decided. On a cooling-only unit auto reads
  cooling, because nothing else is possible.
- **Units that answer no extended query.** Off and fan-only are decided from the status report;
  cool / heat / dry read unknown rather than echoing the mode, because "cooling" on an idle unit
  is precisely the wrong answer the badge exists to avoid.

**What closes the first:** one extended report from a heat-pump unit that is heating (mode heat,
compressor running) whose reversing-valve field reads 0 or 1 -- that fixes the polarity, and auto
can then be decided from it. Defrost (`defrost_status`, same actuator word) can be published as
`defrosting` the same way once one report shows it at 1.

### 59. ⓘ A THIRD presence parameter exists in the SDK: the occupied→unoccupied DELAY (2026-09-06)

Haier's own `wifibase` SDK manual (`catalogue/haigeek_refdocs/wifibase/`, §九 `uhepp.h`) declares three
radar/人感 events on the module↔board UART:

    UHEPP_RADAR_STATUS_GET       获取感知状态
    UHEPP_RADAR_STATUS_SWITCH    人感开关状态切换
    UHEPP_RADAR_SET_DELAY_TIME   ★ 设置人感有人到无人的延时时间

We ship the presence **mode** (off/avoid/follow/on) and read `sensingResult`; the **delay time** —
how long after the room empties before the appliance treats it as unoccupied — is a parameter we have
never seen, in the byte maps or on the wire.

⚠️ **Do NOT ship anything from this.** It is an SDK API surface, not a wire encoding: there is no
attribute name, no `5Dxx` id and no byte position here, and no evidence our AC's board implements these
events. It is recorded so that if a delay-like field ever turns up in a configFile or a capture, its
meaning is already known. Related: memory `presence-sensor-is-module-side-with-distance`,
`docs/LEFTOVER_UNKNOWNS_2026-08-31.md` §A2.


### 60. ⓘ The appliance announces its own key rotation on `:56800` — an unhandled message type (2026-09-08)

While a controller is connected, the appliance sends an unsolicited message with **info type 6**
(`info_code 0xEA66`) when its key version changes. It is **header-only — an empty payload** — and is
rate-limited to roughly one every five minutes. There is also a controller→appliance **type 4** that
asks the appliance to refresh its key, answered with a **type 5** whose body is encrypted under the
session key with the framing the integration already implements (`BE16 length ‖ data ‖ padding`,
AES-CBC). The handshake types we do implement are 0–3, so **types 4, 5 and 6 are all unhandled**.

Today the integration learns about a rotation only when biz-data fails to decrypt, and then re-keys.
The appliance is willing to say so directly, and because the type-6 message carries no payload it
remains readable with a stale key.

⚠️ **Do not build on this yet.** Three things are unsettled: the message does **not** carry the new
version (that arrives in the next handshake reply, which is fine — we already know how to re-key,
what we lack is the trigger); it is unconfirmed on the firmware our reference units run; and the
coordinator polls in short sessions, so a five-minute-debounced push will usually fire with nobody
connected.

▶ **The free first step is in place:** every message read in a session is traced with its **info
type** (`uss.collect_session_blobs`), kept by the coordinator and exported as `uss_messages` in
diagnostics, beside the frame ledger (`coordinator.lan_frames`). Two gaps remain: only the last poll
session's trace is kept, and a message skipped while the handshake waits for its own reply
(`uss._await_message`) is never traced. If one of these messages is ever seen, its bytes settle the
rest.

### 61. ⓘ "i-Feel" (the handset measuring room temperature) is not visible to us — a caveat on `indoorTemperature` (2026-09-08)

On many Haier remotes, a handset button makes the **remote** measure the room temperature and the
appliance follow it instead of its own sensor. Asked whether we can see it: **no**, and the search
that says so was scoped as follows.

* **All 228 distinct attributes** across the 23 air-conditioner families in the published device
  models were listed with their descriptions. The only temperature attributes are
  `targetTemperature`, `indoorTemperature`, `outdoorTemperature` and `tempUnit`, plus comfort flags
  (`autoTempCtrlStatus`, `constDehumidificationStatus`, `tempHumidDisplayMode`, `dualCtrlStatus`).
  **Nothing indicates which sensor feeds the control loop.**
* Nine Chinese HVAC terms for the concept (控温点 · 感温点 · 测温点 · 回风感温 · 温度来源 · 温度补偿
  · 温控点 · 控温方式 · 温度控制方式) appear **nowhere** in the published models, the byte maps, the
  vendor documentation set or the UART protocol specification.
* ★ **The control that makes this a real negative:** Haier *does* model "control method" where it
  wants to — **`humidityCtrMode` 湿度控制方式** exists. There is simply no temperature equivalent.
* The vendor documentation set contains **no infrared protocol material** at all; the few mentions of
  遥控器 are onboarding instructions ("set the remote to cooling mode") and a product category.
* One reference unit declares 87 attributes, of which two are temperature.
* ⛔ Not covered: the per-product panel bundles.

⚠️ **Do not mistake `opSrc` for it.** `opSrc` (控制命令来源) enumerates `0 other / 1 remote /
2 keypad / 3 network` — the source of the last **command**, not of the temperature reading.

⚠️ **The caveat that matters for us.** The handset sends its reading to the appliance over infrared,
and the appliance substitutes it for its own sensor internally. Nothing new appears on the wire —
`indoorTemperature` is reported as usual, with **no indication that its source changed**. So while
i-Feel is active our sensor may be reporting **the remote's location, not the unit's**. Worth a
README line if a user ever reports the reading moving on its own.
⛔ Nothing to implement: there is no attribute to read.

▶ **One cheap test (a hypothesis, not a claim).** If the handset transmits its reading as an infrared
*command*, `opSrc` may flip to **1 (remote)** periodically while i-Feel is on with nobody touching
the remote — an indirect indicator. It is equally possible the appliance treats those frames as
telemetry and never updates `opSrc`. The test costs nothing: enable i-Feel, leave the remote alone,
and watch `opSrc` across two diagnostics downloads.

## Reference — not open items

Kept because each looks like something to "fix" until you know why it is the way it is.

⛔ **Not on the central cabinets, and that is settled rather than untested.** The communication
standard states that a multi-appliance system *must* use the interactive conversation mode, and
those cabinets use the simpler one where the module asks and the appliance only answers — which
their own refusals confirm. So an appliance of that class is not one of these systems, however many
indoor units a building has. This needs hardware that actually talks the interactive mode.

### 85. ✅ SETTLED — diagnostics mask identifiers inside the frames, not only under their own key

**2026-12-18, issue #23.** The reporter noticed it before posting their diagnostics: `device_id` was
redacted in `entry`, but the raw frames carried the same ID as ASCII at bytes 40–51. They masked those
bytes by hand. A decrypted frame opens with an 80-byte envelope, and some Wi-Fi modules carry an
identifier as text in its header:

* **Issue #23's module** (`e_2.5.14`, SDK 1.00) sends its reports in the layout of the outbound op
  request: `00002715`, 36 zero bytes, the device ID as ASCII in a 32-byte field, then a BE32 counter
  and a BE32 length. All 8 envelopes its diagnostics kept use it: reports, command answers and a
  refusal. Diagnostics keep only the latest frame of each kind, so that is 8 frames, not a session's
  worth. One of issue #12's captures (module `e_4.6.21`) uses the same layout.
* **Issue #21's module** (`e_20.0.2`) puts a 10-character id in a TLV (`06 0a`) of the common
  `…4e56…` header. Its files carry two different values, so whether it is fixed per unit is not
  known.
* **The rest carry no text.** Of the 124 envelopes in the maintainers' capture corpus (every
  envelope recorded as hex in 34,793 files; frames recorded from the EPP header onward were not
  counted), 97 have no printable run longer than `NV`. That includes this project's own units.

Every frame diagnostics keeps (`last_raw_status`, `last_raw_extended`, `lan_frames`, each command's
reply) is kept as hex, and redaction by key cannot reach inside a value.

**What ships.** The finished file is masked by value (`diagnostics.mask_device_id`). Any run of six or
more printable bytes in an envelope header (bytes 4–71 of a `0x2714`/`0x2715` frame) becomes `X` at
its own length. That covers an identifier the entry does not hold. In every hex string, the device
ID's ASCII (any case) and its raw bytes are masked the same way. Case and every other byte are kept,
so every offset still holds. Any other string has the ID replaced by the redaction marker. Run over
the corpus, the header rule masks exactly the three identifiers above, in 27 envelopes, and leaves
the other 97 unchanged. Run over the reporter's nine kept frames with an ID planted where theirs was,
the result matches their hand-masked frames byte for byte. It does the same with no ID or a different
one given. Each rule has a test that fails without it. Beside them, a `…4e56…` header passes
unchanged, and so do text in a frame's body and a uPlusId sent as text. The debug log is not masked:
it names the device in its own lines, and `SECURITY.md` asks for pasted logs to be scrubbed.

### 81. ✅ SETTLED — the installed copy imports its two helper libraries relatively; nothing is added to `sys.path`

**Raised 2026-11-26** in the approving review of hacs/default#13895, as a suggestion for a future
release: the generated `__init__.py` put `vendor/` at the front of `sys.path`, so `haismart_hrdp`
and `haismart_extractor` became top-level modules for the whole Home Assistant process — a copy
installed there would shadow ours, and ours would shadow it.

**What the build does now** (`scripts/build-hacs.sh`, step 5): the generated copy reaches the
libraries as `custom_components.haismart.vendor.*`. The build writes `vendor/__init__.py`, rewrites
the integration's `from haismart_hrdp …` / `from haismart_extractor …` to `from .vendor.… import …`
(48 statements, in 15 modules, some inside functions), and fails if any absolute import of either
library is left anywhere in the generated copy — read from the syntax tree, the libraries included,
which import within themselves relatively. The source under `packages/` keeps its absolute imports:
its tests and a source install (`scripts/install-dev.sh`) resolve them against the packages.

**How it is checked:**
* `tests/test_generated_copy.py` (six tests) imports every module of the generated copy in a fresh
  interpreter with a finder that refuses any top-level import of the two libraries, and checks that
  nothing is added to `sys.path`, that both libraries load under the integration, and that every
  relative import resolves — including the ones that run only inside a function. All six fail
  against the earlier, shimmed build; a missing lazy-import target and a `sys.path` append put back
  under another name are each caught (mutation checks, 2026-11-27).
* `scripts/test.sh` runs the whole integration suite a second time, against the generated copy
  (`HAISMART_TEST_TREE=generated`, the repo root as the only pythonpath; `tests/conftest.py` refuses
  to start if it finds the source copy instead, and points the tests' own library imports at the
  bundled modules). CI gates the second report for skips like the first.

**What users see:** the libraries log under the integration's name
(`custom_components.haismart.vendor.haismart_hrdp…`), so Home Assistant's *Enable debug logging*
switch and a single `custom_components.haismart: debug` line now cover them; `TROUBLESHOOTING.md`
and the bug-report template say so. Before, that switch left the protocol library's lines out,
because the manifest declares no `loggers` and Home Assistant adds only the integration's own
package. A source install still logs them as `haismart_hrdp` / `haismart_extractor`.

### 67. ✅ SETTLED — air temperatures use one plausibility band in every family

Surfaced 2026-09-13 while building `haismart_hrdp.ac_view`: the room and outdoor air temperature
was vetoed by two different bands depending on the family — the classic family's `uss._sensor_temp`
at **−70 … 150 °C**, every `wire_models` family (ext-36, ext-46, compact-12, `0d12`, `japan-wall`) at
**−30 … 70 °C** — so a 100 °C outdoor reading was published by one family and dropped by another.

**Fixed 2026-11-08: one band for air, in every family** — `wire_models._PLAUSIBLE_AMBIENT_C`,
**−40 … 70 °C**, applied by both paths and reproduced by `ac_view`. The floor is −40 °C rather than
the wire families' −30 °C, because heat pumps run, and report outdoor air, below −30 °C, and the
classic family showed those readings before. The ENGINEERING readings (coil, discharge, defrost)
are a different quantity and keep `uss._PLAUSIBLE_TEMP_C`, −70 … 150 °C, everywhere — a narrow band
once dropped a real 80 °C discharge reading.

Checked as the item asked: the vendor-decoder oracle (`tools/re/oracle_sweep.py`) gives
byte-identical output before and after, `decoder_equivalence` and its shim are unchanged, and all
53 stored reports decode identically — no capture holds an air reading in the range the two bands
disagreed on. A test pins both families to the same answer at both edges.

### 69. ✅ SETTLED — the translation check compares values, not only keys

Raised 2026-09-13 by item 68, which found an English string reworded with all 30 locales left on the
old wording, and CI green.

**Fixed 2026-11-08.** `scripts/check-translations.py` checks VALUES too: `scripts/translation-sources.json`
fingerprints, for every key, the English and each language's text as last recorded. When the
English moves, the check fails and names every language still carrying the text it had before;
when every language has moved as well, it still fails until `--record` accepts the new state, so
the next English change is compared against the right translations. A new key or a removed one
needs `--record` too. CI's lint job and `release.sh` already run the script. Tests check it against
known answers in a copy of the component. ⓘ The baseline was recorded from the files as they stood,
so it vouches for every change from now on, not for drift that happened before.

### 73. ✅ SETTLED — a server error is an outage, not a refusal; the key refresh retries it

When a localKey rotates and the re-fetch fails, the integration retries quietly for up to 30 minutes
if Haier could not be **reached**, and asks for a reauth at once if Haier **refused**.

**Fixed 2026-11-08: an HTTP 5xx now counts as Haier failing to answer, not refusing.** A non-200
reply raises `CloudHTTPError`, which carries the status, and one helper —
`haismart_extractor.cloud.cloud_unreachable` — decides "unreachable" for both callers: a connection
that never completed, a 5xx, or a 408/429 (the server timing the request out or throttling it). The key refresh retries quietly on it, and the sign-in form says
"cannot reach Haier" rather than "check your password". Any other 4xx, or a non-zero `retCode`, is
Haier answering, and stays a refusal.

**By design, unchanged:** a broker that refuses by hanging up is treated as the network for the
grace period, then escalates, since a refusal can look exactly like that. MQTT's own "server
unavailable" (`CONNACK` return code 3) counts as unreachable, and the grace period's clock is kept
per configuration entry.

Also noted, not a defect: a unit asked for extended status that never answers holds the session for
the full read timeout on each silent cycle (4.0 s, against the 0.6 s idle window); on a unit that
has never answered, three silent cycles per query form stop the query.

### 77. ✅ SETTLED — the device lookup no longer uses the call Home Assistant deprecated

**Found 2026-11-08** on the owner's box: Home Assistant 2026.10 deprecates the unscoped
`device_registry.async_get_device(identifiers=...)` (removed in 2027.8), because identifiers are
now unique only within a config entry. **Fixed:** the coordinator's device lookup uses
`async_get_device_by_identifier(identifier, entry_id)` where Home Assistant has it and the old call
on releases that predate it. A test stubs the new lookup and makes the deprecated one fail, so the
check also runs on the older Home Assistant of the local test environment. The tests' own lookups
go through each entry's devices (`async_entries_for_config_entry`), which every release supports;
reading `device_registry.devices` as a mapping, as they first did, is deprecated in 2026.10 as well
(item 78).

### 78. ✅ SETTLED — CI tests the Home Assistant cores people run, and fails on what those cores report

**Found 2026-11-11.** CI installed Home Assistant unpinned on Python 3.13, which resolves to
2026.2.3 — the newest core Python 3.13 can install. Home Assistant 2026.10 and 2026.11 need Python
3.14, so nothing tested the releases users run. Against 2026.10.4 the integration suite had 15
failures and 58 errors; on 2026.11.1 it did not start. And on 2026.2.3, 11 tests had been skipping
in CI all along: the 10 DHCP-discovery tests (they took `DhcpServiceInfo` from the DHCP component,
which needs `aiodhcpwatcher`) and the ARP host lookup (`aiodiscover`). The old gate counted
collected tests, so a skip passed it.

**What the newer cores report against the integration, now fixed:**
* Home Assistant logs a report whenever a config flow schedules its own reload of an entry that has
  an update listener — a discovery that moves the host, a reauth, a reconfigure — and marks it to
  stop working in 2026.12. The report is about the listener being registered: ours reloads only when
  the options change, and those flows change the data, so the entry was reloaded once. ⛔ Withdrawn:
  "the listener and the flow reload the entry twice" (said here and in `const.py` when this item was
  first written; an independent review read the listener's early return). Where the core has a
  self-reloading options flow (`OptionsFlowWithReload`, 2025.8+), that does the reload and the entry
  registers no listener (`const.OPTIONS_FLOW_RELOADS`); older cores keep the listener, and none of
  them raises over it (the raise arrived in 2025.9, checked against every release's
  `config_entries.py`).
* 2026.11 renames the climate and water-heater temperature members to `native_*`, serving the old
  ones until 2027.11 with a log line for each class that provides them. Each entity class provides
  the set its core defines, never both.
* The DHCP component no longer re-exports `DhcpServiceInfo`; the type comes from
  `homeassistant.helpers.service_info.dhcp`.

**The harness:** 2026.11 publishes its fixtures as `pytest-homeassistant` (earlier cores pair with
`pytest-homeassistant-custom-component`); the tests import the helpers through
`tests/ha_compat.py`. 2026.11 swaps `httpx` for `httpx2` on first import and refuses if `httpx` is
already loaded, so respx's plugin is left out, as `pytest-homeassistant` documents, and the two
library suites leave out the Home Assistant plugin. The diagnostics handshake probe tried to connect
in every diagnostics test — `pytest-socket` blocked it, the probe caught the error, and newer test
packages fail the test — so an autouse fixture answers it as an unreachable unit.

**The gates:** three CI lanes (2026.2.3 on Python 3.13, 2026.10.4 and the latest on 3.14), weekly
as well as on every push; `scripts/check-junit.py` fails the run on any skip, and on a run in which
nothing executed; and the integration suite fails when Home Assistant logs a deprecation against
`haismart` during the run. That gate looks for `haismart` in the message, the logger name and the
attached stack, because a report Home Assistant cannot attribute ("Detected code that reads the
deprecated `HaismartClimate.target_temperature` …") names the integration only through its logger
(`custom_components.haismart.climate`). It was shown to fire by putting the old climate members and
the listener back on 2026.11.1, and by a test reading `target_temperature` there, which the
message-only match let through. Without Home Assistant every test file is left out (each needs it,
directly or through the integration's modules) and the run ends with a notice. Verified on
2025.1.4, 2026.2.3, 2026.10.4 and 2026.11.1, no skips.

### 74. ✅ SETTLED — the byte-map state no longer lays the older report over the newer

`coordinator._model_state` decoded a status report and then **updated** the result with the last
extended report (`7d01`). 60 of the 92 bundled Model IDs with a `7D01` map place status attributes
there too: 28 air conditioners and 32 other classes (washers 14, refrigerators 12, water heaters 2,
four others). A command's reply carries a status report and no extended one, so the extended report
on hand was from the poll before the command, and it put the old values back until the next poll.
Reproduced live: a reply of 24 °C under a last extended report of 23 °C. On an air conditioner that
reached diagnostics only (issue #19's `appliance.model_state` read off at 20 °C beside a state
reading on at 19 °C). On another class it would have reached the entities. The extended report is
now merged underneath, so the status report wins wherever both place an attribute.


### The layout prober is told what the captures were

The prober is the *second* thing to run: an unfamiliar report is first matched against
the offsets its nearest published relatives use (item 23), and the prober handles only what survives
that. Its output is a shortlist to verify, not a result. `probe_layout` scores against
`stated=[StatedState(...)]` — what each capture was known to be — as heavily as the device's published
values, so on two real reports where 77 of 83 candidates tie on plausibility alone, the stated states
separate them, and a reporter's "cool"/"fan-only" work without anyone knowing the model's codes. The
report form has one box per capture, `scripts/probe-diagnostics.py` takes them with `--state`, and
diagnostics dumps `digital_model.reported_values`. What is *not* solvable from here: the search inside
diagnostics runs unaided, because Home Assistant cannot know what state a unit was put in — the states
have to enter from the issue.

### The one rule we decline to honour

`locked_attributes` decides which commands a unit discards (fan-only shows no setpoint; boost and
quiet refuse in the modes that discard them; a faulted unit accepts only power and mode). It drives
*command refusal*, **not** entity availability — that was the bug item 24 fixed. Rules are fetched
per device and merged onto the shadow (which carries no rules); a device with no published rules gets
none, which locks nothing.

Two carve-outs are deliberate. A model marks nearly everything unwritable **while the unit is off** —
including `operationMode`, which is exactly what turns a unit on and which real hardware accepts — so
that rule describes an app greying its own buttons, not what the unit discards, and is skipped (the
self-clean half, which really does hold the unit, is honoured). And the preset control is evaluated
as though no comfort setting were on, because a preset write clears its siblings and a rule letting
sleep lock boost would strand the control meant to undo it. Writes are never gated on any of this;
only availability was, and that is now a refusal instead.

### 43. `invisible` marks hardware a unit lacks — but it is NOT a control gate

**Investigated and closed 2026-08-25. The fix was written, it broke a test, and the test was right.**

**The observation that started it, which stands:** `switch.py` creates the five core toggles
(strong/quiet/health/sleep/lamp) gated only by `supports_field`, which never consults `invisible` —
while the panel controls ten lines below it *do*. `button.py`, `sensor.py` and `climate.py` share the
ungated pattern. On paper that is the phantom-feature bug on the control side.

**The counter-example that closes it.** Gating `supports_field` on an explicit `invisible` mark
immediately withdrew **left-right swing** from the owner's own unit. Its product `AAC1UKZ01` marks
**`windDirectionHorizontal` invisible** (one of 25 invisible attributes of 39) — yet that control was
**shipped and live-verified on that exact hardware**, tracking the handset through
auto → position_4 → fixed.

⇒ **The vendor's `invisible` flag says the unit has no horizontal vane. The unit has one.**

★★ **So the flag is not "this hardware is absent" in the sense a control gate needs.** The asymmetry
decides it:

| | trusting `invisible` | not trusting it |
|---|---|---|
| **sensor** | may hide a real reading | a phantom sensor reading a constant zero |
| **control** | **removes a working control** — demonstrated | offers a control that may do nothing |

For a sensor the flag is worth trusting; for a control it is not, because the failure is worse and we
have a concrete case of it firing wrongly. **Leave the controls ungated.**

★ **What genuinely came out of this, and is worth keeping:**
* **`invisible` and group-set order membership are independent** — measured across the published
  models: **2,156** attribute slots are invisible *and still in their product's order*, **0** are
  invisible and absent from it. Order describes packing, `invisible` describes hardware. Never
  substitute one for the other (this is why the F6 order gate filters no absent hardware, by design).
* **`invisible` is unreliable per-attribute**, at least for `windDirectionHorizontal` on `AAC1UKZ01`.
  ⚠️ That should temper how far the optional-feature gate is trusted, though the risk there
  (a hidden sensor) is mild and no case of it is known.
* The tree was left unchanged and the suite stayed green.

# Settled

### 68. ✅ SETTLED — the setup and repair copy no longer calls every appliance an "air conditioner"

Raised and settled 2026-09-13. **38 English strings** named the appliance as an air conditioner —
every config-flow step title and description, five errors, four aborts, the poll-interval help and
the three key-rotation repair issues — each mirrored across **31 locales**.

✅ **Done, 1,052 strings across 30 locales plus English.** ⛔ **Not by find-and-replace, and the
first attempt proved why.** Substituting a "device" word wherever the AC word appeared produced
grammatical wreckage in the inflected languages, because the replacement noun usually has a
different gender and everything agreeing with it then has to change too: pl *"To urządzenie jest już
**konfigurowany**"*, cs *"Toto zařízení **byla přidána**"*, el *"**Όλα οι** συσκευές"*, and a
malformed *"urządzenie**owi**"* invented by suffixing a case ending onto the wrong stem.

⇒ ★ **The rule that made it tractable: choose a replacement noun of the SAME GENDER as the word it
replaces, and all of that agreement stays correct by construction.** cs/sk *klimatizace/klimatizácia*
(fem) → **jednotka** (fem) · pl *klimatyzator* (masc) → **sprzęt** (masc) · ru *кондиционер* (masc,
hard) → **прибор** (masc, hard — the identical declension class, so a 1:1 map per case) · el
*κλιματιστικό* (neut) → **μηχάνημα** (neut, so every article is untouched). Where gender already
matched, the obvious word was kept (de *Gerät*, fr *appareil*, uk *пристрій*, bg *уред*).
⚠️ Czech and Slovak still needed the **case** pinned per context — case cannot be read off the noun
alone, and *klimatizace* is simultaneously nominative and genitive — so those two carry an explicit
30-context map rather than a bare noun swap.

✅ **Checked rather than assumed:** a before/after fingerprint of **8,897 strings** across all 31
files confirms **every `{placeholder}`, every `**bold**` run, every backtick and every newline is
byte-identical** — only nouns moved. `check-translations.py` 287 keys × 31 files in parity, and the
diff is 2,260 insertions against 2,260 deletions, i.e. line-for-line with no structural change.

⇒ **Two by-products worth keeping:**
* ⛔ **A STALE TRANSLATION THE SWEEP FOUND BY ACCIDENT.** `issues/unknown_report_layout/title` was
  reworded to "this appliance's status format" in English some sessions ago and **all 30 locale files
  were left saying "air conditioner"** — nobody noticed, because the parity check compares KEYS, not
  values. Thai had a second one (`config/step/host/description`, which names the appliance where the
  English uses a `{device}` placeholder). Both are now correct.
* ⚠️ ★ **`scripts/check-translations.py` cannot catch this class of drift at all** — it enforces key
  parity only, so an English rewording that skips the locales passes CI silently, and a partial
  locale rewrite would too. **A value-drift check is the real open item here**, and it is what would
  have caught the stale title above years earlier. Filed as the remaining work, not done.

⚠️ **A second QA pass found three artifacts the substitution itself introduced, and none of them
would have been caught by reading a sample** — they were found by scanning every locale
mechanically:
* **Dutch pluralises `airco` with an apostrophe** (`airco's`), so the noun swap produced
  **`apparaat's`** in three strings; the correct plural is `apparaten`.
* **Dutch pronoun gender:** `airco` is a *de*-word and `apparaat` is a *het*-word, so two `hij`
  referring to the appliance had to become `het`. ⓘ The other four `hij` in that file refer to
  *de sleutel* (the key) and are correct — which is why this needed reading, not replacing.
* **Indonesian capitalisation:** `AC` is capitalised at sentence start, so a word-for-word swap left
  **13 strings beginning `perangkat`** in lower case.
⇒ ★ **The general lesson: a noun swap has to answer for the noun's MORPHOLOGY (plural form, case) and
for everything that AGREES with it (articles, pronouns, participles) — and for its CAPITALISATION,
which is invisible until the word lands at the start of a sentence.**

ⓘ The translations remain machine-written and not natively reviewed, exactly as before this change;
corrections from native speakers are welcome. The tool that did the rewrite, with the per-language
reasoning inline, is `delocalise_ac.py` (session scratchpad, not shipped).

### 71. ✅ SETTLED — air conditioners kept their own write path

Raised as issue #15 and settled 2026-09-15. Turning an air conditioner off from Home Assistant
failed with `onOffStatus='0' not in allowed ['false', 'true']`, and nothing reached the unit.

**The cause was one gate keyed on the wrong condition.** When the byte-map decoder arrived, every
appliance gained a decoder built from Haier's published map. Air conditioners already had a
hand-built one, and the READ side keeps them on it. The WRITE side asked a different question:
`model_write_fields()` was gated on "did the byte map decode this report" rather than on "is this
an air conditioner", and an air conditioner's report decodes both ways. So a change made of
model-writable fields alone was routed to the byte-map write path, which speaks a different
**representation** (the model's published values, not raw EPP) and builds a different **frame** (a
single-parameter write, not the group set).

⇒ The gate is now the same condition the read side uses, so the two cannot drift apart again.

⚠️ **The blast radius was per family, and it was not small.** 26 of the 28 air-conditioner families
in the shipped bundle mark `onOffStatus` writable, so power was diverted on almost all of them —
including the hardware this project develops against. On a `0d12` commercial cabinet, whose byte map
marks 42 attributes writable, **eight of its declared controls** were diverted: power, setpoint,
mode, fan, both vanes, quiet and boost. A setpoint failed differently from power and is the sharper
illustration — 22 °C is EPP 6, so the byte-map validator rejected an ordinary temperature as out of
range `[16, 30]`.

⇒ ★ **Turning on appeared to work, which is why this looked narrower than it was.** Setting a mode
carries `operationMode` as well as power, and most families do not mark that attribute writable, so
the whole change fell back to the air-conditioner path by luck. `climate.turn_on`, a single-field
change, was refused exactly like `turn_off`.

⛔ **Refusing the write was only the visible half.** Teaching the validator to convert `0` to
`"false"` would have let the change through — and then sent it as a `5Dxx` single-parameter write,
which is unconfirmed on the classic families: their published write type is group-only for every
attribute but power, and a live probe found the setpoint id refused by the appliance while the
power id was accepted, on the same unit in the same session. Making the values agree would have
replaced a loud failure with a quiet one.

⇒ ★★ **Two blind spots in the suite let this ship, and both are now closed by
`test_ac_write_path.py`.** No air-conditioner test set a `uplus_id`, so no air-conditioner test ever
loaded a byte map; and the shared model fixture omits `invisible_attributes`, without which the
declaration gate returns nothing and the byte map decodes nothing. Either alone was enough to hide
the gate. **Every test in that file fails against the old code** — checked, not assumed.

### 70. ✅ SETTLED — swing moved to Home Assistant's modern shape: one control per axis

Raised and settled 2026-09-13, from Home Assistant's own developer documentation:

> *"This should only be implemented if the integration has independent control of vertical and
> horizontal swing."* — on `SWING_HORIZONTAL_MODE`

**We do have independent control** — the axes are separate fields on the wire
(`windDirectionVertical` w1, `windDirectionHorizontal` w4) — so HA's intended shape applies:
`swing_modes` = off/on for the up-down axis, `swing_horizontal_modes` = off/on for the left-right
one. The four-way `{off, vertical, horizontal, both}` is HA's **legacy** shape, for integrations
that can only move both axes together.

⛔ **Two wrong shapes preceded this, and both were structural rather than careless.** The four-way
*plus* a horizontal control (shipped for a while) gave `windDirectionHorizontal` two owners that
fought and put two swing dropdowns on the card. The four-way *alone* meant asking for one axis
silently commanded the other — and since the field is the vendor's position enum, that flattened
health-airflow settings and knocked vanes off their stops. ⇒ ★ **One control per axis removes the
whole class of problem by construction: each control writes exactly one field.**

✅ **And a guard is still needed on top of it**, which is the part that is easy to miss: several
codes READ as sweeping (the alternate sweep, the half-range sweeps), so re-asserting `on` over one
would flatten it to the plain sweep. An axis already in the asked-for state is therefore not
written at all.

⚠️ **BREAKING for automations.** `swing_mode: both|vertical|horizontal` no longer exists; the
migration table is in [`behaviour.md`](behaviour.md#swinging-and-pointing). An automation sending an
old value now fails loudly rather than moving a vane it did not mean to, which is the right failure.

ⓘ The vane **selects** are unaffected and remain the only control that reaches the fixed stops and
the health-airflow modes — neither swing shape expresses those.


**49. A refusal names its own reason, and it is reported in the manufacturer's own words.** Done.
An appliance that declines a command answers with a code saying which rule was broken, and each
product publishes its own table of those codes — this integration ships all of them, translated, and
now reads the code off the refusal and renders that product's sentence. ⚠️ Never a global lookup: the
same number means different things on different appliances, so a code a product does not publish is
reported as "the command was not recognised" rather than borrowed from another product. The reader is
held to a refusal recorded from a real central cabinet, which carries the flag that says a checksum
is followed by a CRC — a shape no hand-written fixture had. ★ The distinction it draws is worth more
than the sentence: an appliance answers one code when it does not recognise a command at all, and
another when it recognises the command and does not have the hardware, so a probe can tell whether a
command number exists without writing anything. ⚠️ The central cabinets of item 42 publish an
**empty** reason table of their own, so every refusal they send carries the protocol's generic "not
recognised" code; a product-specific reason will only ever be seen from a family that publishes one.

**51. Presence-based airflow, on the family whose own description publishes it.** Done for the
compact lineage. Those cabinets place the setting in their published group command at a named word
and bit, with the manufacturer's own codes for the two states it has there — and the position is the
one the read map already carries, so the setting reads back where it was written. ⚠️ The attribute
has four states on the shared frame and **two** here, because this lineage gives it a single bit; a
control is therefore built from the values its own family can carry, and the other two are refused by
the encoder rather than silently truncated. Sixteen products gained a control that previously had
neither a switch nor a reading. The central cabinets, written one setting at a time, are offered it
too — provisionally, on the self-checking terms in item 42, because their number for it is derived
from the vendor's own module traffic rather than published. ⇒ **Every product that declares presence
visibly now has a control for it**: 47 on the shared frame, 16 on this lineage, and the central
cabinets on the terms above.

Not open items — collapsed to the conclusion plus a pointer. The full reasoning for each is in the
git history and, where noted, in the canonical docs and the code.

**4. `echoStatus` vs `selfCleaningStatus` — the write contract.** Settled both ways. `echoStatus`
stays read-only: a live self-verifying write is *accepted* but the bit never lands, and the app's own
control panel renders no widget for it either. `selfCleaningStatus` is honoured (a live write started
a cycle; the panel showed **CL**) and ships as a Start-self-clean button plus a
Last-self-clean timestamp. The rule this leaves: the model gives the *candidate* list of controls, a
live self-verifying write gives the *verdict*, and a panel widget predicts that verdict for free — the
four-step gate (`declares ∧ ¬invisible ∧ panel widget ∧ live write`) `panel.py` now implements.

**10. Indoor humidity.** Ships with the air-quality suite (item 37): offered where the unit declares
the probe and does not mark it invisible, zero read as absent, over-100 dropped as a sentinel. A
cross-check against a reporter's hygrometer is still welcome — withdraw rather than defend if it
disagrees.

**11. The central-air category — settled across all three of its classes.** It is **235 published
products in three architectures**, not one family: **28** compact (`8080`, a registered family that
has read and controlled since its map shipped), **20** (`0d21`) publishing the ordinary shared frame
and reachable on first report, and **187** (`0d12`) publishing no group command at all
— read, and controlled a setting at a time (item 42). Their read layout is the shared map at −19,
and it is corroborated against real reports on four anchors rather than inferred from report length.
⚠️ **Never say these units are "cloud-only".** That is a fact about the vendor's app, whose control
API picks a channel per device and falls back to the cloud for one it holds no local byte map for.
These are ordinary local appliances: they answer a status query on the LAN to anything holding their
key, and work with no internet at all. Being listed in the product catalogue means the app can
*operate* a unit, not that the unit needs the cloud.

**12. Control for the central family, a parameter at a time — shipped (item 42).** They publish no
group-set command *and* their firmware refuses that frame outright, so each setting is its own
command. The safety property is argued from that mechanism rather than copied from the group set: a
command either names an attribute the class publishes or it does not, and the appliance accepts or
refuses each one, so a command it does not implement is declined rather than misapplied. That is why
a command can be held back until it is observed and added later without disturbing anything else —
as the two vane commands were, and as presence is now.

**14. Deploy and verify the shipped rules — done.** The rules for all published products
travel with the integration and are consulted when the catalogue is unreachable (the ordinary path on
a firewalled install). Cross-checked on hardware: 19/19 comparable readings agree, the shipped and
fetched copies agree on identity, locking is unchanged and conditional. Found and fixed in passing:
diagnostics now prints the `invisible` flags (`feature_set_known`, `invisible_attributes` — empty and
absent mean different things).

**15. The compact family — see item 31.** The family's own published description carries
thirty-eight positioned fields, ten more than the derived extract it was once measured against, and
places `cloudControlStatus` / `sleepCurveStatus` at word 9. The lasting lesson: **count coverage per
family**, never against the shared map, which is generated from only one of the two published
formats.

**16. A layout that is not a displacement.** Recorded, not urgent — no model of this shape is sold in
the region served. One model elsewhere merges what the shared map spends two words on and packs the
setpoint into four bits, so a decoder assuming "every layout is the shared map at an offset" would
mis-read its setpoint/mode/fan into plausible-but-wrong numbers. The resolver's plausibility guard
(item 23) protects against it but is not a proof; a merged-first-word report is the shape to suspect.

**17. What still needs the cloud — one thing.** Checked row by row against shipped code: address,
device id, wire-model key, byte map, rules, feature set and product code all resolve offline. The
**local key** is the only cloud datum, fetched via an account sign-in and rotating several times a day
unless the unit is firewalled — which is why "fetch once, then firewall" is the working configuration.

**18. Comparison to the vendor app.** Parity with what the app can do **locally**, on every model it
supports. The app additionally displays cloud-shadow attributes it cannot decode and drives
server-side timers — deliberately declined here, because a value that did not come from the appliance
can be stale or wrong exactly when the network is. Two things this does that the app cannot: control a
firewalled unit (these modules are mDNS-silent, so the app never finds them locally), and report the
refrigeration circuit as named readings. Coverage is measured in item 35.

**20. Which model this is — why setup asks.** The appliance announces its **family** but not its
model, and nothing else recovers it: 19 of the 23 products in the reference family are byte-identical
to every observation yet carry four different rule sets. The vendor asks at pairing too, and sign-in
reads that stored answer back — which is why only a hand-made, account-less entry asks. Skipping
applies the family-agreed rules: **all** fault names and unavailability reasons survive, conditional
availability thins safely (a rule nobody disagrees on cannot make the wrong control unavailable).

**21. A reading that looked intermittent — Rule 13.** The compressor discharge line reads 80 °C
cooling hard and was discarded by a validity range chosen for room air (top 70 °C), which looked like
a failing probe for weeks. A range check on a *confirmed* field cannot prevent a decode error — it can
only hide one, as absence, which then reads as absent hardware. Temperatures are now bounded by
physics, not expectation. (`METHOD.md` Rule 13.)

**22. A command's reply must report what a poll does.** The reply after a command is a status report
with no fault frame and (once) no telemetry, so publishing it blanked those readings until the next
poll — worst on a problem sensor, where "unknown" reads as the check having stopped. Fixed three
times, once per reading; the test now guards the rule, not the three: whatever a poll publishes beyond
plain status, the reply must too, by re-reading or by holding for a bounded time.

**23. Layouts resolved from the nearest published relatives — shipped.** An unfamiliar
report is decoded at the offsets its close relatives use, keeping the one the report agrees with; the
report is the only tie-breaker (rules key on product code, declared attributes describe feature set
not layout, and both were tried and failed). Three refusals were deliberate; the read-only one was
lifted by item 30. ⚠️ Assumes item 16's stronger claim; not yet exercised against a genuinely unknown
appliance (both reference units are classic).

**24. A setting the unit ignores is not a fault — fixed.** A control discarded in the current mode
must not go *unavailable*: that means "state cannot be read" for states that read perfectly, hides
the reason, and loses the history. It stays visible and readable, and the *command* is refused with
the model's own words. The refusal lives on the entity, not in `async_send_control`
(a model marks the mode unwritable while off, and turning on *is* a mode write). The self-clean button
is the deliberate exception — an action, not a state.

**25. An outdoor reading that is not a measurement — shipped.** The outdoor probe is dormant
when the unit is off, so the board repeats its last value; published as a MEASUREMENT it dragged
long-term statistics. Now `unknown` after 30 minutes off **and** unchanged — both required. Not a
plausibility band (item 21): the value is correctly decoded and *knowably* unrefreshed, so the bound
is on age and observed stillness, never on the value looking wrong. A genuinely current reading is
never suppressed.

**26. Home Assistant's own network view is unreliable.** `aiodiscover` does not always see these units
(while the MAC sits in the host's ARP table), so the Discovered card cannot be relied on and address
resolution occasionally falls through to a UDISCOVERY broadcast. The dependable way to add a second
appliance is **Add Integration → use the account already added**, not waiting for a card. Do not widen
the manifest matcher — the matcher is correct; what feeds it is not.

**27. One family's byte map was typed, not generated — settled.** extended-46 kept a hand table (11
fields typed, 5 the map already placed omitted → dead switches and an empty declared-attribute list).
It is now derived from the map via `canonical_insert=(pivot, words)` — an insert is a *piecewise*
displacement, not the absence of one — taking its declared attributes from 0 to 54 (53 agreeing with
the manufacturer's record, none disagreeing). Two things stay explicit on purpose: the inserted
block's own tower vane/fan (from captures), and the half-degree setpoint (position from the map,
scaling from a reading — a test asserts the departure).

**28. Fan speed and the up-down vane on the 209-byte family — settled.** Both ship; w25/w26
are the **appliance's own** vane and fan (a diagnostics file's cloud record listed the towers
separately as 3/5 and 0/0, refuting the per-tower explanation they were withdrawn under). ★ Rule 14:
a fact that is overturned takes its dependents with it — a `digital_model` frozen at onboarding and a
staleness-blind agreement count cost two releases here. Open residue: `write_base_word + write_word −
1` fails for two bit-fields (listed in `_WRITE_READ_EXCEPTIONS`); only a live write settles which way,
and the readback is restored so the owner can. `windDirectionHorizontal` stays out. (⛔ The reason first
given — "no report position that reads it back" — no longer holds: the product's own map gives
w26.b13, and a fresh cloud record agrees, 6 = 6; item 39. So it can now be offered on the same
terms as this family's vane and fan — written where it reads back, the write itself unconfirmed —
and simply has not been yet.)

**29. The 209-family group-set writes its own vane/fan, not the tower — settled from source, fixed.**
The shared frame's vane/fan slots (w1/w2.b8) are the twin **towers** on this cabinet; the appliance's
own vane and fan are group-set words 6/7 = report w25/w26 (the write↔read relation, the read map, and
the published packed order all converge). `word_count` is now 7 so the frame reaches them, and the
family obeys the write↔read relation instead of needing an exception. The only hardware residue is
confirmation that the appliance honours a 7-word frame.

**30. Control for read-only related layouts — shipped.** Control went from 590 products to **1,236 at
the time** (the current figure is **1,421** — see the table below, and do not quote 1,236).
Safe without a capture because the group-set is one frame across every published air conditioner, its
report base word is `20 + the layout's own offset` (a definition, not a fitted constant), and *which*
settings a unit has comes from its own published group-set list; families reusing a shared position
have those controls refused (item 32). A layout that publishes no list stays read-only — the safe
default. ⓘ Two families publish an order that refutes the frame outright; they publish a frame of
their own and are read and commanded through it (item 38).

★ **Figures — 1,451 = 1,451 read + write · 0 read-only · 0 without a layout.** Every published
product can resolve a layout; none is refused for want of published data. The 30 whose order refutes
the shared frame are the `japan-wall` family, which publishes its own (item 38). Supersedes
*1,421 / 30 / 0*, *1,206 / 30 / 215*, *1,234 / 217 / 0*, and "1,236 products" everywhere any appears.

| how the layout is reached | products | control |
|---|---|---|
| registered family (compact-12 · extended-46 · extended-36 · japan-wall) | 620 | yes |
| the shared frame, corroborated by the product's own order | 644 | yes |
| no group command at all — written one parameter at a time (item 42) | 187 | yes |

⚠️ **"Control needs a frame, and these have no usable one" is a tempting and wrong reading.** It is
right about the frame and wrong about control: these cabinets do not use a frame at all, and the
mechanism they do use needs no order and no packing. A gate written for one
mechanism had been quietly deciding for a class that uses another.

⚠️ "Can resolve a layout" is not "will decode": the report still has to agree with exactly one
offset. What changed is that nothing is turned away before its report is even looked at.

**32. A control must not be sent to a bit a family reuses — fixed.** Eleven families keep a different
setting at a shared group-set position (self-clean↔sterilization; the twin towers at the vane/fan
slots; humidity-control↔manual-defrost; a keep-warm renamed, *not* reused). Packed by position, the
wrong function would run — the self-clean button would have started a *sterilization* cycle on 248
products. Those controls are now refused per family; everything else is untouched. Established from
the published order, every departure unanimous within its family.

**33. A whole AC category was invisible — fixed.** The product list asked the catalogue for three
categories; the app's own picker asks for none. Asked without a filter it answers 1,999 products
across 38 categories — including **window air conditioners**, which publish the ordinary command set
(30 of 33 group-set settings landing exactly where the shared frame puts them). Sixteen products
added → **1,451**. Second time a parameter *we chose* was mistaken for a property of the data (the
first was the account's region).

**34. A decode that reads nothing came back as a decode — fixed.** A uPlusId match beats report
length (deliberate — an appliance names its family key-free), which let a frame too short to reach a
family's fields read nothing, veto nothing, and return a truthy decode that poisoned the control
baseline (`report too short (93) for extended46 baseline`). `WireModel.decode` now requires both
anchors (indoor + setpoint) to have arrived. Rule 13 again — the guard existed in one caller (item
23) and now lives in `decode`, reaching every family. Found in passing: the in-session baseline gate
was classic-only, so every other family fell back to a cached blob; `is_control_baseline` asks the
registry instead.

**35. Which units are placed offline — measured.** **All 1,451** are placed from published data
alone (item 30's table). The working below is kept because it is how the remainder was resolved,
one class at a time.

The 215 that were once unplaced are **two** central-air classes plus eight others: `0d12` (187, no
group command — item 11), `0d21` (**20, which publish the ordinary shared frame**), four wall and
four window. **Twenty-eight of the 215 therefore publish a frame**, are corroborated against it, and
are reachable on first report; only the 187 are genuinely without published positions. Nor is the
*category* out of scope: 28 further central-air products are a registered family that reads and
controls. The similarity threshold must **not** be lowered to reach any of them (they differ inside
the appliance-type field) — the displacement is measured from the report instead.

★ **The 187 are read as well.** Requiring a group-set order before decoding them was evidence about
the *write* frame standing in for evidence about the *read* frame (Rule 22). They resolve from their
own report like any other appliance, and they are controlled a setting at a time (item 42). So the
current statement is: **1,451 = 1,451 read + write · 0 read-only · 0 refused** — and only the last
thirty (item 38) needed a report from an owner, to check the read side against ground truth.

⚠️ "Placed offline" is not "will work": an unrecognised identifier falls back to report length, so
the set that works on first contact is larger; and a resolved layout still needs its report to agree
with exactly one offset.

**37. The air-quality suite — shipped.** PM2.5, CO₂, formaldehyde, a VOC index and indoor humidity are
sensors where the unit declares the probe and does not mark it invisible; zero is absent and a value
above the published maximum is a sentinel. It forced a correction: the 127-byte layout reads canonical
words 25+ **one word later** (an undescribed `targetRentTime` at report word 6), and the
declared-attribute placement now follows the layout table per report length (a test pins it to the
table's own confirmed offsets). The outdoor coil/air-intake/defrost probes stay diagnostics-only —
zero-for-life on the reference hardware, so as entities they would read `unknown` forever (a live
deploy caught and withdrew six such dead entities).

**40. A frame write must be corroborated by the product's own published order — shipped.**
The order is positional, so it can contradict the frame for a setting under its *own name* — a
departure the bit-reuse table (item 32) is structurally blind to, because that table only records
positions where a *different* attribute was placed. The audit that found it ran every one of the
1,238 published orders against the frame: every twin-tower family lists the appliance's vane, fan
**and horizontal vane** in its appended tail, and the horizontal vane — unlike the other two — was
still being offered at the frame position, where those cabinets keep tower/auxiliary bits. The
frame-path controls are now gated by `consistent_with_frame`: an order corroborates a position, or
drops the moved names (the appended-tail shape), or refutes the frame outright and offers nothing
through it (item 38 — those families are commanded through their own frame instead). The audit itself ships as a test over the full bundle, so a future catalogue regeneration
that introduces a new departure fails the suite instead of quietly being offered frame positions its
own contract contradicts.

**44. A refused command was reported as SUCCESS — fixed.** On every unit whose command sessions
have been seen, an op connection opens with
the unit's routine status push (frameType `0x06`) and alarm push (`0x04`) *before* the answer to our
own frame arrives, so a refusal always travels alongside a perfectly decodable status blob. Taking
that blob as "the unit answered with its updated state" reported the refusal as success and displayed
the **pre-command** state as the result — the setting appeared to have been accepted and the entity
did not even look stale. Detection was already right; only the precedence was wrong. The refusal is
checked first now, and the reply is still decoded so the seed baseline is refreshed either way.
Regression test `test_a_refusal_is_not_masked_by_the_routine_status_push`, confirmed to fail against
the old ordering.

**46. The co-command rules that could never fire — fixed.** Rules triggered by an on/off setting
were read in one vocabulary only, so 3,139 rules on 847 products parsed to an empty match set and
never sent their paired command (switching off did not clear self-clean, boost did not clear quiet).
The reader takes every vocabulary the settings use, the rule bundle is re-derived from the published
models, and a bundle-wide test refuses an empty condition.


### 52. The roof cabinets' big-data telemetry — SETTLED: compressor frequency and temperatures are live; power/current are not reported

⚠️ **Reworked 2026-09-01.** Three earlier readings of this were wrong in turn and are all corrected
here at the point of the claim. The truth, from the issue #12 cabinet (`AE2C52Q00`) captured with
the frame-keeping build, and from Haier's own generated UART protocol for this class:

* **The cabinet answers the telemetry query over the LAN.** `lan_frames` holds a **147-byte
  `06/7d01`** report. ⛔ Withdrawn: *"the same class of appliance answers nothing at all… what is
  missing is delivery."* The silence was the parser's, not the module's.
* **It is the documented `0D012` big-data frame, and it is DECODED (shipped).** The `7d01` payload
  is Haier's *big-data information (BIT-position format)*, whose field layout is the vendor's own
  **附录H** in `catalogue/profiles_0d12/0D012_UART通讯协议.txt`. The payload offset is confirmed the
  right one because its first eight bytes decode to the live state exactly (target 25 °C, mode cool,
  on, human-sensing 3). 附录H places `power` at Byte29, `compressorFrequency` Byte36,
  `compressorCurrent` Byte37, `compressorStatus` Byte40 — which is **word-for-word the published
  span-21 layout** one word-run past this class's extra indoor/outdoor PM2.5, CH₂O, VOC and CO₂
  readings (hence the 27-word span). That map ships as `uss._BIGDATA_VENDOR_DOC[27]`;
  `parse_extended_status` decodes the frame and the coordinator no longer writes the unit off.
  ⛔ Withdrawn: the intermediate claim that the tail was *"the classic 14-byte tail, decode with the
  classic offsets"* — the classic-offset read landed on undocumented bytes past Byte41 and only
  looked plausible while idle.
* ⛔ **The 附录H byte positions were WRONG for this product** (corrected once more, from the wire).
  The vendor appendix places `power` at Byte29 and `compressorFrequency`/`compressorCurrent` at
  Byte36/37, and those read a flat zero on the hardware. The real running block is the **classic
  engineering trailer at the END of the frame** — the identical block the 141-byte wall units carry,
  six bytes further along a 147-byte report — so it is decoded from the frame length, not from the
  appendix offsets.
* **SETTLED on three live captures** (once the build keeps polling, the reporter's downloads are
  live): the readings TRACK the compressor exactly — `compressorFrequency` **0 Hz idle → 40 cruising
  → 103 cooling hard**, evaporator coil **25 → 17 → 10.5 °C** (colder under load), discharge line
  **33 → 49 → 79 °C** (hotter), compressor **off → on → on**. These four (plus fan state) are real
  and shipped. Textbook refrigeration physics, self-consistent across the three states.
* **Power and current are NOT reported by this three-phase class.** `power` reads a flat 0;
  `compressorCurrent` is railed at its documented full-scale ceiling (`0x01FF` = 51.1 A — the vendor
  model gives it a 9-bit field, 0.0–51.1 A — unchanged whether the compressor is off or at 103 Hz,
  which no real current does). The vendor model documents **only** `power` (W) and `compressorCurrent`
  (A) here — **no voltage, no per-phase reading, no energy/kWh counter anywhere** in the 0D012 model
  (three-phase appears only as a *fault* code, `threePhaseSupplyErr`). So power cannot be
  reconstructed on-device, and a supply voltage would not help (there is no real current to multiply,
  and the compressor drive frequency does not convert to watts). Those two entities are retired for
  such a unit (`coordinator`, keyed on the decode dropping them) rather than shown as a constant that
  tracks nothing. Item closed for these cabinets; real energy needs an external meter.
* **Every path checked — the enumeration behind the negative** (so "no power" is scoped, not
  assumed): the vendor's Appendix C is the COMPLETE 0D012 command table and holds exactly **three**
  commands — `4D01` getAllProperty (→ 6D01), `4DFE` getBigDataFrame (→ 7D01), `5D01` onOff set.
  There is **no 7D02, no 4C01/5C01 per-attribute read, and no "detailed running data" query** in the
  61-page protocol. The 62-field 7D01 model's only load/electrical fields are `power` (W),
  `compressorFrequency` (Hz) and `compressorCurrent` (A) — **no voltage, per-phase current, power
  factor, reactive power, second current or kWh accumulator anywhere**, in 7D01 or the 101-field
  6D01 status. So there is no fuller frame or channel we have not read.
* **The board DOES measure current and voltage — it just never exposes the value.** The 6D01 model
  carries the electrical quantities only as PROTECTION FAULT BITS: `powerProtection` (over-voltage),
  `outdoorACProtection` / `outdoorDCProtection` (over-current), `ctCurrentErr` (CT abnormal),
  `threePhaseSupplyErr`. A unit needs a CT and voltage sensing to raise those, so the measurement
  exists internally — it reaches the protocol only as a threshold trip (a named fault we already
  surface), never as a readable analog value.
* **The two fields are real, and populated on OTHER classes.** Prior art issue #39 (a single-phase
  residential Casarte, smartAir2 family) sends live, varying `power` (0 / 256 W) and
  `compressorCurrent` (0.0 / 76.8 / 153.7 raw) on the same two fields — so they work on Haier
  hardware in general; this three-phase central class simply leaves them empty (`power` 0) and
  railed (`compressorCurrent` at its documented max `0x01FF` = 51.1 A). Why frequency but not amps:
  of the model's three load fields this class populates only the frequency.
* **Why the app shows nothing yet the cloud could:** the protocol routes 7D01 "only to the cloud
  server" by design (`user data → all endpoints; big-data → cloud only`), which is why the app's
  local view has no telemetry; the module relays 7D01 to a LAN controller anyway (that is how we get
  it), and the frame it relays is the BOARD's own — its temps and frequency track load, so the empty
  power/current are the board's own empties on this class, not a module placeholder or a richer
  copy the cloud keeps back.
* **The HARDWARE EPP was checked, not just the cloud template — they are byte-for-byte identical.**
  The board's own UART protocol document, the APK-bundled EPP wire models, the big-data
  function-model PDF and the master/slave comms spec all define the SAME 63 big-data fields at the
  SAME byte positions (`power` Byte29-30, `compressorFrequency` Byte36, `compressorCurrent`
  Byte37-38); the cloud template dropped nothing. There is **no separate diagnostic/engineering
  frame** — the "run-monitoring data area" (运行监控数据区) IS the 7D big-data set, spec'd as
  "synced to the app via the message platform, not pushed in the status loop" (the cloud routing
  above). Residential AC classes (`02011/02012/03012`) carry the **identical** three electrical
  fields and no voltage either — home units are not privileged. A `380 V` / phase scan of all four
  LAN frame types across five captures found nothing (the one 0xC0=384 candidate is a fixed
  status-structure flag, constant across every state and `0x3f` on the wall units).
* **The platform CAN model readable voltage — every AC class deliberately omits it.** Washing
  machines (`05001*`, `voltage` 0–500 V), range hoods (`0900*`, `voltage` 85–285 V), fridges (DC fan
  drive voltages) and water heaters (`dcVoltage`) expose a readable voltage on their own 7D01. That
  the fridge/washer/hood models carry it while EVERY Haier AC model (residential and the central-AC
  sibling `0D021`, which shares this template) omits it is strong evidence the omission is model
  design, not truncation. The board monitors voltage/current for outdoor-unit protection — proven by
  the errCode enum (7 power over-voltage · 26/28 AC/DC over-current · 30 CT abnormal · 37 three-phase
  supply) — and exposes that monitoring **only as the protection verdict (an alarm bit)**, never the
  measured value.
* **Honest residue (needs a capture, not more reading):** the on-disk `0D012_UART通讯协议.txt` is the
  GENERIC template-generated document, not the reporter's specific OEM outdoor board
  (`HCFI-38XTR32F`/`AE2C52Q00`). A particular OEM board could in principle define extra 7D fields —
  but the spec forbids the big-data area from duplicating anything, and every source (generic doc,
  both public templates, all residential + commercial AC EPP models) converges on the same three
  electrical fields, so it is a long shot. Confirming or refuting it needs a **UART capture** of that
  board (module↔board), which this project has never taken; prior-art issue trackers are the capture
  corpus if one surfaces. ★ **Simulator dig (2026-09-01) added actionable items** (memory
  `esphome-hon-source-is-the-decode-reference`): **compact-12/smartAir2 gains 5 controls we don't
  ship** — display, lock, ten-degree, half-degree, temp-unit (byte/bit-exact) — plus a `room_humidity`
  SENSOR; a concrete feature add for the 16 compact-12 products. The 7 hON `0d12` single-param
  candidates are double-confirmed. And `GET_DEVICE_CONFIGURATION 0x7C→0x7D` is a documented but
  uncharacterized per-unit config exchange — a live `0x7C` probe is the standing lead for the
  per-unit feature gate (likely module-blocked over :56800, untried). **RE of the vendor's E++ tool** (2026-09-01) surfaced two endpoints we do not use — a
  function-model file (`resource/funcModelFile`, parallel to the `logicLimit` we fetch) and the
  per-board PCB E++ file store — but the first needs a signed request and serves the same class
  model we already have (no voltage), and the second is behind the developer login and scoped to the
  OEM's account. So neither reaches the electrical data; the board↔module UART tap (decoded with the
  vendor's own U+串口监听工具, whose E++ crypto could be recovered from `SerialAssistant.exe`) remains
  the only avenue, and it needs physical access to a cabinet. ★ **Update — the board-direct case is already in the prior art.** esphome replaces the
  Wi-Fi module with an ESP on the board UART, so its captures ARE board-direct; prior-art issue #19
  (HaierProtocol 0.9.20, the hOn family) logs raw `7D01` frames off the board whose current field
  reads the SAME railed `01FF` we see via the module relay. So a serial tap would NOT recover the
  electrical data on an hOn unit — the board itself sends the placeholder; esphome-at-UART sees what
  we see, and reported no usable current for that unit. (The smartAir2 Casarte's live power/current
  is an older protocol on a single-phase board — not transferable.) ★ **Closed: 47/47 hON frames rail the current.** Every genuine hON `7D01` big-data
  frame in the prior-art corpus — 47, residential `U-AC` and commercial `U-BAC` (the `0d12` family's
  own device name, #115) — has `current`=`01FF` and no usable power; ZERO live. The railed field is a
  HON-PROTOCOL-WIDE property, not our unit or the module; the one live capture is smartAir2. No sliver
  remains. ★ **esphome confirms the group-set NACK too:** prior-art #115 is a `U-BAC` unit
  (commercial hON = our `0d12` family); esphome sent a group-set `60 01` and got `type 03` INVALID,
  code `00 01` — U-BAC/`0d12` REFUSES the group-set, exactly our finding. esphome has no
  single-param fallback, so it can only READ these cabinets; our `5Dxx` single-param path is the
  correct one and a genuine differentiator. (It also means esphome never requests big-data `4DFE` on
  U-BAC in that log — 0 occurrences — consistent with the group-set being rejected first.) ★ **The esphome hON SOURCE (not just its logs) is the register map we'd been reconstructing.**
  `esphome/components/haier` (`hon_packet.h`) defines the single-parameter `DataParameters` register
  (`CONTROL` + `0x5D00+id`, our exact write path); it matches our 9 confirmed 0d12 ids bit-for-bit
  and adds the standard ids `0x07 USE_FAHRENHEIT` (2nd witness for the withheld `5D07 tempUnit`),
  `0x09 DISPLAY`, `0x0A TEN_DEGREE`, `0x0D SELF_CLEANING`, `0x16 BEEPER`, `0x17 LOCK_REMOTE`,
  `0x1B SLEEP` — residential-derived CANDIDATES to probe on a 0d12 via the provisional mechanism.
  So "the 5Dxx numbering is not derivable" was true of HAIER'S PUBLISHED DATA; esphome's RE of real
  devices derives the STANDARD register (the enum GAP at 0x08 still neither confirms nor denies the
  provisional `5D23` presence, and it holds nothing for 4-sided vanes / ampereControl / powerSource).
  esphome also confirms NO voltage/energy field in hON (3rd source), and names fields we do not yet
  surface — `room_humidity` (status byte12), the expansion valve as a %, and 51 named alarm bits
  incl. the electrical/three-phase protections a 0d12 raises.

  ★ **Cross-checks done 2026-09-01 (esphome source):**
  * **Alarms — VALIDATED 51/51.** Our `ALARM_LABELS` is position-for-position identical to esphome's
    `HON_ALARM_MESSAGES` (all 51), and RICHER — we carry the service codes (`F1`/`E2`/`E14`/`E18`)
    esphome lacks; the only nit is esphome's "CBD" typo at idx13 where we correctly say "PCB". So
    "fault names right through position 50" is now independently confirmed for every bit.
  * ⛔ **~~Seven NEW candidate single-parameter controls for `0d12`~~ — SIX ARE PHANTOMS, and this
    bullet's attribute names were guesses the configuration later corrected.** Prior art's
    `DataParameters` ids `0x07/09/0A/0D/16/17/1B` are, per the manufacturer's own configuration for
    this class, `tempUnit` · `screenDisplayStatus` · `10degreeHeatingStatus` · `selfCleaningStatus` ·
    `echoStatus` · `lockStatus` · `electricHeatingStatus` — not the `muteStatus` / `silentSleepStatus`
    this bullet guessed for `0x16` / `0x1B` (those are `19` and `18`, and `muteStatus` was already
    shipped). **`0x07 tempUnit` ships**, because 19 products declare it. **No `0d12` product declares
    any of the other six**, so the declaration gate would never surface them and wiring them would be
    phantom controls; they are held in the register validator's byte-map-only list, which trips if a
    configuration re-sweep ever makes one declarable. The same list holds `0x08`
    `halfDegreeSettingStatus` — see item 57, and note the scope of "declared by no product" there.
    The register today is **ten settled ids plus five provisional** (presence `5D23` and the four
    cassette louvres).
  * **Per-unit feature detection — NOT in the hON handshake** (dug esphome, 2026-09-01). The
    device-version answer's `functions[1]` bitmap is PROTOCOL negotiation (CRC/interactive/multinode/
    roles), not an appliance-feature manifest; esphome gates nothing on it. Human-sensing has no
    capability marker (result field reads `00`=N/A whether or not a PIR is fitted). The only untested
    place a manifest could live is the config frames `0x7C`/`0xE9`/`0xEB` — likely module-terminated
    over `:56800` (like `0x61`/`0x70`), but `0x7C` is an untried probe on a live unit (⛔ disable an
    entry first). So the per-product presence/feature gate must stay panel-derived or class-based; the
    wire offers no per-unit capability read.

These cabinets answer a query for their detailed running data when it is asked over the wire inside
the appliance — a recording of one shows the manufacturer's own module asking nine times and the
board answering all nine, with a frame that is populated and changes between recordings.

⚠️ What is in that frame is only partly known, and it does **not** obviously include power. Its
first three quarters are the ordinary status report repeated, leaving seven readings of which two
are always empty and one is a fixed placeholder. Of the four that carry anything, one behaves like a
temperature — lowest while cooling, highest in fan-only — and none behaves like a wattage. On the
wall-mounted models the same seven readings carry power, current and compressor speed; on these they
appear not to.

Checked against the machine's own state, which each recording carries: three of the nine were taken
with the unit cooling and six were not, and **not one reading distinguishes them**. On the
wall-mounted models those same readings are the most load-dependent numbers in the protocol.

So the appliance answers, and its answer contains nothing that behaves like power or compressor
load. No description of this family's detailed-data layout exists anywhere we hold, so this is a
reading of how the numbers behave rather than a decode — and "cooling" is inferred from the setpoint
being below the room temperature rather than observed. A recording taken beside a meter reading
would settle it outright.

**What would close it:** a recording of that frame taken beside known conditions — the compressor
running, then off. That is how every other family's power reading was placed.

ⓘ ⛔ **Superseded 2026-09-01.** This said the vendor's *design template* described a 62-reading
frame that "does not line up — power lands on an empty word", concluding no description placed
anything. That was the full-function template read against the wrong offset. The class's real
big-data layout IS documented — 附录H of the generated UART protocol — and DOES line up (power at
Byte29 = word15, the span-21 position); the earlier mismatch was the analysis, not the data. What
remains open is only whether the board fills those documented fields when the compressor runs.

### 51. The cumulative energy counter is not read on a relative's layout

An air conditioner whose layout is worked out from a close relative's gets eleven readings, and the
cumulative electricity counter is not one of them. A unit whose own family map is registered does
get it.

This is not currently costing anyone: of every report attached to this project, the only appliances
decoded from a relative's layout are the central cabinets, and none of those publishes a counter at
all. It is written down because that is a fact about the reports we happen to hold rather than about
the design.

⚠️ It is deliberately not added on spec. The counter is a 32-bit value that extends *backwards* from
its stated position, so on a layout that carries extra words in the middle it lands somewhere no
report has ever confirmed — and a wrong lifetime-kWh figure in someone's energy dashboard is worse
than no figure at all.

**What closes it:** one diagnostics file from an air conditioner that is decoded from a relative's
layout *and* whose model lists the counter. The value can then be checked rather than assumed.
