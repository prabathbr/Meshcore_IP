"""Print channel name + secret hex on a USB companion (compare to SHA-256('#iptest'))."""
from __future__ import annotations

import argparse
import asyncio
import json
from hashlib import sha256

from meshcore_ip.radio import connect_serial, ensure_channel, list_channels


def _digest(s: str) -> str:
    return sha256(s.encode("utf-8")).digest()[:16].hex()


async def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--port", required=True)
    p.add_argument("--channel", default="iptest")
    p.add_argument("--align", action="store_true", help="Rewrite slot to SHA-256('#name')[:16]")
    p.add_argument("--force", action="store_true", help="set_channel even if the secret already matches")
    args = p.parse_args()
    hashed = args.channel if args.channel.startswith("#") else "#" + args.channel
    expect = {
        "iptest": _digest("iptest"),
        "#iptest": _digest("#iptest"),
        hashed: _digest(hashed),
    }
    mc = await connect_serial(args.port, args.port)
    try:
        before = await list_channels(mc)
        aligned = None
        if args.align:
            aligned = await ensure_channel(mc, args.channel, force=args.force)
        after = await list_channels(mc) if args.align else before
        print(
            json.dumps(
                {
                    "port": args.port,
                    "expect_secret_iptest": expect["iptest"],
                    "expect_secret_hash_iptest": expect["#iptest"],
                    "channels": after,
                    "aligned": aligned,
                },
                indent=2,
            )
        )
    finally:
        await mc.disconnect()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
