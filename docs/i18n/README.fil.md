# Haismart Local — Mga Haier appliance sa Home Assistant, walang cloud

**🌐 [English](../../README.md) · [Bahasa Indonesia](README.id.md) · [ไทย](README.th.md) · [Tiếng Việt](README.vi.md) · [Bahasa Melayu](README.ms.md) · Filipino**

Kontrolin ang inyong Haier appliance mula sa Home Assistant nang buo sa sariling network ninyo.
Mag-sign in kayo nang **isang beses** para makuha ng integration ang encryption key ng unit —
pagkatapos noon, ang Home Assistant ay direktang nakikipag-usap na lamang sa appliance sa inyong LAN
sa pamamagitan ng TCP port 56800. Ang pagbasa ng estado at pagpapadala ng utos ay hindi na lumalabas
ng inyong network, at patuloy itong gumagana kahit mawalan kayo ng internet.

> ⚠️ Buod lamang ang pahinang ito. **Nasa Ingles lamang ang kumpletong dokumentasyon** — tingnan ang
> [pangunahing README](../../README.md) para sa mas malalim na pag-install, troubleshooting, mga
> halimbawa ng automation, at kung paano maging ganap na malaya sa cloud.

> ℹ️ Nasa Ingles pa ang mga screen ng integration para sa wikang Filipino. Kung nais ninyong isalin
> ang mga ito, malugod naming tatanggapin ang isang pull request — tingnan ang
> [CONTRIBUTING.md](../../CONTRIBUTING.md).

## Suportado ba ang aking appliance?

**Ang app na ginagamit ninyo ang mahalaga, hindi ang bansa ninyo.** Kung ang inyong appliance ay
ipinapares sa **Haier / Haismart** app (kilala rin bilang *Haier U+* o *uHome*), nasa tamang lugar
kayo.

| Ang app ninyo | Suportado dito? | Gamitin sa halip |
|---|---|---|
| **Haier / Haismart / Haier U+ / uHome** | ✅ **Oo** | — |
| hOn (karamihan sa Europa) | ❌ Hindi — hindi binubuksan ng mga module na ito ang port 56800 | [Andre0512/hon](https://github.com/Andre0512/hon) |
| Haier 智家 (mainland China) | ❌ Hindi — ibang cloud | [banto6/haier](https://github.com/banto6/haier) |
| SmartHQ (US / GE Appliances) | ❌ Hindi — ganap na ibang platform | — |
| SmartAir2 / Smart Clima (mas lumang unit) | ⚠️ Kadalasan ay hindi — gumagamit sila ng parehong port na may lumang protocol na walang encryption; may isang unit na kilalang gumagana rito, tingnan ang [DEVICES.md](../../DEVICES.md#older-smartair2-units) | [oxystin/homebridge-haier-air-conditioner](https://github.com/oxystin/homebridge-haier-air-conditioner) |

**Mabilisang pagsusuri:** kung gumana ang `nc -z <ip-ng-appliance-ninyo> 56800`, aktibo ang lokal na
protocol.

Ang mga bagay na **walang sariling Wi-Fi module** — mga bombilya, saksakan, kurtina, at sensor ng
pinto at galaw na nasa likod ng isang Haier gateway — ay hindi maaabot anuman ang app: wala silang
sariling address at hindi sila nagsasalita ng protocol na ito.

### Mga aircon

Ito ang pinakahinog at pinakamasusing nasubukan. Nakalista sa [`DEVICES.md`](../../DEVICES.md) ang
mga unit na kumpirmadong gumagana. Wala roon ang modelo ninyo? Malamang gumana pa rin ito, at hindi
ito swerte lamang: dala na ng integration ang opisyal na paglalarawan ng **bawat aircon sa katalogo
ng gumawa — 1,451 product code na sumasaklaw sa 1,416 numero ng modelo** — kung anong mga setting
mayroon ang bawat modelo, ano ang tawag sa bawat depekto, at aling mga kontrol ang binabalewala sa
aling kalagayan, kaya kaya nitong i-configure ang sarili para sa unit na hindi pa namin nakikita.

> Ang katalogo ng gumawa ay sinasala ayon sa rehiyon **at** ayon sa kategorya ng produkto — iyan ang dahilan kung bakit madaling maiwan ang mga window aircon. Naririto ang **bawat kategorya ng aircon mula sa bawat rehiyon**.

### Iba pang appliance

Suportado rin ang mga water heater (kuryente, gas at heat pump), refrigerator, washing machine,
washer-dryer, range hood, gas stove, sterilising cabinet, oven at air purifier — **166 uri ng produkto
sa 37 na klase ng device** — ngunit sa ibang paraan: walang kodigong nakalaan sa bawat appliance,
kundi ang opisyal na byte map ng Haier para sa uring iyon, sinala ng deklarasyon mismo ng inyong
unit kung alin sa mga iyon ang talagang mayroon ito.

Naka-off bilang default ang mga kontrol ng mga appliance na ito, maliban sa water heater; i-on ang mga
ito sa **Configure** ng integration. Hindi kailanman binibigyan ng kontrol ang gas stove, oven at
sterilising cabinet — nananatili ang lahat ng pagbasa.

⚠️ Sa gumawa nanggaling ang mga mapa, **ngunit karamihan sa mga kategoryang iyon ay hindi pa
nasusubukan sa tunay na kagamitan dito**. Sa ngayon ay **isang** setting pa lamang sa appliance na
hindi aircon ang matagumpay na naipadalhan ng utos — ang itinakdang temperatura ng isang heat-pump
water heater, na tinanggap ng appliance at nabasa muli bilang kumpirmasyon. Hindi pa napapatunayan
ang iba. Kung mayroon kayo ng alinman sa mga ito, mangyaring
[iulat ninyo ito](../TROUBLESHOOTING.md#before-you-open-an-issue) — pati na kung maayos ang lahat.
Nasa [Appliance support in detail](../appliances.md) (Ingles) ang mga detalye.

Dalawang bagay ang sadyang hindi pa iniaalok hangga't walang nakapagpapatunay sa mga ito: ang mga
setting na isinusulat sa pamamagitan ng *group* na utos (ang mga oras ng reserbasyon ng water heater,
ang programa ng washing machine), at ang 27 uri ng produkto na inilalathala lamang ng Haier sa lumang
format ng profile.

## Ano ang makukuha ninyo

### Mga aircon

Isang device kada aircon: **Climate** (temperatura, mode, bilis ng bentilador, swing — hiwalay para sa pataas-pababa at pakaliwa-pakanan — on/off), mga
sensor ng temperatura sa **loob** at **labas**, mga **switch** (Strong, Quiet, Health, Sleep, Display
light), pagpipiliang **Eco**, pagpipilian ng **posisyon ng vane** kung inilalathala ito ng unit
ninyo, sensor ng **Fault** na pinangangalanan ang sira kasama ang code na ipinapakita ng unit,
**self-clean** (isang button at isang sensor), **power** at **energy** kung iniuulat ito ng unit,
**air quality** kung mayroon itong mga probe, **paalala sa pagpapalit ng filter** kung mayroon nito,
at mga diagnostic: **Model ID** at **Cloud connection** (kung kaya pa ng aircon na abutin ang mga
server ng Haier — kapaki-pakinabang kapag hinarangan ninyo ito).

Nakadepende sa modelo ninyo kung alin ang lalabas: binabasa ng integration ang sariling modelo ng
unit ninyo at inaalok lamang ang talagang mayroon ito. Buong listahan:
[What you get](../../README.md#what-you-get).

### Iba pang appliance

Binubuo ang kanilang mga entity mula sa byte map ng gumawa kasama ang deklarasyon mismo ng unit: ang
isang numerong maisusulat ay nagiging **number** na nasa saklaw na idineklara ng inyong unit, ang
listahan ng pagpipilian ay nagiging **dropdown** na may mga label ng gumawa, ang isang switch ay
nagiging **switch**, ang isang pagbasa ay nagiging **sensor** na may tamang yunit, at ang talaan ng
depekto ay nagiging **Fault** sensor ng mismong appliance na iyon. May sariling entity na
`water_heater` pa ang mga water heater, kasama ang sarili nitong saklaw ng temperatura at mga mode
ng paggana.

## Pag-install

Nasa HACS default catalog ang Haismart, kaya hindi na kailangang magdagdag muna ng repository, at
hindi kailangan ng GitHub account.

**Home Assistant 2026.11 at mas bago (Marketplace):**

1. **Settings → Marketplace**, saka hanapin ang **Haismart**.
1. Piliin ang **Haismart (Haier local)** → **Install**, at **Install** ulit sa dialog.
1. Kapag kaya, agad na binubuksan ng Marketplace ang setup; sasabihin nito kung kailangan munang
   i-restart ang Home Assistant.

**Home Assistant 2026.10 at mas luma (HACS):**

1. Tiyaking naka-install ang [HACS](https://hacs.xyz/).
1. Sa HACS, hanapin ang **Haismart** → **Download**.
1. **I-restart ang Home Assistant.** Sa startup lamang nilo-load ang code na in-install ng HACS.

Hindi lumalabas sa paghahanap? Idagdag ito gamit ang link: **Settings → Marketplace → Add from link**
→ `https://github.com/enapt/haismart-local` → **Add** (kailangan dito ng koneksyon sa GitHub), o sa
HACS → three-dot menu → **Custom repositories**, uri na **Integration**.

Pagkatapos mag-update, i-restart ang Home Assistant; sa 2026.11 at mas bago, may repair na
magpapaalala at puwedeng mag-restart para sa iyo.

Naka-install na sa HACS? Wala kang kailangang gawin pag-upgrade sa Home Assistant 2026.11: kusa nitong
inililipat sa Marketplace ang mga na-install ng HACS, at patuloy na darating ang mga update.

**Isang kopya lang ang i-install.** Ang mga fork ng repository na ito ay nag-i-install ng parehong
`haismart` integration sa parehong folder. Para lumipat mula sa isang fork, alisin muna ang fork, saka
i-install ang repository na ito at i-restart. Mananatili ang iyong mga appliance.

Pagkatapos: **Settings → Devices & Services → + Add Integration → Haismart**.

## Pag-set up

Piliin ang **Sign in** (inirerekomenda): ilagay ang email (o numero ng telepono) at password ng
inyong Haier account, at ang bansa kung saan **nakarehistro ang account**. Ililista ng integration
ang inyong mga appliance, awtomatikong kukunin ang key ng napili ninyo, at hahanapin ito sa inyong
network.

> ⚠️ **Ang pinakakaraniwang pagkakamali sa pag-set up:** ang field ng bansa ay ang **dialling code
> ng bansa kung saan ginawa ang inyong Haier account** — hindi kung saan naka-install ang
> appliance, at hindi kinakailangang kung saan kayo nakatira ngayon. Kapag mali ito, iniuulat ng
> server ng Haier na "account not registered", na parang maling password ang dating.

**Nag-sign in ba kayo gamit ang Google, Facebook o Apple?** Walang password ang mga account na iyon. Gumawa
ng Haier account gamit ang email at password, **i-share ang appliance sa account na iyon** sa app,
at saka gamitin ang account na iyon dito.

### Mayroon na kayo ng lokal na key ng unit na ito?

Ito ang offline na paraan, at halos wala itong itinatanong. Hahanapin ng Home Assistant ang mga
Haier device sa inyong network, hihilingin sa bawat isa na magpakilala, at ilalista ang mga sumagot —
piliin lamang ninyo ang sa inyo at i-paste ang key. Ang address at device ID ay mula na mismo sa
appliance.

Pagkatapos ay itatanong nito kung **anong modelo** ang mayroon kayo, sa anyo ng maikling listahan ng
mga modelong kabilang sa parehong pamilya ng produkto ng inyong unit, ayon sa numerong nakalimbag sa
label nito. Sulit itong sagutin: binubuksan nito ang mga pangalan ng depekto, ang mga panuntunan sa
availability, at ang tunay na listahan ng tampok ng inyong unit. **Ayos lang laktawan ito** —
gagamitin ang mga panuntunang pinagkakasunduan ng lahat ng modelo sa pamilyang iyon, at saklaw pa rin
nito ang lahat ng pangalan ng depekto.

> Ang key ang tanging bagay na hindi ibibigay ng appliance. Kung wala kayong naka-save — mula sa
> **Reconfigure → Show the local key** ng dating pag-install, o mula sa backup — gamitin na lamang ang **Sign in**;
> kukunin nito ang key para sa inyo.

### Kung paulit-ulit itong humihingi ng bagong key

Ang appliance na nakakaabot pa sa mga server ng Haier ay binibigyan ng **bagong lokal na key nang
ilang beses sa isang araw**. Kung idinagdag ang entry nang walang Haier account, hindi makakakuha ng
bago ang Home Assistant — pagkatapos magpalit ng key, sa susunod na restart ay hihinto sa paggana ang
device at magmumukhang nawala ang configuration nito. Ang muling pagdagdag nang manu-mano ay tatagal
lamang hanggang sa susunod na palit.

Dalawang paraan para tuluyang matapos ito, at mabuting gawin habang gumagana pa ang lahat:

- **Idagdag ang inyong Haier account** sa unit na iyon: Settings → Devices & Services → Haismart →
  ang device → Reconfigure → *Add my Haier account, so the key refreshes itself*. Awtomatiko nang kukunin ang bawat palit ng
  key.
- **O harangan ang internet ng appliance** sa inyong router. Titigil na itong magpalit ng key at
  mananatiling wasto ang hawak ninyo. Hindi apektado ang lokal na kontrol sa alinmang paraan.

Bago humarang, **itabi muna ang key**: sa entry ng appliance, piliin ang **Reconfigure → Show the local
key** — ipinapakita nito ang key nang walang binabago, at kasama rin ang key sa bawat backup ng Home
Assistant. Ang
pinakasimpleng panuntunang napatunayang gumagana ay ang pagtanggi sa trapiko papunta sa
`43.156.75.60`, ang gateway ng Haier; iwanang bukas ang LAN, dahil kailangan pa rin ng Home Assistant
ang port 56800. Huwag gamitin ang mga feature ng router na tinatawag na "MAC filtering" o "IP
filtering" — madalas nitong tuluyang inaalis ang device sa LAN. Kapag gumana ang pagharang, magiging
**off** ang diagnostic sensor na **Cloud connection** sa loob ng ilang minuto. Ang mga detalye ay nasa
[Going fully cloud-independent](../../README.md#going-fully-cloud-independent) (Ingles).

### Pagdaragdag ng isa pang appliance

Nakatabi ang account mula sa una ninyong unit, kaya nag-aalok ang **Add Integration → Haismart** ng
pangatlong pagpipilian, una sa listahan: **Use the Haier account already added** — walang password,
key o address. Inililista nito ang mga appliance sa account na iyon na hindi pa naka-set up; pumili ng
isa. Ang unit na lumalabas sa kahong **Discovered** ng Home Assistant ay humahantong sa parehong
kumpirmasyon. Gumagana rin ang pag-sign in nang ikalawang beses, pero walang naidudulot na pakinabang.

## Bago mag-install

- Kailangang nasa **iisang subnet** ang Home Assistant at ang appliance. Walang cloud relay na
  panghalili.
- Tumatanggap ang appliance ng **isang lokal na session lamang sa bawat pagkakataon** (mga 17
  segundo kada session).
- Kapag nagpatakbo ng isa pang lokal na Haier integration sa parehong unit, parehong magkakaproblema
  ang dalawa.
- Ang pag-install nito ay **hindi humihinto sa pakikipag-usap ng appliance ninyo sa Haier**, maliban
  kung haharangan ninyo ito sa firewall.
- Maayos ang **DHCP reservation** para sa appliance ngunit hindi kailangan: kapag nagbago ang IP
  address nito, hahanapin muli ng integration ang unit sa device ID nito at susunod dito.

## Kailangan ng tulong?

Mag-ulat ng isyu sa [GitHub Issues](https://github.com/enapt/haismart-local/issues) — **sa Ingles
kung maaari**. Basahin muna ang [bahaging "Before you open an issue"](../TROUBLESHOOTING.md#before-you-open-an-issue)
sa gabay sa troubleshooting.

## Paalala

Isang independiyenteng proyekto ng komunidad, **hindi kaanib, hindi awtorisado, at hindi inendorso ng
Haier**. Ang "Haier", "Haismart" at "Haier U+" ay mga trademark ng kani-kanilang may-ari, ginagamit
dito para lamang tukuyin ang hardware na gumagana kasama ng software na ito. Nagsa-sign in ang setup sa
account API ng Haier gamit ang **sarili ninyong** credentials; walang nilalampasan. Ang pagbabahagi ng
device sa ikalawang account ay maaaring saklaw ng terms of service ng app, at kayo ang may pananagutan
sa pagsunod dito. Ibinibigay kung ano ito, nang walang warranty, para gamitin sa hardware na pag-aari
ninyo sa sarili ninyong network. Ang tekstong may bisa ay ang [bersiyong Ingles](../../README.md#disclaimer).
