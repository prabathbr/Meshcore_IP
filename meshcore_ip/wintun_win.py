"""Direct ctypes binding to wintun.dll (not pytuntap, not OpenVPN TAP, not pytap3)."""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import sys
import uuid
from pathlib import Path

if sys.platform != "win32":
    raise ImportError("wintun_win is Windows-only")


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_uuid(cls, value: uuid.UUID) -> "_GUID":
        raw = value.bytes_le
        result = cls()
        ctypes.memmove(ctypes.byref(result), raw, 16)
        return result


def find_wintun_dll() -> str:
    """Prefer an explicit path, then this repo's vendor copy, then Tailscale."""
    candidates: list[str] = []
    env = os.environ.get("MESHCORE_WINTUN_DLL")
    if env:
        candidates.append(env)
    here = Path(__file__).resolve()
    candidates.append(str(here.parent / "wintun.dll"))
    candidates.append(str(here.parents[1] / "vendor" / "wintun.dll"))
    candidates.append(str(Path.cwd() / "vendor" / "wintun.dll"))
    candidates.append(str(Path.cwd() / "wintun.dll"))
    # Optional convenience on machines that already run Tailscale; not required.
    candidates.append(r"C:\Program Files\Tailscale\wintun.dll")
    found = ctypes.util.find_library("wintun") if hasattr(ctypes, "util") else None
    if found:
        candidates.append(found)
    candidates.append("wintun.dll")
    errors = []
    for path in candidates:
        if not path:
            continue
        if path != "wintun.dll" and not os.path.isfile(path):
            continue
        try:
            ctypes.WinDLL(path, use_last_error=True)
            return path
        except OSError as exc:
            errors.append(f"{path}: {exc}")
    raise FileNotFoundError(
        "Could not load wintun.dll. Place a signed copy at vendor/wintun.dll "
        "or set MESHCORE_WINTUN_DLL. Download: https://www.wintun.net/ "
        + "; ".join(errors)
    )


def _remove_ndis_adapter(name: str) -> None:
    """Drop a leftover Wintun NIC so CreateAdapter can reuse the name."""
    import subprocess

    subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            f"Get-NetAdapter -Name '{name}' -ErrorAction SilentlyContinue | "
            "Remove-NetAdapter -Confirm:$false",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )


class WintunDevice:
    ERROR_NO_MORE_ITEMS = 259
    ERROR_BUFFER_OVERFLOW = 111
    WAIT_OBJECT_0 = 0
    INFINITE = 0xFFFFFFFF

    def __init__(self, name: str, mtu: int = 140) -> None:
        self.name = name
        self.mtu = mtu
        self._dll = ctypes.WinDLL(find_wintun_dll(), use_last_error=True)
        self._bind()
        guid = _GUID.from_uuid(uuid.uuid5(uuid.NAMESPACE_DNS, "meshcore-ip:" + name))
        ctypes.set_last_error(0)
        self.adapter = self._open_adapter(name)
        if not self.adapter:
            self.adapter = self._create_adapter(name, "Wintun", ctypes.byref(guid))
        if not self.adapter:
            err = ctypes.get_last_error()
            if err == 183:  # orphaned NDIS adapter after taskkill
                ctypes.set_last_error(0)
                self.adapter = self._open_adapter(name)
            if not self.adapter and err == 183:
                _remove_ndis_adapter(name)
                ctypes.set_last_error(0)
                self.adapter = self._create_adapter(name, "Wintun", ctypes.byref(guid))
            if not self.adapter:
                raise ctypes.WinError(err or ctypes.get_last_error())
        self.session = self._start_session(self.adapter, 0x400000)
        if not self.session:
            error = ctypes.get_last_error()
            self._close_adapter(self.adapter)
            self.adapter = None
            raise ctypes.WinError(error)
        self._wait_event = self._get_read_wait_event(self.session)
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self._kernel32.WaitForSingleObject.restype = ctypes.c_uint32
        self._closed = False

    def _bind(self) -> None:
        pointer = ctypes.c_void_p
        self._create_adapter = self._dll.WintunCreateAdapter
        self._create_adapter.argtypes = [
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.POINTER(_GUID),
        ]
        self._create_adapter.restype = pointer
        self._open_adapter = self._dll.WintunOpenAdapter
        self._open_adapter.argtypes = [ctypes.c_wchar_p]
        self._open_adapter.restype = pointer
        self._start_session = self._dll.WintunStartSession
        self._start_session.argtypes = [pointer, ctypes.c_uint32]
        self._start_session.restype = pointer
        self._end_session = self._dll.WintunEndSession
        self._end_session.argtypes = [pointer]
        self._end_session.restype = None
        self._close_adapter = self._dll.WintunCloseAdapter
        self._close_adapter.argtypes = [pointer]
        self._close_adapter.restype = None
        self._receive_packet = self._dll.WintunReceivePacket
        self._receive_packet.argtypes = [pointer, ctypes.POINTER(ctypes.c_uint32)]
        self._receive_packet.restype = pointer
        self._release_packet = self._dll.WintunReleaseReceivePacket
        self._release_packet.argtypes = [pointer, pointer]
        self._release_packet.restype = None
        self._allocate_packet = self._dll.WintunAllocateSendPacket
        self._allocate_packet.argtypes = [pointer, ctypes.c_uint32]
        self._allocate_packet.restype = pointer
        self._send_packet = self._dll.WintunSendPacket
        self._send_packet.argtypes = [pointer, pointer]
        self._send_packet.restype = None
        self._get_read_wait_event = self._dll.WintunGetReadWaitEvent
        self._get_read_wait_event.argtypes = [pointer]
        self._get_read_wait_event.restype = pointer

    def read(self, size: int | None = None) -> bytes:
        while True:
            packet_size = ctypes.c_uint32()
            packet = self._receive_packet(self.session, ctypes.byref(packet_size))
            if packet:
                try:
                    n = packet_size.value if size is None else min(size, packet_size.value)
                    return ctypes.string_at(packet, n)
                finally:
                    self._release_packet(self.session, packet)
            error = ctypes.get_last_error()
            if error != self.ERROR_NO_MORE_ITEMS:
                raise ctypes.WinError(error)
            result = self._kernel32.WaitForSingleObject(self._wait_event, self.INFINITE)
            if result != self.WAIT_OBJECT_0:
                raise ctypes.WinError(ctypes.get_last_error())

    def write(self, packet: bytes) -> int:
        ptr = self._allocate_packet(self.session, len(packet))
        if not ptr:
            error = ctypes.get_last_error()
            if error == self.ERROR_BUFFER_OVERFLOW:
                return 0
            raise ctypes.WinError(error)
        if packet:
            ctypes.memmove(ptr, packet, len(packet))
        self._send_packet(self.session, ptr)
        return len(packet)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if getattr(self, "session", None):
            self._end_session(self.session)
            self.session = None
        if getattr(self, "adapter", None):
            self._close_adapter(self.adapter)
            self.adapter = None
