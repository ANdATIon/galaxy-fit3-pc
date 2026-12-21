"""Galaxy Fit3 SAP çerçeveleme ve saat mesajı (yalnızca saat için gereken kısım).

Protokol: https://github.com/GokulArumugam/Fit3Bridge (docs/PROTOCOL.md), GPL-3.0;
o da yuriyurin/Fit3-App (GPL-3.0-only) kaynağından aktarılmış. Bu dosya da GPL-3.0.
"""
from datetime import datetime

SERVICE_UUID = "00001a1a-0000-1000-8000-00805f9b34fb"
NOTIFY_UUID = "797ae4e9-2e58-4fe8-b48d-b5c79599fb9b"
WRITE_UUID = "63e30bad-4206-4596-839f-e47cbf7a4b5d"

OOBE = 1  # SAP servis numarası: kurulum, saat/dil

# Salt okunur "saat bilgisi/yazılım sürümü" isteği.
WATCH_INFO_REQUEST = bytes([0x01, 0x04, 0x02, 0, 0, 0, 0x05, 0, 0x0E])


def crc16(data: bytes) -> bytes:
    """CRC-16/ARC, büyük-endian."""
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc.to_bytes(2, "big")


def is_capability_request(data: bytes) -> bool:
    return len(data) == 105 and data[0] == 104 and data[1] == 0x14


def capability_response(request: bytes) -> bytes:
    return bytes([request[0], 0x15]) + request[2:]


def transport_mtu(request: bytes) -> int:
    return request[0x2C] << 8 | request[0x2D]


def encode_single(service: int, message: bytes, mtu: int) -> bytes:
    body = bytes([0x00, 0x40, service, service]) + message
    if mtu < 256:
        prefix = bytes([len(body), len(body)])
    else:
        length = len(body).to_bytes(2, "big")
        prefix = length + crc16(length)
    frame = prefix + body + crc16(body)
    if len(frame) > mtu:
        raise ValueError("Mesaj tek çerçeveye sığmıyor")
    return frame


def encode_message(service: int, message: bytes, mtu: int) -> list[bytes]:
    """Sığarsa tek çerçeve, sığmazsa en fazla 16 parça."""
    overhead = (2 if mtu < 256 else 4) + 2  # önek + CRC
    if overhead + 4 + len(message) <= mtu:
        return [encode_single(service, message, mtu)]

    def frame(body: bytes) -> bytes:
        if mtu < 256:
            prefix = bytes([len(body), len(body)])
        else:
            length = len(body).to_bytes(2, "big")
            prefix = length + crc16(length)
        return prefix + body + crc16(body)

    offset = mtu - overhead - 4
    frames = [frame(bytes([0x02, 0x00, service, service]) + message[:offset])]
    step = mtu - overhead - 2
    while offset < len(message):
        chunk = message[offset:offset + step]
        offset += step
        kind = 3 if offset >= len(message) else 2
        if len(frames) > 15:
            raise ValueError("Mesaj 16 parçadan uzun")
        frames.append(frame(bytes([kind << 1, len(frames)]) + chunk))
    return frames


class Reassembler:
    """Gelen çerçeveleri doğrular, parçalı mesajları birleştirir."""

    def __init__(self) -> None:
        self._reset()

    def _reset(self) -> None:
        self.service, self.stream, self.next, self.data = None, None, 0, b""

    def push(self, frame: bytes) -> tuple[int, bytes] | None:
        if len(frame) >= 8 and frame[0] == frame[1] and frame[0] + 4 == len(frame):
            body = frame[2:-2]
        elif (len(frame) >= 10 and int.from_bytes(frame[:2], "big") + 6 == len(frame)
              and frame[2:4] == crc16(frame[:2])):
            body = frame[4:-2]
        else:
            raise ValueError("geçersiz çerçeve başlığı")
        if crc16(body) != frame[-2:]:
            raise ValueError("CRC hatalı")
        if body[0] >> 6:
            raise ValueError("desteklenmeyen kontrol çerçevesi")

        kind, seq, stream = body[0] >> 1 & 3, body[1] & 0x0F, body[1] >> 5
        if kind == 0:
            self._reset()
            return body[2], body[4:]
        if kind == 1:
            self.service, self.stream, self.next, self.data = body[2], stream, 1, body[4:]
            return None
        if self.service is None or stream != self.stream or seq != self.next:
            self._reset()
            return None
        self.data += body[2:]
        self.next += 1
        if kind != 3:
            return None
        result = self.service, self.data
        self._reset()
        return result


def time_message(now: datetime, locale_id: int, hour24: bool = True) -> bytes:
    """Saat, saat dilimi, 24 saat ayarı ve bandın dili (hepsi tek mesajda)."""
    offset = int(now.utcoffset().total_seconds())
    epoch = str(int(now.timestamp())).encode("ascii")
    return (
        bytes([0x83, 1]) + locale_id.to_bytes(2, "little")
        + bytes([2, 0, 3, len(epoch)]) + epoch
        + bytes([4, offset < 0]) + abs(offset).to_bytes(2, "little")
        + bytes([5, hour24])
    )
