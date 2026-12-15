"""Native Linux TUN via /dev/net/tun (no pytuntap)."""

from __future__ import annotations

import fcntl
import os
import struct

IFF_TUN = 0x0001
IFF_NO_PI = 0x1000
TUNSETIFF = 0x400454CA
_IFNAMSIZ = 16


class LinuxTun:
    def __init__(self, name: str, mtu: int = 140) -> None:
        self.mtu = mtu
        self.fd = os.open("/dev/net/tun", os.O_RDWR)
        flags = IFF_TUN | IFF_NO_PI
        request = struct.pack(f"{_IFNAMSIZ}sH", name.encode()[: _IFNAMSIZ - 1], flags)
        try:
            result = fcntl.ioctl(self.fd, TUNSETIFF, request)
        except Exception:
            os.close(self.fd)
            raise
        self.name = result[:_IFNAMSIZ].split(b"\0", 1)[0].decode()
        self._closed = False

    def read(self, size: int | None = None) -> bytes:
        return os.read(self.fd, size or max(self.mtu, 1500))

    def write(self, packet: bytes) -> int:
        return os.write(self.fd, packet)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        os.close(self.fd)
