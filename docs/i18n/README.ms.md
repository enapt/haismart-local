# Haismart Local — Perkakas Haier dalam Home Assistant, tanpa awan

**🌐 [English](../../README.md) · [Bahasa Indonesia](README.id.md) · [ไทย](README.th.md) · [Tiếng Việt](README.vi.md) · Bahasa Melayu · [Filipino](README.fil.md)**

Kawal perkakas Haier anda daripada Home Assistant sepenuhnya melalui rangkaian anda sendiri. Anda
log masuk **sekali sahaja** supaya integrasi ini dapat mengambil kunci penyulitan unit anda —
selepas itu Home Assistant hanya berhubung dengan perkakas itu melalui TCP port 56800 dalam LAN
anda. Membaca status dan menghantar arahan tidak pernah keluar daripada rangkaian anda, dan tetap
berfungsi walaupun Internet anda terputus.

> ⚠️ Halaman ini ialah ringkasan. **Dokumentasi penuh hanya dalam bahasa Inggeris** — lihat
> [README utama](../../README.md) untuk pemasangan lanjutan, penyelesaian masalah, contoh automasi,
> dan cara memutuskan hubungan awan sepenuhnya.

> ℹ️ Home Assistant tidak menyenaraikan bahasa Melayu sebagai bahasa antara muka, jadi integrasi ini
> tiada terjemahan Melayu. Pengguna di Malaysia dan Brunei biasanya menetapkan Home Assistant kepada
> **Bahasa Indonesia** (sangat serupa dan diterjemahkan sepenuhnya di sini) atau **English**.

## Adakah perkakas saya disokong?

**Yang penting ialah aplikasi yang anda guna, bukan negara anda.** Jika perkakas anda dipasangkan
dengan aplikasi **Haier / Haismart** (juga berjenama *Haier U+* atau *uHome*), anda berada di tempat
yang betul.

| Aplikasi anda | Disokong di sini? | Guna sebagai ganti |
|---|---|---|
| **Haier / Haismart / Haier U+ / uHome** | ✅ **Ya** | — |
| hOn (kebanyakan Eropah) | ❌ Tidak — modul ini langsung tidak membuka port 56800 | [Andre0512/hon](https://github.com/Andre0512/hon) |
| Haier 智家 (China tanah besar) | ❌ Tidak — awan berbeza | [banto6/haier](https://github.com/banto6/haier) |
| SmartHQ (AS / GE Appliances) | ❌ Tidak — platform yang berlainan sama sekali | — |
| SmartAir2 / Smart Clima (unit lama) | ⚠️ Kebanyakannya tidak — kebanyakan menggunakan port yang sama dengan protokol lama tanpa penyulitan; sesetengahnya berfungsi di sini, lihat [DEVICES.md](../../DEVICES.md#older-smartair2-units) | [oxystin/homebridge-haier-air-conditioner](https://github.com/oxystin/homebridge-haier-air-conditioner) |

**Semakan pantas:** jika `nc -z <ip-perkakas-anda> 56800` berjaya, protokol setempat sedang
mendengar.

Perkakas yang **tiada modul Wi-Fi sendiri** — mentol, soket, langsir, penderia pintu dan gerakan
yang berada di belakang get laluan Haier — tidak dapat dicapai dengan aplikasi mana pun: ia tiada
alamat sendiri dan tidak bertutur dengan protokol ini.

### Penghawa dingin

Inilah yang paling matang dan paling banyak diuji. Unit yang disahkan berfungsi disenaraikan dalam
[`DEVICES.md`](../../DEVICES.md). Model anda tiada di situ? Besar kemungkinan ia tetap berfungsi, dan
bukan secara kebetulan: integrasi ini sudah membawa perihalan rasmi **setiap penghawa dingin dalam
katalog pengeluar — 1,451 kod produk yang merangkumi 1,416 nombor model** — tetapan yang ada pada
setiap model, nama bagi setiap kerosakan, dan kawalan mana yang diabaikan dalam keadaan tertentu,
jadi ia menyediakan dirinya sendiri untuk unit yang belum pernah kami lihat.

> Katalog pengeluar ditapis mengikut wilayah **dan** mengikut kategori produk — itulah sebabnya penghawa dingin tingkap mudah tertinggal. Di sini **setiap kategori penghawa dingin daripada setiap wilayah** disertakan.

### Perkakas lain

Pemanas air (elektrik, gas dan pam haba), peti sejuk, mesin basuh, mesin basuh-pengering, penghisap
asap dapur, dapur gas, kabinet pensteril, ketuhar dan penulen udara turut disokong — **166 jenis
produk dalam 37 kelas peranti** — tetapi melalui mekanisme yang berbeza: bukan kod khusus bagi
setiap perkakas, sebaliknya peta bait rasmi Haier bagi jenis produk itu, ditapis oleh perisytiharan
unit anda sendiri tentang ciri yang benar-benar ada padanya.

Kawalan pada perkakas ini, kecuali pemanas air, dimatikan secara lalai; hidupkannya dalam
**Configure** integrasi. Dapur gas, ketuhar dan kabinet pensteril tidak sekali-kali diberi kawalan —
semua bacaan kekal ada.

⚠️ Petanya datang daripada pengeluar, **tetapi kebanyakan kategori itu belum pernah diuji pada
perkakas sebenar di sini**. Setakat ini hanya **satu** tetapan pada perkakas selain penghawa dingin
pernah berjaya dihantar — suhu tetapan pemanas air pam haba, yang diterima oleh perkakas itu dan
disahkan semula. Selebihnya masih belum terbukti. Jika anda memiliki salah satunya, sila
[laporkan](../TROUBLESHOOTING.md#before-you-open-an-issue) — termasuk jika semuanya berjalan lancar.
Perinciannya ada dalam [Appliance support in detail](../appliances.md) (bahasa Inggeris).

Dua perkara sengaja belum ditawarkan sehingga seseorang dapat mengesahkannya: tetapan yang ditulis
melalui arahan *kumpulan* (masa tempahan pemanas air, program mesin basuh), serta 27 jenis produk yang
hanya diterbitkan Haier dalam format profil lama.

## Apa yang anda dapat

### Penghawa dingin

Satu peranti bagi setiap penghawa dingin: **Climate** (suhu, mod, kelajuan kipas, ayunan — berasingan untuk arah atas-bawah dan kiri-kanan — hidup/mati),
penderia **suhu dalaman** dan **luaran**, **suis** (Kuat, Senyap, Kesihatan, Tidur, Lampu paparan),
pilihan **Eco**, pilihan **kedudukan bilah** jika unit anda menerbitkannya, penderia **Kerosakan**
yang menamakan kerosakan itu berserta kod yang dipaparkan unit anda, **pembersihan sendiri** (sebuah
butang dan sebuah penderia), **kuasa** dan **tenaga** jika unit anda melaporkannya, **kualiti udara**
jika unit anda mempunyai penderianya, **peringatan tukar penapis** jika unit anda menyimpannya, serta
diagnostik: **ID Model**, **Sambungan awan** (sama ada penghawa dingin masih boleh menghubungi pelayan
Haier — berguna jika anda menyekatnya), dan **Kunci setempat**.

Yang muncul bergantung pada model anda: integrasi membaca model unit anda sendiri dan hanya
menawarkan apa yang unit itu benar-benar ada. Senarai penuh:
[What you get](../../README.md#what-you-get).

### Perkakas lain

Entitinya dibina daripada peta bait pengeluar berserta perisytiharan unit itu sendiri: nombor yang
boleh ditulis menjadi **number** dengan julat unit anda sendiri, senarai pilihan menjadi
**dropdown** dengan label pengeluar, suis menjadi **switch**, bacaan menjadi **sensor** dengan unit
yang betul, dan jadual kerosakan menjadi penderia **Fault** milik perkakas itu. Pemanas air turut
mendapat entiti `water_heater` tersendiri, lengkap dengan julat suhu dan mod operasinya sendiri.

## Pemasangan

Haismart ada dalam katalog lalai HACS, jadi tiada repositori yang perlu ditambah dahulu dan tiada
akaun GitHub diperlukan.

**Home Assistant 2026.11 dan lebih baharu (Marketplace):**

1. **Settings → Marketplace**, kemudian cari **Haismart**.
1. Pilih **Haismart (Haier local)** → **Install**, kemudian **Install** sekali lagi dalam dialog.
1. Jika boleh, Marketplace terus membuka persediaan; ia memberitahu anda jika Home Assistant perlu
   dimulakan semula dahulu.

**Home Assistant 2026.10 dan lebih lama (HACS):**

1. Pastikan [HACS](https://hacs.xyz/) sudah dipasang.
1. Dalam HACS, cari **Haismart** → **Download**.
1. **Mulakan semula Home Assistant.** Kod yang dipasang oleh HACS hanya dimuatkan semasa permulaan.

Tidak dijumpai dalam carian? Tambahkannya melalui pautan: **Settings → Marketplace → Add from link** →
`https://github.com/enapt/haismart-local` → **Add** (cara ini memerlukan sambungan GitHub), atau HACS →
menu tiga titik → **Custom repositories**, jenis **Integration**.

Selepas kemas kini, mulakan semula Home Assistant; pada 2026.11 dan lebih baharu, satu repair
mengingatkan anda dan boleh memulakannya semula untuk anda.

Sudah dipasang dengan HACS? Tiada apa yang perlu dilakukan apabila naik taraf ke Home Assistant
2026.11: ia memindahkan pemasangan HACS ke Marketplace secara automatik, dan kemas kini terus tiba.

**Pasang satu salinan sahaja.** Fork repositori ini memasang integrasi `haismart` yang sama ke dalam
folder yang sama. Untuk bertukar daripada fork, buang fork itu dahulu, kemudian pasang repositori ini
dan mulakan semula. Perkakas anda dikekalkan.

Kemudian: **Settings → Devices & Services → + Add Integration → Haismart**.

## Persediaan

Pilih **Log masuk** (disyorkan): masukkan e-mel (atau nombor telefon) dan kata laluan akaun Haier
anda, berserta negara tempat **akaun** anda didaftarkan. Integrasi akan menyenaraikan perkakas anda,
mengambil kuncinya secara automatik, dan mencarinya dalam rangkaian anda.

> ⚠️ **Kesilapan persediaan paling lazim:** medan negara ialah **kod telefon negara tempat akaun
> Haier anda dicipta** — bukan tempat perkakas dipasang, dan tidak semestinya tempat anda tinggal
> sekarang. Jika silap, pelayan Haier melaporkan "akaun tidak berdaftar", yang kelihatan
> seperti kata laluan salah.

**Log masuk dengan Google, Facebook atau Apple?** Akaun tersebut tiada kata laluan. Cipta akaun Haier dengan
e-mel dan kata laluan, **kongsi perkakas itu kepada akaun tersebut** dalam aplikasi, kemudian guna
akaun itu di sini.

### Sudah ada kunci setempat unit ini?

Laluan luar talian, yang hampir tidak bertanya apa-apa. Home Assistant mencari peranti Haier
pada rangkaian anda, meminta setiap satu memperkenalkan diri, lalu menyenaraikan yang menjawab —
anda cuma memilih milik anda dan menampal kuncinya. Alamat dan ID peranti datang daripada perkakas
itu sendiri.

Selepas itu ia bertanya **model apa** yang anda miliki, sebagai senarai pendek model dalam keluarga
produk unit anda, mengikut nombor yang tercetak pada labelnya. Menjawabnya berbaloi: ia membuka nama
kerosakan, peraturan ketersediaan, dan senarai ciri sebenar unit anda. **Melangkaunya tidak
mengapa** — peraturan yang dipersetujui oleh semua model dalam keluarga itu akan digunakan, dan itu
tetap merangkumi kesemua nama kerosakan.

> Kunci ialah satu-satunya perkara yang tidak akan diberikan oleh perkakas itu. Jika anda tiada
> simpanan — daripada **Reconfigure → Show the local key** pemasangan terdahulu, atau daripada sandaran — gunakan
> **Log masuk** sahaja; cara itu mengambilkannya untuk anda.

### Jika ia terus meminta kunci baharu

Perkakas yang masih berhubung dengan pelayan Haier diberi **kunci setempat baharu beberapa kali
sehari**. Jika entri ditambah tanpa akaun Haier, Home Assistant tidak dapat mengambil yang
baharu — selepas kunci bertukar, permulaan semula berikutnya menyebabkan peranti berhenti berfungsi
dan kelihatan seperti kehilangan tetapannya. Menambahnya semula secara manual hanya bertahan sehingga
pertukaran seterusnya.

Dua cara menyelesaikannya buat selamanya, kedua-duanya elok dilakukan sementara semuanya masih
berfungsi:

- **Tambah akaun Haier anda** pada unit itu: Settings → Devices & Services → Haismart → peranti →
  Reconfigure → *Add my Haier account, so the key refreshes itself*. Pertukaran kunci kemudian diambil secara automatik.
- **Atau sekat capaian internet perkakas itu** pada penghala anda. Kuncinya berhenti bertukar dan
  yang anda miliki kekal sah. Kawalan setempat tidak terjejas dalam kedua-dua keadaan.

Sebelum menyekat, **simpan kuncinya dahulu**: pada entri perkakas, pilih **Reconfigure → Show the local
key** — ia menunjukkan kunci itu tanpa mengubah apa-apa, dan kunci itu turut tersimpan dalam setiap
sandaran Home Assistant. Peraturan
paling mudah yang terbukti berkesan ialah menolak trafik ke `43.156.75.60`, get laluan Haier; biarkan
LAN terbuka, kerana Home Assistant masih memerlukan port 56800. Jangan gunakan ciri penghala bernama
"MAC filtering" atau "IP filtering" — ciri itu sering memutuskan peranti daripada LAN sepenuhnya.
Apabila sekatan berjaya, penderia diagnostik **Cloud connection** bertukar kepada **off** dalam
beberapa minit. Perinciannya di
[Going fully cloud-independent](../../README.md#going-fully-cloud-independent) (bahasa Inggeris).

### Menambah perkakas lain

Akaun daripada unit pertama anda disimpan, jadi **Add Integration → Haismart** menawarkan pilihan
ketiga di bahagian atas: **Use the Haier account already added** — tanpa kata laluan, kunci atau
alamat. Ia menyenaraikan perkakas dalam akaun itu yang belum disediakan; pilih salah satu. Perkakas
yang muncul dalam kotak **Discovered** Home Assistant membawa kepada pengesahan yang sama. Log masuk
kali kedua juga berfungsi, tetapi tidak memberi apa-apa faedah.

## Sebelum memasang

- Home Assistant dan perkakas itu mesti berada pada **subnet yang sama**. Tiada geganti awan
  sebagai sandaran.
- Perkakas itu menerima **satu sesi setempat pada satu masa** (kira-kira 17 saat setiap sesi).
- Menjalankan integrasi setempat Haier yang lain terhadap unit yang sama akan menyebabkan kedua-duanya
  bermasalah.
- Memasang ini **tidak menghentikan perkakas anda daripada berhubung dengan Haier**, melainkan anda
  menyekatnya dengan tembok api.
- **Tempahan DHCP** untuk perkakas itu kemas, tetapi tidak wajib: jika alamatnya berubah, integrasi
  mencari semula unit itu melalui ID perantinya dan mengikutinya.

## Perlukan bantuan?

Laporkan masalah di [GitHub Issues](https://github.com/enapt/haismart-local/issues) — **dalam bahasa
Inggeris jika boleh**. Sila baca [bahagian "Before you open an issue"](../TROUBLESHOOTING.md#before-you-open-an-issue)
dalam panduan penyelesaian masalah dahulu.

## Penafian

Projek komuniti bebas, **tidak bergabung dengan, tidak diberi kuasa dan tidak disokong oleh Haier**.
"Haier", "Haismart" dan "Haier U+" ialah tanda dagangan pemilik masing-masing, digunakan di sini hanya
untuk mengenal pasti perkakasan yang boleh berfungsi dengan perisian ini. Persediaan log masuk ke API
akaun Haier dengan kelayakan **anda sendiri**; tiada apa-apa yang dipintas. Berkongsi peranti dengan
akaun kedua mungkin tertakluk pada syarat perkhidmatan aplikasi, dan pematuhannya ialah tanggungjawab
anda. Disediakan seadanya, tanpa waranti, untuk digunakan dengan perkakasan milik anda pada rangkaian
anda sendiri. Teks yang berkuat kuasa ialah [versi bahasa Inggeris](../../README.md#disclaimer).
