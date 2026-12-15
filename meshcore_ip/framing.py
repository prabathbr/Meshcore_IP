"""Fragment IP packets into Meshcore channel datagrams and reassemble them.

Channel payload limits (verified, not guessed):

* meshcore_py ``send_channel_data`` rejects payloads longer than **163** bytes
  (hardcoded ``MAX_CHANNEL_DATA_LENGTH`` in messaging.py).
* Firmware radio-side cap is **165** (``MAX_GROUP_DATA_LENGTH`` =
  ``MAX_PACKET_PAYLOAD - CIPHER_BLOCK_SIZE - 3``). Host-frame
  ``MAX_CHANNEL_DATA_LENGTH`` is 167; 166–167 look legal then fail on air.
* Practical LoRa group frames are ~150 bytes before retries get ugly.

We send **100-byte** channel datagrams (4-byte header + up to 96 bytes of IP).
That sits under every published cap and leaves more headroom than 120 on weak links.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

MAGIC = 0xA6
HEADER_LEN = 4
DATAGRAM_SIZE = 100  # total bytes given to send_channel_data
CHUNK = DATAGRAM_SIZE - HEADER_LEN  # 96
ASSEMBLY_TTL_S = 20.0


def fragment(packet: bytes, msg_id: int, datagram_size: int = DATAGRAM_SIZE) -> list[bytes]:
    if not packet:
        return []
    chunk = max(1, datagram_size - HEADER_LEN)
    count = (len(packet) + chunk - 1) // chunk
    if count > 255:
        raise ValueError(f"IP packet {len(packet)} bytes needs {count} fragments (max 255)")
    frames = []
    mid = msg_id & 0xFF
    for idx in range(count):
        part = packet[idx * chunk : (idx + 1) * chunk]
        frames.append(bytes([MAGIC, mid, idx, count]) + part)
    return frames


def parse_frame(datagram: bytes) -> tuple[int, int, int, bytes] | None:
    if len(datagram) < HEADER_LEN + 1 or datagram[0] != MAGIC:
        return None
    msg_id, idx, count = datagram[1], datagram[2], datagram[3]
    if count < 1 or idx >= count:
        return None
    return msg_id, idx, count, datagram[HEADER_LEN:]


@dataclass
class Reassembler:
    ttl_s: float = ASSEMBLY_TTL_S
    _pending: dict[int, tuple[float, int, dict[int, bytes]]] = field(default_factory=dict)

    def push(self, datagram: bytes) -> bytes | None:
        parsed = parse_frame(datagram)
        if parsed is None:
            # Unframed IPv4 (legacy / single-datagram) still accepted.
            if datagram and (datagram[0] >> 4) == 4:
                return datagram
            return None
        msg_id, idx, count, part = parsed
        now = time.monotonic()
        self._expire(now)
        if count == 1:
            return part
        deadline, expected, parts = self._pending.get(msg_id, (now + self.ttl_s, count, {}))
        if expected != count:
            deadline, expected, parts = now + self.ttl_s, count, {}
        parts[idx] = part
        if len(parts) == expected:
            self._pending.pop(msg_id, None)
            return b"".join(parts[i] for i in range(expected))
        self._pending[msg_id] = (deadline, expected, parts)
        return None

    def _expire(self, now: float) -> None:
        dead = [key for key, (deadline, _, _) in self._pending.items() if now > deadline]
        for key in dead:
            self._pending.pop(key, None)
