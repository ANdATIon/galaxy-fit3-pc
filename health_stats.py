"""health_data CSV'lerini okuyup günlük sağlık özetlerini hesaplar (çevrimdışı).

`fit3_parse.py` çıktısı olan adım, kalp atımı, uyku ve antrenman CSV'lerini
kullanır. Bir türün dosyası yoksa o tür için 0/boş değer üretir; adım günlük
CSV'si yoksa ayrıntı kayıtlarından özet çıkarır.
"""
import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

WEEKDAYS_TR = ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar")


@dataclass
class DayStats:
    day: str  # YYYY-MM-DD
    steps: int = 0
    distance_m: float = 0.0
    calories: float = 0.0
    active_s: float = 0.0
    records: int = 0
    # Kalp atımı (günlük ortalama/min/max, ölçüm sayısı)
    hr_avg: float = 0.0
    hr_min: int = 0
    hr_max: int = 0
    hr_samples: int = 0
    # Uyku (bitiş tarihine göre; dakika, ortalama skor, oturum sayısı)
    sleep_minutes: float = 0.0
    sleep_score: float = 0.0
    sleep_sessions: int = 0
    # Antrenman özeti
    workout_count: int = 0
    workout_minutes: float = 0.0
    workout_calories: float = 0.0

    @property
    def date_obj(self) -> date:
        return date.fromisoformat(self.day)

    @property
    def distance_km(self) -> float:
        return self.distance_m / 1000.0

    @property
    def active_minutes(self) -> int:
        return int(round(self.active_s / 60.0))

    @property
    def total_calories(self) -> float:
        return self.calories + self.workout_calories

    @property
    def has_hr(self) -> bool:
        return self.hr_samples > 0

    @property
    def has_sleep(self) -> bool:
        return self.sleep_sessions > 0

    @property
    def has_workout(self) -> bool:
        return self.workout_count > 0


def weekday_tr(day: str) -> str:
    return WEEKDAYS_TR[date.fromisoformat(day).weekday()]


def _num(value) -> float:
    try:
        text = str(value).strip().replace(",", ".")
        return float(text) if text else 0.0
    except (TypeError, ValueError):
        return 0.0


def _read_csv(path: Path):
    if not path.exists():
        return []
    try:
        with path.open(newline="", encoding="utf-8-sig") as f:
            return list(csv.DictReader(f, delimiter=";"))
    except OSError:
        return []


def load_daily_stats(data_dir: Path) -> list[DayStats]:
    """Günlük istatistikleri tarihe göre artan sırada döndürür."""
    data_dir = Path(data_dir)

    detail_by_day: dict[str, dict] = defaultdict(
        lambda: {"active_s": 0.0, "records": 0, "steps": 0, "distance_m": 0.0, "calories": 0.0}
    )
    for row in _read_csv(data_dir / "adimlar_detay.csv"):
        day = str(row.get("baslangic", "")).strip()[:10]
        if len(day) != 10:
            continue
        agg = detail_by_day[day]
        agg["active_s"] += _num(row.get("aktif_sn"))
        agg["records"] += 1
        agg["steps"] += int(round(_num(row.get("adim"))))
        agg["distance_m"] += _num(row.get("mesafe_m"))
        agg["calories"] += _num(row.get("kalori"))

    days: dict[str, DayStats] = {}
    for row in _read_csv(data_dir / "adimlar_gunluk.csv"):
        day = str(row.get("tarih", "")).strip()[:10]
        if len(day) != 10:
            continue
        days[day] = DayStats(
            day=day,
            steps=int(round(_num(row.get("adim")))),
            distance_m=_num(row.get("mesafe_m")),
            calories=_num(row.get("kalori")),
        )

    for day, agg in detail_by_day.items():
        stats = days.get(day)
        if stats is None:
            # Günlük CSV yoksa/eksikse ayrıntı kayıtlarından türet.
            stats = DayStats(
                day=day,
                steps=agg["steps"],
                distance_m=agg["distance_m"],
                calories=agg["calories"],
            )
            days[day] = stats
        stats.active_s = agg["active_s"]
        stats.records = agg["records"]

    def ensure(day: str) -> DayStats:
        stats = days.get(day)
        if stats is None:
            stats = DayStats(day=day)
            days[day] = stats
        return stats

    # Kalp atımı: günlük özet varsa onu, yoksa ayrıntıdan türet.
    hr_daily = _read_csv(data_dir / "kalp_atimi_gunluk.csv")
    if hr_daily:
        for row in hr_daily:
            day = str(row.get("tarih", "")).strip()[:10]
            if len(day) != 10:
                continue
            stats = ensure(day)
            stats.hr_avg = _num(row.get("ort"))
            stats.hr_min = int(round(_num(row.get("min"))))
            stats.hr_max = int(round(_num(row.get("max"))))
            stats.hr_samples = int(round(_num(row.get("olcum"))))
    else:
        by_day: dict[str, list[dict]] = defaultdict(list)
        for row in _read_csv(data_dir / "kalp_atimi.csv"):
            day = str(row.get("zaman", "")).strip()[:10]
            if len(day) == 10:
                by_day[day].append(row)
        for day, rows in by_day.items():
            bpm = [_num(r.get("bpm")) for r in rows]
            bpm = [v for v in bpm if v > 0]
            if not bpm:
                continue
            stats = ensure(day)
            stats.hr_avg = round(sum(bpm) / len(bpm), 1)
            stats.hr_min = int(round(min(_num(r.get("min")) or _num(r.get("bpm")) for r in rows)))
            stats.hr_max = int(round(max(_num(r.get("max")) or _num(r.get("bpm")) for r in rows)))
            stats.hr_samples = len(bpm)

    # Uyku: oturumları bitiş (uyanma) gününe yaz.
    sleep_acc: dict[str, dict] = defaultdict(
        lambda: {"minutes": 0.0, "score_sum": 0.0, "score_n": 0, "sessions": 0})
    for row in _read_csv(data_dir / "uyku.csv"):
        day = str(row.get("bitis", "")).strip()[:10]
        if len(day) != 10:
            continue
        acc = sleep_acc[day]
        acc["minutes"] += _num(row.get("sure_dk"))
        acc["sessions"] += 1
        score = _num(row.get("skor"))
        if score > 0:
            acc["score_sum"] += score
            acc["score_n"] += 1
    for day, acc in sleep_acc.items():
        stats = ensure(day)
        stats.sleep_minutes = acc["minutes"]
        stats.sleep_sessions = acc["sessions"]
        if acc["score_n"]:
            stats.sleep_score = acc["score_sum"] / acc["score_n"]

    # Antrenman: başlangıç gününe yaz.
    workout_acc: dict[str, dict] = defaultdict(
        lambda: {"count": 0, "minutes": 0.0, "calories": 0.0})
    for row in _read_csv(data_dir / "antrenman.csv"):
        day = str(row.get("baslangic", "")).strip()[:10]
        if len(day) != 10:
            continue
        acc = workout_acc[day]
        acc["count"] += 1
        acc["minutes"] += _num(row.get("sure_dk"))
        acc["calories"] += _num(row.get("kalori"))
    for day, acc in workout_acc.items():
        stats = ensure(day)
        stats.workout_count = acc["count"]
        stats.workout_minutes = acc["minutes"]
        stats.workout_calories = acc["calories"]

    return [days[key] for key in sorted(days)]


def day_window(days: list[DayStats], end: date, count: int) -> list[tuple[date, DayStats | None]]:
    """`end` ile biten ardışık `count` takvim günü; kaydı olmayan gün için None."""
    by_day = {d.day: d for d in days}
    dates = [end - timedelta(days=i) for i in range(count - 1, -1, -1)]
    return [(d, by_day.get(d.isoformat())) for d in dates]


def load_intraday(data_dir: Path) -> dict[str, dict]:
    """Gün → {"heart": [(dakika, bpm, min, max)], "hours": [24 saatlik adım]}."""
    result: dict[str, dict] = defaultdict(lambda: {"heart": [], "hours": [0] * 24})

    def when(value) -> datetime | None:
        try:
            return datetime.fromisoformat(str(value).strip())
        except ValueError:
            return None

    for row in _read_csv(Path(data_dir) / "kalp_atimi.csv"):
        moment, bpm = when(row.get("zaman")), _num(row.get("bpm"))
        if moment is not None and bpm > 0:
            result[moment.date().isoformat()]["heart"].append((
                moment.hour * 60 + moment.minute, bpm,
                _num(row.get("min")) or bpm, _num(row.get("max")) or bpm))
    for row in _read_csv(Path(data_dir) / "adimlar_detay.csv"):
        moment = when(row.get("baslangic"))
        if moment is not None:
            result[moment.date().isoformat()]["hours"][moment.hour] += int(round(_num(row.get("adim"))))
    for item in result.values():
        item["heart"].sort()
    return dict(result)


def last_pull_time(data_dir: Path) -> datetime | None:
    """Boş olmayan en yeni ham kayıt dosyasının (yerel) zamanı."""
    for path in sorted(Path(data_dir).glob("raw_*.jsonl"), reverse=True):
        try:
            if path.stat().st_size:
                return datetime.strptime(path.stem, "raw_%Y%m%d_%H%M%S")
        except (OSError, ValueError):
            continue
    return None
