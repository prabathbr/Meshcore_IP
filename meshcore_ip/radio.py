"""Companion serial control path; IP rides Meshcore channel messages."""

from __future__ import annotations

import asyncio
import base64
import logging
from dataclasses import dataclass
from typing import Callable, Optional

from meshcore import EventType, MeshCore
from meshcore.serial_cx import SerialConnection

from .config import DATA_TYPE_IP, TEXT_PREFIX
from .framing import DATAGRAM_SIZE, Reassembler, fragment

log = logging.getLogger("meshcore_ip")


@dataclass
class RadioSession:
    mc: MeshCore
    port: str
    label: str
    channel_idx: int
    channel_name: str
    self_name: str
    data_type: int = DATA_TYPE_IP
    datagram_size: int = DATAGRAM_SIZE
    binary_ok: bool = True
    _msg_id: int = 0
    _reasm: Reassembler = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self._reasm is None:
            self._reasm = Reassembler()


def _matches(channel_name: str, wanted: str) -> bool:
    def clean(value: str) -> str:
        return (value or "").strip().lstrip("#").lower()

    return clean(channel_name) == clean(wanted)


async def connect_serial(
    port: str,
    label: str,
    baud: int = 115200,
    boot_wait: float = 6.0,
    appstart_timeout: float = 8.0,
) -> MeshCore:
    """Open the companion UART, wait out USB reset, then appstart.

    MeshCore.create_serial() uses a 2s appstart timeout, which is often too
    short after an ESP32 USB reset.
    """
    last_error = "no attempt"
    for dtr, rts in ((False, False), (True, False), (False, True)):
        log.info("Connecting %s %s dtr=%s rts=%s", label, port, dtr, rts)
        connection = SerialConnection(port, baud, cx_dly=0.2, dtr=dtr, rts=rts)
        mc = MeshCore(connection, debug=False, default_timeout=10)
        await mc.dispatcher.start()
        try:
            result = await mc.connection_manager.connect()
            if result is None:
                await mc.disconnect()
                last_error = "serial open failed"
                continue
            log.info(
                "%s port open; waiting %.0fs for firmware then appstart (timeout %.0fs)",
                label,
                boot_wait,
                appstart_timeout,
            )
            await asyncio.sleep(boot_wait)
            log.info("%s sending companion appstart", label)
            res = await mc.commands.send_appstart(timeout=appstart_timeout)
            if res is None or res.type == EventType.ERROR:
                last_error = f"appstart {getattr(res, 'payload', None)}"
                await mc.disconnect()
                await asyncio.sleep(1)
                continue
            log.info(
                "Connected %s as %s",
                label,
                (mc.self_info or {}).get("name") or (res.payload or {}).get("name"),
            )
            return mc
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            try:
                await mc.disconnect()
            except Exception:
                pass
            await asyncio.sleep(1)
    raise RuntimeError(
        f"{label} ({port}) did not answer Meshcore companion appstart "
        f"({last_error}). USB serial is only the companion control path. "
        f"Close MeshCore.exe if it has this COM port. Baud is 115200. "
        f"If the port opens but appstart times out, the image is almost "
        f"certainly companion_radio_ble (USB is a boot log, not the framed "
        f"protocol). Flash companion_radio_usb or companion_radio_usb_ble "
        f"for this board, unplug/replug, then retry."
    )


def _wanted_secret(hashed_name: str) -> bytes:
    from hashlib import sha256

    return sha256(hashed_name.encode("utf-8")).digest()[:16]


async def list_channels(mc: MeshCore) -> list[dict]:
    found = []
    for idx in range(16):
        result = await mc.commands.get_channel(idx)
        if result.type == EventType.ERROR:
            break
        payload = result.payload or {}
        secret = payload.get("channel_secret") or b""
        found.append(
            {
                "idx": idx,
                "name": payload.get("channel_name", ""),
                "secret_hex": secret.hex() if isinstance(secret, (bytes, bytearray)) else "",
            }
        )
    return found


def _channel_name_for_secret(wanted: str) -> str:
    """App-style names include '#'; that hash must match on every radio."""
    name = (wanted or "iptest").strip()
    if not name.startswith("#"):
        name = "#" + name
    return name


async def ensure_channel(mc: MeshCore, wanted: str, force: bool = False) -> dict:
    """Create or realign the named channel. Secret is SHA-256('#name')[:16] (MeshCore app)."""
    from meshcore import EventType

    wanted_hash = _channel_name_for_secret(wanted)
    want_secret = _wanted_secret(wanted_hash)
    channels = await list_channels(mc)
    existing = [c for c in channels if _matches(c.get("name", ""), wanted)]
    if existing:
        slot = existing[-1]
        if (
            not force
            and slot.get("secret_hex") == want_secret.hex()
            and (slot.get("name") or "") == wanted_hash
        ):
            return slot
        idx = int(slot["idx"])
        log.info(
            "Realigning channel idx=%s name=%r secret=%s -> %s (%s)",
            idx,
            slot.get("name"),
            (slot.get("secret_hex") or "")[:8],
            want_secret.hex()[:8],
            wanted_hash,
        )
    else:
        empty = next((c for c in channels if not (c.get("name") or "").strip()), None)
        if empty is not None:
            idx = int(empty["idx"])
        elif channels:
            idx = int(channels[-1]["idx"]) + 1
        else:
            idx = 0
        if idx > 15:
            raise RuntimeError("no free channel slot (0-15)")
        log.info("Creating channel %r at idx=%s", wanted_hash, idx)
    # meshcore_py hashes the name string it is given. Pass "#iptest" so the
    # secret is SHA-256("#iptest")[:16] (afc02715…), matching the MeshCore app.
    result = await mc.commands.set_channel(idx, wanted_hash, want_secret)
    if result.type == EventType.ERROR:
        raise RuntimeError(f"set_channel({idx}, {wanted_hash}) failed: {result.payload}")
    got = (verify := await mc.commands.get_channel(idx)).payload or {}
    secret = got.get("channel_secret") or b""
    if secret != want_secret:
        raise RuntimeError(
            f"channel secret on idx={idx} is {secret.hex()[:8]}… "
            f"wanted {want_secret.hex()[:8]}… (SHA-256({wanted_hash!r})[:16])"
        )
    return {
        "idx": idx,
        "name": got.get("channel_name", wanted_hash),
        "secret_hex": secret.hex() if isinstance(secret, (bytes, bytearray)) else "",
    }


def pick_channel(channels: list[dict], wanted: str) -> dict:
    named = [c for c in channels if _matches(c.get("name", ""), wanted)]
    if named:
        return named[-1]
    if not channels:
        raise RuntimeError("device reported no channels")
    log.warning(
        "channel %r not found; using last slot idx=%s name=%r",
        wanted,
        channels[-1]["idx"],
        channels[-1]["name"],
    )
    return channels[-1]


async def open_radio(
    port: str,
    label: str,
    channel: str,
    baud: int = 115200,
    data_type: int = DATA_TYPE_IP,
    datagram_size: int = DATAGRAM_SIZE,
) -> RadioSession:
    mc = await connect_serial(port, label, baud=baud)
    chosen = await ensure_channel(mc, channel)
    log.info("%s using channel idx=%s name=%r", label, chosen["idx"], chosen["name"])
    await mc.start_auto_message_fetching()
    self_name = (mc.self_info or {}).get("name") or "radio"
    return RadioSession(
        mc=mc,
        port=port,
        label=label,
        channel_idx=int(chosen["idx"]),
        channel_name=str(chosen["name"] or channel),
        self_name=str(self_name),
        data_type=data_type,
        datagram_size=datagram_size,
    )


async def _send_frame(session: RadioSession, frame: bytes) -> None:
    if session.binary_ok and hasattr(session.mc.commands, "send_channel_data"):
        result = await session.mc.commands.send_channel_data(
            session.channel_idx, session.data_type, frame
        )
        if result.type != EventType.ERROR:
            return
        log.warning(
            "%s send_channel_data failed (%s); falling back to text channel messages",
            session.label,
            result.payload,
        )
        session.binary_ok = False
    text = TEXT_PREFIX + base64.b64encode(frame).decode("ascii")
    if len(text.encode("utf-8")) > 150:
        log.error("%s text fallback frame too large (%s chars)", session.label, len(text))
        return
    result = await session.mc.commands.send_chan_msg(session.channel_idx, text)
    if result.type == EventType.ERROR:
        log.error("%s send_chan_msg failed: %s", session.label, result.payload)


async def send_ip_payload(session: RadioSession, packet: bytes) -> None:
    session._msg_id = (session._msg_id + 1) & 0xFF
    frames = fragment(packet, session._msg_id, session.datagram_size)
    for frame in frames:
        if len(frame) > session.datagram_size:
            log.error("%s frame %s > %s", session.label, len(frame), session.datagram_size)
            return
        await _send_frame(session, frame)


def subscribe_ip(session: RadioSession, on_packet: Callable[[bytes], None]):
    async def on_data(event):
        payload = event.payload or {}
        if int(payload.get("channel_idx", -1)) != session.channel_idx:
            return
        if int(payload.get("data_type", -1)) != session.data_type:
            return
        raw_hex = payload.get("payload") or ""
        try:
            frame = bytes.fromhex(raw_hex)
        except ValueError:
            return
        packet = session._reasm.push(frame)
        if packet:
            on_packet(packet)

    async def on_text(event):
        payload = event.payload or {}
        if int(payload.get("channel_idx", -1)) != session.channel_idx:
            return
        text = payload.get("text") or ""
        if not text.startswith(TEXT_PREFIX):
            return
        try:
            frame = base64.b64decode(text[len(TEXT_PREFIX) :])
        except Exception:
            return
        packet = session._reasm.push(frame)
        if packet:
            on_packet(packet)

    session.mc.subscribe(EventType.CHANNEL_DATA_RECV, on_data)
    session.mc.subscribe(EventType.CHANNEL_MSG_RECV, on_text)


async def close_radio(session: Optional[RadioSession]) -> None:
    if session is None:
        return
    try:
        await session.mc.stop_auto_message_fetching()
    except Exception:
        pass
    try:
        await session.mc.disconnect()
    except Exception:
        pass
