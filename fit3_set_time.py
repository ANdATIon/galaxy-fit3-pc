"""Galaxy Fit3 ile el sıkışır ve istenirse Brüksel saatini gönderir.

  python fit3_set_time.py                 # yalnızca el sıkışma + bilgi isteği
  python fit3_set_time.py --lang tr       # ek olarak saati gönderir

--lang: bandın menü dili. Saat mesajı dili de ayarladığı için zorunlu.
Kullanıcı sözleşmesi onayı, sıfırlama veya eşleştirme komutu GÖNDERİLMEZ.
"""
import argparse
import asyncio
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

import fit3_sap as sap
from ble_common import DEFAULT_ADDRESS, connect, find_band, make_client

TZ = ZoneInfo("Europe/Brussels")
LANGUAGES = {"tr": 69, "en": 13, "en-us": 100, "nl": 51, "fr": 20, "de": 11}


async def run(address: str, lang: str | None) -> int:
    device = await find_band(address)
    client = make_client(device)
    frames: asyncio.Queue[bytes] = asyncio.Queue()
    reassembler = sap.Reassembler()

    async def next_frame(timeout: float) -> bytes:
        data = await asyncio.wait_for(frames.get(), timeout)
        print(f"  <- {data.hex()}")
        return data

    async def write(data: bytes) -> None:
        print(f"  -> {data.hex()}")
        await client.write_gatt_char(sap.WRITE_UUID, data, response=True)

    async def request(message: bytes, reply_header: int, mtu: int) -> bytes | None:
        """OOBE isteği gönderir, beklenen yanıt başlığını 15 sn bekler."""
        await write(sap.encode_single(sap.OOBE, message, mtu))
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 15
        while (left := deadline - loop.time()) > 0:
            try:
                data = await next_frame(left)
            except TimeoutError:
                break
            try:
                result = reassembler.push(data)
            except ValueError as e:
                print(f"     (çözülemedi: {e})")
                continue
            if result and result[0] == sap.OOBE and result[1][:1] == bytes([reply_header]):
                return result[1]
        return None

    await connect(client)
    try:
        print(f"Bağlandı. ATT MTU = {client.mtu_size}")
        await client.start_notify(sap.NOTIFY_UUID, lambda _, d: frames.put_nowait(bytes(d)))

        print("Bandın el sıkışma paketi bekleniyor (20 sn)...")
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 20
        capability = None
        while capability is None and (left := deadline - loop.time()) > 0:
            try:
                data = await next_frame(left)
            except TimeoutError:
                break
            if sap.is_capability_request(data):
                capability = data
        if capability is None:
            print("Bileklik el sıkışma paketi göndermedi. Hiçbir şey yazılmadı.")
            return 2

        mtu = sap.transport_mtu(capability)
        if not 15 <= mtu <= 500:
            print(f"Beklenmeyen MTU {mtu}; durduruldu.")
            return 2
        await write(sap.capability_response(capability))
        await asyncio.sleep(0.25)

        info = await request(sap.WATCH_INFO_REQUEST, 0x41, mtu)
        if info is None:
            print("Bilgi isteğine yanıt gelmedi.")
            return 3
        text = "".join(chr(b) if 32 <= b < 127 else "." for b in info)
        print(f"El sıkışma BAŞARILI. Bileklik yanıtı: {text}")

        if lang is None:
            print("Saat gönderilmedi (--lang verilmedi).")
            return 0

        now = datetime.now(TZ)
        reply = await request(sap.time_message(now, LANGUAGES[lang]), 0x43, mtu)
        if reply is None:
            print("Saat mesajı gönderildi ama onay gelmedi; bilekliğin ekranını kontrol edin.")
            return 4
        print(f"Saat gönderildi ve bileklik onayladı: {now:%Y-%m-%d %H:%M:%S %Z}")
        return 0
    finally:
        await client.disconnect()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--lang", choices=LANGUAGES)
    parser.add_argument("address", nargs="?", default=DEFAULT_ADDRESS)
    args = parser.parse_args()
    sys.exit(asyncio.run(run(args.address, args.lang)))
