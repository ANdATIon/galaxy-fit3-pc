"""Galaxy Fit3'ten tüm sağlık verilerini ister, onaylar ve HAM olarak kaydeder.

Adım, kalp atımı, uyku, kalori ve antrenman kayıtları bileklikten gelir; gelen her
sağlık mesajı filigranlı "aldım" onayıyla (SYNC_DATA ack, büyük aktarımda ayrıca
parça onayı) yanıtlanır. Böylece bileklik aynı kaydı tekrar tekrar göndermek yerine
sıradaki kayıt türlerine geçer.

  python fit3_health.py [--seconds 60]
  python fit3_health.py --height-cm 175 --weight-kg 70 --birth-year 1990 --gender male

Protokol: yuriyurin/Fit3-App ve Gadgetbridge PR 7052 (Fit3Health* sınıfları).
"""
import argparse
import asyncio
import json
import struct
import sys
import time
from datetime import datetime
from pathlib import Path

import fit3_sap as sap
from ble_common import DEFAULT_ADDRESS, connect, find_band, make_client

HEALTH = 10
SAMSUNG_EPOCH = 631_152_000  # 1990-01-01 UTC
DATA_DIR = Path(__file__).with_name("health_data")

# Fit3HealthDeviceInfo: bandın 0x20 istemine canlı yakalamadan kopyalanan sabit yanıt.
DEVICE_INFO_RESPONSE = bytes.fromhex(
    "e0 0b a1 04 33 c0 01 c1 00 c2 02 a2 2b d0 6a 00 b1 01 ae 01 04 03 0a"
    "af 07 00 b1 01 b2 97 32 15 8e 08 16 8e 08 14 8e 08 2d 8e 08 2e 01 00"
    "2f 01 00 31 8e 08 32 01 00 33 01 00 30 8e 08 45 07 00 46 8e 08 47 07"
    "00 51 07 00 52 07 00 3a 8e 08 3b 8e 08 1d 8e 08 4c 8e 08 4d 8e 08 4e"
    "8e 08 4f 8e 08 50 8e 08 3c 07 00 3d 01 00 0e 07 00 0f 01 00 4b 0e 00"
    "53 0e 00 20 01 00 1f 01 00 2c 01 00 07 01 00 06 01 00 37 01 00 09 8e"
    "08 39 01 00 48 23 00 49 23 00 1c 07 00 03 8e 08 23 8e 08 40 8e 08 41"
    "8e 08 18 8e 08 19 8e 08 42 8e 08 12 01 00 28 8e 08 3f 10 27 b3 0d 12"
    "06 d0 07 01 00"
)


def _u32(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset:offset + 4], "little")


def device_info_record(last_sync: int = 0, start: int = 0, end: int = 0) -> bytes:
    """25 baytlık gövde + 05 19 başlığı (Fit3HealthDeviceInfoRecord.build)."""
    def i32(value: int) -> bytes:
        return struct.pack("<I", int(value) & 0xFFFFFFFF)

    return (
        bytes([0x05, 0x19, 0x01, 0x00, 0x02, 0x00, 0x00, 0x03, 0x04, 0x33])
        + bytes([0x04]) + i32(last_sync)
        + bytes([0x05]) + i32(start)
        + bytes([0x06]) + i32(end)
        + bytes([0x07, 0x01])
    )


def request_data_message(seq: int, last_sync: int = 0) -> bytes:
    """REQUEST_DATA (id 3): başlangıç 0, bitiş şimdi; last_sync 0 = her şeyi gönder."""
    end = int(time.time()) - SAMSUNG_EPOCH
    return bytes([0x03, 0xE0]) + struct.pack("<H", seq & 0xFFFF) + device_info_record(
        last_sync, 0, end)


def request_data_response(request: bytes, last_sync: int = 0) -> bytes | None:
    """Bandın 03 E0 <seq> isteğine filigranlı yanıt (Fit3HealthRequestData.buildResponse)."""
    if len(request) < 4 or request[1] != 0xE0:
        return None
    return b"\x43" + request[1:4] + b"\x04\x02\x01\x01" + device_info_record(last_sync)


def sync_data_ack(push: bytes, last_sync: int = 0) -> bytes | None:
    """82 ... SYNC_DATA push'una filigranlı onay (Fit3HealthSyncData.buildAck)."""
    if len(push) < 5 or push[2] != 0xE0:
        return None
    return (
        bytes([0x42, 0x03]) + push[2:5] + bytes([0x04, 0x02, 0x01, 0x01])
        + device_info_record(last_sync)
    )


def trailing_device_info(payload: bytes) -> tuple[int, int]:
    """Mesaj sonundaki 05 19 ... kaydından (band saati, bandın bildiği filigran)."""
    total = 27
    if not payload or len(payload) < total:
        return -1, -1
    start = len(payload) - total
    if payload[start] != 0x05 or payload[start + 1] != 0x19:
        return -1, -1
    body = start + 2
    if (payload[body] != 1 or payload[body + 2] != 2 or payload[body + 5] != 3
            or payload[body + 8] != 4 or payload[body + 13] != 5
            or payload[body + 18] != 6 or payload[body + 23] != 7):
        return -1, -1
    return _u32(payload, body + 19), _u32(payload, body + 9)


class BulkReassembler:
    """0x3f parçalı büyük sağlık aktarımını birleştirir; 0x3e onayı üretir."""

    def __init__(self) -> None:
        self.buf = bytearray()
        self.expected = -1

    @staticmethod
    def build_ack(version: int, ok: bool, n: int) -> bytes:
        # [0x3e][(version << 3) | sonuç][parça sayısı:4 LE]
        return bytes([0x3E, ((version << 3) | (1 if ok else 0)) & 0xFF]) + struct.pack(
            "<I", n & 0xFFFFFFFF)

    def on_chunk(self, body: bytes) -> tuple[bytes | None, bytes | None]:
        if len(body) < 6 or body[0] != 0x3F:
            return None, None
        op = body[1]
        version, flag = op >> 3, op & 7
        idx = _u32(body, 2)
        payload = body[6:]
        if flag == 0:  # ilk parça: yeni nesne
            self.buf.clear()
        elif self.expected < 0 or idx != self.expected:
            # Sıra dışı parça: yarım nesneyi at; son parçaysa başarısız onayla.
            self.buf.clear()
            self.expected = -1
            if flag == 2:
                return self.build_ack(version, False, idx + 1), None
            return None, None
        self.buf.extend(payload)
        self.expected = idx + 1
        if flag == 2:  # son parça
            assembled = bytes(self.buf)
            self.buf.clear()
            self.expected = -1
            return self.build_ack(version, True, idx + 1), assembled
        return None, None


def capability_reply(message: bytes) -> bytes | None:
    """Bandın A0 (yetenek) isteğine, Samsung Health eklentisi gibi yanıt."""
    if len(message) < 5 or message[0] != 0xA0 or message[2] != 0xE0:
        return None

    def text(param: int, value: str) -> bytes:
        raw = value.encode()
        return bytes([param, len(raw)]) + raw

    def obj(param: int, value: dict) -> bytes:
        return text(param, json.dumps(value, separators=(",", ":")))

    return b"".join([
        bytes([0xE0, 13, 0xE0]), message[3:5],
        bytes([0xA1, 0x04, 0x51]),
        struct.pack("<Bi", 0xA2, 7_006_011),
        text(0xC0, "com.samsung.android.app.shealth.RESPONSE_CAPABILITY"),
        text(0xC1, "shealth"),
        text(0xC2, "wearable"),
        obj(0xAE, {"pedometer": 4, "heart_rate": 4}),
        obj(0xAF, {"wearable_messaging": True, "compression": True,
                   "wm_chunk_size": 10000, "sync_duration": 30, "blob_compression": True}),
        obj(0xB1, {"common_sync": "com.samsung.android.app.shealth.wearable.syncmanager"}),
        obj(0xB3, {"pedometer_sync": {"support_wearable_all_step": True},
                   "goal_support": {"pedometer": 1, "floor": 1, "water": 0},
                   "daily_activity": {"support": False},
                   "dashboard_config_sync": {"version": 1000, "is_support": True}}),
        obj(0xAC, {"os": "android", "os_version": "16", "country_iso": "", "one_ui_version": -1}),
        obj(0xC3, {"message_version": 5.18, "message_support": True,
                   "message_compression": True, "message_compression_format": "gzip",
                   "message_size": 10000}),
        obj(0xAD, {"support": False, "target_list": "settings.band.manage_exercises"}),
    ])


def gm_capability_reply(message: bytes) -> bytes | None:
    """Bandın A2 isteğine yanıt (E2 ...): seq ve protokol sürümünü geri yollar."""
    if len(message) < 8 or message[0] != 0xA2 or message[2] != 0xE0 or message[5] != 0xE1:
        return None
    seq, proto = message[3:5], message[6:8]
    return (
        bytes([0xE2, 0x06, 0xD0, 0x02, 0xD1, 0x00])
        + struct.pack("<BiBi", 0xD2, 7_006_011, 0xD3, 6_040_000)
        + b"\xE0" + seq + b"\xE1" + proto
    )


def wearable_msg_reply(message: bytes) -> bytes | None:
    """Bandın 04 (WEARABLE_MSG) isteğine 44 yanıtı; antrenman kaydını serbest bırakır."""
    if len(message) < 22 or message[0] & 0x3F != 0x04:
        return None
    return bytes([
        0x44, message[1], message[2], message[3],
        message[13], message[15], message[16], message[20], message[21],
        message[17], message[18], message[19],
    ])


def user_profile_message(seq: int, update_time: int, gender: str, birth_year: int,
                         birth_month: int, birth_day: int, height_cm: float,
                         weight_kg: float, metric: bool = True) -> bytes:
    """82 05 E0 <seq> ... profil (0b), boy (1c), kilo (1d) (Fit3HealthUserProfile)."""
    row_version = 0x042C21AE
    unit = 1 if metric else 2
    keys = (
        bytes([1, 2 if gender == "female" else 1,
               3, unit,
               5, unit,
               6, birth_day & 0xFF, birth_month & 0xFF]) + struct.pack("<H", birth_year)
        + bytes([7, unit, 8, unit, 10, 1, 9, unit])
    )
    profile_body = (
        bytes([0x05]) + struct.pack("<I", update_time)
        + bytes([0x97]) + struct.pack("<I", row_version)
        + bytes([0x99]) + struct.pack("<I", row_version)
        + bytes([0xA1]) + struct.pack("<I", len(keys)) + keys
    )
    out = bytearray()
    out += bytes([0x82, 0x05, 0xE0]) + struct.pack("<H", seq & 0xFFFF)
    out += device_info_record(update_time, update_time, update_time)
    out += bytes([0x0B]) + struct.pack("<I", len(profile_body)) + profile_body
    for marker, tag, value in ((0x1C, 0xA3, height_cm), (0x1D, 0xA4, weight_kg)):
        out += bytes([marker, 0x05]) + struct.pack("<I", update_time)
        out += bytes([tag]) + struct.pack("<f", value)
        out += bytes([0x97]) + struct.pack("<I", row_version)
        out += bytes([0x99]) + struct.pack("<I", row_version)
    return bytes(out)


async def run(address: str, seconds: int, profile: dict | None = None, link=None,
              on_progress=None, idle: float = 6.0) -> int:
    """link=(client, mtu, kuyruk, kilit) verilirse açık bağlantı kullanılır ve kapatılmaz.

    seconds üst sınırdır; veri `idle` saniye boyunca gelmezse daha erken biter.
    Sağlık mesajı sayısını döndürür.
    """
    if link is None:
        client = make_client(await find_band(address))
        frames: asyncio.Queue[bytes] = asyncio.Queue()
        mtu, lock = 0, asyncio.Lock()
    else:
        client, mtu, frames, lock = link
    reassembler = sap.Reassembler()
    bulk = BulkReassembler()
    DATA_DIR.mkdir(exist_ok=True)
    path = DATA_DIR / f"raw_{datetime.now():%Y%m%d_%H%M%S}.jsonl"
    loop = asyncio.get_running_loop()
    count = 0
    requested = False
    request_seq = 0
    retries = 0
    last_kick: float | None = None
    data_pushes = 0
    watermark = 0
    profile_sent = profile is None

    with path.open("w", encoding="utf-8") as log:
        def record(direction: str, service: int | None, data: bytes) -> None:
            log.write(json.dumps({"t": time.time(), "dir": direction,
                                  "service": service, "hex": data.hex()}) + "\n")
            log.flush()
            if service in (None, HEALTH):
                head = data[:24].hex(" ")
                print(f"  {direction} svc={service} {len(data):5} bayt  {head}")

        async def send(service: int, message: bytes) -> None:
            record("->", service, message)
            async with lock:
                for frame in sap.encode_message(service, message, mtu):
                    await client.write_gatt_char(sap.WRITE_UUID, frame, response=True)

        async def send_profile_once() -> None:
            nonlocal profile_sent, request_seq
            if profile_sent or profile is None:
                return
            profile_sent = True
            request_seq += 1
            now_1990 = int(time.time()) - SAMSUNG_EPOCH
            await send(HEALTH, user_profile_message(
                request_seq, now_1990, profile["gender"], profile["birth_year"],
                profile["birth_month"], profile["birth_day"],
                profile["height_cm"], profile["weight_kg"]))

        def advance_watermark(payload: bytes) -> None:
            nonlocal watermark
            band_time, _ = trailing_device_info(payload)
            if band_time > watermark:
                watermark = band_time

        async def handle_push(payload: bytes, what: str) -> None:
            nonlocal data_pushes
            band_time, band_sync = trailing_device_info(payload)
            advance_watermark(payload)
            marker = payload[5] if len(payload) > 5 else -1
            # Yalnız cihaz bilgisi (0x05) veya uygulama tercihi (0x95) taşıyan
            # push'lar veri sayılmaz; aksi halde istek yeniden denenmez.
            if marker not in (0x05, 0x95):
                data_pushes += 1
            seq = int.from_bytes(payload[3:5], "little") if len(payload) >= 5 else -1
            print(f"  {what}: {len(payload)} bayt, seq={seq}, ilk kayıt="
                  f"0x{marker:02x}, filigran={watermark}"
                  + (f" (banttaki={band_sync})" if band_sync >= 0 else ""))
            ack = sync_data_ack(payload, watermark)
            if ack is not None:
                await send(HEALTH, ack)
            await send_profile_once()

        if link is None:
            await connect(client)
        try:
            if link is None:
                await client.start_notify(
                    sap.NOTIFY_UUID, lambda _, d: frames.put_nowait(bytes(d)))

            deadline = loop.time() + 20
            while not mtu:
                data = await asyncio.wait_for(frames.get(), deadline - loop.time())
                if sap.is_capability_request(data):
                    mtu = sap.transport_mtu(data)
                    await client.write_gatt_char(
                        sap.WRITE_UUID, sap.capability_response(data), response=True)
            print(f"Bağlantı hazır (MTU {mtu}).")

            # Zamanlanmış istekler: (saniye, servis, mesaj)
            start = loop.time()
            plan = [
                (0.3, sap.OOBE, sap.WATCH_INFO_REQUEST),
                (2.0, HEALTH, bytes([0x34])),                # sağlık yeteneği sorgusu
            ]
            last_rx = 0.0
            while (now := loop.time() - start) < seconds:
                if not client.is_connected:
                    raise ConnectionError("Bileklik bağlantısı aktarım sırasında koptu.")
                # Aktarım bitti: veri geldiyse `idle`, hiç gelmediyse iki kat sessizlik.
                if (requested and not plan
                        and now - last_rx >= (idle if data_pushes else 2 * idle)):
                    break
                if plan and now >= plan[0][0]:
                    _, service, message = plan.pop(0)
                    await send(service, message)
                    if (service == HEALTH and len(message) >= 2
                            and message[0] == 0x03 and message[1] == 0xE0):
                        last_kick = now
                    continue
                # Veri hiç gelmezse isteği birkaç kez yinele.
                if (requested and data_pushes == 0 and last_kick is not None
                        and not plan and retries < 3 and now - last_kick >= 10.0):
                    retries += 1
                    request_seq += 1
                    plan.append((now, HEALTH, request_data_message(request_seq)))
                    continue
                try:
                    data = await asyncio.wait_for(frames.get(), 0.2)
                except TimeoutError:
                    continue
                last_rx = loop.time() - start
                try:
                    result = reassembler.push(data)
                except ValueError as e:
                    print(f"  (çözülemedi: {e})")
                    record("<-", None, data)
                    continue
                if result is None:
                    record("<<", None, data)  # parçalı mesajın ara çerçevesi
                    continue
                service, message = result
                record("<-", service, message)
                count += service == HEALTH
                if on_progress and service == HEALTH:
                    on_progress(count)
                if service != HEALTH or not message:
                    continue
                head = message[0]
                if head == 0x3F:  # büyük sağlık aktarımı parçası
                    ack, assembled = bulk.on_chunk(message)
                    if ack is not None:
                        await send(HEALTH, ack)
                    if assembled is not None:
                        await handle_push(assembled, "büyük aktarım (birleştirildi)")
                    continue
                if head == 0x82 and len(message) >= 5 and message[2] == 0xE0:
                    await handle_push(message, "SYNC_DATA push")
                    continue
                if head == 0x03 and len(message) >= 4 and message[1] == 0xE0:
                    # Bant telefondan veri istiyor: filigranlı yanıt; profil ilk turda.
                    advance_watermark(message)
                    reply = request_data_response(message, watermark)
                    if reply is not None:
                        await send(HEALTH, reply)
                    await send_profile_once()
                    continue
                if head & 0x3F == 0x04 and not head & 0x40:
                    reply = wearable_msg_reply(message)
                    if reply is not None:
                        await send(HEALTH, reply)
                    continue
                if head & 0x3F == 0x20 and head == 0xA0:
                    reply = capability_reply(message)
                    if reply is not None:
                        await send(HEALTH, reply)
                        if not requested:  # veri isteği yeteneklerden sonra
                            requested = True
                            request_seq += 1
                            plan.append((now + 1.0, HEALTH, request_data_message(request_seq)))
                            plan.sort(key=lambda p: p[0])
                    continue
                if head == 0xA2:
                    reply = gm_capability_reply(message)
                    if reply is not None:
                        await send(HEALTH, reply)
                    continue
                if head & 0x3F == 0x20 and not head & 0x40:
                    # 0x20 cihaz bilgisi isteği: sabit yetenek tablosu.
                    await send(HEALTH, DEVICE_INFO_RESPONSE)
                    continue
                if head == 0x01:
                    await send(HEALTH, b"\x41")
                    continue
        finally:
            if link is None:
                await client.disconnect()

    print(f"\n{count} sağlık mesajı alındı. Ham kayıt: {path}")
    return count


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("address", nargs="?", default=DEFAULT_ADDRESS)
    parser.add_argument("--height-cm", type=float, default=None)
    parser.add_argument("--weight-kg", type=float, default=None)
    parser.add_argument("--birth-year", type=int, default=None)
    parser.add_argument("--birth-month", type=int, default=1)
    parser.add_argument("--birth-day", type=int, default=1)
    parser.add_argument("--gender", choices=("male", "female"), default="male")
    args = parser.parse_args()
    profile = None
    if args.height_cm and args.weight_kg and args.birth_year:
        profile = {
            "height_cm": args.height_cm,
            "weight_kg": args.weight_kg,
            "birth_year": args.birth_year,
            "birth_month": args.birth_month,
            "birth_day": args.birth_day,
            "gender": args.gender,
        }
    asyncio.run(run(args.address, args.seconds, profile))
