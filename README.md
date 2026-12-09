# QRSYS — Elektron material buxgalteriyasi

Temir yo'l uzellari uchun material buxgalteriyasini to'liq raqamlashtiruvchi platforma: talabnoma-nakladnoy
(МФУ-25), kirim orderi (M-4), omborlar o'rtasida ko'chirish, elektron hisob-fakturalar, ombor qoldiqlari,
hisobotlar (aylanma vedomost, MOL hisoboti, bekatlar bo'yicha sarf, amortizatsiya), bekatlar va bo'linmalar,
imzo zanjiri (ERI / E-IMZO), avtomatik tekshiruv, 1C dan import, QR inventarizatsiya va audit jurnali.

Interfeys: o'zbek va rus tillarida; sokin ofis uslubi (yorug', xohlasa qorong'i); kompyuter va telefon.

## Tez ishga tushirish (Windows)

Kerak: Python 3.11 yoki undan yangi.

```powershell
.\run.cmd
```

Keyin brauzerda oching: http://127.0.0.1:8000

`run.cmd` birinchi marta `.venv` yaratadi va kutubxonalarni o'rnatadi. Boshqa port: `.\run.cmd 8080`.
(`run.ps1` ham bor, lekin Windows'da skriptlar bloklangan bo'lsa `run.cmd` dan foydalaning.)

| Skript | Vazifasi |
|---|---|
| `run.cmd` | faqat shu kompyuterda (`127.0.0.1`) |
| `run_lan.cmd` | butun ofis tarmog'i uchun: manzilni (`http://10.x.x.x:8000`) ko'rsatadi, QR yorliqlar shu manzilga olib boradi |
| `run_prod.cmd` | production: HTTPS proksi ortida (pastdagi «Production» ga qarang) |
| `run_tests.cmd` | avtomatik testlar (vaqtinchalik bazada, ish bazasiga tegmaydi) |
| `backup.cmd` | zaxira nusxa: `backups\qrsys_YYYY-MM-DD_HHMM.zip` |

Birinchi ishga tushishda baza (`backend/data/qrsys.db`) yaratiladi va boshlang'ich ma'lumotlar yuklanadi.
Bazani toza holatga qaytarish: serverni to'xtating, `backend/data/qrsys.db*` fayllarini o'chiring va
qayta ishga tushiring.

### Demo foydalanuvchilar

Yangi (bo'sh) bazada quyidagi profillar yaratiladi:

| Login | Profil |
|---|---|
| `bosh.buxgalter` | Bosh buxgalter |
| `material.buxgalter` | Material buxgalter |
| `omborxona` | Omborxona (Склад МТС) |
| `nurbulok` | Stansiya boshlig'i (Ст Нурбулок) |
| `rahbar` | Ruxsat beruvchi rahbar |
| `admin` | Administrator |

Parol — `login` + `1` (masalan `admin` → `admin1`), pastdagi «Parollar» ga qarang.
Qolgan bekatlarning profillari «Foydalanuvchilar → Bekatlar uchun loginlar» orqali yaratiladi.
**Ishga chiqishdan oldin demo foydalanuvchilarni o'chiring yoki parollarini almashtiring.**

## Foydalanuvchilar va loginlar

Profillar: **Bosh buxgalter**, **Material buxgalter**, **Omborxona**, **Stansiya boshlig'i** (har bir
bekatga bitta), **Ruxsat beruvchi rahbar**, **Administrator**. Har bir profil bitta mas'ul shaxsga
biriktiriladi (E-IMZO imzosi va audit jurnali shu shaxsga bog'lanadi). Boshqaruv: **Foydalanuvchilar**
sahifasi (faqat administrator).

### Rollar — kim nima qiladi

| Rol | Vazifasi |
|---|---|
| **Administrator** | Faqat boshqaruv: profillar (yangi, parol tiklash, blokdan ochish, faollashtirish), yangi bekat / ombor / bo'lim / korxona («Bekatlar va bo'linmalar» → «Yangi bo'linma»), «Tizim holati» sahifasi (server, baza, zaxira nusxa, ogohlantirishlar, kirishlar), 1C dan bekatlar va foydalanuvchilar importi, audit. Buxgalteriya va ombor hujjatlarini ko'rmaydi va ularga aralashmaydi. |
| **Material buxgalter** | Barcha hujjatlarni tuzadi: kirim orderi (qo'lda yoki Excel'dan), ichki ko'chirish, talabnoma (bo'lim uchun yoki bekat talabnomasini tekshiradi); kirim va chiqim faqat u orqali. |
| **Bosh buxgalter** | Material buxgalter yuborgan hujjatni tasdiqlaydi (yoki rad etadi). |
| **Ruxsat beruvchi rahbar** | Bosh buxgalter tasdiqlagan hujjatga ruxsat beradi; yakunlangan hujjatlarni ko'radi. |
| **Omborxona** | Hujjat faqat rahbar ruxsatidan keyin ko'rinadi (faqat o'z ombori); haqiqatda berilgan / qabul qilingan miqdorni kiritadi. |
| **Stansiya boshlig'i** | O'z bekati materiallari («Mening materiallarim») va talabnomalari; yangi talabnoma tuzadi. |

Ombor qoldig'ini rahbar, bosh buxgalter, material buxgalter va omborxona ko'radi.

- **Yangi foydalanuvchi** — F.I.Sh., lavozim, rol, bo'linma, JShShIR (14 raqam), telefon. Login F.I.Sh.dan
  avtomatik tuziladi (`karimov.anvar`) yoki qo'lda kiritiladi.
- **Bekatlar uchun loginlar** — har bir bekatga bitta profil: **stansiya boshlig'i** (`adjibugut`), u
  talabnoma beradi va materialni qabul qiladi. Avval
  «Tekshirish» ro'yxatni ko'rsatadi; allaqachon login bor bo'linmalar o'tkazib yuboriladi. Keyin har bir
  loginni tahrirlab, xodimning F.I.Sh. va JShShIR'ini kiriting.
- **Exceldan import** — `Excel shablon` ni yuklab oling, to'ldiring va yuklang; avval tekshiruv, so'ng yaratish.
- **Parollar** — tashkilot tanlagan tartib: parol = login + `1` (`admin` → `admin1`, `adjibugut` → `adjibugut1`);
  yangi yaratilgan va parolni tiklangan har bir profil shu parolni oladi, almashtirish majburiy emas.
  Tartib `PASSWORD_PATTERN` muhit o'zgaruvchisida (`{login}1`); bo'sh qiymat — tasodifiy vaqtinchalik parol
  va birinchi kirishda majburiy almashtirish.
- **Parolni ko'rish** — Foydalanuvchilar sahifasida har bir qatorda ko'z tugmasi, «Parollarni ko'rsatish»
  (hammasi) va «Parollar ro'yxati (CSV)». Faqat administrator; har bir ko'rish audit jurnaliga yoziladi.
  Parolning nusxasi bazada `SECRET_KEY` bilan shifrlangan holda saqlanadi (kirish uchun alohida xesh tekshiriladi).
  **Diqqat:** login + 1 parolni taxmin qilish oson — kalitni (`SECRET_KEY`) va bazani himoya qiling.
- Foydalanuvchi o'z parolini yon paneldagi kalit tugmasi orqali almashtirishi mumkin (kamida 8 belgi, harf va
  raqam); administrator yangi parolni ham ko'radi.
- **5 marta** noto'g'ri parol — login **15 daqiqaga** bloklanadi (`LOGIN_MAX_ATTEMPTS`, `LOGIN_LOCK_MINUTES`);
  administrator darhol ochishi mumkin.
- Parolni tiklash, o'chirish (faolsizlantirish), rol yoki bo'linmani o'zgartirish foydalanuvchining barcha
  ochiq sessiyalarini yopadi. Administrator o'zini o'chira yoki rolini tushira olmaydi.
- **Stansiya boshlig'i** faqat o'z bekatining talabnomalarini ko'radi va imzolaydi;
  boshqa bekat hujjati «topilmadi» deb ko'rsatiladi.
- Yangi ustunlar mavjud bazaga ishga tushishda avtomatik qo'shiladi (`backend/app/migrate.py`).

## Boshlang'ich ma'lumotlar

- **138 bo'linma** — `цехлар.xls` (1C) dan: 75 stansiya, 2 ombor, 35 bo'lim, 26 boshqa obyekt
  (`backend/app/seed_data/units.json`, qayta yaratish: `python backend/tools_import_units.py цехлар.xls`).
- **Kirim orderi № 1608** (03.11.2026), **Talabnoma № 838** (02.12.2026), **Hisob-faktura № 17**
  (11.11.2026) — taqdim etilgan hujjatlardan.
- "Kirim orderi № 0 — Boshlang'ich qoldiq" — **demo** qoldiq (talabnomani sinash uchun). Haqiqiy
  qoldiqlarni "1C import → Ombor qoldiqlari" orqali yuklang.
- Maxsus kiyim kiyish muddatlari (12 / 36 oy) — namuna; normativ bo'yicha "Nomenklatura" da tuzating.

## Hujjat oqimi

Barcha hujjatlar bitta zanjirda: **Material buxgalter → Bosh buxgalter → Ruxsat beruvchi rahbar →
Omborxona**. Omborxona hujjatni faqat rahbar ruxsatidan keyin ko'radi.

**Talabnoma (МФУ-25):** Stansiya boshlig'i (talab qildi) → Material buxgalter (tekshirdi: ombor, operatsiya
turi, xarajat shifri, analitik hisob, "kim orqali") → Bosh buxgalter → Ruxsat beruvchi rahbar → Omborxona
(haqiqatda berilgan miqdor) → Stansiya boshlig'i (qabul qildi). Material buxgalter bo'lim uchun o'zi ham
talabnoma tuza oladi (u holda birinchi bosqich yo'q; bo'linmada stansiya boshlig'i bo'lmasa — oxirgi ham).

**Kirim orderi (M-4):** Material buxgalter (tayyorladi — qo'lda yoki «Exceldan yuklash» orqali 1C
«Приходный ордер» faylidan) → Bosh buxgalter → Ruxsat beruvchi rahbar → Omborxona (qabul qilingan miqdor —
qoldiqqa kiradi).

**Ichki ko'chirish (omborlar o'rtasida):** Material buxgalter (tayyorladi) → Bosh buxgalter → Ruxsat beruvchi
rahbar → Omborxona (jo'natuvchi ombor, haqiqatda jo'natilgan miqdor — qoldiqdan chiqadi) → Omborxona (qabul
qiluvchi ombor — qoldiqqa kiradi, o'sha tannarxda). Jo'natilgan va qabul qilinmagan material «yo'lda»
bo'ladi. Excel: «Накладная на внутреннее перемещение».

Yangi zanjirdan oldin boshlangan hujjatlar o'z eski bosqichlari bilan yakunlanadi.

Qoidalar:
- Bosqich uchun majburiy maydonlar to'ldirilmaguncha imzo qo'yib bo'lmaydi (masalan, bosh buxgalter
  uchun: operatsiya turi, xarajat shifri, analitik hisob, "kim orqali").
- "Berildi" / "Qabul qilindi" miqdorini faqat omborchi kiritadi; qisman berish mumkin; ombordagi
  qoldiqdan ko'p berib bo'lmaydi.
- Bir kishi bitta hujjatda ikki xil rol uchun imzo qo'ya olmaydi (stansiya boshlig'i talab qiladi va o'zi
  qabul qiladi — bu bitta rol).
- Rad etishda sabab majburiy; material harakati bo'lgan hujjatni rad etib bo'lmaydi.
- Har bir imzo oldingi imzolar bilan xesh-zanjirga bog'lanadi; har bir amal audit jurnaliga yoziladi.
- Ombor hisobi o'zgarmas harakatlar jurnaliga asoslangan; berish o'rtacha tannarx bo'yicha.

### Bosma shakllar (1C ko'rinishida)

Har bir hujjatda «Bosma shakl» tugmasi: hujjat 1C chiqaradigan ko'rinishning o'zida ochiladi, «Chop etish»
(yoki brauzerda «PDF sifatida saqlash») va «Excel» yuklab olish shu yerdan.

| Hujjat | Shakl |
|---|---|
| Kirim orderi | «Приходный ордер» (M-4) |
| Talabnoma | «Требование-накладная», форма МФУ №25 |
| Ichki ko'chirish | МФУ №25 (накл №; jo'natuvchi va qabul qiluvchi omborlar) |
| Hisobdan chiqarish akti | «Акт списания материалов» (1C shabloni yo'q — o'sha uslubda; 1C dagi shakl yuborilsa aynan unga moslanadi) |
| Materialniy otchyot | «Материальный отчет» (1C dagi otdel otchyoti `иво11,26.xls` shabloni) |
| Hisob-faktura | Soliq / Didox bosma shakli (summa so'z bilan, «Юборилган / Қабул қилинган» muhrlari) |

Shablon — 1C ning asl fayllari (`backend/app/forms/*.xls`): ustun kengligi, qator balandligi, birlashtirilgan
kataklar, shrift va chiziqlar o'sha fayldan olinadi, qatorlar soniga qarab cho'ziladi. Yuklab olingan Excel
«1C import» orqali qayta yuklansa ham o'qiladi. Shaklni o'zgartirish uchun 1C dan yangi bosma shaklni o'sha nom
bilan almashtirish kifoya (qiymat kataklari `forms.py` da).

### Bekat va bo'linmalar balansi, partiyalar (FIFO)

Har bir bekat, bo'linma va obyektning o'z material balansi bor (omborlar — `stock_moves`, qolganlari —
`unit_moves`). Har bir kirim orderi **partiya** ochadi: narx, yetkazib beruvchi, INN, kelgan sana. Talabnoma
bo'yicha ombordan eng eski partiyalar birinchi chiqadi (FIFO), bekat aynan o'sha partiyalarni oladi — shuning
uchun yetkazib beruvchi, sana va INN bekatning otchyotigacha boradi.

- **Hisobdan chiqarish akti** (`writeoff`): bekat boshlig'i tuzadi (profili yo'q bo'linma uchun — material
  buxgalter) → material buxgalter → bosh buxgalter → rahbar. Rahbar tasdiqlaganda materiallar bo'linma
  balansidan FIFO bo'yicha chiqadi; bo'linmada bor miqdordan ko'p yozib bo'lmaydi. Omborxona aktni ko'rmaydi.
- **Materialniy otchyot** — bekat sahifasida oyni tanlab «Materialniy otchyot»: har bir material va partiya
  bo'yicha oy boshidagi qoldiq, kirim, chiqim, oy oxiridagi qoldiq (miqdor va summa), yetkazib beruvchi, kelgan
  sana, INN. Ekranda, chop etish va Excel. Ko'radi: buxgalterlar, rahbar, o'z bekatini — bekat boshlig'i,
  o'z omborini — omborxona. API: `GET /api/units/{id}/material-report?month=YYYY-MM&format=json|html|xlsx`.
- **Boshlang'ich qoldiq** — 1C dagi «Материальный отчет» fayli «1C import → Materialniy otchyot» orqali:
  «По складу …» dagi bo'linma topiladi, oxirgi qoldiq («Остаток на …») o'sha sanadan bir kun oldingi qoldiq
  sifatida, har bir qator alohida partiya bo'lib yoziladi. O'sha bo'linma va oy ikkinchi marta yuklanmaydi.

## Hisobotlar

«Hisobotlar» sahifasi (bosh buxgalter, material buxgalter, rahbar, omborxona); har biri Excel'ga.

- **Aylanma vedomost** (оборотно-сальдовая) — davr boshidagi qoldiq, kirim, chiqim, oxirgi qoldiq (miqdor
  va summa), ombor va schyot bo'yicha. Butun tashkilot bo'yicha ichki ko'chirish kirim/chiqim hisoblanmaydi.
- **MOL hisoboti** (материальный отчёт) — bitta ombor: boshlang'ich qoldiq, har bir kirim va chiqim hujjati,
  oxirgi qoldiq, mas'ul shaxs.
- **Bekatlar bo'yicha sarf** — davr ichida har bir bekat / bo'linmaga berilgan materiallar; bosilganda
  nomenklatura bo'yicha tafsilot.
- **Amortizatsiya** — asosiy vositalar bo'yicha (pastga qarang).

Davr: «Shu oy / Chorak / Yil» tugmalari yoki sanalar.

## 1C dan import

"1C import" sahifasi: hujjatlar (talabnoma, kirim orderi) — material buxgalter; qoldiqlar va nomenklatura —
bosh buxgalter, material buxgalter; inventar — ular va omborxona; bekatlar va foydalanuvchilar — admin. Har bir fayl avval **tekshiriladi**
(natija va muammolar ko'rsatiladi), faqat tasdiqlangandan keyin saqlanadi.

| Turi | Fayl |
|---|---|
| Talabnoma (МФУ-25) | 1C dagi "Требование-накладная" bosma shakli → Excel. Qoralama yaratiladi. |
| Kirim orderi (M-4) | 1C dagi "Приходный ордер" bosma shakli → Excel. Yetkazib beruvchi kodi bo'yicha topiladi. |
| Ombor qoldiqlari | Ustunlar: Код, Наименование, Ед., Счет, Количество, Сумма (masalan, ОСВ) |
| Materialniy otchyot | 1C dagi "Материальный отчет" (По складу …) — bo'linmaning boshlang'ich qoldig'i, partiyalar bilan |
| Nomenklatura | Ustunlar: Код, Наименование, Ед., Счет |
| Bekatlar / bo'linmalar | 1C omborlar ro'yxati (`цехлар.xls` formati) — faqat admin |

Bir xil raqam va sanali hujjat ikkinchi marta import qilinmaydi. Ma'lumotnomada yo'q materiallar
avtomatik qo'shiladi (tekshiruvda ro'yxati ko'rsatiladi).

## QR inventarizatsiya

"Inventarizatsiya" bo'limi: asosiy vositalar reyestri, QR yorliqlar, planshet va telefonda inventarizatsiya.

- **Import:** "1C import → Inventar (qurilmalar)" — inventarizatsiya jadvali (.xlsx, har bir varaq bitta
  jihoz turi: Kompyuterlar, Noutbuklar, Printerlar, Monobloklar). Har bir qurilmaga inventar raqami
  beriladi: `BX-0150-000001` (prefiks · schyot · tartib raqami). Bir xil fayl ikkinchi marta import
  qilinmaydi. Bo'lim nomlaridagi turli apostroflar (bo‘lim / bo’lim / bo`lim) bir xil qilinadi; qolgan
  dublikatlarni (Молия / Moliya) "Bo'limlarni birlashtirish" bilan bitta nomga keltiring.
- **Yorliq:** 50×30 mm termo-yorliq. Brauzerning chop etish oynasi orqali chiqadi, shuning uchun
  planshetga ulangan har qanday printer ishlaydi (USB, tarmoq, Bluetooth ko'chma printer). Chop etishda
  printer sozlamasida qog'oz o'lchami 50×30 mm, chekka 0, masshtab 100% bo'lishi kerak. QR faqat
  kartochka havolasini saqlaydi (`<PUBLIC_URL>/#/a/BX-0150-000001`).
- **Inventarizatsiya:** komissiya bo'lim (yoki butun tashkilot) bo'yicha inventarizatsiya ochadi,
  "Hozirgi xona" ni kiritadi va skanerlaydi: kamera, Bluetooth/USB skaner (kod + Enter) yoki
  raqamni qo'lda kiritish. Natija: Topildi / Joyi o'zgargan / Yangi yorliq / Yangi. Yakunlanganda
  topilmaganlar "Topilmadi (kamomad)" bo'ladi va INV-1 akt (Excel) chiqadi.
- **Telefon:** QR ni telefonning oddiy kamerasi bilan skanerlash kifoya — kartochka ochiladi (kerak
  bo'lsa avval login, keyin aynan shu kartochka). Brauzer ichidagi kamera **HTTPS** talab qiladi va
  hamma joyda ishlaydi: Android Chrome'da brauzerning o'z QR o'quvchisi (BarcodeDetector), iPhone, Windows
  planshet/kompyuter va Firefox'da `frontend/js/vendor/jsQR.js` (jsQR 1.4.0, Apache-2.0, npm'dan, loyiha
  ichida — internetga murojaat yo'q).
- **Amortizatsiya:** to'g'ri chiziqli usul; foydalanishga kiritilgan yilning 1-yanvaridan, oy tugaganda
  hisoblanadi. Foydali xizmat muddati turi bo'yicha: kompyuter jihozlari 5 yil (20 %), mebel va boshqalar
  7 yil (Soliq kodeksi, 308-modda); kartochkada har bir vosita uchun alohida muddat kiritish mumkin.
  Kartochkada jamg'arilgan amortizatsiya va qoldiq qiymat ko'rinadi; «Hisobotlar → Amortizatsiya» —
  sana bo'yicha vedomost va Excel. Qiymati yoki yili kiritilmagan vositalar hisobga kirmaydi (soni
  ko'rsatiladi). Muddat va boshlanish sanasini tashkilot hisob siyosatiga moslab tekshiring.
- **Bo'lim → bo'linma:** reyestrdagi bo'lim nomlarini bekat / bo'lim / obyektga bog'lash (bosh buxgalter,
  material buxgalter). Tizim mos nomni taklif qiladi (kirill va lotin yozuvini solishtiradi), tasdiqlash
  sizda. Bog'langandan keyin **stansiya boshlig'i** faqat o'z bekatining jihozlarini ko'radi; shu bo'limga
  qo'shilgan yangi vosita ham avtomatik bog'lanadi.
- **Ko'chirish akti (OS-2):** reyestrda vositalarni belgilab «Ko'chirish akti» — yangi bo'lim, xona va/yoki
  mas'ul shaxs, asos (buyruq). Vositalar kartochkasi yangilanadi, tarixiga «akt № …» yoziladi, Excel akt
  («Акт о внутреннем перемещении ОС») yuklanadi; barcha aktlar «Ko'chirish aktlari» bo'limida.
- **Rollar:** yozish — bosh buxgalter, buxgalter, omborchi; kartochkani ko'rish — hamma
  (stansiya boshlig'i — faqat o'z bekatiga bog'langan jihozlar).

Sozlamalar (`.env`):

```
PUBLIC_URL=https://qrsys.example.uz     # QR shu manzilga olib boradi — telefonlar ocha oladigan manzil bo'lsin
ASSET_PREFIX=BX                          # inventar raqami prefiksi
LABEL_TITLE=O'ZBEKISTON TEMIR YO'LLARI   # yorliqdagi 1-qator
LABEL_ORG=BUXORO MTU                     # yorliqdagi 2-qator (standart: tashkilotning 1C kodi)
```

`PUBLIC_URL` ko'rsatilmasa, QR sahifa ochilgan manzilni oladi — serverning o'zida `127.0.0.1` orqali
chop etilgan yorliqlar telefonda ochilmaydi. Ishga chiqishdan oldin albatta o'rnating.

Schyotlar (BHMS 21): 0150 — kompyuter jihozlari (kompyuter, noutbuk, printer, monoblok), 0140 — mebel va
ofis jihozlari, 0190 — boshqa. Tashkilotning hisob siyosatiga moslab tekshiring.

## Elektron imzo (E-IMZO)

`SIGNATURE_MODE` muhit o'zgaruvchisi:

- `internal` (standart) — ichki xesh-zanjir imzo. Sinov va ishlab chiqish uchun; yuridik kuchga ega emas.
- `eimzo` — malakali ERI. Foydalanuvchi kompyuterida **E-IMZO** dasturi o'rnatilgan bo'lishi kerak.
  Imzo oynasida kalit tanlanadi, parolni E-IMZO o'z oynasida so'raydi (platforma parolni ko'rmaydi),
  hujjatning kanonik matni (`/api/documents/{id}/sign-payload`) PKCS#7 bilan imzolanadi va serverga
  yuboriladi. Server imzoni **E-IMZO server** orqali tekshiradi: imzo yaroqliligi, imzolangan matn
  hujjatga mosligi, foydalanuvchida JShShIR (`users.pinfl`) ko'rsatilgan bo'lsa — sertifikat egasi.

`eimzo` rejimi uchun sozlash (`.env.example` ga qarang):

```
SIGNATURE_MODE=eimzo
EIMZO_SERVER_URL=http://<e-imzo-server>:8080
EIMZO_API_KEYS=<domen>:<E-IMZO bergan domen kaliti>
```

Integratsiya paytida tekshirilishi kerak: E-IMZO server javobidagi maydon nomlari
(`backend/app/eimzo.py` → `_extract`) va brauzer mijozidagi funksiya nomlari (`frontend/js/eimzo.js`)
tashkilotda o'rnatilgan E-IMZO versiyasiga mosligi. Mantiq soxta E-IMZO server bilan sinovdan o'tgan;
haqiqiy E-IMZO bilan hali sinalmagan.

## Ofis tarmog'ida ishlatish (LAN)

1. Server bo'ladigan kompyuterda `.\run_lan.cmd` — u tarmoq manzilini ko'rsatadi (masalan
   `http://10.73.100.20:8000`). Boshqa kompyuter, planshet va telefonlar shu manzilni ochadi.
2. Boshqa qurilmalar ulana olmasa, Windows Firewall'da portni bir marta oching (administrator sifatida):
   `netsh advfirewall firewall add rule name="QRSYS 8000" dir=in action=allow protocol=TCP localport=8000`
3. Manzil o'zgarmasligi uchun routerda shu kompyuterga doimiy IP bering va `.env` ga yozing:
   `PUBLIC_URL=http://10.73.100.20:8000` (QR yorliqlar shu manzilga olib boradi).

Telefon / planshet brauzerida **kamera bilan skanerlash HTTPS talab qiladi**. Oddiy telefon kamerasi bilan
yorliqni skanerlash va Bluetooth/USB skaner HTTP'da ham ishlaydi. HTTPS uchun pastdagi Caddy (B variant).

## Internetga chiqarish (bepul: Render + Neon)

Bir server — bir nechta temir yo'l uzeli. Har bir uzel faqat o'z ma'lumotini ko'radi.

- **Platforma administratori** (`superadmin`, `orgs.py`): «Tashkilotlar» sahifasida uzel yaratadi (nomi, 1C kodi,
  INN, login prefiksi `smq`, inventar prefiksi `SM`), uzelning birinchi administratorini oladi (`smq.admin`),
  uzelni o'chiradi/yoqadi, administrator parolini tiklaydi. Uzellarning hujjat va materiallarini ko'rmaydi.
  Paroli `PASSWORD_PATTERN` bo'yicha (`superadmin1`) yoki `SUPERADMIN_PASSWORD` dan.
- **Uzel administratori**: «1C import» orqali bekatlar ro'yxatini yuklaydi, xodimlarga login ochadi (loginlar
  uzel prefiksi bilan: `smq.material`, `smq.nurbulok`).

Joylashtirish:

1. **Neon** (neon.com, bepul PostgreSQL, 1 GB): loyiha va baza yarating, connection string'ni oling
   (`postgresql://...?sslmode=require`).
2. **Mavjud ma'lumotni ko'chirish** (ixtiyoriy, sayt ochilishidan oldin): avval tekshiruv, keyin ko'chirish:
   `python deploy/copy_db.py --to "<neon connection string>"`, so'ng `--commit` bilan.
3. **GitHub**: loyihani shaxsiy (private) repozitoriyga yuklang. `.gitignore` baza, parollar varaqlari
   (`loginlar/`) va `.env` ni chiqarib tashlaydi.
4. **Render** (render.com): «New → Blueprint», repozitoriyni tanlang — `render.yaml` o'qiladi. `DATABASE_URL`
   ga Neon manzilini, `PUBLIC_URL` ga `https://<nom>.onrender.com` ni kiriting.

Bepul tarifning cheklovlari: Render 15 daqiqa tashrif bo'lmasa uxlaydi (keyingi ochilish ~1 daqiqa), Neon bazasi
1 GB. Serverlar O'zbekistondan tashqarida — shaxsiy ma'lumotlar uchun qonun talabini hisobga oling.
PostgreSQL'da testlar: `TEST_DATABASE_URL=<nomida test bor bo'sh baza>` bilan `run_tests.cmd`.

## Production

- **Ishga tushirish:** `run_prod.cmd` — faqat `127.0.0.1:8000` da tinglaydi, foydalanuvchilar HTTPS proksi
  orqali kiradi. Windows xizmati sifatida (server qayta yonganda o'zi ishga tushadi) —
  [NSSM](https://nssm.cc): `nssm install QRSYS "C:\QRSYS\run_prod.cmd"`, so'ng `nssm start QRSYS`.
- **HTTPS:** `deploy/Caddyfile` (Windows uchun eng oson, sertifikatni o'zi oladi; domen bo'lmasa —
  `tls internal` varianti, Caddy ildiz sertifikatini planshetlarga bir marta o'rnatish kerak) yoki
  `deploy/nginx.conf` (Linux). `.env` dagi `PUBLIC_URL` ni `https://...` manzilga o'zgartiring.
  E-IMZO `https` sahifalarda `wss://127.0.0.1:64443` ga ulanadi.
- **Sozlamalar:** `.env.example` → `.env`. `SECRET_KEY` (aks holda `backend/data/.secret_key` avtomatik
  yaratiladi — zaxira nusxaga kiradi), `PUBLIC_URL`, `PASSWORD_PATTERN`.
- **Baza:** kichik va o'rta hajm uchun SQLite yetarli (bitta worker). Ko'p foydalanuvchi uchun PostgreSQL:
  `pip install "psycopg[binary]"`, `DATABASE_URL=postgresql+psycopg://user:pass@host/qrsys`, so'ng
  `--workers` ni 2–4 ga oshirish mumkin. PostgreSQL bilan ishlash hali sinalmagan.
- **Docker** (Linux server, PostgreSQL bilan): `.env` da `POSTGRES_PASSWORD` va `PUBLIC_URL`, keyin
  `docker compose up -d --build`. Ilova `127.0.0.1:8000` da; oldiga `deploy/nginx.conf`.
- **Migratsiyalar:** yangi jadval va ustunlar ishga tushishda avtomatik qo'shiladi (`migrate.py`);
  ustun nomini/turini o'zgartirish uchun Alembic qo'shish kerak.
- API hujjatlari: http://127.0.0.1:8000/api/docs

## Zaxira nusxa (backup)

`backup.cmd` → `backups\qrsys_YYYY-MM-DD_HHMM.zip`: baza (server ishlab turganda ham to'g'ri nusxa,
yaxlitlik tekshiruvi bilan; PostgreSQL bo'lsa `pg_dump`), jihozlar rasmlari va maxfiy kalit
(`.secret_key` — saqlangan parollarni o'qish uchun kerak). Eng yangi 30 tasi saqlanadi (`BACKUP_KEEP`),
papka — `BACKUP_DIR` (boshqa disk yoki tarmoq papkasi tavsiya etiladi).

- **Har kuni avtomatik:** administrator sifatida `deploy\schedule_backup.cmd 23:30` (Windows
  Task Scheduler'da «QRSYS backup» vazifasi).
- **Tiklash:** serverni to'xtating → `backend\data\qrsys.db*` fayllarini boshqa joyga olib qo'ying → zip
  ichidagi hamma narsani `backend\data\` ga chiqaring → serverni ishga tushiring.
- Zip ichida parol kaliti bor: zaxira papkasiga faqat administratorlar kira olsin.

## Testlar

`run_tests.cmd` — 19 ta avtomatik test (`tests/`, standart `unittest`): talabnoma zanjiri va bekat
cheklovi, ichki ko'chirish va tannarx, hisobotlar balansi, parollar (login+1, ko'rish faqat admin, siyosat,
bloklash), foydalanuvchilar importi, amortizatsiya, bo'lim → bo'linma, ko'chirish akti. Har o'zgarishdan
keyin ishga tushiring.

## Tuzilma

```
backend/app/
  main.py        API (FastAPI) va veb-mijozni berish
  models.py      ma'lumotlar modeli (ko'p tashkilotli)
  workflow.py    imzo zanjirlari, tekshiruvlar, ombor provodkasi
  assets.py      asosiy vositalar, QR, inventarizatsiya, INV-1 akt, inventar jadvali importi, amortizatsiya hisobi
  fixed_assets.py  amortizatsiya vedomosti, bo'lim → bo'linma bog'lash, ko'chirish akti (OS-2)
  reports.py     aylanma vedomost, MOL hisoboti, bekatlar bo'yicha sarf (+ Excel)
  deps.py        autentifikatsiya, rollar, bo'linma bo'yicha cheklov, audit (API modullari uchun umumiy)
  users.py       foydalanuvchilar: yaratish, bekatlar uchun loginlar, Excel import, parol siyosati, bloklash
  migrate.py     mavjud bazaga yetishmayotgan jadval va ustunlarni qo'shish (Alembic gacha)
  eimzo.py       E-IMZO imzosini tekshirish
  importer.py    1C Excel import
  stock.py       partiyalar (FIFO), bekat/bo'linma balansi, hisobdan chiqarish, materialniy otchyot
  orgs.py        bir nechta uzel: platforma administratori, uzel yaratish/o'chirish
  forms.py       bosma shakllar (Приходный ордер, МФУ-25, Материальный отчет, Акт списания, hisob-faktura): Excel va HTML
  forms/         1C shablonlari (.xls)
  seed.py        boshlang'ich ma'lumotlar
backend/app/seed_data/units.json   138 bo'linma (цехлар.xls dan)
frontend/                 veb-mijoz (build talab qilinmaydi, tashqi CDN yo'q — ichki tarmoqda ishlaydi)
  css/app.css             dizayn (ofis uslubi)
  js/views/               ekranlar
  js/eimzo.js             E-IMZO brauzer mijozi
  js/labels.js            QR yorliq (50×30 mm) va chop etish
  js/scanner.js           kamera / skaner orqali QR o'qish (vendor/jsQR.js — zaxira dekoder)
  js/i18n.js              uz / ru / en
deploy/                   backup.py, schedule_backup.cmd, Caddyfile, nginx.conf, lan_url.py
tests/                    avtomatik testlar (run_tests.cmd)
Dockerfile, docker-compose.yml
```

## Keyingi bosqichlar

- E-IMZO ni tashkilot E-IMZO serveri va haqiqiy kalitlar bilan sinash; E-IMZO kaliti bilan kirish
- Didox / Soliq dan hisob-fakturalarni avtomatik olish (API kirish ma'lumotlari kerak)
- QR inventarizatsiya: haqiqiy ko'chma printer bilan yorliqni sinash; jihozlarning boshlang'ich qiymati va
  yilini 1C dan yuklash (amortizatsiya uchun); bo'limlarni bekatlarga bog'lab chiqish
- Foydalanuvchilar: bekat loginlarini real F.I.Sh./JShShIR bilan to'ldirish
- PostgreSQL va Docker bilan sinash; Alembic migratsiyalari
