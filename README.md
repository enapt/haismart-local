# Haismart Local — Haier appliances in Home Assistant, with no cloud

[![HACS Default](https://img.shields.io/badge/HACS-Default-41BDF5.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=enapt&repository=haismart-local&category=integration)
[![Release](https://img.shields.io/github/v/release/enapt/haismart-local?color=green)](https://github.com/enapt/haismart-local/releases/latest)
[![Validate](https://img.shields.io/github/actions/workflow/status/enapt/haismart-local/validate.yml?branch=main&label=validate)](https://github.com/enapt/haismart-local/actions/workflows/validate.yml)
[![License](https://img.shields.io/github/license/enapt/haismart-local)](LICENSE)
[![Discord](https://img.shields.io/badge/Discord-join%20the%20chat-5865F2?logo=discord&logoColor=white)](https://discord.gg/EFfknne8Bm)

_Control your Haier appliance from Home Assistant entirely over your own network. You sign in once
so the integration can fetch your unit's key; after that it talks only to the appliance, on your
LAN. Everything else it needs ships with it — the published details of **every air conditioner in
the range**, and the byte-level model of **every other appliance category Haier documents**. Keep a
copy of that key and setup works with no internet at all._

**In the HACS default catalog** — on Home Assistant 2026.11 and later, search for **Haismart** under
**Settings → Marketplace**; on earlier releases, in HACS. No GitHub account is needed to install it.
[Installation](#installation) has the steps.

> **This is the home of the project.** Releases are cut and issues answered at
> [`enapt/haismart-local`](https://github.com/enapt/haismart-local), and it is the copy the catalog
> lists. Copies exist elsewhere, with version numbers of their own; if you arrived from one, check
> what you are running against [the releases](https://github.com/enapt/haismart-local/releases).

**🌐 Getting started in your language:** [Bahasa Indonesia](docs/i18n/README.id.md) ·
[ไทย](docs/i18n/README.th.md) · [Tiếng Việt](docs/i18n/README.vi.md) ·
[Bahasa Melayu](docs/i18n/README.ms.md) · [Filipino](docs/i18n/README.fil.md)\
_The integration's own screens follow your Home Assistant language, in 31 languages. These docs are
English-only; the pages above cover install and setup._

<details>
<summary><b>Table of contents</b></summary>

- [Is my appliance supported?](#is-my-appliance-supported) —
  [air conditioners](#air-conditioners) · [everything else](#everything-else)
- [What you get](#what-you-get) —
  [an air conditioner](#an-air-conditioner) · [any other appliance](#any-other-appliance)
- [Before you install](#before-you-install)
- [Installation](#installation)
- [Set up your appliance](#set-up-your-appliance)
- [Automation examples](#automation-examples)
- [Going fully cloud-independent](#going-fully-cloud-independent)
- [Something not working?](#something-not-working)
- [Documentation](#documentation) — every guide in this repository
- [Contributing](#contributing) · [Credits](#credits)
- [How sign-in works](#how-sign-in-works) · [Disclaimer](#disclaimer)

</details>

> [!IMPORTANT]
> Your Haier account is used **once**, during setup, to fetch your appliance's local encryption
> key. From then on Home Assistant talks directly to the appliance over TCP port 56800 on your LAN,
> and keeps working if your internet does not.

## Is my appliance supported?

**The app you use is what matters, not the country you're in.** If your appliance pairs with the
**Haier / Haismart** app (also branded *Haier U+* or *uHome*), you're in the right place. Despite the
"SE-Asia" label the platform carries internally, accounts registered well outside that region work
fine.

| Your app | Supported here? | Use instead |
|---|---|---|
| **Haier / Haismart / Haier U+ / uHome** | ✅ **Yes** | — |
| hOn (mostly Europe) | ❌ No — these modules don't open port 56800 at all | [Andre0512/hon](https://github.com/Andre0512/hon) |
| Haier 智家 (mainland China) | ❌ No — different cloud | [banto6/haier](https://github.com/banto6/haier) |
| SmartHQ (US / GE Appliances) | ❌ No — different platform entirely | — |
| SmartAir2 / Smart Clima (older units) | ⚠️ Usually not — they use the same port with an older, unencrypted protocol; one unit is known to work here, see [DEVICES.md](DEVICES.md#older-smartair2-units) | [oxystin/homebridge-haier-air-conditioner](https://github.com/oxystin/homebridge-haier-air-conditioner) |

**Quick check:** if `nc -z <your-appliance-ip> 56800` succeeds, the local protocol is listening.

Anything with **no Wi-Fi module of its own** is out of reach whatever app it uses — bulbs, sockets,
curtains, door and motion sensors sitting behind a Haier gateway have no address of their own and do
not speak this protocol.

### Air conditioners

The case this was built for, and by far the best tested. Confirmed units are listed in
[`DEVICES.md`](DEVICES.md) — but yours will very likely work even if it isn't there, and not by
luck: the integration carries the published description of **every air conditioner in the
manufacturer's catalogue, 1,451 product codes covering 1,416 model numbers**, in every region and
category, window units included. Which settings each has, what its faults are called, which controls
it ignores in which state — so it configures itself for a unit nobody here has ever seen.

Many of those entries are the same unit in another colour or market, and 21 model names are shared
by more than one product, which is why setup asks which product yours is rather than trusting the
label. If something decodes oddly, that's a
[great issue to open](docs/TROUBLESHOOTING.md#before-you-open-an-issue).

### Everything else

Water heaters (electric, gas and heat-pump), refrigerators, washing machines, a twin washer + dryer,
cooker hoods, gas hobs, sterilising cabinets, ovens and air purifiers are covered too —
**166 product types across 37 device classes** — but through a different mechanism, and the
difference is worth knowing before you rely on it.

There is no appliance-specific code behind any of them. Haier publishes, per product type, the
position and meaning of every field in a status report; the integration ships those maps and fetches
one for a type it does not already carry. Your appliance's own model then says which of those fields
it actually has, and each becomes an entity of the right kind — see
[any other appliance](#any-other-appliance) for what that produces.

⚠️ **The maps are the manufacturer's, and most categories have never been seen on real hardware
here.** One non-air-conditioner has been commanded successfully — a heat-pump water heater's
setpoint, accepted by the appliance and read back — but that is one attribute on one unit, not a
guarantee for the rest. The decode
is checked against every capture held here — air conditioners from four families, a heat-pump water
heater, a washing machine and a twin washer + dryer. If you own one of the rest, it should come up correctly and its diagnostics will
say exactly what was decoded; please
[open an issue](docs/TROUBLESHOOTING.md#before-you-open-an-issue) either way, including one that
just works. Two things are deliberately withheld until somebody can verify them: settings written
through a *group* command (a water heater's reservation times, a washer's programme), and the 27
product types Haier publishes only in an older profile format.

➡️ **[Appliance support in detail](docs/appliances.md)** — every device class carried, which tier of
evidence each sits in, and what is deliberately withheld.

## What you get

### An air conditioner

One device per air conditioner, with:

| Entity | What it does |
|---|---|
| **Climate** | Setpoint, mode (cool / heat / dry / fan-only / auto), fan speed, **swing on each vane axis separately**, presets (eco / sleep / boost), on/off. Heat is offered only when the unit itself reports it can heat. On units that report their compressor it also says what the unit is *doing* — cooling, idle, drying, heating, fan, off — which Home Assistant's tile card badges on the icon and the thermostat card prints under the temperature |
| **Indoor / outdoor temperature** | The AC's own room reading, and the outdoor probe on units that have one |
| **Switches** | Strong, Quiet, Health, Sleep, Display light |
| **Eco** | Eco level, on models where it's confirmed |
| **Left-right vane** / **Up-down vane** | Where each vane points, on units that publish its positions. Four-way cassettes get a select per louvre |
| **Power** / **Energy** | Live watts, and a running kWh total straight onto the Energy dashboard, on the units that report them. Most units carry the energy register and never fill it in; there it reads *unknown*. See [Energy monitoring](docs/behaviour.md#energy-monitoring) |
| **Running telemetry** *(diagnostic)* | Compressor current and frequency, coil and discharge temperatures, and whether the compressor and indoor fan are actually running |
| **Air quality** | PM2.5, CO₂, formaldehyde, a VOC index and humidity on units carrying the probes, plus the unit's own rating of the air. No probe, no entity; a probe reading nothing shows *unknown* rather than a fake zero |
| **Self-clean** | A **Start self-clean** button (a cycle runs to completion, so a button rather than a switch), a sensor for whether one is running, and a **Last self-clean** timestamp for "days since" reminders. The button greys out when a cycle can't be started |
| **Filter** *(diagnostic, problem)* | The AC's own filter-change reminder. Units that meter their purifier board also get **Purifier runtime** in hours |
| **Extra controls** | The optional functions the vendor app offers a control for — fresh air, electric heating, ambient light, energy saving, mould prevention, dry-out, heatstroke prevention, presence-based airflow, the display's temperature unit — as switches and selects, on units that have them |
| **Optional features** *(diagnostic, on/off)* | Read-only for the functions the app offers no control for: 10 °C keep-warm, intelligent mode, humidification, the buzzer, the control-panel lock, purification, and others your unit has |
| **Presence** *(diagnostic, enum)* | Where a presence-sensing unit is directing air (off / avoid / follow / on) and what its sensor sees (nobody, one person, several). Only on units with the sensor; where the airflow can be commanded it is a select under *Extra controls* instead |
| **Fault** *(diagnostic, problem)* | Whether the unit reports a fault. Its attributes name the active faults with the service code the unit shows (E1, F4, …) — what an engineer will ask for |
| **Last changed by** *(diagnostic)* | Handset, the unit's own panel, or the network — an automation trigger for when someone picks up the remote |
| **Model ID** *(diagnostic)* | The identifier that selects your unit's report layout; the full value is on its `uplus_id` attribute. Quote it in a bug report about a model that isn't decoded |
| **Cloud connection** *(diagnostic, on/off)* | Whether the AC itself can still reach Haier's servers — see [going fully cloud-independent](#going-fully-cloud-independent) |

Which appear depends on your model: the integration reads your unit's own model and offers only
what that unit has, so a heat pump gets Heat and a cooling-only unit does not. A setting your AC
ignores in its current mode keeps its control visible and showing the real state; the command is
refused with the reason rather than the control being greyed out.

➡️ **[How the controls behave](docs/behaviour.md)** — mode-dependent settings, presets, vane
positions, **energy monitoring** and **polling**, in detail.

### Any other appliance

Your appliance's entities are built from two things: the manufacturer's published byte map for its
product class, and **your unit's own declaration** of which of those fields it actually has. Nothing
a unit does not declare becomes an entity, so you do not get a phantom control for a feature your
model was never built with.

Each declared field becomes the kind of entity it deserves, carrying the manufacturer's own unit,
range and option list:

| Haier says | You get |
|---|---|
| a writable number with a range | a **number**, clamped to *your unit's* declared range |
| a writable option list | a **dropdown** with the manufacturer's own labels |
| a writable on/off | a **switch** |
| a reading with a unit | a **sensor**, with the right device class so it charts and totals correctly |
| a read-only on/off | a **binary sensor** |
| a fault table | a **fault** sensor naming the faults **that appliance** can raise |

A **water heater** additionally gets a real `water_heater` entity — its own temperature range and
its own operating modes, not a thermostat's. Categories with a natural Home Assistant entity get one
as that support is confirmed; everything else is fully readable through the entities above.

**Not every appliance gets controls.** Only one setting on an appliance that is not an air
conditioner has been seen accepted (that water heater's setpoint), so a writable field becomes a
control only where that is a reasonable risk:

* a **water heater** gets its controls;
* a **washing machine or washer-dryer** of a class the integration has a layout for (`0501`, `0504`)
  is read-only until you turn on **Configure → Enable washer and dryer controls**, and each command
  then needs remote control turned on at the machine's own panel; any other laundry appliance stays
  read-only;
* **anything else** of a type Haier names — a refrigerator, a cooker hood, an air purifier — is
  read-only until you turn on **Configure → Enable controls (unconfirmed)**, and a setting may be
  refused; a type nobody here can name stays read-only. Even with the option on, nothing that
  lights, heats or cooks is offered (a hood's heated self-clean, for one), nor upkeep such as a
  firmware update, network pairing or the clock;
* a **gas hob, an oven or a sterilising cabinet never gets a control**. Every reading is still there.

[Appliance support](docs/appliances.md#what-is-actually-proven-and-what-is-not) has the detail.

Every generated entity also carries Haier's own identifier and description for the field
(`haier_attribute`, `haier_description`) as attributes, so anything named oddly is easy to report
precisely. A few names are that raw identifier rather than English: the air purifier publishes two
of its switches only in pinyin.

**What the bigger categories actually carry.** These are read from the manufacturer's maps, not a
wish list — your unit gets the subset it declares:

| Category | types | Some of what it reads and controls |
|---|---:|---|
| **Water heaters** (electric) | 76 | Target and current temperature · heating status · tank volume · power draw · reservation schedules with their own temperatures · changed-by |
| **Refrigerators** | 16 | Fridge and freezer temperatures, targets and sensor readings · door status · quick-freeze and quick-chill · intelligence mode · interior light · ambient sensor |
| **Washing machines** | 15 | Spin speed · cycle phase · remaining wash time · actual load weight · detergent level · water used · permanent-press and loosen options · child-lock · read-only unless you turn its controls on ([details](docs/appliances.md#washing-machine-0501)) |
| **Twin washer + dryer** | 1 | Both drums, each from its own status report: programme, cycle phase, remaining time, door and door lock, spin, temperature, dry level, dosing · read-only unless you turn its controls on ([details](docs/appliances.md#twin-washer--dryer-0504)) |
| **Gas water heaters** | 9 | Target and outlet temperature · water flow · valve and flow status · safety lock · energy saving · smart temperature sensing · methane alarm |
| **Sterilising cabinets** | 5 | Air quality · humidity · air-cleaning status · door smart-open · lock · clock · read only, never controlled |
| **Cooker hoods** | 4 | Fan speed (level and percent) · scene lighting · self-clean · smart wind and pressurise · gesture control · presence sensing |
| **Gas hobs** | 3 | Per-burner ignition and flame status · per-burner target temperature and timers · child-lock · read only, never controlled |
| **Heat-pump water heaters** | 2 | Target and current temperature · operating mode · electric-heating and auto-defrost · four reservation schedules · off-peak windows · energy saved |
| **Steam ovens** | 2 | Cleaning/bake status and steps · probe and sensor temperatures · waste-water and water-hardness · standby · read only, never controlled |
| **Air purifiers** | 1 | Air quality (dust and LED) · filter life · humidity · fan velocity · timer |

**A worked example — the heat-pump water heater from [issue #13](https://github.com/enapt/haismart-local/issues/13):**
27 entities, built with no water-heater-specific code. A `water_heater` entity at its declared
35–75 °C with the eight modes that unit lists (instant heat, off-peak, three reservation
combinations, keep-warm, Eco sterilise, adaptive); sensors for its working state and remaining hot
water; a dual-source heating switch; the reservation schedule; and a fault sensor reading that
appliance's own 32-fault table. Its decode agrees with Haier's own cloud on **every** value, across
five separate downloads — and the fifth confirms a setpoint change sent *from* Home Assistant being
accepted by the appliance.

## Before you install

- Home Assistant and the appliance must be on the **same subnet**. There's no cloud relay to fall
  back on.
- The appliance accepts **one local session at a time**. Running another Haier local integration
  against the same unit will make both misbehave.
- Installing this **does not stop your appliance talking to Haier**. It keeps its own cloud connection
  unless you firewall it — see [going fully cloud-independent](#going-fully-cloud-independent).
- A **DHCP reservation** is optional: if the appliance's address moves, the integration finds the
  unit again by its device ID and follows it.
- Social logins (Google / Facebook / Apple) have no password to sign in with. Create an email/password
  Haier account, **share the appliance to it** in the app, and use that here — sharing grants the same
  local access as ownership.

## Installation

### Option 1 — the Marketplace or HACS (recommended)

Haismart is in the HACS default catalog. Home Assistant 2026.11 and later list that catalog in the
**Marketplace** they have built in; earlier releases use [HACS](https://hacs.xyz/). Installing from
the catalog needs no GitHub account.

The quickest way is the button, which opens this repository in whichever yours has:\
[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=enapt&repository=haismart-local&category=integration)

Or find it yourself:

**Marketplace (Home Assistant 2026.11 and later):**

1. **Settings** → **Marketplace**, and search for **Haismart**.
1. Select **Haismart (Haier local)** → **Install**, then **Install** again in the dialog.
1. The Marketplace opens the setup straight away when it can, and tells you when Home Assistant has
   to restart first.

**HACS (Home Assistant 2026.10 and earlier):**

1. Open **HACS** from the sidebar and search for **Haismart**.
1. Open **Haismart (Haier local)** → **Download**, then **Download** again in the version dialog.
1. **Restart Home Assistant.** Code installed by HACS loads only at startup — reloading the entry is
   not enough.

<details>
<summary>Search doesn't find it — add it by link</summary>

**Marketplace:** **Settings** → **Marketplace** → **Add from link**, top right → GitHub link
`https://github.com/enapt/haismart-local` → **Add**. Adding a repository by link needs a GitHub
connection; the Marketplace asks for one the first time.

**HACS:** three-dot menu, top right → **Custom repositories** → repository
`https://github.com/enapt/haismart-local`, type **Integration** → **Add**, then search for
**Haismart** again.

</details>

**Updating.** New releases arrive under **Settings** → **Updates**. Restart Home Assistant after
installing one — on 2026.11 and later a repair reminds you, and can restart it for you.

**Installed it with HACS already?** There is nothing to do on upgrading to Home Assistant 2026.11: it
moves what HACS installed into the Marketplace when it first starts, including a copy you added as a
custom repository, and updates keep arriving.

**Install one copy.** Forks of this repository install the same `haismart` integration into the
same folder, so a second copy overwrites the first one's files while both keep offering updates. To
switch from a fork to this repository, remove the fork in HACS or the Marketplace first, then install
this one and restart. Your appliances are kept: they belong to the integration, not to the copy.

<details>
<summary>Option 2 — manual installation</summary>

1. Download the source of the [latest release](https://github.com/enapt/haismart-local/releases/latest).
1. Copy the `custom_components/haismart/` folder into your Home Assistant `config/custom_components/`.
1. Restart Home Assistant.

It's fully self-contained — no `pip install` step, the helper libraries are bundled.

</details>

## Set up your appliance

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=haismart)

Or: **Settings → Devices & Services → + Add Integration → Haismart**. If it isn't listed, hard-refresh
your browser (<kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>R</kbd>). Then pick one of the paths offered:

**Sign in (recommended).** Enter your Haier account email (or phone), password, and the country your
**account** was registered in. The integration lists your appliances, fetches the chosen one's key,
finds it on your network, and reads which model it is — you won't paste or choose anything.

> The country field is the **phone dialling code of the country your Haier account was created in**
> — not where the appliance is installed, and not necessarily where you live now. Getting it wrong is the
> single most common setup failure, because Haier's server reports it as "account not registered",
> which reads like a wrong password.

**I already have this unit's local key.** The offline route. Home Assistant looks for Haier
appliances on your network, asks each to identify itself, and lists what answered; you pick yours
and paste the key. If you have no key saved — from a previous install (its **Reconfigure → Show the
local key**), or a backup — sign in instead: the appliance itself will never hand it over.

The offline route then asks **which model** you have, from the short list of models sharing your
unit's product family, by the number printed on its label; signing in needs no answer, because the
account already says. Answering unlocks the fault names, the
availability rules and your unit's real feature list. **Skipping is fine** — the rules every model
in that family agrees on are used instead, which still covers every fault name.

### Adding another appliance

The account from your first unit is stored, so **Add Integration → Haismart** offers a third choice,
first in the list: **use the Haier account already added** — no password, no key, no address. It
lists the appliances on that account that are not set up yet; pick one. A unit appearing in Home
Assistant's **Discovered** box leads to the same confirmation.

Signing in a second time works but gains nothing: each sign-in registers a new terminal with Haier,
and every appliance already set up on that account is updated with the new credentials.

## Automation examples

```yaml
# Pre-cool the living room before you get home
automation:
  - alias: "Pre-cool before arrival"
    triggers:
      - trigger: zone
        entity_id: person.me
        zone: zone.home
        event: enter
    actions:
      - action: climate.set_temperature
        target: { entity_id: climate.living_room_ac }
        data: { temperature: 23, hvac_mode: cool }
```

```yaml
# Quiet mode overnight
automation:
  - alias: "AC quiet at night"
    triggers:
      - trigger: time
        at: "22:30:00"
    actions:
      - action: switch.turn_on
        target: { entity_id: switch.living_room_ac_quiet }
```

## Going fully cloud-independent

**The local key is the only thing that has to come from Haier.** Everything else — how to read the
reports, the faults and rules of every published product, which model yours is — ships with the
integration or comes from the appliance. The one remaining cloud dependency is that Haier's server
can **rotate** the key, which the integration re-fetches. If you'd rather your appliance never
phoned home at all:

1. **Archive the key first.** On the appliance's entry, choose **Reconfigure → Show the local key**:
   it shows the key and its version with the device ID, address and model ID, and changes nothing.
   Only an administrator can open it. The key is also in every Home Assistant backup, because it is
   stored in the entry.
2. **Block the appliance's internet access** at your router — the simplest rule that works is denying traffic
   to `43.156.75.60`, Haier's gateway. Keep the LAN open: Home Assistant still needs port 56800.
   DNS blocking has not been verified as a way to cut the units off, so prefer the address rule; and
   router features called "MAC filtering" or "IP filtering" often cut the device off your LAN
   entirely.
3. The key can then never rotate, so the copy you archived stays valid indefinitely, however long
   has passed. You can always re-add the unit later through the offline path with no cloud involved.
4. **Check that it worked.** The **Cloud connection** diagnostic sensor asks the appliance itself — over a
   local query that never contacts Haier — whether it can still reach the cloud. Once your block is
   in place it turns **off** within a couple of minutes, and off is the state you want. Local control
   is unaffected the whole time.

Full details, including the domain list: [`INSTALL.md`](INSTALL.md).

## Something not working?

Three things cover most of it:

* **Sign-in fails** — it is almost always the **country code**: the dialling code of the country your
  Haier account was registered in, which may not be where you live.
* **It keeps asking for the key** — the appliance can still reach Haier, so its key keeps changing,
  and this setup has no account to fetch the new one with (or Home Assistant cannot reach Haier's key
  service). Sign in, or block the appliance from the internet so the key stops changing:
  [Going fully cloud-independent](#going-fully-cloud-independent) explains the trade-off, and the
  troubleshooting guide explains how to get a fresh key by hand.
* **The appliance changed IP** — handled for you. The integration follows it by MAC, usually within
  the same poll.

➡️ **[Full troubleshooting guide](docs/TROUBLESHOOTING.md)** — every known failure, its cause and its
fix, plus **what to include when you open an issue** so it can be answered in one round trip.

## Documentation

| | |
|---|---|
| [`INSTALL.md`](INSTALL.md) | Installing, the cloud-independent setup, and the domains involved |
| [`docs/appliances.md`](docs/appliances.md) | **Which appliances are supported, and how well** — the device classes, what is proven and what is not |
| [`docs/behaviour.md`](docs/behaviour.md) | How the controls behave: mode-dependent settings, presets, vanes, energy, polling |
| [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) | Every known failure and its fix, and what to include in an issue |
| [`docs/new-model.md`](docs/new-model.md) | Getting an unsupported model working — what to send and why |
| [`docs/report-layouts.md`](docs/report-layouts.md) | The report layouts, per family, and how a new one is identified |
| [`docs/VENDOR_LABELS.md`](docs/VENDOR_LABELS.md) | Where the fan-speed and mode names come from |
| [`docs/FUTURE_WORK.md`](docs/FUTURE_WORK.md) | Open items, with what each would take |

## Contributing

Pull requests are welcome, whether or not you write Python:

- **Report a new model** — the capture procedure in [`docs/new-model.md`](docs/new-model.md) turns
  adding a model into a desk job. No hardware access needed on our side.
- **Translations** — one JSON file per language under
  [`translations/`](packages/ha-haismart/custom_components/haismart/translations).
- **Code** — see [`CONTRIBUTING.md`](CONTRIBUTING.md). It's a three-package monorepo; tests run with
  no hardware and no network.
- **Just using it and saying it worked** on a model not in [`DEVICES.md`](DEVICES.md) is a real
  contribution too.

Protocol details, if you want to dig in: [`PROTOCOL.md`](PROTOCOL.md).

## Credits

### Contributors

| Who | What they brought |
|---|---|
| [**@darkdiamond**](https://github.com/darkdiamond) | Support for more than one model: a second report layout, the self-describing digital model, heat mode and horizontal swing. Also the sign-in country picker, localisation and this repo's CI. |
| [**@nutkkc**](https://github.com/nutkkc) | Central cabinets: captures, diagnostics and patient hardware testing on a `0d012` roof cabinet, covering the one-setting-at-a-time controls, the vanes and the running telemetry. ขอบคุณมาก 🙏 |
| [**@kucau0901**](https://github.com/kucau0901) (Yusri Salleh) | The first laundry appliance, an HWD140 twin washer + dryer, with its opt-in controls and safety gates. Also the "what kind of appliance is this?" question at setup, and the raw values behind the [laundry dashboard card](https://github.com/kucau0901/haismart-laundry-card). Terima kasih banyak 🙏 |
| [**@waqaskhawaja**](https://github.com/waqaskhawaja) | Several appliances on one account: they now take turns with Haier's service instead of cutting each other's requests off. |

And to everyone who opens an issue, reports a model, or stars the repo. ⭐

### Earlier work on Haier's protocols

| Project | What it covers |
|---|---|
| [bstuff/haier-ac-remote](https://github.com/bstuff/haier-ac-remote), [roeij/py-haier-ac-remote](https://github.com/roeij/py-haier-ac-remote) | Early port-56800 work |
| [KoalaBear84/HaierAC](https://github.com/KoalaBear84/HaierAC) | Protocol logging, session behaviour |
| [oxystin/homebridge-haier-air-conditioner](https://github.com/oxystin/homebridge-haier-air-conditioner) | SmartAir2 units and a valuable compatibility list |
| [paveldn/haier-esphome](https://github.com/paveldn/haier-esphome) | The e++ frame layer |
| [banto6/haier](https://github.com/banto6/haier) | The mainland-China cloud |
| [Andre0512/hon](https://github.com/Andre0512/hon), [pyhOn](https://github.com/Andre0512/pyhOn) | The hOn platform |

## How sign-in works

Setup uses the app's own sign-in flow with your own account: the integration signs a normal API
request with the app-level identifiers shared by every install of the Haismart app, and Haier
returns your appliance's local key. Nothing is bypassed, and no per-user secret of anyone else's is
involved — the same interoperability model [`banto6/haier`](https://github.com/banto6/haier) uses
for Haier's mainland app and [pyhOn](https://github.com/Andre0512/pyhOn) for the hOn platform. Those
identifiers ship as defaults and are overridable by environment variable (`HAISMART_APP_ID`,
`HAISMART_APP_KEY`, `HAISMART_CLIENT_ID`, `HAISMART_APP_VERSION`). Everything after setup is local,
on port 56800.

## Disclaimer

An independent community project, **not affiliated with, authorised, or endorsed by Haier**. "Haier",
"Haismart" and "Haier U+" are trademarks of their respective owners, used here only to identify the
hardware this software interoperates with.

Setup signs in to Haier's account API with **your own** credentials; nothing is bypassed. Sharing a
device to a secondary account may be governed by the app's terms of service, and compliance is your
responsibility. Provided as-is, without warranty, for use with hardware you own on your own network.

Licensed under [MIT](LICENSE).
