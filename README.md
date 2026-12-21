# Galaxy Fit3 for PC

Use a Samsung Galaxy Fit3 (SM-R390) from a Windows PC, without an Android phone.
Built with Python, [PySide6](https://doc.qt.io/qtforpython-6/) and
[bleak](https://github.com/hbldh/bleak) (Bluetooth Low Energy).

> Unofficial hobby project. Not affiliated with or endorsed by Samsung.

## Features

- **One-tap sync** of time, calendar, weather and health data
- **Health**: steps, heart rate, calories, sleep and workouts, with 7/30-day charts and an hour-by-hour view of each day
- **Calendar**: weekly view, multiple `.ics` files, recurring events, manual events
- **Weather**: current conditions plus hourly and daily forecasts, sent to the band
- **Time and language**: band clock, time zone, 12/24-hour format and menu language
- **Interface**: translucent window, dark and light themes, five accent colours, seven languages (Turkish, English, Dutch, French, German, Spanish, Italian)

## Getting started

You need Windows, Python 3 and a Galaxy Fit3. The project was developed with Python 3.13 on Windows 11.

```powershell
git clone https://github.com/ANdATIon/galaxy-fit3-pc.git
```

```powershell
cd galaxy-fit3-pc
```

```powershell
pip install -r requirements.txt
```

```powershell
python fit3_app.py
```

On first launch, click **Scan for devices**, pick your band and choose **Select and connect**.
Your choice is remembered. The app starts in Turkish; change the language under
**Ayarlar → Arayüz dili** (Settings → App language).

The translucent background needs Windows 11 22H2 or later with transparency effects turned on.
Otherwise the window uses a solid background.

## Using the app

**Sync** runs each step in order: time, calendar, weather, health. The first time, it shows what it
will do and asks for confirmation once. If one step fails, the others still run.

- **Sending a calendar replaces the list on the band.** The nearest 70 events are sent. If your list is empty, one-tap sync skips the calendar step.
- **Sending the time also sets the band's menu language.** Check it on the *Time and language* page first.
- Calendar times are shown and sent in the Europe/Brussels time zone.
- Click an event to edit it, or double-click an empty slot to add one.
- Automatic sync, connecting at startup and running in the system tray are off by default. Turn them on in **Settings**.

## Command line

Set the time and menu language (`tr`, `en`, `en-us`, `nl`, `fr`, `de`):

```powershell
python fit3_set_time.py --lang en
```

Send a calendar file:

```powershell
python fit3_calendar.py --ics takvim.ics
```

Send a single event (this also replaces the list on the band):

```powershell
python fit3_calendar.py "Exam" "2027-01-12 09:00" --minutes 120 --location "Room 1"
```

Send the weather:

```powershell
python fit3_weather.py Brussels --tz Europe/Brussels
```

Download health data, then convert it to CSV:

```powershell
python fit3_health.py --seconds 60
```

```powershell
python fit3_parse.py
```

These tools use the band selected in the app. If none is selected, they search for one by name.
Their console output is in Turkish.

### Health files

`fit3_parse.py` writes these files to `health_data/`:

| File | Contents |
|---|---|
| `adimlar_gunluk.csv`, `adimlar_detay.csv` | Daily and detailed steps, distance, calories, active time |
| `kalp_atimi.csv`, `kalp_atimi_gunluk.csv` | Heart rate samples and daily summary |
| `uyku.csv` | Sleep start, end, duration and score |
| `antrenman.csv` | Workout type, duration, distance, calories, heart rate |

## Privacy

Your data stays on your computer. The app contacts one online service,
[wttr.in](https://wttr.in), and sends it the city name to get the weather.

These files hold personal data and are excluded by `.gitignore`: `health_data/`, `*.ics`,
`takvim_durumu.json`, `cihaz_secimi.json`, `ayarlar.json` and `gatt.txt`.

## How it works

The band has no standard Current Time Service, so everything goes through Samsung's own
BLE service:

| | UUID |
|---|---|
| Service | `00001a1a-0000-1000-8000-00805f9b34fb` |
| Notify (band → PC) | `797ae4e9-2e58-4fe8-b48d-b5c79599fb9b` |
| Write (PC → band) | `63e30bad-4206-4596-839f-e47cbf7a4b5d` |

1. Subscribe to notifications. The band sends a 105-byte greeting with `data[1] = 0x14`.
2. Send the same packet back with `data[1] = 0x15`.
3. Request the watch info. After that, messages are framed, split to fit the MTU and protected with CRC-16/ARC:

```
[length prefix] [00 40 service service] [message] [CRC-16/ARC]
```

| Service | Purpose |
|---|---|
| 1 | Setup, time and language |
| 5 | Weather |
| 8 | Calendar |
| 10 | Health data |

No application-level encryption or key was required on this channel.

## Limitations

- Tested with one band (firmware `R390XXU0AXHD`) that was already paired with the PC.
- One-tap sync has been tested with a simulated band, not yet confirmed on real hardware.
- The protocol is unofficial. A Samsung firmware update could break it.
- The app does not send reset, pairing or user-agreement commands.

## Project files

| File | Purpose |
|---|---|
| `fit3_app.py` | Desktop app and BLE connection |
| `theme.py`, `charts.py`, `week_view.py` | Theme and icons, charts, weekly calendar |
| `i18n.py`, `app_settings.py` | Translations, saved settings |
| `calendar_store.py`, `ics_events.py` | Calendar list, `.ics` reader |
| `health_stats.py` | Health summaries for the app |
| `fit3_sap.py`, `ble_common.py` | Message framing, scanning and connecting |
| `fit3_set_time.py`, `fit3_calendar.py`, `fit3_weather.py`, `fit3_health.py`, `fit3_parse.py` | Command-line tools, also used by the app |
| `gatt_dump.py` | Lists the band's GATT services |

## Credits

The protocol work was done by others. This project adapts it:

- [Fit3Bridge](https://github.com/GokulArumugam/Fit3Bridge) (GPL-3.0): connection and time
- [Fit3-App](https://github.com/yuriyurin/Fit3-App) (GPL-3.0): health data
- [Gadgetbridge PR 7052](https://codeberg.org/Freeyourgadget/Gadgetbridge/pulls/7052) (AGPL-3.0, Copyright (C) 2026 Vitaliy Tomin): calendar and health data

## License

[GNU Affero General Public License v3.0](LICENSE). Parts adapted from GPL-3.0 projects remain
under GPL-3.0, as noted in the source files; section 13 of both licenses allows combining them.
