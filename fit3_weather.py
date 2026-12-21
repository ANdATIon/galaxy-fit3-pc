"""Galaxy Fit3 hava durumu gönderici (SAP servis 5 / CH_WEATHER).

wttr.in'den anlık durum, saatlik (en fazla 24) ve günlük (en fazla 8) tahmin alır;
bilekliğin beklediği TLV biçimine çevirir.

Kullanım:
  python fit3_weather.py Brussels [--tz Europe/Brussels]
"""
import argparse
import asyncio
import json
import struct
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, time as dt_time, timedelta
from zoneinfo import ZoneInfo

import ble_common
import fit3_sap as sap

CH_WEATHER = 0x05
SAMSUNG_EPOCH = 631_152_000  # (protokol sabiti; mesajlarda kullanılmıyor)
DEFAULT_TZ = "Europe/Brussels"
HOURLY_LIMIT = 24
DAILY_LIMIT = 8

MONTHS_TR = ("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
             "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık")
WEEKDAYS_SHORT_TR = ("Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz")

_SNOW_CODES = {179, 182, 185, 227, 230, 317, 320, 323, 326, 329, 332, 335, 338,
               350, 362, 365, 368, 371, 374, 377}
_RAIN_CODES = {176, 263, 266, 281, 284, 293, 296, 299, 302, 305, 308, 311, 314,
               353, 356, 359}
_THUNDER_CODES = {200, 386, 389, 392, 395}
_CLOUD_CODES = {119, 122, 143, 248, 260}


def _int(value, default: int = 0) -> int:
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return default


def _float(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def resolve_tz(tz_name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo((tz_name or "").strip() or DEFAULT_TZ)
    except Exception:
        return ZoneInfo(DEFAULT_TZ)


def _band_epoch(unix_ts: int | float, tz: ZoneInfo | str = DEFAULT_TZ) -> int:
    """Unix zamanını, seçilen saat diliminin yerel epoch değerine çevirir."""
    zone = resolve_tz(tz) if isinstance(tz, str) else tz
    offset = datetime.fromtimestamp(int(unix_ts), zone).utcoffset()
    return int(unix_ts) + int(offset.total_seconds() if offset else 0)


def _band_local(moment: datetime) -> int:
    offset = moment.utcoffset()
    return int(moment.timestamp()) + int(offset.total_seconds() if offset else 0)


def _wmo_to_samsung_icon(code: int) -> int:
    """WW0/wttr.in hava kodunu Samsung ikon koduna eşler (1 güneş, 4 bulut, 6 yağmur, 9 fırtına, 11 kar)."""
    if code in (113,):
        return 1
    if code in (116,):
        return 2
    if code in _CLOUD_CODES:
        return 4
    if code in _RAIN_CODES:
        return 6
    if code in _THUNDER_CODES:
        return 9
    if code in _SNOW_CODES:
        return 11
    return 2


def weather_symbol(code: int) -> str:
    """Arayüzde gösterilecek BMP uyumlu sembol."""
    icon = _wmo_to_samsung_icon(code)
    return {1: "☀", 2: "⛅", 4: "☁", 6: "☂", 9: "⚡", 11: "❄"}.get(icon, "☁")


def weather_text(code: int) -> str:
    """Hava kodu için kısa Türkçe açıklama."""
    if code == 113:
        return "Açık"
    if code == 116:
        return "Parçalı bulutlu"
    if code in (119,):
        return "Bulutlu"
    if code in (122,):
        return "Çok bulutlu"
    if code in (143, 248, 260):
        return "Puslu / sisli"
    if code in _THUNDER_CODES:
        return "Gök gürültülü fırtına"
    if code in _SNOW_CODES:
        return "Karlı"
    if code in _RAIN_CODES:
        if code in (302, 305, 308, 356, 359):
            return "Yağmurlu"
        return "Hafif yağmur"
    return "Parçalı bulutlu"


def _uv_label_en(uv: int) -> str:
    return "Low" if uv < 3 else ("Moderate" if uv < 6 else ("High" if uv < 8 else "Very High"))


def _uv_label_tr(uv: int) -> str:
    return "Düşük" if uv < 3 else ("Orta" if uv < 6 else ("Yüksek" if uv < 8 else "Çok yüksek"))


def _parse_date(value) -> "datetime.date | None":
    try:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def _parse_clock(value, default: dt_time) -> dt_time:
    for fmt in ("%I:%M %p", "%H:%M"):
        try:
            return datetime.strptime(str(value).strip(), fmt).time()
        except (TypeError, ValueError):
            continue
    return default


def _solar_times(day_data: dict, day, tz: ZoneInfo) -> tuple[datetime, datetime]:
    astro = (day_data.get("astronomy") or [{}])[0]
    rise_t = _parse_clock(astro.get("sunrise"), dt_time(6, 0))
    set_t = _parse_clock(astro.get("sunset"), dt_time(20, 0))
    rise = datetime.combine(day, rise_t, tzinfo=tz)
    sunset = datetime.combine(day, set_t, tzinfo=tz)
    return rise, sunset


def fetch_weather(city: str) -> dict:
    url = f"https://wttr.in/{urllib.parse.quote(city)}?format=j1"
    req = urllib.request.Request(url, headers={"User-Agent": "curl/8.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def prepare_weather(city: str, data: dict, tz_name: str = DEFAULT_TZ,
                    now_ts: int | None = None) -> dict:
    """wttr.in j1 yanıtını hem mesaj hem arayüz için hazırlar."""
    tz = resolve_tz(tz_name)
    tz_label = (tz_name or "").strip() or DEFAULT_TZ
    try:
        ZoneInfo(tz_label)
        tz_key = tz_label
    except Exception:
        tz_key = DEFAULT_TZ
        tz = ZoneInfo(tz_key)
    if now_ts is None:
        now_ts = int(time.time())
    now = datetime.fromtimestamp(now_ts, tz)

    cur_list = data.get("current_condition") or [{}]
    cur = cur_list[0]
    day_list = data.get("weather") or []
    today = day_list[0] if day_list else {}

    code = _int(cur.get("weatherCode"), 116)
    temp_c = _int(cur.get("temp_C"), 0)
    feels_c = _int(cur.get("FeelsLikeC"), temp_c)
    high_c = _int(today.get("maxtempC"), temp_c)
    low_c = _int(today.get("mintempC"), temp_c)
    humidity = _int(cur.get("humidity"), 0)
    wind_kmh = _int(cur.get("windspeedKmph"), 0)
    wind_dir = str(cur.get("winddir16Point", "") or "")[:4]
    uv = _int(cur.get("uvIndex"), 0)
    precip_mm = _float(cur.get("precipMM"), 0.0)
    visibility = _float(cur.get("visibility"), 0.0)
    pressure = _float(cur.get("pressure"), 0.0)

    today_date = _parse_date(today.get("date")) or now.date()
    sunrise, sunset = _solar_times(today, today_date, tz)
    is_day = 1 if sunrise <= now <= sunset else 0

    hourly_items = []
    for day_data in day_list:
        day = _parse_date(day_data.get("date"))
        if day is None:
            continue
        rise, set_ = _solar_times(day_data, day, tz)
        for hour_data in day_data.get("hourly") or []:
            try:
                hour = int(str(hour_data.get("time", "0"))) // 100
            except ValueError:
                continue
            if not 0 <= hour <= 23:
                continue
            moment = datetime.combine(day, dt_time(hour, 0), tzinfo=tz)
            ts = moment.timestamp()
            if ts < now_ts - 1200:  # içinde bulunduğumuz 3 saatlik dilim dahil
                continue
            hcode = _int(hour_data.get("weatherCode"), code)
            hourly_items.append({
                "ts": ts,
                "local": _band_local(moment),
                "time": moment.strftime("%H:%M"),
                "temp_c": _int(hour_data.get("tempC"), temp_c),
                "code": hcode,
                "icon": _wmo_to_samsung_icon(hcode),
                "symbol": weather_symbol(hcode),
                "desc": weather_text(hcode),
                "is_day": 1 if rise <= moment <= set_ else 0,
                "precip": max(0, min(100, _int(hour_data.get("chanceofrain"), 0))),
            })
    hourly_items.sort(key=lambda item: item["ts"])
    hourly_items = hourly_items[:HOURLY_LIMIT]

    daily_items = []
    for day_data in day_list[:DAILY_LIMIT]:
        day = _parse_date(day_data.get("date"))
        if day is None:
            continue
        hours = day_data.get("hourly") or []
        midday = hours[4] if len(hours) > 4 else (hours[-1] if hours else {})
        dcode = _int(midday.get("weatherCode"), code)
        if day == now.date():
            label = "Bugün"
        elif day == now.date() + timedelta(days=1):
            label = "Yarın"
        else:
            label = f"{WEEKDAYS_SHORT_TR[day.weekday()]} {day.day} {MONTHS_TR[day.month - 1]}"
        noon = datetime.combine(day, dt_time(12, 0), tzinfo=tz)
        daily_items.append({
            "day": day.isoformat(),
            "label": label,
            "local": _band_local(noon),
            "code": dcode,
            "icon": _wmo_to_samsung_icon(dcode),
            "symbol": weather_symbol(dcode),
            "desc": weather_text(dcode),
            "high_c": _int(day_data.get("maxtempC"), temp_c),
            "low_c": _int(day_data.get("mintempC"), temp_c),
        })

    return {
        "city": city,
        "tz": tz_key,
        "now_ts": now_ts,
        "now_local": _band_epoch(now_ts, tz),
        "temp_c": temp_c,
        "feels_c": feels_c,
        "high_c": high_c,
        "low_c": low_c,
        "code": code,
        "icon": _wmo_to_samsung_icon(code),
        "symbol": weather_symbol(code),
        "description": weather_text(code),
        "humidity": humidity,
        "wind_kmh": wind_kmh,
        "wind_dir": wind_dir,
        "uv": uv,
        "uv_label_en": _uv_label_en(uv),
        "uv_label_tr": _uv_label_tr(uv),
        "precip_mm": precip_mm,
        "visibility_km": visibility,
        "pressure_mb": pressure,
        "is_day": is_day,
        "sunrise": sunrise.strftime("%H:%M"),
        "sunset": sunset.strftime("%H:%M"),
        "sunrise_local": _band_local(sunrise),
        "sunset_local": _band_local(sunset),
        "updated": now.strftime("%H:%M"),
        "updated_date": f"{now.day} {MONTHS_TR[now.month - 1]} {now.year}",
        "hourly": hourly_items,
        "daily": daily_items,
    }


def summarize_weather(city: str, data: dict, tz_name: str = DEFAULT_TZ,
                      now_ts: int | None = None) -> dict:
    return prepare_weather(city, data, tz_name, now_ts)


def build_weather_message(city: str, data: dict | None = None,
                          tz_name: str = DEFAULT_TZ, now_ts: int | None = None) -> bytes:
    if data is None:
        data = fetch_weather(city)
    p = prepare_weather(city, data, tz_name, now_ts)

    body = bytearray()
    count = 0

    def wb(pid: int, val: int) -> None:
        nonlocal count
        body.extend((pid & 0xFF, val & 0xFF))
        count += 1

    def w16(pid: int, val: int) -> None:
        nonlocal count
        body.append(pid & 0xFF)
        body.extend(struct.pack("<h", int(val)))
        count += 1

    def w32(pid: int, val: int) -> None:
        nonlocal count
        body.append(pid & 0xFF)
        body.extend(struct.pack("<I", int(val) & 0xFFFFFFFF))
        count += 1

    def ws(pid: int, val: str) -> None:
        nonlocal count
        raw = val.encode("utf-8")[:255]
        body.append(pid & 0xFF)
        body.append(len(raw))
        body.extend(raw)
        count += 1

    # Ayarlar (telefonun kendi hava uygulaması ayarları)
    wb(0x08, 1)  # CP_TYPE_ACC
    wb(0x06, 0)  # Celsius
    wb(0x09, 0)  # show location popup
    wb(0x0A, 1)  # location on
    wb(0x07, 0)  # auto refresh

    # Mevcut konum
    wb(0x0B, 1)  # has current location
    wb(0x0C, 0)  # location index
    wb(0x12, 1)  # is current location
    ws(0x0D, p["city"])
    ws(0x0E, "")
    ws(0x0F, "")
    wb(0x10, p["icon"])
    w32(0x13, p["now_local"])
    w16(0x14, p["temp_c"])
    w16(0x15, p["high_c"])
    w16(0x16, p["low_c"])
    wb(0x11, p["is_day"])
    w16(0x18, p["high_c"])  # dünkü yüksek (veri yok; bugünkü aralık)
    w16(0x19, p["low_c"])
    w32(0x1A, p["sunrise_local"])
    w32(0x1B, p["sunset_local"])
    ws(0x1C, "")  # saat dilimi adı (boş)
    w16(0x17, p["feels_c"])

    # Saatlik tahmin
    hourly = p["hourly"]
    wb(0x1D, len(hourly))
    for idx, h in enumerate(hourly):
        wb(0x1E, idx)
        wb(0x22, h["is_day"])
        w32(0x1F, h["local"])
        wb(0x20, h["icon"])
        w16(0x21, h["temp_c"])
        wb(0x23, h["precip"])

    # Günlük tahmin
    daily = p["daily"]
    wb(0x24, len(daily))
    for idx, d in enumerate(daily):
        wb(0x25, idx)
        w32(0x26, d["local"])
        wb(0x27, d["icon"])
        wb(0x28, d["icon"])
        wb(0x29, d["icon"])
        w16(0x2A, d["high_c"])
        w16(0x2B, d["low_c"])

    # İndeksler (PM10, PM2.5, AQI, UV, Rüzgar, Nem)
    w16(0x2C, 0)
    w16(0x2D, 0)
    w16(0x2E, 0)
    w16(0x2F, 0)
    w16(0x30, 0)
    w16(0x31, 0)
    w16(0x32, p["uv"])
    ws(0x33, p["uv_label_en"])
    w16(0x34, p["wind_kmh"])
    ws(0x35, p["wind_dir"])
    w16(0x36, p["humidity"])

    return bytes([0xC1]) + struct.pack("<H", count) + bytes(body)


async def send_weather(city: str, tz_name: str = DEFAULT_TZ) -> None:
    data = await asyncio.to_thread(fetch_weather, city)
    msg = build_weather_message(city, data=data, tz_name=tz_name)
    view = summarize_weather(city, data, tz_name)
    print(f"{city}: {view['temp_c']}°C, {view['description']} "
          f"(hissedilen {view['feels_c']}°, yüksek {view['high_c']}° / düşük {view['low_c']}°, "
          f"{len(view['hourly'])} saatlik, {len(view['daily'])} günlük)")
    device = await ble_common.find_band()
    async with ble_common.make_client(device) as client:
        mtu = 247
        done = asyncio.Event()

        def on_notify(_char, data: bytearray) -> None:
            nonlocal mtu
            raw = bytes(data)
            if sap.is_capability_request(raw):
                mtu = sap.transport_mtu(raw)
                asyncio.get_running_loop().create_task(
                    client.write_gatt_char(sap.WRITE_UUID, sap.capability_response(raw), response=False)
                )
                done.set()

        await client.start_notify(sap.NOTIFY_UUID, on_notify)
        await asyncio.wait_for(done.wait(), timeout=10)
        for frame in sap.encode_message(CH_WEATHER, msg, mtu):
            await client.write_gatt_char(sap.WRITE_UUID, frame, response=False)
        await asyncio.sleep(1.0)
        print(f"Hava durumu gönderildi: {city} ({len(msg)} bayt)")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("city", nargs="*", help="Şehir adı (varsayılan: Brussels)")
    parser.add_argument("--tz", default=DEFAULT_TZ, help="Saat dilimi (varsayılan: Europe/Brussels)")
    ns = parser.parse_args()
    asyncio.run(send_weather(" ".join(ns.city) or "Brussels", ns.tz))
