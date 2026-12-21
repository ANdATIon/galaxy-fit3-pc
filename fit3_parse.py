"""health_data/raw_*.jsonl kayıtlarındaki tüm sağlık verisini CSV'ye çevirir (çevrimdışı).

Adım (0x07), kalp atımı (0x0a), uyku (0x10) ve antrenman (0x80) kayıtları
birleştirilmiş büyük aktarımlar dahil taranır. Kalori, adım kayıtlarındaki 19.
alan (kcal) ve antrenman kayıtlarındaki 17. etiketten gelir.

  python fit3_parse.py
"""
import csv
import json
import math
import struct
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

DATA_DIR = Path(__file__).with_name("health_data")
SAMSUNG_EPOCH = 631_152_000
STEPS = 7
HEART_RATE = 0x0A
SLEEP = 0x10
WORKOUT = 0x80
APP_PREFERENCES = 0x95
# 1990 epoch ile 2020-01-01Z .. 2035-01-01Z aralığı (HR/uyku doğrulaması).
MIN_START_1990 = 946_684_800
MAX_START_1990 = 1_420_070_400
MIN_HR, MAX_HR = 25, 250

# Adım kaydı alanları; 23 numara 1 bayt, diğerleri 4 bayt.
PEDO_TAGS = frozenset((1, 2, 3, 5, 16, 17, 18, 19, 20, 21, 22, 23))
PEDO_HEADER = ["baslangic", "adim", "yurume", "kosu", "mesafe_m", "kalori", "aktif_sn"]
PEDO_DAILY = ["tarih", "adim", "mesafe_m", "kalori"]
HR_FIELDS = ["zaman", "bpm", "min", "max"]
HR_DAILY_FIELDS = ["tarih", "ort", "min", "max", "olcum"]
SLEEP_FIELDS = ["baslangic", "bitis", "sure_dk", "skor", "sonuc", "uid"]
WORKOUT_FIELDS = ["baslangic", "bitis", "sure_dk", "tur", "mesafe_m", "kalori",
                   "adim", "ort_kalp", "min_kalp", "max_kalp"]


def health_messages(path: Path):
    """Banttan gelen sağlık mesajları; büyük aktarım parçaları birleştirilmiş."""
    chunks, expected = b"", 0
    for line in path.open(encoding="utf-8"):
        row = json.loads(line)
        if row["service"] != 10 or row["dir"] != "<-":
            continue
        message = bytes.fromhex(row["hex"])
        if message[0] & 0x3F != 63:
            yield message
            continue
        phase, number = message[1] & 3, int.from_bytes(message[2:6], "little")
        if phase == 0:
            chunks, expected = b"", 0
        if number != expected:
            print(f"UYARI: eksik parça ({expected} beklenirken {number})")
            chunks, expected = b"", 0
            continue
        chunks += message[6:]
        expected += 1
        if phase == 2:
            yield chunks
            chunks, expected = b"", 0
    if chunks:
        print("UYARI: yarım kalan bir aktarım atlandı.")


def number(raw: bytes) -> int:
    return int.from_bytes(raw, "little")


def real(raw: bytes) -> float:
    return struct.unpack("<f", raw)[0]


def f32(value: int) -> float:
    """Etiket değeri olarak okunmuş 32 biti IEEE 754 tek duyarlığa çevirir."""
    return struct.unpack("<f", struct.pack("<I", value & 0xFFFFFFFF))[0]


def u32(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset:offset + 4], "little")


def signed32(value: int) -> int:
    return value - 0x100000000 if value >= 0x80000000 else value


def tz_from_ms(offset_ms: int | None):
    """Kayıttaki saat dilimi farkı (ms) makul aralıktaysa onu, değilse yerel dilimi kullan."""
    if offset_ms is not None and -14 * 3600 * 1000 <= offset_ms <= 14 * 3600 * 1000:
        return timezone(timedelta(milliseconds=offset_ms))
    return datetime.now().astimezone().tzinfo


def time_text(unix_ts: int, tz) -> str:
    return datetime.fromtimestamp(unix_ts, tz).isoformat(sep=" ", timespec="seconds")


# ---------- Kayıt ayrıştırıcıları ----------

def parse_pedometer_at(data: bytes, marker: int):
    """07 {devam, 12 etiket/değer alanı} ... 00; (kayıtlar, bitiş) veya None."""
    if marker < 0 or marker >= len(data) or data[marker] != STEPS:
        return None
    pos, records = marker + 1, []
    while True:
        if pos >= len(data) or data[pos] not in (0, 1):
            return None
        has_more = data[pos]
        pos += 1
        fields = {}
        for _ in range(12):
            if pos >= len(data):
                return None
            tag = data[pos]
            if tag not in PEDO_TAGS or tag in fields:
                return None
            width = 1 if tag == 23 else 4
            if pos + 1 + width > len(data):
                return None
            fields[tag] = int.from_bytes(data[pos + 1:pos + 1 + width], "little")
            pos += 1 + width
        if not _valid_pedometer(fields):
            return None
        records.append(fields)
        if has_more == 0:
            return records, pos


def _valid_pedometer(fields: dict) -> bool:
    start = fields[1]
    if not MIN_START_1990 <= start <= MAX_START_1990:
        return False
    if not (0 <= fields[16] <= 100_000 and 0 <= fields[21] <= 100_000
            and 0 <= fields[20] <= 100_000 and 0 <= fields[22] <= 86_400_000):
        return False
    distance, speed, calorie = f32(fields[17]), f32(fields[18]), f32(fields[19])
    return (math.isfinite(distance) and 0 <= distance <= 100_000
            and math.isfinite(speed) and 0 <= speed <= 1000
            and math.isfinite(calorie) and 0 <= calorie <= 10_000)


def _parse_hr_body(data: bytes, start: int, end: int):
    pos, start_1990, tz_ms = start, -1, None
    heart, low, high = -1, -1, -1
    binning = []
    while pos < end:
        tag = data[pos]
        pos += 1
        if tag in (1, 2, 3, 5, 0x97, 0x99):
            if pos + 4 > end:
                return None
            raw = u32(data, pos)
            if tag == 1:
                start_1990 = raw
            elif tag == 3:
                tz_ms = signed32(raw)
            pos += 4
        elif tag in (0x20, 0x21, 0x22, 0x23):
            if pos + 1 > end:
                return None
            value = data[pos]
            if tag == 0x20:
                heart = value
            elif tag == 0x21:
                low = value
            elif tag == 0x22:
                high = value
            pos += 1
        elif tag == 0x25:
            if pos + 2 > end:
                return None
            pos += 2
        elif tag == 0x24:  # BINNING: [bayt sayısı:4 LE] + count/4 * 4 bayt
            if pos + 4 > end:
                return None
            count = u32(data, pos)
            if count > 300 or count % 4 or pos + 4 + count > end:
                return None
            entries = pos + 4
            for e in range(count // 4):
                o = entries + e * 4
                binning.append((data[o], data[o + 1], data[o + 2], data[o + 3]))
            pos = entries + count
        else:
            return None
    if pos != end or not MIN_START_1990 <= start_1990 <= MAX_START_1990:
        return None
    base = start_1990 + SAMSUNG_EPOCH
    samples = []
    if not binning:  # tek ölçüm (nokta okuma)
        if MIN_HR <= heart <= MAX_HR:
            lo = low if MIN_HR <= low <= MAX_HR else heart
            hi = high if MIN_HR <= high <= MAX_HR else heart
            samples.append((base, heart, lo, hi, tz_ms))
        return samples
    for minute, hr, lo, hi in binning:
        if not MIN_HR <= hr <= MAX_HR:
            continue
        lo = lo if MIN_HR <= lo <= MAX_HR else hr
        hi = hi if MIN_HR <= hi <= MAX_HR else hr
        samples.append((base + minute * 60, hr, lo, hi, tz_ms))
    return samples


def parse_heart_rate_at(data: bytes, marker: int):
    """0a {devam, uzunluk:4 LE, gövde} ...; (örnekler, bitiş) veya None."""
    if marker < 0 or marker >= len(data) or data[marker] != HEART_RATE:
        return None
    pos, samples = marker + 1, []
    while True:
        if pos + 5 > len(data) or data[pos] not in (0, 1):
            return None
        has_more = data[pos]
        length = u32(data, pos + 1)
        if length < 2 or length > 4096 or pos + 5 + length > len(data):
            return None
        body_start, body_end = pos + 5, pos + 5 + length
        parsed = _parse_hr_body(data, body_start, body_end)
        if parsed is None:
            return None
        samples.extend(parsed)
        pos = body_end
        if has_more == 0:
            return samples, pos


def _parse_sleep_body(data: bytes, start: int, end: int):
    pos, start_1990, end_1990, tz_ms = start, -1, -1, None
    score, result, uid = -1, -1, ""
    while pos < end:
        tag = data[pos]
        pos += 1
        if tag in (1, 2, 3, 5, 0x28, 0x50, 0x97, 0x99):
            if pos + 4 > end:
                return None
            raw = u32(data, pos)
            if tag == 1:
                start_1990 = raw
            elif tag == 2:
                end_1990 = raw
            elif tag == 3:
                tz_ms = signed32(raw)
            pos += 4
        elif tag in (0x51, 0x53, 0x56):
            if pos + 1 > end:
                return None
            if tag == 0x53:
                score = data[pos]
            elif tag == 0x56:
                result = data[pos]
            pos += 1
        elif tag in (0x75, 0x52):
            if pos + 16 > end:
                return None
            if tag == 0x75:
                raw_uid = data[pos:pos + 16].split(b"\x00", 1)[0]
                uid = raw_uid.decode("ascii", errors="ignore")
            pos += 16
        elif 0x1C <= tag <= 0x25:
            if pos + 2 > end:
                return None
            pos += 2
        else:
            return None
    if pos != end or not MIN_START_1990 <= start_1990 <= MAX_START_1990:
        return None
    if not start_1990 < end_1990 <= start_1990 + 86_400:
        return None
    return (start_1990 + SAMSUNG_EPOCH, end_1990 + SAMSUNG_EPOCH, tz_ms, score, result, uid)


def parse_sleep_at(data: bytes, marker: int):
    """10 {devam, uzunluk:4 LE, gövde} ...; (oturumlar, bitiş) veya None."""
    if marker < 0 or marker >= len(data) or data[marker] != SLEEP:
        return None
    pos, sessions = marker + 1, []
    while True:
        if pos + 5 > len(data) or data[pos] not in (0, 1):
            return None
        has_more = data[pos]
        length = u32(data, pos + 1)
        if length < 2 or length > 4096 or pos + 5 + length > len(data):
            return None
        session = _parse_sleep_body(data, pos + 5, pos + 5 + length)
        if session is None:
            return None
        sessions.append(session)
        pos += 5 + length
        if has_more == 0:
            return sessions, pos


WORKOUT_STRING_TAGS = frozenset((16, 21, 45, 46))  # yorum, özel tür, konum, canlı veri


def _workout_known_tag(tag: int) -> bool:
    if tag in (5, 151, 153):
        return True
    return (1 <= tag <= 60 and tag not in WORKOUT_STRING_TAGS
            and tag not in (48, 58))


def parse_workout_at(data: bytes, marker: int):
    """80 [5 bayt çerçeve] [etiket/değer gövdesi] (Fit3HealthWorkout.parse)."""
    if marker < 0 or marker >= len(data) or data[marker] != WORKOUT:
        return None
    pos = marker + 6
    if pos > len(data):
        return None
    start = end = tz_ms = exercise_type = duration_ms = count = None
    calories = distance = max_hr = min_hr = mean_hr = None
    while pos + 1 <= len(data):
        tag = data[pos]
        if tag == 117:  # 16 baytlık data UUID, uzunluk öneki yok
            pos += 17
            continue
        if tag in WORKOUT_STRING_TAGS:
            if pos + 5 > len(data):
                break
            length = u32(data, pos + 1)
            if length < 0 or pos + 5 + length > len(data):
                break
            pos += 5 + length
            continue
        if not _workout_known_tag(tag) or pos + 5 > len(data):
            break
        raw = u32(data, pos + 1)
        if tag == 1:
            start = raw + SAMSUNG_EPOCH
        elif tag == 2:
            end = raw + SAMSUNG_EPOCH
        elif tag == 3:
            tz_ms = signed32(raw)
        elif tag == 17:
            calories = struct.unpack("<f", raw.to_bytes(4, "little"))[0]
        elif tag == 18:
            duration_ms = raw
        elif tag == 19:
            distance = struct.unpack("<f", raw.to_bytes(4, "little"))[0]
        elif tag == 20:
            exercise_type = raw
        elif tag == 22:
            count = raw
        elif tag == 36:
            max_hr = struct.unpack("<f", raw.to_bytes(4, "little"))[0]
        elif tag == 37:
            min_hr = struct.unpack("<f", raw.to_bytes(4, "little"))[0]
        elif tag == 38:
            mean_hr = struct.unpack("<f", raw.to_bytes(4, "little"))[0]
        pos += 5
    if start is None or end is None or exercise_type is None:
        return None
    if not (MIN_START_1990 <= start - SAMSUNG_EPOCH <= MAX_START_1990):
        return None
    if not 0 <= end - start <= 48 * 3600 or not 0 <= exercise_type <= 5000:
        return None
    if calories is not None and (not math.isfinite(calories) or not 0 <= calories <= 50_000):
        return None
    if distance is not None and (not math.isfinite(distance) or not 0 <= distance <= 1_000_000):
        return None
    return {
        "start": start, "end": end, "tz": tz_ms, "type": exercise_type,
        "duration_ms": duration_ms or 0, "distance": distance or 0.0,
        "calories": calories or 0.0, "count": count or 0,
        "max_hr": max_hr, "min_hr": min_hr, "mean_hr": mean_hr,
    }


def _find_series(data: bytes, marker_byte: int, parser, start: int = 5):
    """Ayrıştırıcının doğruladığı tüm serileri bul; eşleşince serinin sonundan devam et."""
    i, found = start, []
    while i < len(data):
        if data[i] == marker_byte:
            result = parser(data, i)
            if result is not None:
                items, i = result
                found.extend(items)
                continue
        i += 1
    return found


def _hr_number(value):
    if value is None or not math.isfinite(value) or not 0 < value <= 300:
        return ""
    return int(round(value))


# ---------- CSV dönüşümü ----------

def _write_csv(name: str, rows: list[dict], fieldnames: list[str]) -> None:
    with (DATA_DIR / name).open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, delimiter=";")
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    step_rows: dict[int, dict] = {}
    hr_samples: dict[int, dict] = {}
    sleep_sessions: dict[int, dict] = {}
    workouts: dict[int, dict] = {}
    marker_counts: dict[int, int] = defaultdict(int)

    for path in sorted(DATA_DIR.glob("raw_*.jsonl")):
        for message in health_messages(path):
            if len(message) <= 5 or message[0] != 0x82 or message[2] != 0xE0:
                continue
            first_marker = message[5]
            marker_counts[first_marker] += 1
            if first_marker == APP_PREFERENCES:
                continue  # uygulama tercihleri; aktivite kaydı içermez

            for fields in _find_series(message, STEPS, parse_pedometer_at):
                start_1990 = fields[1]
                tz = tz_from_ms(signed32(fields[3]))
                start = datetime.fromtimestamp(start_1990 + SAMSUNG_EPOCH, tz)
                step_rows[start_1990] = {
                    "baslangic": start.isoformat(sep=" "),
                    "adim": fields[16],
                    "yurume": fields[21],
                    "kosu": fields[20],
                    "mesafe_m": round(f32(fields[17]), 1),
                    "kalori": round(f32(fields[19]), 2),
                    "aktif_sn": round(fields[22] / 1000),
                }

            for timestamp, hr, low, high, tz_ms in _find_series(
                    message, HEART_RATE, parse_heart_rate_at):
                hr_samples[timestamp] = {
                    "zaman": time_text(timestamp, tz_from_ms(tz_ms)),
                    "bpm": hr, "min": low, "max": high,
                }

            for start, end, tz_ms, score, result, uid in _find_series(
                    message, SLEEP, parse_sleep_at):
                sleep_sessions[start] = {
                    "baslangic": time_text(start, tz_from_ms(tz_ms)),
                    "bitis": time_text(end, tz_from_ms(tz_ms)),
                    "sure_dk": int(round((end - start) / 60)),
                    "skor": score,
                    "sonuc": result,
                    "uid": uid,
                }

            for i in range(5, len(message)):
                if message[i] != WORKOUT:
                    continue
                workout = parse_workout_at(message, i)
                if workout is None:
                    continue
                tz = tz_from_ms(workout["tz"])
                duration_s = (workout["duration_ms"] / 1000 if workout["duration_ms"] > 0
                              else workout["end"] - workout["start"])
                workouts[workout["start"]] = {
                    "baslangic": time_text(workout["start"], tz),
                    "bitis": time_text(workout["end"], tz),
                    "sure_dk": int(round(duration_s / 60)),
                    "tur": workout["type"],
                    "mesafe_m": round(workout["distance"], 1),
                    "kalori": round(workout["calories"], 1),
                    "adim": workout["count"],
                    "ort_kalp": _hr_number(workout["mean_hr"]),
                    "min_kalp": _hr_number(workout["min_hr"]),
                    "max_kalp": _hr_number(workout["max_hr"]),
                }

    if not (step_rows or hr_samples or sleep_sessions or workouts):
        print("Ham sağlık kaydı bulunamadı.")
        return 1

    ordered = [step_rows[key] for key in sorted(step_rows)]
    daily = defaultdict(lambda: {"adim": 0, "mesafe_m": 0.0, "kalori": 0.0})
    for row in ordered:
        day = daily[row["baslangic"][:10]]
        for key in day:
            day[key] += row[key]
    step_days = [{"tarih": d, **{k: round(v, 1) for k, v in totals.items()}}
                 for d, totals in sorted(daily.items())]

    hr_rows = [hr_samples[key] for key in sorted(hr_samples)]
    hr_by_day: dict[str, list[dict]] = defaultdict(list)
    for row in hr_rows:
        hr_by_day[row["zaman"][:10]].append(row)
    hr_days = []
    for day in sorted(hr_by_day):
        vals = hr_by_day[day]
        hr_days.append({
            "tarih": day,
            "ort": round(sum(r["bpm"] for r in vals) / len(vals), 1),
            "min": min(r["min"] for r in vals),
            "max": max(r["max"] for r in vals),
            "olcum": len(vals),
        })

    sleep_rows = [sleep_sessions[key] for key in sorted(sleep_sessions)]
    workout_rows = [workouts[key] for key in sorted(workouts)]

    _write_csv("adimlar_detay.csv", ordered, PEDO_HEADER)
    _write_csv("adimlar_gunluk.csv", step_days, PEDO_DAILY)
    _write_csv("kalp_atimi.csv", hr_rows, HR_FIELDS)
    _write_csv("kalp_atimi_gunluk.csv", hr_days, HR_DAILY_FIELDS)
    _write_csv("uyku.csv", sleep_rows, SLEEP_FIELDS)
    _write_csv("antrenman.csv", workout_rows, WORKOUT_FIELDS)

    all_days = set(daily) | set(hr_by_day) | {r["bitis"][:10] for r in sleep_rows} | {
        r["baslangic"][:10] for r in workout_rows}
    print(f"{len(ordered)} adım, {len(hr_rows)} kalp ölçümü, {len(sleep_rows)} uyku, "
          f"{len(workout_rows)} antrenman kaydı")
    for day in step_days[-7:]:
        print(f"  {day['tarih']}  {day['adim']:6} adım  {day['mesafe_m'] / 1000:5.2f} km  "
              f"{day['kalori']:6.1f} kcal")
    if marker_counts:
        print("İlk kayıt işaretçileri: " + ", ".join(
            f"0x{k:02x}:{v}" for k, v in sorted(marker_counts.items())))
    print(f"{len(all_days)} gün kayıtlı • son gün {max(all_days)}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
