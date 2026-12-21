"""Bilekliğin tüm GATT servis/karakteristiklerini listeler ve gatt.txt'ye yazar.

Kullanım:  python gatt_dump.py [MAC_ADRESI]
"""
import asyncio
import sys
from pathlib import Path

from ble_common import DEFAULT_ADDRESS, connect, find_band, make_client

OUTPUT = Path(__file__).with_name("gatt.txt")


def fmt(value: bytes) -> str:
    if not value:
        return "(boş)"
    text = bytes(value).rstrip(b"\x00")
    out = value.hex(" ")
    try:
        s = text.decode("utf-8")
        if s and s.isprintable():
            out += f'  "{s}"'
    except UnicodeDecodeError:
        pass
    return out


async def main() -> None:
    address = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_ADDRESS
    device = await find_band(address)
    lines: list[str] = []

    def out(line: str = "") -> None:
        print(line)
        lines.append(line)

    client = make_client(device)
    await connect(client)
    try:
        out(f"Cihaz: {device.name}  [{device.address}]")
        for service in client.services:
            out()
            out(f"SERVİS {service.uuid}  ({service.description})  handle={service.handle}")
            for char in service.characteristics:
                out(f"  KARAKTERİSTİK {char.uuid}  ({char.description})  handle={char.handle}")
                out(f"    özellikler: {', '.join(char.properties)}")
                if "read" in char.properties:
                    try:
                        value = await asyncio.wait_for(client.read_gatt_char(char), 10)
                        out(f"    değer: {fmt(value)}")
                    except Exception as e:
                        out(f"    okunamadı: {type(e).__name__}: {e}")
                for desc in char.descriptors:
                    out(f"    descriptor {desc.uuid}  ({desc.description})")

        cts = client.services.get_service("00001805-0000-1000-8000-00805f9b34fb")
        out()
        out(f"Current Time Service (0x1805): {'VAR' if cts else 'YOK'}")
    finally:
        # Yarıda kesilse bile o ana kadar okunanlar kaydedilsin.
        if lines:
            OUTPUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
            print(f"\nKaydedildi: {OUTPUT}")
        await client.disconnect()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(main())
