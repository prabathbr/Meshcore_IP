"""Minimal IPv4/ICMP helpers for same-host NAT and tiny pings."""

from __future__ import annotations

import socket
import struct


def checksum(data: bytes) -> int:
    if len(data) % 2:
        data += b"\x00"
    total = sum(struct.unpack(f"!{len(data) // 2}H", data))
    total = (total >> 16) + (total & 0xFFFF)
    total += total >> 16
    return (~total) & 0xFFFF


def is_ipv4(packet: bytes) -> bool:
    return len(packet) >= 20 and (packet[0] >> 4) == 4


def protocol(packet: bytes) -> int:
    return packet[9] if len(packet) > 9 else -1


def src_dst(packet: bytes) -> tuple[str, str]:
    return socket.inet_ntoa(packet[12:16]), socket.inet_ntoa(packet[16:20])


def ipv4_to_int(ip: str) -> int:
    parts = [int(p) for p in ip.split(".")]
    if len(parts) != 4 or any(p < 0 or p > 255 for p in parts):
        raise ValueError(f"not an IPv4 address: {ip!r}")
    return (parts[0] << 24) | (parts[1] << 16) | (parts[2] << 8) | parts[3]


def int_to_ipv4(n: int) -> str:
    n &= 0xFFFFFFFF
    return f"{(n >> 24) & 255}.{(n >> 16) & 255}.{(n >> 8) & 255}.{n & 255}"


def network_of(ip: str, netmask: str) -> str:
    return int_to_ipv4(ipv4_to_int(ip) & ipv4_to_int(netmask))


def prefix_of(netmask: str) -> int:
    return bin(ipv4_to_int(netmask)).count("1")


def subnet_cidr(ip: str, netmask: str) -> str:
    return f"{network_of(ip, netmask)}/{prefix_of(netmask)}"


def rewrite(packet: bytes, src: str | None = None, dst: str | None = None) -> bytes:
    if not is_ipv4(packet):
        return packet
    ihl = (packet[0] & 0x0F) * 4
    buf = bytearray(packet)
    if src:
        buf[12:16] = socket.inet_aton(src)
    if dst:
        buf[16:20] = socket.inet_aton(dst)
    buf[10:12] = b"\x00\x00"
    buf[10:12] = struct.pack("!H", checksum(bytes(buf[:ihl])))
    proto = buf[9]
    if proto == 1 and len(buf) >= ihl + 8:
        buf[ihl + 2 : ihl + 4] = b"\x00\x00"
        buf[ihl + 2 : ihl + 4] = struct.pack("!H", checksum(bytes(buf[ihl:])))
    return bytes(buf)


def should_forward(packet: bytes) -> bool:
    """Drop chatty IPv6 / discovery; keep ICMP (ping) and IPv4 unicast."""
    if not is_ipv4(packet):
        return False
    proto = protocol(packet)
    dst = packet[16:20]
    if dst[0] >= 224:  # multicast / experimental
        return False
    if dst == b"\xff\xff\xff\xff" or dst[3] == 255:  # limited / subnet broadcast
        return False
    if proto in (17,):  # UDP: drop mDNS/LLMNR/NetBIOS/DHCP/SSDP
        if len(packet) < 28:
            return False
        sport, dport = struct.unpack("!HH", packet[20:24])
        if {sport, dport} & {67, 68, 137, 138, 1900, 5353, 5355}:
            return False
    return True
