# Supported devices

Model number alone is **not** a sufficient compatibility key — the Wi-Fi module and its firmware
matter at least as much. Two units with the same model sticker can behave differently if one shipped
with a newer module.

**You do not need to write any of that down.** The integration knows it, and a diagnostics download
carries it under `device_identity`: the `model_number` off the sticker, the `product_code` it is
keyed on, the `uplus_id`, and the module's `module_firmware` and `module_sdk_version` as the
appliance itself reports them. **Settings → Devices & Services → Haismart → ⋮ → Download
diagnostics**, and attach the file.

(If your unit is not yet added, or will not connect at all, then the model number off the sticker is
the useful thing to quote.)

The integration builds itself from the model description your appliance's own cloud profile
provides, so a model missing from this table will very likely still work. The table records what has
actually been **observed**, not the limit of what is supported.

⚠️ **This page is mostly about air conditioners**, because that is what has been observed. Other
appliance categories are supported by a different route — the manufacturer's published byte map plus
the unit's own declaration — and how far that has been verified is set out in
[`docs/appliances.md`](docs/appliances.md). Read that before relying on a non-AC appliance.

That holds even for a report layout nobody has ever sent in: a unit whose Model ID
resembles published models close to it is read using the offsets those relatives use, provided the
report agrees with the result. Such a unit **reads and commands**: the group-set command is packed
identically across the published air-conditioner descriptions, and the product's own published
attribute list says which settings its version of that command carries, so the core controls are
offered without anyone having captured that model.

It extends to a class of central cabinets that publishes **no group-set command
at all** — their firmware does not accept one. Those are commanded a setting at a time instead, with
power, setpoint, mode, fan speed, health, quiet, boost, both vanes and the display unit offered
where the unit's own description declares them, and presence-based airflow and the four-way louvres
on self-checking terms; a change touching several settings simply sends several commands. (None of
the published air conditioners is left read-only: the two families whose list disagrees with the
shared command layout publish a frame of their own, the japan-wall family.) The capture procedure in
[`docs/new-model.md`](docs/new-model.md) is what promotes such a layout to a confirmed family and
unlocks the readings beyond the core climate block. So an absence from this table usually means
"nobody has told us", not "it will not work".

The integration also ships the published description of **every air conditioner in
the manufacturer's catalogue — 1,451 product codes, covering 1,416 model numbers** — so it can name
your unit, apply its own fault names and availability rules, and offer it in the setup list, with no
account and no internet. (Those are catalogue entries, not distinct machines: many are the same unit
in another colour or for another market, and the 1,451 products collapse to **26 hardware families**.
21 model names are shared by more than one product — 56 products between them — so a model number
alone does not always identify the product.) The catalogue answers according to the country code an
account registered with, and is filtered by product category as well; every region and every
air-conditioner category ships here, window units included.

A diagnostics download from a unit on a recognised layout reads **every attribute that unit
declares and the published description places** — far more than the family map names — and prints it
beside the values the unit publishes through its cloud profile, two independent sources for the same
readings. A feature-rich unit declares more than that: its description lists what the *product*
supports, and the layouts published for it are older than some of those functions, so a setting can
be declared with nowhere on the wire to read it. That is a gap in what the manufacturer published,
not a fault in the unit or the download. That is usually enough to confirm a model belongs in this
table without anyone here owning one.

## Confirmed working — air conditioners

| Product code | Model | Report | Heat | Notes |
|---|---|---|---|---|
| `AACRL2E00` | PRO X INV-42/3PH | 125-byte classic | ✅ | `deviceType 0201201d`, OUI `24:E8:CE`. Reverse-cycle wall-mounted split; the reference unit for heat support. |
| `AAC1UKZ01` | HSU-24VRRA03TF | 127-byte classic | ❌ | `deviceType 0201203a`, OUI `AC:B7:22`. Cooling-only. The original unit this project was written for. |
| `AL00MU00V` | HSU-12HFMF/013WUSDC(W) | 117-byte compact-12 | ✅ | OUI `04:E2:29`. A **different wire family** — all attributes (sensors included) are packed into one word array. Reading and control both confirmed on real hardware. |
| — | Conducto Wind AD24M-LM | 117-byte compact-12 | ✅ | A 7.1 kW ducted heat pump on a `KZW-W001` module, first paired with SmartAir2, added with a hand-entered key and no account. Its model number is not in the catalogue, so it has no published model here. **Reading and control confirmed on hardware by the reporter, Heat included** — Heat with a local change of the reporter's that always offers it; the shipped rule (Heat offered once the unit has been seen in heat mode, since this family's report does not say whether a unit can heat) has not yet run on this unit. See [Behaviour](docs/behaviour.md#your-unit-describes-itself). |
| `AAD180E00` | HSU-12KCROC(IN)-R32 | 165-byte extended-36 | ❌ | `deviceType 02012036`. Cooling-only: its own model lists no heat mode, although its report leaves the heat-capability bit clear — which is why that bit is not taken as evidence of heat (see [Behaviour](docs/behaviour.md#your-unit-describes-itself)). The classic bit map **displaced by 19 words**: the report carries a voice/media block first, so the climate attributes start at word 20. **Confirmed on hardware by the reporter**: reading and full control — temperature, modes, fan speed, health, display light. |
| `AAD933E00` | HS-25VRB03 | 175-byte extended-36 | ❌ | Module `MK-QTWiFi3.1S`, firmware `e.4.3.00` / `R_6.0.01`, Malaysia. The extended-36 map with five further words of counters on the end. **Confirmed on hardware by the reporter**: reading and full control — power, mode, temperature, fan speed, both swings, no snap-back. Its report carries **live power in watts**, which no other family here reports directly, plus a working **cumulative energy total in watt-hours** — the only unit here with both, so it feeds the Energy dashboard with no helper — and it publishes both vanes' positions. **Self-clean is confirmed on hardware**: the button starts a cycle and the unit's own panel shows `CL`. |
| `AD0P34E00` | HW-10VCQ33-W | 109-byte window unit | ❌ | A window air conditioner (class `3912`). Its Model ID resembles no published model closely enough to inherit an offset, so its report is tried against every offset in use and picks the classic map for itself; the report is eight words long and carries **no outdoor probe**. Cooling-only, with no fan-only mode and no swing — its model marks the vane as hardware it lacks, and the remote confirms it. Its energy-saving mode is a mode code of its own, reached through the **eco preset** and shown as Cool. **Confirmed on hardware by the reporter**: setpoint and fan speed hold after a write, corroborated by the unit's own report. |
| `AE2C52Q00` | HCFI-38XTR32F | 133-byte central cabinet | ❌ | `deviceType 0D012006`, OUI `3C:16:40`. A ceiling-suspended cabinet, cooling-only. Its report is the shared map at the classic offset with **four extra words inserted** before the sensors, so the room and outdoor temperatures sit four words further down than elsewhere. It publishes **no group-set command** and its firmware refuses one, so it is commanded a setting at a time: power, setpoint, mode, fan speed, health, quiet, boost, both vane axes and the display's temperature unit — **the owner confirmed both vanes moving on hardware**, and the command numbers are the manufacturer's own, from the device configuration that describes this class byte for byte. Presence-based airflow and the four-way cassette louvres are offered provisionally, where a unit declares them: each checks itself against the unit's own reading on first use and withdraws if the unit refuses it. The module relays the running-status report, so **compressor frequency, the coil and discharge temperatures and the compressor state are live**; power and current are not reported by this three-phase class, and those two entities are removed rather than left reading zero. |
| `AACVX7E00` | HSU-24HFAB/013WUSDC(W)-T3 | 209-byte extended-46 | ✅ | OUI `5C:24:1F`. Extended-36 with a further ten-word block inserted at word 25, and a **half-degree setpoint**. Reading is confirmed against every captured state this project holds, fan speed included — it answers from the inserted block rather than the usual word. Control covers power, mode, temperature, fan speed and the up-down vane. On twin-airflow hardware the shared command's vane and fan bits belong to the **left tower**, so this family commands the appliance's own vane and fan from the appended part of its published settings list instead — the same words the report reads them back from. |

## Confirmed working — other appliances

| Product code | Model | Report | Notes |
|---|---|---|---|
| `GK0GXZE0J` | Heat-pump water heater (class `2001`) | 167-byte | Reported in [issue #13](https://github.com/enapt/haismart-local/issues/13) with five diagnostics downloads, one variable changed each. Decoded from Haier's published map for the class and **cross-checked against Haier's own cloud shadow: 26 of 26 attributes on every capture, 130/130, no disagreements.** Driven end to end through a real Home Assistant instance: 27 entities, a `water_heater` at its declared **35–75 °C** with the 8 modes the unit lists, its working state, remaining hot water, dual-source heating, the reservation schedule and a 32-fault table. ✅ **Commanded and read back on the reporter's own hardware** — a setpoint change sent from Home Assistant was accepted by the appliance (2026-09-14). ⚠️ That is the setpoint only; the unit's other three writable settings have not been exercised. |
| — | HWD140-BD14LCGNU1 twin washer + dryer (class `0504`) | 165 + 225-byte | Contributed by [@kucau0901](https://github.com/kucau0901), who owns one: run through Home Assistant on the owner's own unit, which **read it correctly from both of its status reports** — the dryer's `6D01` and the washer's `6D02`, each under its own command. **Every field agrees with Haier's own cloud for the same moment: 44 of 44 dryer, 111 of 111 washer.** Read-only by default. ⚠️ Its opt-in controls (start, pause, cancel and 42 options per [the appliance notes](docs/appliances.md#twin-washer--dryer-0504)) have **not yet been seen accepted** by the machine. |

> A washing machine (class `0501`) has also had its traffic decoded correctly — 93 attributes, from
> a board-level capture published by another project — but it has never been driven through Home
> Assistant and never commanded. It is not listed above because nothing here has run against one.
> Like the washer-dryer it is read-only by default, and its opt-in controls go through the same gates
> ([the appliance notes](docs/appliances.md#washing-machine-0501)).

> **"Report" is the status layout, not just a length.** Most models share the *classic* family (the
> setpoint/mode/fan/power in a leading control-word block, sensors after it); the length only varies
> with how many control words the model carries. A few models use a genuinely different packing
> (**compact-12**, **japan-wall**), or the classic packing at a different offset or with an inserted
> block (**extended-36**, **extended-46**, the **central cabinet**),
> which the integration recognises and decodes automatically. Full inventory:
> [`docs/report-layouts.md`](docs/report-layouts.md).

## What the Eco levels actually do

On units with a multi-level Eco control (the remote shows **L1 / L2 / L3**), the levels are **current
limits on the compressor**, not comfort tweaks — and a **higher number is more restrictive**, which is
the opposite of what most people assume.

Measured on an `HSU-24VRRA03TF` (23 200 BTU, 220 V) cooling a room from 28 °C with the setpoint held
at 22 °C, so the unit was working hard and each level had something to cap:

| Eco | Power | Current | Compressor |
|---|---|---|---|
| L1 | ≈ 1350 W | 6.0 A | 66 Hz |
| L2 | ≈ 1130 W | 5.0 A | 55 Hz |
| L3 | ≈ 800 W | 3.5 A | 40 Hz |
| Off | ≥ 1350 W | ≥ 6.0 A | ≥ 66 Hz |

So **L3 draws about 41 % less than L1** — and cools correspondingly more slowly. If a room is not
getting cool enough, an Eco level is worth checking before anything else. The caps are round current
values, which is a hint at the feature's origin: it is designed for running an air conditioner off a
generator or a limited supply, and doubles as an energy saver.

Two caveats on the numbers: they are one unit at one ambient, so treat the ratios rather than the
absolute watts as the useful part; and the "Off" row is a lower bound, because the compressor was
still ramping when it was measured.

If your unit's Eco behaves differently, please say so in an issue — levels may well be scaled per
model or per capacity.

## Why the outdoor temperature stops moving when the AC is off

This one gets reported as a bug and is not one. The outdoor probe sits in the **outdoor** unit,
which is dormant while the air conditioner is off, so the indoor board keeps sending the last value
it managed to take. The indoor probe is on the indoor board, which stays awake — which is why one
reading carries on updating and the other appears frozen.

It is the appliance repeating itself, not the integration caching: the same behaviour is documented
independently for this protocol ("remains unchanged, reflecting the last measured value").

What the integration does about it: after the unit has been off for **30 minutes with the reading
unchanged**, the sensor reports `unknown` rather than a number. A parked reading is still broadly
true for a while, but a unit switched off overnight would otherwise write a value measured at dusk
into eight hours of history and drag the day's minimum with it. A unit that *does* keep refreshing
the reading while off simply carries on — the check waits for the value to actually stand still, so
a genuine measurement is never suppressed.

## Known NOT to work

These pair with the **hOn** app. Their Wi-Fi modules refuse the connection outright
(`ECONNREFUSED` on port 56800) — there is no local listener at all, so this is not something that can
be fixed here. Use [Andre0512/hon](https://github.com/Andre0512/hon) instead.

`AS35TAMHRA-C` · `AS50S2SF1FA-BH` · `AS25S2SF1FA-BH` · `AS352SF1FA-WH` ·
`adh125h1erg` (module `HI-WB101DEI`) · `1U71RACFRA` (SmartHQ)

## Older SmartAir2 units

Units pairing with **SmartAir2 / Smart Clima** usually use the same port with an older, unencrypted
variant that has no local key. Those are not supported here; see
[oxystin/homebridge-haier-air-conditioner](https://github.com/oxystin/homebridge-haier-air-conditioner),
which lists `AS09QS2ERA-W`, `AD35S2SS1FA`, `HSU-07HT103/R2`, `AS50S2SD1FA-CL` and others as working.

Not every SmartAir2 unit is one of them: one ducted unit on a `KZW-W001` module, first paired with
SmartAir2, answers here with a local key and reads and controls as the 117-byte compact-12 family
(the table above). An open port 56800 does not tell the two apart, since both listen there. What
decides it is whether setup can obtain a local key for the unit and the unit accepts it.

Worth noting from that project: module `KZW-W002` firmware `e_2.3.12` works while `2.5.14` does not
— a concrete example of firmware mattering more than the model number.

## Report yours

Whether it works or not, please tell us — use the
[new model report](https://github.com/enapt/haismart-local/issues/new?template=new_model.yml)
issue template, or follow [`docs/new-model.md`](docs/new-model.md).
