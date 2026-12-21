"""Arayüzün takvim durumu: eklenen .ics takvimleri, elle yapılanlar ve son gönderilen liste."""
import json
from datetime import datetime
from pathlib import Path

import fit3_calendar as cal
from ics_events import events_between, upcoming_events

LIMIT = 70


def _dump(ev: cal.Event) -> dict:
    return {"title": ev.title, "start": ev.start.isoformat(), "end": ev.end.isoformat(),
            "location": ev.location, "description": ev.description, "id": ev.id}


def _load(data: dict) -> cal.Event:
    return cal.Event(
        data["title"],
        datetime.fromisoformat(data["start"]).astimezone(cal.TZ),
        datetime.fromisoformat(data["end"]).astimezone(cal.TZ),
        data.get("location", ""), data.get("description", ""), id=data["id"])


class CalendarStore:
    def __init__(self, path: Path, default_ics: Path | None = None) -> None:
        self.path = path
        self.sources: list[dict] = []          # {"path": str, "enabled": bool}
        self.manual: list[cal.Event] = []
        self.hidden: set[int] = set()          # dosyadan gelip silinen/düzenlenenler
        self.sent: list[cal.Event] | None = None  # None: henüz hiç gönderilmedi
        self.errors: dict[str, str] = {}
        self.color_of: dict[int, int] = {}     # etkinlik kimliği → renk sırası (0: elle eklenen)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.sources = list(data.get("sources", []))
            self.manual = [_load(e) for e in data.get("manual", [])]
            self.hidden = set(data.get("hidden", []))
            if data.get("sent") is not None:
                self.sent = [_load(e) for e in data["sent"]]
        except FileNotFoundError:
            if default_ics is not None and default_ics.exists():
                self.sources = [{"path": str(default_ics), "enabled": True}]
        except (OSError, ValueError, KeyError, TypeError) as e:
            self.errors[str(path)] = str(e)

    def save(self) -> None:
        data = {
            "sources": self.sources,
            "manual": [_dump(e) for e in self.manual],
            "hidden": sorted(self.hidden),
            "sent": None if self.sent is None else [_dump(e) for e in self.sent],
        }
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        temp.replace(self.path)

    def _collect(self, read, keep) -> list[cal.Event]:
        """Açık takvimleri `read(yol)` ile okur, elle eklenenlerden `keep` olanları katar."""
        found: dict[int, cal.Event] = {}
        for index, source in enumerate(self.sources):
            if not source.get("enabled", True):
                continue
            try:
                for ev in read(source["path"]):
                    if ev.id not in self.hidden:
                        found[ev.id] = ev
                        self.color_of[ev.id] = index + 1
                self.errors.pop(source["path"], None)
            except Exception as e:
                self.errors[source["path"]] = str(e)
        for ev in self.manual:
            if keep(ev):
                found[ev.id] = ev
                self.color_of[ev.id] = 0
        return sorted(found.values(), key=lambda e: e.start)

    def events(self, now: datetime) -> list[cal.Event]:
        """Açık takvimlerden ve elle eklenenlerden en yakın LIMIT etkinlik."""
        return self._collect(lambda path: upcoming_events(path, now, LIMIT + len(self.hidden)),
                             lambda ev: ev.end > now)[:LIMIT]

    def between(self, begin: datetime, finish: datetime) -> list[cal.Event]:
        """Haftalık görünüm için, geçmiş dahil, aralıktaki tüm etkinlikler."""
        return self._collect(lambda path: events_between(path, begin, finish),
                             lambda ev: ev.start < finish and ev.end > begin)

    def add_source(self, path: Path) -> str | None:
        """Takvimi ekler; okunamıyorsa hata metnini döndürür."""
        try:
            upcoming_events(str(path), datetime.now(cal.TZ), LIMIT)
        except Exception as e:
            return str(e)
        if all(Path(s["path"]) != path for s in self.sources):
            self.sources.append({"path": str(path), "enabled": True})
            self.save()
        return None

    def remove_source(self, index: int) -> None:
        del self.sources[index]
        self.save()

    def set_enabled(self, index: int, enabled: bool) -> None:
        self.sources[index]["enabled"] = enabled
        self.save()

    def delete(self, ids: set[int]) -> None:
        manual_ids = {e.id for e in self.manual}
        self.manual = [e for e in self.manual if e.id not in ids]
        self.hidden |= ids - manual_ids
        self.save()

    def put(self, event: cal.Event, replaces: int | None = None) -> None:
        """Elle etkinlik ekler ya da var olanı (dosyadan geleni de) değiştirir."""
        if replaces is not None:
            self.delete({replaces})
        self.manual.append(event)
        self.save()

    def clear(self) -> None:
        self.sources, self.manual, self.hidden = [], [], set()
        self.save()

    def mark_sent(self, events: list[cal.Event]) -> None:
        self.sent = list(events)
        self.save()
