"""Galaxy Fit3 takvimine etkinlik gönderir (SAP servis 8).

  python fit3_calendar.py --ics takvim.ics
  python fit3_calendar.py "Başlık" "2026-12-15 14:00" [--minutes 60] [--location ...]

Uyarı: gönderilen liste bilekliğin takvim listesinin yerine geçer.

Mesaj düzeni Gadgetbridge PR 7052'deki Fit3Calendar.java'dan uyarlandı
(Copyright (C) 2026 Vitaliy Tomin, AGPL-3.0). Bu dosya da AGPL-3.0.
"""
import argparse
import asyncio
import struct
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import fit3_sap as sap
from ble_common import DEFAULT_ADDRESS, connect, find_band, make_client

TZ = ZoneInfo("Europe/Brussels")
CALENDAR = 8

# Bandın istek numaraları
NOW, UPCOMING, SYNC, DETAIL, SETTINGS, HOLIDAYS, SYNC_DETAIL = 0, 1, 7, 9, 12, 13, 14


@dataclass
class Event:
    title: str
    start: datetime
    end: datetime
    location: str = ""
    description: str = ""
    id: int = 1
    color: int = 0xFF9FE1E7


def tz_bytes(moment: datetime) -> bytes:
    offset = int(moment.utcoffset().total_seconds())
    return struct.pack("<BH", offset < 0, abs(offset))


def text(param: int, value: str) -> bytes:
    raw = value.encode()[:100].decode(errors="ignore").encode()
    return bytes([param, len(raw)]) + raw


def event_type(e: Event, now: datetime) -> int:
    first = e.start.date()
    last = max(e.start, e.end - timedelta(milliseconds=1)).astimezone(e.start.tzinfo).date()
    today = now.astimezone(e.start.tzinfo).date()
    if first == last:
        return 0
    return 2 if first == today else 3 if last == today else 4


def event_info(e: Event, now: datetime) -> bytes:
    return (
        bytes([0x02, e.color != 0, 0x03]) + e.color.to_bytes(4, "little")
        + text(0x04, e.title)
        + bytes([0x05, event_type(e, now), 0x06])
        + int(e.start.timestamp()).to_bytes(8, "little")
        + b"\x07" + tz_bytes(e.start)
        + b"\x08" + int(e.end.timestamp()).to_bytes(8, "little")
    )


def settings_message(now: datetime) -> bytes:
    # 0x27 = haftanın ilk günü (2 = Pazartesi)
    return b"\x4c\x27\x02\x09" + tz_bytes(now) + text(0x28, "Central European Time")


def holidays_message() -> bytes:
    return bytes([0xCD, 0x24, 0, 0, 0, 0])


def paginate(events: list[Event]) -> list[list[Event]]:
    """Mesaj başına en fazla 10 etkinlik ve yaklaşık 980 bayt."""
    pages, page, size = [], [], 30
    for e in events:
        cost = 46 + min(len(e.title.encode()), 100)
        if page and (len(page) >= 10 or size + cost > 980):
            pages.append(page)
            page, size = [], 30
        page.append(e)
        size += cost
    return pages + [page]


def list_message(events: list[Event], seq: int, stamp_ms: int, now: datetime,
                 pages: int = 1, page: int = 0) -> bytes:
    out = bytes([0xC8, 6, 0x21, seq, 0x22, pages, 0x23, page, 0x10, len(events), 0x09])
    out += tz_bytes(now) + b"\x11" + stamp_ms.to_bytes(8, "little")
    for index, e in enumerate(events):
        out += bytes([0x01, index, 0x12]) + e.id.to_bytes(8, "little")
        out += event_info(e, now) + bytes([0x0E, 0])
    return out


def detail_message(e: Event, now: datetime) -> bytes:
    return (
        bytes([0xC9, 16, 0x12]) + e.id.to_bytes(8, "little") + event_info(e, now)
        + bytes([0x0E, 0])
        + text(0x13, e.description) + text(0x14, e.location)
        + text(0x15, "Central European Time") + text(0x16, "PC")
        + bytes([0x17, 0, 0x18, 0x19])  # hatırlatıcı yok
    )


async def run(address: str, events: list[Event], seconds: int) -> int:
    device = await find_band(address)
    client = make_client(device)
    frames: asyncio.Queue[bytes] = asyncio.Queue()
    reassembler = sap.Reassembler()
    loop = asyncio.get_running_loop()
    mtu = 0
    sent_list = False
    by_id = {e.id: e for e in events}
    detailed: set[int] = set()
    last_activity = 0.0

    async def send(service: int, message: bytes) -> None:
        if service == CALENDAR:
            print(f"  -> takvim {message[:16].hex(' ')} ({len(message)} bayt)")
        for frame in sap.encode_message(service, message, mtu):
            await client.write_gatt_char(sap.WRITE_UUID, frame, response=True)

    async def send_list() -> None:
        nonlocal sent_list
        now = datetime.now(TZ)
        pages = paginate(events)
        stamp = int(now.timestamp() * 1000)
        for number, page in enumerate(pages):
            await send(CALENDAR, list_message(page, 1, stamp, now, len(pages), number))
        sent_list = True
        print(f"  {len(events)} etkinlik {len(pages)} mesajda gönderildi.")

    await connect(client)
    try:
        await client.start_notify(sap.NOTIFY_UUID, lambda _, d: frames.put_nowait(bytes(d)))
        deadline = loop.time() + 20
        while not mtu:
            data = await asyncio.wait_for(frames.get(), deadline - loop.time())
            if sap.is_capability_request(data):
                mtu = sap.transport_mtu(data)
                await client.write_gatt_char(sap.WRITE_UUID, sap.capability_response(data), response=True)
        print(f"El sıkışma tamam (MTU {mtu}).")
        await asyncio.sleep(0.3)
        await send(sap.OOBE, sap.WATCH_INFO_REQUEST)

        start = loop.time()
        poked = False
        last_activity = start
        while loop.time() - start < seconds:
            if sent_list and loop.time() - last_activity > 10:
                break
            # Bant kendiliğinden eşitleme istemezse "takvim değişti" diye dürt.
            if not sent_list and not poked and loop.time() - start > 6:
                await send(CALENDAR, bytes([SYNC]))
                poked = True
            try:
                data = await asyncio.wait_for(frames.get(), 0.2)
                result = reassembler.push(data)
            except TimeoutError:
                continue
            except ValueError as e:
                print(f"  (çözülemedi: {e})")
                continue
            if not result or result[0] != CALENDAR or not result[1]:
                continue
            message = result[1]
            last_activity = loop.time()
            print(f"  <- takvim {message[:24].hex(' ')}")
            if message[0] & 0x40:  # bandın yanıtı, istek değil
                continue
            now = datetime.now(TZ)
            request = message[0] & 0x3F
            if request == SETTINGS:
                await send(CALENDAR, settings_message(now))
            elif request == HOLIDAYS:
                await send(CALENDAR, holidays_message())
            elif request in (NOW, UPCOMING):
                await send(CALENDAR, b"\x43")
            elif request in (SYNC, SYNC_DETAIL):
                await send_list()
            elif request == DETAIL:
                wanted = int.from_bytes(message[2:10], "little")
                if event := by_id.get(wanted):
                    await send(CALENDAR, detail_message(event, now))
                    detailed.add(wanted)
    finally:
        await client.disconnect()

    if not sent_list:
        print("Bant eşitleme istemedi; etkinlik gönderilemedi.")
        return 1
    print(f"Bant {len(detailed)} etkinliğin ayrıntısını istedi.")
    print("Bitti, bağlantı kesildi. Şimdi bileklikte takvime bakın.")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("title", nargs="?")
    parser.add_argument("start", nargs="?", help='"YYYY-AA-GG SS:DD", Brüksel saati')
    parser.add_argument("--ics", help="Outlook'tan indirilen .ics dosyası")
    parser.add_argument("--minutes", type=int, default=60)
    parser.add_argument("--location", default="")
    parser.add_argument("--description", default="")
    parser.add_argument("--seconds", type=int, default=120, help="en uzun bağlı kalma süresi")
    args = parser.parse_args()
    if args.ics:
        from ics_events import upcoming_events
        items = upcoming_events(args.ics, datetime.now(TZ))
    elif args.title and args.start:
        begin = datetime.strptime(args.start, "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
        items = [Event(args.title, begin, begin + timedelta(minutes=args.minutes),
                       args.location, args.description)]
    else:
        parser.error("--ics ya da başlık ve başlangıç verin")
    if not items:
        sys.exit("Yaklaşan etkinlik yok; bilekliğe bir şey gönderilmedi.")
    print(f"{len(items)} etkinlik: {items[0].start:%d.%m %H:%M} - {items[-1].start:%d.%m %H:%M}")
    sys.exit(asyncio.run(run(DEFAULT_ADDRESS, items, args.seconds)))
