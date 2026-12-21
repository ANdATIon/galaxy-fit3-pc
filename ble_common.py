"""Galaxy Fit bilekliğini bulmak için ortak kod."""
import asyncio
import json
from pathlib import Path

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice

NAME_HINT = "galaxy fit"
DEVICE_FILE = Path(__file__).with_name("cihaz_secimi.json")


def saved_address() -> str:
    """Arayüzde seçilen bilekliğin adresi; seçim yoksa boş (ada göre aranır)."""
    try:
        return str(json.loads(DEVICE_FILE.read_text(encoding="utf-8")).get("address", "")).strip()
    except (OSError, ValueError, AttributeError):
        return ""


DEFAULT_ADDRESS = saved_address()


async def find_band(address: str = DEFAULT_ADDRESS, timeout: float = 4.0) -> BLEDevice:
    print(f"{timeout:.0f} sn BLE taraması yapılıyor...")
    found = await BleakScanner.discover(timeout=timeout, return_adv=True)
    for dev, adv in sorted(found.values(), key=lambda x: x[1].rssi, reverse=True):
        print(f"  {dev.address}  RSSI={adv.rssi:4}  {adv.local_name or dev.name or '(isimsiz)'}")

    for dev, adv in found.values():
        if dev.address.upper() == address.upper():
            return dev
    for dev, adv in found.values():
        if NAME_HINT in (adv.local_name or dev.name or "").lower():
            return dev

    if not address:
        raise SystemExit("Bileklik bulunamadı. Yakında olduğundan emin olun ya da arayüzden bir kez seçin.")
    # Windows'a bağlı/eşleşmiş cihaz yayın yapmayabilir; adresle doğrudan bağlan.
    print(f"Bileklik taramada görünmedi, {address} adresine doğrudan bağlanılacak.")
    return BLEDevice(address, "Galaxy Fit (eslesmis)", None)


def make_client(device: BLEDevice) -> BleakClient:
    return BleakClient(device, timeout=30.0, winrt={"use_cached_services": False})


async def connect(client: BleakClient, attempts: int = 3) -> None:
    for i in range(1, attempts + 1):
        try:
            await client.connect()
            return
        except Exception as e:
            print(f"Bağlantı denemesi {i}/{attempts} başarısız: {type(e).__name__}: {e}")
            if i == attempts:
                raise
            await asyncio.sleep(1)
