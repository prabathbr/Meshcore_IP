"""CLI for IP-over-Meshcore. Ports, channel, and IPs are flags/env, not constants."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from dataclasses import replace

from .config import (
    Endpoint,
    Settings,
    apply_ini,
    find_config_path,
    load_ini,
    log_label,
)
from .bridge import Bridge
from .radio import close_radio, connect_serial, ensure_channel, list_channels, open_radio
from .ipv4 import subnet_cidr
from .tun import AdminRequired, add_host_route, create_tun, ensure_subnet_route

log = logging.getLogger("meshcore_ip")


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="meshcore_ip",
        description="IP tunnel over a Meshcore channel (meshcore_py). "
        "Serial is only the companion control path.",
    )
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument(
        "--config",
        help="Path to meshcore_ip.ini (port/channel/ip/payload). Default: meshcore_ip.ini next to this folder.",
    )
    p.add_argument("--channel", help="Meshcore channel name without requiring '#'. Default: iptest")
    p.add_argument("--baud", type=int)
    p.add_argument(
        "--payload",
        type=int,
        help="Channel datagram size in bytes (ini payload; default 100, max 163).",
    )
    p.add_argument(
        "--no-nat",
        action="store_true",
        help="Two machines: use local IPs on the mesh (no same-host .1/.2 NAT).",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    dual = sub.add_parser("dual", help="Two radios + two TUNs on this host (test bed).")
    dual.add_argument("--a-port")
    dual.add_argument("--b-port")
    dual.add_argument("--a-ip")
    dual.add_argument("--b-ip")
    dual.add_argument("--a-wire")
    dual.add_argument("--b-wire")
    dual.add_argument("--a-tun")
    dual.add_argument("--b-tun")
    dual.add_argument("--a-label")
    dual.add_argument("--b-label")

    up = sub.add_parser("up", help="One radio + one TUN on 10.91.0.0/24 (shared #iptest LAN).")
    up.add_argument("--port", help="Override [endpoint] port in meshcore_ip.ini")
    up.add_argument("--ip", help="Override [endpoint] ip (this host only)")
    up.add_argument("--tun", help="Override [endpoint] tun (default mcip0)")
    up.add_argument("--label", help="Log label only (default: this PC hostname). Not written to the radio.")
    up.add_argument("--netmask", help="Override [endpoint] netmask")

    check = sub.add_parser("check", help="Connect radio(s), list channels, no TUN.")
    check.add_argument("--port", action="append", dest="ports", help="Repeat for each radio.")

    chan = sub.add_parser(
        "channel",
        help="Create the named Meshcore channel on a USB companion if it is missing.",
    )
    chan.add_argument("--port", help="USB companion port; default is [endpoint] port in the ini")
    chan.add_argument("--label", help="Log label only (default: this PC hostname). Not written to the radio.")

    show = sub.add_parser("show-config", help="Print the loaded meshcore_ip.ini values and exit.")
    return p


def _settings_from_args(args: argparse.Namespace) -> Settings:
    s = Settings()
    cfg = find_config_path(getattr(args, "config", None))
    if cfg is not None:
        s = apply_ini(s, load_ini(cfg))
        s = replace(s, config_path=str(cfg))
    if args.channel:
        s = replace(s, channel=args.channel)
    if args.baud:
        s = replace(s, baud=args.baud)
    if getattr(args, "payload", None):
        from .config import clamp_payload, mtu_for_payload

        payload = clamp_payload(args.payload)
        s = replace(s, datagram_size=payload, mtu=mtu_for_payload(payload))
    if getattr(args, "no_nat", False):
        s = s.with_nat(False)
    if args.cmd == "dual":
        a = s.a
        b = s.b
        if args.a_port:
            a = replace(a, port=args.a_port)
        if args.b_port:
            b = replace(b, port=args.b_port)
        if args.a_ip:
            a = replace(a, local_ip=args.a_ip)
        if args.b_ip:
            b = replace(b, local_ip=args.b_ip)
        if args.a_wire:
            a = replace(a, wire_ip=args.a_wire)
        if args.b_wire:
            b = replace(b, wire_ip=args.b_wire)
        if args.a_tun:
            a = replace(a, tun_name=args.a_tun)
        if args.b_tun:
            b = replace(b, tun_name=args.b_tun)
        if args.a_label:
            a = replace(a, label=args.a_label)
        if args.b_label:
            b = replace(b, label=args.b_label)
        if not args.a_wire and args.a_ip and s.same_host_nat:
            a = replace(a, wire_ip=_sibling_ip(args.a_ip))
        if not args.b_wire and args.b_ip and s.same_host_nat:
            b = replace(b, wire_ip=_sibling_ip(args.b_ip))
        if s.same_host_nat:
            a = replace(a, peer_ip=b.wire_ip)
            b = replace(b, peer_ip=a.wire_ip)
        else:
            a = replace(a, peer_ip=b.local_ip)
            b = replace(b, peer_ip=a.local_ip)
        s = replace(s, a=a, b=b)
    return s


def _sibling_ip(ip: str) -> str:
    parts = ip.split(".")
    parts[-1] = str(int(parts[-1]) + 1)
    return ".".join(parts)


async def _run_dual(settings: Settings) -> int:
    bridges: list[Bridge] = []
    sessions = []
    try:
        for ep in (settings.a, settings.b):
            session = await open_radio(
                ep.port,
                ep.label,
                settings.channel,
                baud=settings.baud,
                datagram_size=settings.datagram_size,
            )
            sessions.append(session)
            tun = create_tun(ep.tun_name, ep.local_ip, ep.netmask, settings.mtu)
            add_host_route(ep.peer_ip, tun.name)
            bridge = Bridge(endpoint=ep, session=session, tun=tun)
            bridge.start()
            bridges.append(bridge)
            log.info(
                "up %s tun=%s local=%s wire=%s peer=%s channel=%s idx=%s",
                ep.label,
                tun.name,
                ep.local_ip,
                ep.wire_ip,
                ep.peer_ip,
                session.channel_name,
                session.channel_idx,
            )
        print(
            f"ping {settings.a.local_ip} -> {settings.a.peer_ip} "
            f"(and {settings.b.local_ip} -> {settings.b.peer_ip})",
            flush=True,
        )
        while True:
            await asyncio.sleep(3600)
    except AdminRequired as exc:
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        for bridge in bridges:
            await bridge.stop()
        for session in sessions:
            await close_radio(session)
    return 0


def _up_endpoint(args: argparse.Namespace, settings: Settings) -> Endpoint:
    ep = settings.up
    if args.port:
        ep = replace(ep, port=args.port)
    if args.ip:
        ep = replace(ep, local_ip=args.ip, wire_ip=args.ip)
    if args.tun:
        ep = replace(ep, tun_name=args.tun)
    ep = replace(ep, label=args.label or log_label())
    if args.netmask:
        ep = replace(ep, netmask=args.netmask)
    missing = [name for name, value in (("port", ep.port), ("ip", ep.local_ip)) if not value]
    if missing:
        raise SystemExit(
            "Missing "
            + ", ".join(missing)
            + ". Edit meshcore_ip.ini [endpoint] or pass --port --ip."
        )
    return ep


async def _run_up(args: argparse.Namespace, settings: Settings) -> int:
    ep = _up_endpoint(args, settings)
    if settings.config_path:
        log.info("config %s", settings.config_path)
    session = None
    tun = None
    try:
        session = await open_radio(
            ep.port,
            ep.label,
            settings.channel,
            baud=settings.baud,
            datagram_size=settings.datagram_size,
        )
        tun = create_tun(ep.tun_name, ep.local_ip, ep.netmask, settings.mtu)
        ensure_subnet_route(ep.local_ip, ep.netmask, tun.name)
        subnet = subnet_cidr(ep.local_ip, ep.netmask)
        bridge = Bridge(endpoint=ep, session=session, tun=tun)
        bridge.start()
        log.info(
            "up host=%s node=%s tun=%s ip=%s subnet=%s channel=%s idx=%s payload=%s (no NAT)",
            ep.label,
            session.self_name,
            tun.name,
            ep.local_ip,
            subnet,
            session.channel_name,
            session.channel_idx,
            settings.datagram_size,
        )
        print(
            f"{tun.name} {ep.local_ip} on {subnet}  "
            f"(Windows: ping -n 4 -l 32 -S {ep.local_ip} <other-host-on-{subnet}>  |  "
            f"Linux: ping -c 4 -s 32 -I {ep.local_ip} <other-host>)",
            flush=True,
        )
        while True:
            await asyncio.sleep(3600)
    except AdminRequired as exc:
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        if tun:
            tun.close()
        await close_radio(session)
    return 0


async def _run_show_config(settings: Settings) -> int:
    ep = settings.up
    print(f"config={settings.config_path or '(no meshcore_ip.ini found)'}")
    print(f"channel={settings.channel}")
    print(f"baud={settings.baud}")
    print(f"port={ep.port}")
    print(f"ip={ep.local_ip}")
    print(f"subnet={subnet_cidr(ep.local_ip, ep.netmask)}")
    print(f"tun={ep.tun_name}")
    print(f"host={log_label()}")
    print(f"payload={settings.datagram_size}")
    print("nat=off (whole subnet on this TUN; ping any other 10.91.0.x)")
    return 0


async def _run_channel(args: argparse.Namespace, settings: Settings) -> int:
    import json

    port = args.port or settings.up.port
    label = args.label or settings.up.label
    mc = await connect_serial(port, label, baud=settings.baud)
    try:
        before = await list_channels(mc)
        info = mc.self_info or {}
        created = await ensure_channel(mc, settings.channel)
        after = await list_channels(mc)
        print(
            json.dumps(
                {
                    "port": port,
                    "node": info.get("name"),
                    "public_key": info.get("public_key"),
                    "freq": info.get("radio_freq"),
                    "channel": created,
                    "channels_before": before,
                    "channels_after": after,
                },
                indent=2,
            )
        )
    finally:
        await mc.disconnect()
    return 0


async def _run_check(args: argparse.Namespace, settings: Settings) -> int:
    ports = args.ports or ([settings.up.port] if settings.config_path else [settings.a.port, settings.b.port])
    for i, port in enumerate(ports):
        label = f"radio-{i}"
        session = await open_radio(port, label, settings.channel, baud=settings.baud)
        try:
            print(
                f"{label} port={port} node={session.self_name} "
                f"channel=#{session.channel_name} idx={session.channel_idx}"
            )
        finally:
            await close_radio(session)
    return 0


async def _async_main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    settings = _settings_from_args(args)
    if args.cmd == "dual":
        return await _run_dual(settings)
    if args.cmd == "up":
        return await _run_up(args, settings)
    if args.cmd == "check":
        return await _run_check(args, settings)
    if args.cmd == "channel":
        return await _run_channel(args, settings)
    if args.cmd == "show-config":
        return await _run_show_config(settings)
    return 1


def main(argv: list[str] | None = None) -> int:
    try:
        return asyncio.run(_async_main(argv))
    except KeyboardInterrupt:
        return 0
    except AdminRequired as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
