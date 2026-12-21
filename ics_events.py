"""Outlook/Google .ics dosyasından etkinlikleri okur; tekrar kurallarını açar."""
import re
import zlib
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from dateutil.rrule import rruleset, rrulestr

from fit3_calendar import Event

BRUSSELS = ZoneInfo("Europe/Brussels")
RECUR_HORIZON = timedelta(days=366)  # yaklaşan listede tekrarlar ne kadar ileriye açılır
WINDOWS_ZONES = {
    "Romance Standard Time": "Europe/Brussels",
    "W. Europe Standard Time": "Europe/Berlin",
    "Central Europe Standard Time": "Europe/Budapest",
    "Central European Standard Time": "Europe/Warsaw",
    "GMT Standard Time": "Europe/London",
    "Turkey Standard Time": "Europe/Istanbul",
    "UTC": "UTC",
}


def unescape(value: str) -> str:
    return re.sub(r"\\(.)", lambda m: " " if m[1] in "nN" else m[1], value).strip()


def _zone(params: str) -> ZoneInfo:
    match = re.search(r'TZID="?([^";:]+)', params)
    if not match:
        return BRUSSELS
    name = WINDOWS_ZONES.get(match[1], match[1])
    try:
        return ZoneInfo(name)
    except Exception:
        raise ValueError(f"Bilinmeyen saat dilimi: {match[1]}") from None


def moment(params: str, value: str) -> datetime:
    """Değeri kendi saat diliminde döndürür (tekrarlar o dilimde açılmalıdır)."""
    if "T" not in value:
        return datetime.strptime(value, "%Y%m%d").replace(tzinfo=BRUSSELS)
    if value.endswith("Z"):
        return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    return datetime.strptime(value, "%Y%m%dT%H%M%S").replace(tzinfo=_zone(params))


def _duration(value: str) -> timedelta:
    match = re.fullmatch(r"\+?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", value)
    if not match:
        raise ValueError(f"Bilinmeyen süre: {value}")
    weeks, days, hours, minutes, seconds = (int(g or 0) for g in match.groups())
    return timedelta(weeks=weeks, days=days, hours=hours, minutes=minutes, seconds=seconds)


def _rule_set(rule: str, start: datetime, excluded: list[datetime], extra: list[datetime]) -> rruleset:
    """Tekrarları, başlangıcın yerel saatinde (dilimsiz) açan küme."""
    zone = start.tzinfo

    def until(match) -> str:
        value = match[1]
        if "T" not in value:
            return f"UNTIL={value}T235959"
        if value.endswith("Z"):
            local = moment("", value).astimezone(zone)
            return f"UNTIL={local:%Y%m%dT%H%M%S}"
        return match[0]

    result = rruleset()
    naive = start.replace(tzinfo=None)
    if rule:
        result.rrule(rrulestr(re.sub(r"UNTIL=([0-9TZ]+)", until, rule), dtstart=naive))
    else:
        result.rdate(naive)
    for value in extra:
        result.rdate(value.astimezone(zone).replace(tzinfo=None))
    for value in excluded:
        result.exdate(value.astimezone(zone).replace(tzinfo=None))
    return result


@lru_cache(maxsize=16)
def _parse(path: str, _mtime_ns: int) -> list[dict]:
    with open(path, encoding="utf-8-sig") as f:
        text = re.sub(r"\r?\n[ \t]", "", f.read())  # katlanmış satırlar
    items, overrides = [], {}
    for block in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", text, re.S):
        # İç bileşenlerin (hatırlatıcı) alanları etkinliğinkilerle karışmasın.
        block = re.sub(r"BEGIN:VALARM.*?END:VALARM", "", block, flags=re.S)
        lines = [(name, params, value.rstrip("\r")) for name, params, value in re.findall(
            r'^([A-Z-]+)((?:;(?:"[^"\r\n]*"|[^":\r\n])*)?):(.*)$', block, re.M)]
        fields = {name: (params, value) for name, params, value in lines}

        def dates(wanted: str) -> list[datetime]:
            return [moment(params, v) for name, params, value in lines if name == wanted
                    for v in value.split(",") if "/" not in v]

        uid = fields.get("UID", ("", ""))[1]
        if "RECURRENCE-ID" in fields:  # serinin tek bir tekrarı değiştirilmiş/iptal edilmiş
            overrides.setdefault(uid, []).append(moment(*fields["RECURRENCE-ID"]))
        if fields.get("STATUS", ("", ""))[1] == "CANCELLED":
            continue
        start = moment(*fields["DTSTART"])
        if "DTEND" in fields:
            length = moment(*fields["DTEND"]) - start
        elif "DURATION" in fields:
            length = _duration(fields["DURATION"][1])
        else:
            length = timedelta(days=1) if "T" not in fields["DTSTART"][1] else timedelta(hours=1)
        summary = unescape(fields.get("SUMMARY", ("", ""))[1])
        items.append({
            "uid": uid, "start": start, "length": length, "summary": summary,
            # Küçük ekranda yer açmak için ders kodlarını (QM1234) başlıktan çıkar.
            "title": re.sub(r"\bQM\d{4}\s+", "", summary) or "Etkinlik",
            "location": unescape(fields.get("LOCATION", ("", ""))[1]),
            "rule": fields.get("RRULE", ("", ""))[1],
            "extra": dates("RDATE"), "excluded": dates("EXDATE"),
            "override": "RECURRENCE-ID" in fields,
        })
    for item in items:
        item["set"] = None
        if (item["rule"] or item["extra"]) and not item["override"]:
            item["set"] = _rule_set(item["rule"], item["start"],
                                    item["excluded"] + overrides.get(item["uid"], []), item["extra"])
    return items


def events_between(path: str, begin: datetime, finish: datetime | None,
                   recur_until: datetime | None = None) -> list[Event]:
    """[begin, finish) ile kesişen etkinlikler. finish None ise tek seferlikler sınırsızdır."""
    events = []
    for item in _parse(str(path), Path(path).stat().st_mtime_ns):
        zone, length = item["start"].tzinfo, item["length"]
        starts = [item["start"]]
        if item["set"] is not None:
            low = (begin - length).astimezone(zone).replace(tzinfo=None)
            high = (finish or recur_until or begin + RECUR_HORIZON).astimezone(zone).replace(tzinfo=None)
            starts = [s.replace(tzinfo=zone) for s in item["set"].between(low, high, inc=True)]
        for start in starts:
            start = start.astimezone(BRUSSELS)
            end = start + length
            if end <= begin or (finish is not None and start >= finish):
                continue
            events.append(Event(
                title=item["title"], start=start, end=end, location=item["location"],
                description=item["summary"],
                id=zlib.crc32(f"{item['uid']}|{start.isoformat()}".encode()) or 1))
    return sorted(events, key=lambda e: e.start)


def upcoming_events(path: str, now: datetime, limit: int = 70) -> list[Event]:
    return events_between(path, now, None)[:limit]
