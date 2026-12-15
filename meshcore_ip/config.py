"""Runtime settings. Test-bed values are defaults, never required."""

from __future__ import annotations

import os
import sys
from configparser import ConfigParser
from dataclasses import dataclass, field, replace
from pathlib import Path


def _env(key: str, default: str) -> str:
    value = os.environ.get(key)
    return default if value is None or value == "" else value


def _env_int(key: str, default: int) -> int:
    value = os.environ.get(key)
    return default if value is None or value == "" else int(value)


def default_port_a() -> str:
    return _env("MESHCORE_IP_A_PORT", "COM19" if sys.platform == "win32" else "/dev/ttyACM0")


def default_port_b() -> str:
    return _env("MESHCORE_IP_B_PORT", "COM20" if sys.platform == "win32" else "/dev/ttyACM1")


# Meshcore channel datagrams: see framing.py for verified 163/165/167 caps.
# We send 100-byte frames (4-byte header + ≤96 IP) for weak-link headroom.
DATA_TYPE_IP = 0xFF01  # testing/dev range 0xFF00–0xFFFE
TEXT_PREFIX = "MCIP1:"
MAX_PAYLOAD = 163  # meshcore_py send_channel_data hard limit
DATAGRAM_SIZE = 100
HEADER_MIN_PAYLOAD = 20
MTU = 288  # 3 * 96-byte chunks; a 60-byte ping still fits in one frame

ADMIN_HELP_WINDOWS = """
Windows blocked WintunCreateAdapter (WinError 5 Access is denied).
Creating a Wintun adapter needs an elevated process. No extra installer
and no reboot: put a signed wintun.dll in vendor/wintun.dll (or set
MESHCORE_WINTUN_DLL), then run the tunnel as Administrator.

Smallest action:
  1. Close any app that still has the radio serial port open.
  2. Copy meshcore_ip.ini.example to meshcore_ip.ini and set port / ip.
  3. Right-click run_up.bat → Run as administrator → Yes on UAC.
     (or Win+X → Terminal (Admin), cd here, then run_up.bat)

Download Wintun from https://www.wintun.net/ (not bundled).
pip install -r requirements.txt  (meshcore / meshcore_py + pyserial)

Then ping any other host on 10.91.0.0/24, for example:

     ping -n 4 -l 32 -S 10.91.0.1 10.91.0.2
""".strip()

ADMIN_HELP_LINUX = """
Opening /dev/net/tun or configuring the interface needs CAP_NET_ADMIN.

Smallest action (pick one):

  sudo .venv/bin/python -m meshcore_ip --channel iptest --no-nat up --port /dev/ttyACM0 --ip 10.91.0.1

  # or, once per interpreter:
  sudo setcap cap_net_admin+eip "$(readlink -f .venv/bin/python)"
  .venv/bin/python -m meshcore_ip --channel iptest --no-nat up --port /dev/ttyACM0 --ip 10.91.0.1

Then ping any other host on 10.91.0.0/24, for example:

  ping -c 4 -s 32 -I 10.91.0.1 10.91.0.2
""".strip()


@dataclass
class Endpoint:
    """One radio + one TUN.

    local_ip is assigned on the host TUN. wire_ip is what we put on the mesh
    so two TUNs on the same host do not hairpin. On two separate machines,
    set wire_ip equal to local_ip (NAT off).
    """

    port: str
    tun_name: str
    local_ip: str
    wire_ip: str
    peer_ip: str = ""
    netmask: str = "255.255.255.0"
    label: str = ""
    prefix: int = 24

    def __post_init__(self) -> None:
        if not self.label:
            self.label = log_label()


def log_label() -> str:
    """Windows hostname for logs only. Never written to the Meshcore device."""
    import socket

    return socket.gethostname()


def clamp_payload(n: int) -> int:
    return max(HEADER_MIN_PAYLOAD, min(int(n), MAX_PAYLOAD))


def mtu_for_payload(n: int) -> int:
    return 3 * (clamp_payload(n) - 4)


def default_up_endpoint() -> Endpoint:
    """One radio + TUN on 10.91.0.0/24. Overridden by meshcore_ip.ini."""
    ip = _env("MESHCORE_IP_UP_IP", "10.91.0.1")
    return Endpoint(
        port=_env("MESHCORE_IP_UP_PORT", "COM1" if sys.platform == "win32" else "/dev/ttyACM0"),
        tun_name=_env("MESHCORE_IP_UP_TUN", "mcip0"),
        local_ip=ip,
        wire_ip=ip,
        netmask=_env("MESHCORE_IP_UP_NETMASK", "255.255.255.0"),
        label=log_label(),
    )


@dataclass
class Settings:
    channel: str = field(default_factory=lambda: _env("MESHCORE_IP_CHANNEL", "iptest"))
    baud: int = field(default_factory=lambda: _env_int("MESHCORE_IP_BAUD", 115200))
    data_type: int = DATA_TYPE_IP
    mtu: int = MTU
    datagram_size: int = DATAGRAM_SIZE
    same_host_nat: bool = True
    config_path: str | None = None
    up: Endpoint = field(default_factory=default_up_endpoint)
    a: Endpoint = field(
        default_factory=lambda: Endpoint(
            port=default_port_a(),
            tun_name=_env("MESHCORE_IP_A_TUN", "mcip0"),
            local_ip=_env("MESHCORE_IP_A_IP", "10.24.0.1"),
            wire_ip=_env("MESHCORE_IP_A_WIRE", "10.24.0.2"),
            peer_ip=_env("MESHCORE_IP_A_PEER", "10.91.0.2"),
            label=_env("MESHCORE_IP_A_LABEL", "radio-a"),
        )
    )
    b: Endpoint = field(
        default_factory=lambda: Endpoint(
            port=default_port_b(),
            tun_name=_env("MESHCORE_IP_B_TUN", "mcip1"),
            local_ip=_env("MESHCORE_IP_B_IP", "10.91.0.1"),
            wire_ip=_env("MESHCORE_IP_B_WIRE", "10.91.0.2"),
            peer_ip=_env("MESHCORE_IP_B_PEER", "10.24.0.2"),
            label=_env("MESHCORE_IP_B_LABEL", "radio-b"),
        )
    )

    def with_nat(self, enabled: bool) -> "Settings":
        if enabled:
            return self
        a = replace(self.a, wire_ip=self.a.local_ip, peer_ip=self.b.local_ip)
        b = replace(self.b, wire_ip=self.b.local_ip, peer_ip=self.a.local_ip)
        return replace(self, same_host_nat=False, a=a, b=b)


def find_config_path(explicit: str | None = None) -> Path | None:
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get("MESHCORE_IP_CONFIG")
    if env:
        candidates.append(Path(env).expanduser())
    candidates.append(Path.cwd() / "meshcore_ip.ini")
    here = Path(__file__).resolve()
    candidates.append(here.parents[1] / "meshcore_ip.ini")
    candidates.append(here.parent / "meshcore_ip.ini")
    seen: set[Path] = set()
    for path in candidates:
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path
        if resolved in seen:
            continue
        seen.add(resolved)
        if path.is_file():
            return path
    return None


def load_ini(path: Path) -> dict[str, str]:
    parser = ConfigParser(inline_comment_prefixes=("#", ";"))
    parser.read(path, encoding="utf-8")
    if parser.has_section("endpoint"):
        section = parser["endpoint"]
    elif parser.sections():
        section = parser[parser.sections()[0]]
    else:
        return {}
    return {key: value.strip() for key, value in section.items() if value.strip()}


def apply_ini(settings: Settings, values: dict[str, str]) -> Settings:
    channel = values.get("channel", settings.channel)
    baud = int(values["baud"]) if values.get("baud") else settings.baud
    payload = clamp_payload(int(values["payload"])) if values.get("payload") else settings.datagram_size
    up = settings.up
    port = values.get("port", up.port)
    ip = values.get("ip", values.get("local_ip", up.local_ip))
    tun = values.get("tun", up.tun_name)
    netmask = values.get("netmask", up.netmask)
    up = replace(
        up,
        port=port,
        tun_name=tun,
        local_ip=ip,
        wire_ip=ip,
        peer_ip="",
        netmask=netmask,
        label=log_label(),
    )
    return replace(
        settings,
        channel=channel,
        baud=baud,
        datagram_size=payload,
        mtu=mtu_for_payload(payload),
        same_host_nat=False,
        up=up,
    )


def admin_help() -> str:
    return ADMIN_HELP_WINDOWS if sys.platform == "win32" else ADMIN_HELP_LINUX
