# Galaxy Fit3'ü bilgisayardan kullanma

Samsung Galaxy Fit3 (SM-R390) için, Android telefon olmadan, Windows bilgisayardan
Python + [PySide6](https://doc.qt.io/qtforpython-6/) arayüzü ve
[bleak](https://github.com/hbldh/bleak) ile Bluetooth (BLE) üzerinden:

- saati ayarlama,
- takvime ders programı gönderme,
- adım, kalp atımı, kalori, uyku ve antrenman verilerini çekme,
- hava durumu ve tahmin gönderme,
- bunların hepsi için yarı saydam, koyu/açık temalı masaüstü arayüzü ve tek tuşla eşitleme.

## Kullanım

Komutlar proje klasöründe çalıştırılır. İlk kurulum:

```powershell
pip install -r requirements.txt
```

### Masaüstü arayüzü

```powershell
python fit3_app.py
```

Açılışta **Cihaz Seç** penceresi gelir. Uygulama artık kendiliğinden tarama yapıp
bağlanmaz; ilk açılışta **Cihazları Tara** ile taramayı siz başlatır, listeden
Galaxy Fit3'ünüzü seçer ve **Seç ve Bağlan** ile bağlanırsınız. Seçim `cihaz_secimi.json` dosyasına kaydedilir,
sonraki açılışlarda listede hazır görünür. **Kapat** ile bağlanmadan diskteki verileri
inceleyebilirsiniz; üst çubuktaki **Cihaz Seç**,
**Bağlan** ve **Kes** düğmeleriyle seçimi her zaman değiştirebilirsiniz.

Bölümler soldaki menüden seçilir; sol alttaki düğme menüyü yazılı olarak genişletir.

**Eşitle** (sağ üst) sırayla saati, takvimi, hava durumunu gönderir ve sağlık verisini çeker.
İlk kullanımda ne yapacağını gösterip bir kez onay ister. Bir adımın hatası ötekileri durdurmaz.
Takvim listesi boşsa takvim adımı atlanır (bileklikteki takvim silinmesin diye).

- **Özet**: bugünün adım halkası, kalp atımı, kalori, son 7 takvim gününün adım grafiği, canlı
  saat ve sıradaki etkinlik. Bugüne ait kayıt yoksa halka boş kalır ve son kayıt altında yazar.
- **Sağlık**: özet kartlar; 7 veya 30 günlük, dönem dönem gezilebilen grafik (adım, kalp, kalori,
  uyku); seçilen günün kalp atımı çizgisi ve saatlik adımı; günlük tablo. Grafikte bir çubuğa ya da
  tabloda bir satıra tıklamak o günü açar. "Kalori (7 gün)" son 7 takvim gününün toplamıdır.
  **Verileri Çek** açık BLE bağlantısını kullanır, veri gelmesi bitince durur ve `fit3_parse.py`
  çalıştırır; girilen süre (5–600 sn) üst sınırdır. **Yenile** yalnızca CSV'leri yeniden okur.
- **Takvim**: haftalık görünüm ve liste. Etkinliğe tıklayınca düzenleme penceresi açılır, boş saate
  çift tıklayınca yeni etkinlik eklenir. Birden çok `.ics` takvimi eklenebilir; her birinin rengi
  farklıdır. En yakın 70 etkinlik gönderilir ve bilekliğin mevcut listesinin yerine geçer.
  Tarihler Brüksel saatine göredir.
- **Hava Durumu**: anlık durum, saatlik ve günlük tahmin. Otomatik yenileme yalnızca uygulama
  açıkken ve bileklik bağlıyken çalışır.
- **Saat ve Dil**: bilekliğin menü dili, saat dilimi, tarih/saat ve 24 saat biçimi.
- **Günlük**: işlem çıktıları.
- **Ayarlar**: tema, vurgu rengi, saydamlık, arayüz dili (Türkçe, English, Nederlands, Français,
  Deutsch, Español, Italiano), adım hedefi, Eşitle'nin kapsamı, otomatik eşitleme, açılışta
  bağlanma, sistem tepsisinde çalışma ve Windows bildirimleri. Otomatik olanlar kapalı gelir.

Saydam (akrilik) arka plan Windows 11 22H2 ve üstünde çalışır; Windows'ta saydamlık efektleri
kapalıysa ya da pencere önde değilse zemin düz görünebilir.

### Saat

```powershell
python fit3_set_time.py --lang en
```

`--lang` bandın menü dilidir (`tr`, `en`, `en-us`, `nl`, `fr`, `de`). Saat mesajı dili de
ayarladığı için zorunludur; verilmezse yalnızca el sıkışma yapılır, saat değişmez.
Saat Europe/Brussels dilimine göre hesaplanır. Yaz/kış saati geçişinden sonra komutu
yeniden çalıştırın.

### Takvim

1. Outlook (web) → Ayarlar → Calendar → Shared calendars → **Publish a calendar** →
   *Can view all details* → **ICS** bağlantısından dosyayı indirin.
2. Dosyayı `takvim.ics` adıyla bu klasöre koyun, Outlook'ta **Unpublish** yapın.
3. Gönderin:

```powershell
python fit3_calendar.py --ics takvim.ics
```

Bitmemiş en yakın 70 etkinliğe kadar gönderilir. **Gönderilen liste bilekliğin takvim
listesinin yerine geçer.** Program değişirse dosyayı yeniden indirip komutu çalıştırın.
Tekrarlayan etkinlikler (`RRULE`, `RDATE`, `EXDATE` ve tek tek değiştirilen tekrarlar) desteklenir;
yaklaşan listede bir yıl ileriye kadar açılır.

Tek bir etkinlik göndermek için (bu da listenin yerine geçer):

```powershell
python fit3_calendar.py "Sınav" "2027-01-12 09:00" --minutes 120 --location "C102"
```

### Sağlık verileri

```powershell
python fit3_health.py --seconds 60
```

```powershell
python fit3_parse.py
```

`fit3_health.py` tüm sağlık kayıtlarını ister, gelen her mesajı filigranlı "aldım"
onayıyla yanıtlar ve ham veriyi `health_data/raw_*.jsonl` dosyasına yazar. Bileklik
onaydan sonra sıradaki kayıt türlerine geçer; aynı kaydı tekrar tekrar göndermez.
Büyük aktarımlar `0x3f` parçalarından birleştirilir, parça onayı `0x3e` ve mesaj onayı
`0x42` ile verilir. Antrenman kayıtlarının açılması için `0x04` isteğine de yanıt verilir.

İsteğe bağlı olarak bandın kalori/mesafe hesabında kullanacağı profil ilk bağlantıda
gönderilebilir:

```powershell
python fit3_health.py --height-cm 175 --weight-kg 70 --birth-year 1990 --gender male
```

`fit3_parse.py` ham kayıtlardan şu CSV'leri üretir:

| Dosya | İçerik |
|---|---|
| `adimlar_gunluk.csv`, `adimlar_detay.csv` | Adım, mesafe, kalori (adım kaydı alanı 19), aktif süre |
| `kalp_atimi.csv` | Zaman, bpm, min, max (dakikalık binning veya nokta ölçüm) |
| `kalp_atimi_gunluk.csv` | Tarih, ortalama, min, max, ölçüm sayısı |
| `uyku.csv` | Başlangıç, bitiş, süre (dk), skor, sonuç tipi, oturum kimliği |
| `antrenman.csv` | Tür, başlangıç/bitiş, süre, mesafe, kalori, adım, kalp özeti |

Kalori iki yerden toplanır: adım kayıtlarındaki kcal alanı ve antrenman kayıtlarındaki
kalori etiketi. Ham dosyada başka işaretçiler de saklanır (ör. `0x17` yakılan kalori,
`0x8b` dakikalık aktivite, `0xa5` kalp bölgeleri, `0x95` uygulama tercihleri); bunların
tel formatı çözülmediği için CSV'ye aktarılmaz, `raw_*.jsonl` içinde durur.
`fit3_parse.py` her çalıştırmada ilk kayıt işaretçilerinin sayısını da yazar.

### Hava durumu

```powershell
python fit3_weather.py Brussels --tz Europe/Brussels
```

Veriler [wttr.in](https://wttr.in) üzerinden alınır; internet bağlantısı gerekir.

### Kişisel dosyalar

`takvim.ics`, `takvim_durumu.json`, `health_data/` ve `cihaz_secimi.json` kişisel veri içerir;
paylaşmayın. Arayüz ayarları `ayarlar.json` içinde tutulur.

Arayüzde seçilen bileklik adresi `cihaz_secimi.json` içinde saklanır. Komut satırı araçları da
bu adresi kullanır; seçim yoksa bilekliği adına göre arar.

## Nasıl yapıldı

### 1. Bilekliği inceleme

`gatt_dump.py` ile tüm GATT servisleri listelendi (`gatt.txt`, cihaza özel olduğu için depoda yok). Standart saat
servisi (Current Time Service, `0x1805` / `0x2A2B`) bileklikte **yoktu**. Bu yüzden
saat, aşağıdaki özel protokolle ayarlanıyor.

### 2. Protokolü bulma

Protokol burada çözülmedi; başkalarının yayımladığı çalışmalardan uyarlandı:

| Konu | Kaynak |
|---|---|
| Bağlantı ve saat | [Fit3Bridge](https://github.com/GokulArumugam/Fit3Bridge) ([PROTOCOL.md](https://github.com/GokulArumugam/Fit3Bridge/blob/main/docs/PROTOCOL.md)) |
| Sağlık verisi | [Fit3-App](https://github.com/yuriyurin/Fit3-App) |
| Takvim | [Gadgetbridge PR 7052](https://codeberg.org/Freeyourgadget/Gadgetbridge/pulls/7052) (`Fit3Calendar.java`) |

### 3. Bağlantı

| | UUID |
|---|---|
| Servis | `00001a1a-0000-1000-8000-00805f9b34fb` |
| Bildirim (bileklik → PC) | `797ae4e9-2e58-4fe8-b48d-b5c79599fb9b` |
| Yazma (PC → bileklik) | `63e30bad-4206-4596-839f-e47cbf7a4b5d` |

1. Bildirim karakteristiğine abone ol.
2. Bileklik 105 baytlık bir tanışma paketi gönderir (`data[1] = 0x14`).
3. Aynı paketi `data[1] = 0x15` yaparak geri gönder.
4. Bilgi iste (`01 04 02 00 00 00 05 00 0e`); yanıt `0x41` ile başlar.

Tanışma paketi dışındaki her mesaj şu çerçeveye konur, uzunsa parçalara bölünür:

```
[uzunluk öneki] [00 40 servis servis] [mesaj] [CRC-16/ARC]
```

| Servis | İş |
|---|---|
| 1 | Kurulum, saat ve dil |
| 8 | Takvim |
| 10 | Sağlık verisi |

### 4. Saat mesajı (servis 1)

```
83 01 <dil:2> 02 00 03 <uzunluk> <epoch, ASCII> 04 <eksi mi> <fark saniye:2> 05 <24 saat mi>
```

Epoch 1970'ten beri geçen saniyedir (UTC). Fark Brüksel için kışın 3600, yazın 7200'dür.
2 baytlık sayılar küçük bayt önce yazılır. Bileklik `0x43` ile onaylar.

### 5. Takvim (servis 8)

Bileklik sorar, bilgisayar yanıtlar: ayarlar (`0c`), tatiller (`0d`, boş gönderilir),
etkinlik listesi (`07`), ardından her etkinliğin ayrıntısı (`09`). Liste mesaj başına en
fazla 10 etkinlik içerir.

### 6. Sağlık verisi (servis 10)

Bileklik önce karşı tarafın yeteneklerini sorar; kod Samsung Health eklentisi gibi
yanıtlar (`A0` → `E0`, `A2` → `E2`, `20` → sabit cihaz bilgisi). Ardından veri istenir
(`03 E0 <seq> 05 19 ...`) ve kayıtlar ya tek mesajda (`82 ... E0 <seq> ...`) ya da
`3f` parçaları halinde gelir. Her mesaj sonundaki `05 19 ...` cihaz bilgisi kaydındaki
`end_time` filigran olarak kullanılır; `82` yanıtı `42 03` + aynı `seq` + `04 02 01 01`
+ filigranlı cihaz bilgisiyle onaylanır. Bandın `03 E0 <seq>` isteğine `43` + aynı
`seq` + aynı blok yanıtı verilir. `04` (wearable mesaj) istekleri `44` ile
yanıtlanır; bu, antrenman kaydını serbest bırakır. Kayıt türleri: `07` adım, `0a`
kalp atımı, `10` uyku, `80` antrenman.

### Şifreleme

Kullanılan kanalda uygulama düzeyinde şifreleme veya anahtar istenmedi. GATT listesindeki
`AES_128-CBC-PKCS5Padding` yazısı başka bir serviste (`eedd5e73…`); ona dokunulmadı.

## Sonuç (14 Aralık 2026)

Yazılım `R390XXU0AXHD`, sıfırlama veya yeniden eşleştirme gerekmedi.

- Saat: ekranda doğrulandı.
- Takvim: test etkinliği bağlantı kesildikten sonra bileklikte göründü; 25 ders gönderildi.
  Bilekliği yeniden başlattıktan sonra kalıp kalmadığı henüz doğrulanmadı.
- Adım: 119 kayıt alındı.

Sınırlar:

- Tek bir bileklikte, bu bilgisayarla zaten eşleştirilmiş haldeyken denendi.
- Protokol resmi değil; Samsung yazılım güncellemesiyle değiştirebilir.
- Kullanıcı sözleşmesi onayı, sıfırlama ve eşleştirme komutları bilerek gönderilmiyor.

## Dosyalar

| Dosya | İşi |
|---|---|
| `fit3_app.py` | Masaüstü arayüzü ve BLE bağlantısı |
| `theme.py` | Renkler, stil, ikonlar ve saydam arka plan |
| `charts.py` | Adım halkası, günlük ve gün içi grafikler |
| `week_view.py` | Haftalık takvim görünümü |
| `app_settings.py` | `ayarlar.json` okuma/yazma |
| `calendar_store.py` | Arayüzdeki takvim listesi ve son gönderilen etkinlikler |
| `i18n.py` | Arayüz çevirileri |
| `fit3_set_time.py` | Saati gönderir (komut satırı) |
| `fit3_calendar.py` | Takvimi gönderir (komut satırı) |
| `ics_events.py` | `.ics` dosyasını okur |
| `fit3_health.py` | Sağlık verisini ham olarak kaydeder |
| `fit3_parse.py` | Ham sağlık verisini (adım, kalp, uyku, antrenman) CSV'ye çevirir |
| `health_stats.py` | Sağlık CSV'lerini okuyup arayüz için özetler |
| `fit3_weather.py` | Hava durumu ve tahmini gönderir |
| `fit3_sap.py` | Çerçeveleme ve saat mesajı |
| `ble_common.py` | Tarama ve bağlantı |
| `gatt_dump.py` | GATT servislerini `gatt.txt`'ye yazar |

## Lisans

Kod başka projelerden uyarlandı:

- `fit3_sap.py`, `fit3_set_time.py`, `fit3_health.py`: GPL-3.0 projelerinden.
- `fit3_calendar.py`: Gadgetbridge'den, AGPL-3.0 (Copyright (C) 2026 Vitaliy Tomin).

Paylaşılırsa bu lisanslar geçerlidir.
