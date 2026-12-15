"""Bridge one host TUN to one Meshcore radio channel."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from . import ipv4
from .config import Endpoint
from .radio import RadioSession, send_ip_payload, subscribe_ip
from .tun import TunIface

log = logging.getLogger("meshcore_ip")


@dataclass
class Bridge:
    endpoint: Endpoint
    session: RadioSession
    tun: TunIface
    _task: asyncio.Task | None = None
    tx_ok: int = 0
    rx_ok: int = 0
    dropped: int = 0

    def start(self) -> None:
        subscribe_ip(self.session, self._on_mesh)
        self._task = asyncio.create_task(self._tun_reader(), name=f"tun-{self.tun.name}")

    def _on_mesh(self, packet: bytes) -> None:
        if not ipv4.should_forward(packet):
            self.dropped += 1
            return
        src, dst = ipv4.src_dst(packet)
        if dst == self.endpoint.wire_ip and self.endpoint.wire_ip != self.endpoint.local_ip:
            packet = ipv4.rewrite(packet, dst=self.endpoint.local_ip)
            src, dst = ipv4.src_dst(packet)
        if dst != self.endpoint.local_ip:
            self.dropped += 1
            return
        try:
            self.tun.write(packet)
            self.rx_ok += 1
            log.info("%s mesh->tun %s -> %s (%s B)", self.session.label, src, dst, len(packet))
        except Exception as exc:
            log.warning("%s tun write failed: %s", self.session.label, exc)

    async def _tun_reader(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            packet = await loop.run_in_executor(None, self.tun.read)
            if not packet or not ipv4.should_forward(packet):
                self.dropped += 1
                continue
            src, dst = ipv4.src_dst(packet)
            if src == self.endpoint.local_ip and self.endpoint.wire_ip != self.endpoint.local_ip:
                packet = ipv4.rewrite(packet, src=self.endpoint.wire_ip)
            try:
                await send_ip_payload(self.session, packet)
                self.tx_ok += 1
                log.info(
                    "%s tun->#%s %s -> %s (%s B)",
                    self.session.label,
                    self.session.channel_name,
                    src,
                    dst,
                    len(packet),
                )
            except Exception as exc:
                log.warning("%s channel send failed: %s", self.session.label, exc)

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self.tun.close()
