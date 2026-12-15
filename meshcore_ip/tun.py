"""OS TUN facade: Wintun on Windows, /dev/net/tun on Linux."""

from __future__ import annotations

import logging
import platform
import shutil
import subprocess
from dataclasses import dataclass
from typing import Any

from .config import admin_help
from .ipv4 import network_of, prefix_of, subnet_cidr

log = logging.getLogger("meshcore_ip")


class AdminRequired(RuntimeError):
    def __init__(self, cause: BaseException | None = None):
        super().__init__(admin_help())
        self.cause = cause


def _is_access_denied(exc: BaseException) -> bool:
    text = str(exc).lower()
    errno = getattr(exc, "errno", None)
    return (
        isinstance(exc, PermissionError)
        or errno in (1, 13)
        or "access is denied" in text
        or "winerror 5" in text
        or "operation not permitted" in text
        or "permission denied" in text
    )


def _run(args: list[str]) -> None:
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise OSError(detail or " ".join(args))


@dataclass
class TunIface:
    name: str
    local_ip: str
    netmask: str
    device: Any

    def read(self, size: int | None = None) -> bytes:
        return self.device.read(size)

    def write(self, packet: bytes) -> int:
        return self.device.write(packet)

    def close(self) -> None:
        try:
            self.device.close()
        except Exception:
            pass


def create_tun(name: str, ip: str, netmask: str, mtu: int) -> TunIface:
    system = platform.system()
    try:
        if system == "Windows":
            from .wintun_win import WintunDevice

            device = WintunDevice(name=name, mtu=mtu)
            _configure_windows(device.name, ip, netmask, mtu)
        elif system == "Linux":
            from .tun_linux import LinuxTun

            device = LinuxTun(name=name, mtu=mtu)
            _configure_linux(device.name, ip, netmask, mtu)
        else:
            raise RuntimeError(
                f"{system} is not supported. Use Windows (Wintun) or Linux (native TUN)."
            )
    except Exception as exc:
        if _is_access_denied(exc):
            raise AdminRequired(exc) from exc
        raise
    return TunIface(name=device.name, local_ip=ip, netmask=netmask, device=device)


def _configure_windows(name: str, ip: str, netmask: str, mtu: int) -> None:
    try:
        _run(["netsh", "interface", "set", "interface", f"name={name}", "admin=enabled"])
        _run(
            [
                "netsh",
                "interface",
                "ipv4",
                "set",
                "address",
                f"name={name}",
                "source=static",
                f"address={ip}",
                f"mask={netmask}",
            ]
        )
        _run(
            [
                "netsh",
                "interface",
                "ipv4",
                "set",
                "subinterface",
                name,
                f"mtu={mtu}",
                "store=active",
            ]
        )
        _allow_icmp_windows(name, ip)
    except OSError as exc:
        if _is_access_denied(exc):
            raise AdminRequired(exc) from exc
        raise


def _allow_icmp_windows(name: str, ip: str) -> None:
    """Inbound Echo Request on the Wintun NIC. Ignore add-if-exists."""
    rule = "meshcore-ip-icmpv4-in"
    subprocess.run(
        [
            "netsh",
            "advfirewall",
            "firewall",
            "delete",
            "rule",
            f"name={rule}",
        ],
        capture_output=True,
        text=True,
    )
    result = subprocess.run(
        [
            "netsh",
            "advfirewall",
            "firewall",
            "add",
            "rule",
            f"name={rule}",
            "dir=in",
            "action=allow",
            "protocol=icmpv4:8,any",
            "profile=any",
            f"localip={ip}",
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        log.warning("ICMP firewall rule failed: %s", (result.stderr or result.stdout).strip())
    else:
        log.info("allowed inbound ICMPv4 echo on %s (%s)", name, ip)
    subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            f"Set-NetConnectionProfile -InterfaceAlias '{name}' -NetworkCategory Private -ErrorAction SilentlyContinue; "
            "Get-NetFirewallRule -ErrorAction SilentlyContinue | "
            "Where-Object { $_.DisplayName -like '*Echo Request - ICMPv4-In*' } | "
            "Enable-NetFirewallRule",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )


def _configure_linux(name: str, ip: str, netmask: str, mtu: int) -> None:
    prefix = _netmask_to_prefix(netmask)
    try:
        if shutil.which("ip"):
            _run(["ip", "addr", "flush", "dev", name])
            _run(["ip", "addr", "add", f"{ip}/{prefix}", "dev", name])
            _run(["ip", "link", "set", "dev", name, "up", "mtu", str(mtu)])
        else:
            _run(["ifconfig", name, ip, "netmask", netmask, "mtu", str(mtu), "up"])
    except OSError as exc:
        if _is_access_denied(exc):
            raise AdminRequired(exc) from exc
        raise


def add_host_route(dest_ip: str, interface_name: str) -> None:
    """Same-host dual NAT only: pin one /32 to this TUN."""
    system = platform.system()
    try:
        if system == "Windows":
            idx = _windows_if_index(interface_name)
            subprocess.run(
                ["route", "delete", dest_ip],
                capture_output=True,
                text=True,
            )
            result = subprocess.run(
                [
                    "route",
                    "add",
                    dest_ip,
                    "mask",
                    "255.255.255.255",
                    "0.0.0.0",
                    "metric",
                    "1",
                    "if",
                    str(idx),
                ],
                capture_output=True,
                text=True,
            )
            if result.returncode != 0:
                log.warning("route add %s failed: %s", dest_ip, result.stderr or result.stdout)
            else:
                log.info("host route %s/32 via %s ifIndex=%s", dest_ip, interface_name, idx)
        else:
            if shutil.which("ip"):
                _run(["ip", "route", "replace", f"{dest_ip}/32", "dev", interface_name])
            else:
                _run(["route", "add", "-host", dest_ip, "dev", interface_name])
    except OSError as exc:
        log.warning("route add %s failed: %s", dest_ip, exc)


def ensure_subnet_route(ip: str, netmask: str, interface_name: str) -> None:
    """On-link 10.91.0.0/24 (or whatever netmask) via this TUN. No per-peer /32."""
    network = network_of(ip, netmask)
    cidr = subnet_cidr(ip, netmask)
    system = platform.system()
    try:
        if system == "Windows":
            idx = _windows_if_index(interface_name)
            result = subprocess.run(
                [
                    "route",
                    "add",
                    network,
                    "mask",
                    netmask,
                    "0.0.0.0",
                    "metric",
                    "1",
                    "if",
                    str(idx),
                ],
                capture_output=True,
                text=True,
            )
            detail = (result.stderr or result.stdout or "").strip()
            if result.returncode != 0:
                if "already exists" in detail.lower() or "object already exists" in detail.lower():
                    log.info("subnet route %s already on %s ifIndex=%s", cidr, interface_name, idx)
                else:
                    log.warning("route add %s failed: %s", cidr, detail)
            else:
                log.info("subnet route %s via %s ifIndex=%s metric=1", cidr, interface_name, idx)
        else:
            prefix = prefix_of(netmask)
            if shutil.which("ip"):
                _run(["ip", "route", "replace", f"{network}/{prefix}", "dev", interface_name])
                log.info("subnet route %s via %s", cidr, interface_name)
            else:
                _run(["route", "add", "-net", network, "netmask", netmask, "dev", interface_name])
    except OSError as exc:
        log.warning("route add %s failed: %s", cidr, exc)


def _windows_if_index(name: str) -> int:
    result = subprocess.run(
        ["netsh", "interface", "ipv4", "show", "interfaces"],
        capture_output=True,
        text=True,
        check=True,
    )
    for line in result.stdout.splitlines():
        if name.lower() in line.lower():
            for part in line.split():
                if part.isdigit():
                    return int(part)
    raise RuntimeError(f"could not find interface index for {name!r}")


def _netmask_to_prefix(netmask: str) -> int:
    parts = [int(p) for p in netmask.split(".")]
    bits = "".join(f"{p:08b}" for p in parts)
    return bits.count("1")
