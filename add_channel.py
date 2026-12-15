"""Connect to a USB companion radio and create #iptest if missing."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys

from meshcore_ip.config import log_label
from meshcore_ip.radio import connect_serial, ensure_channel, list_channels


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", required=True)
    parser.add_argument("--channel", default="iptest")
    parser.add_argument("--label", help="Log label only (default: this PC hostname). Not written to the radio.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    mc = await connect_serial(args.port, args.label or log_label())
    try:
        before = await list_channels(mc)
        info = (mc.self_info or {})
        created = await ensure_channel(mc, args.channel)
        after = await list_channels(mc)
        print(
            json.dumps(
                {
                    "port": args.port,
                    "node": info.get("name"),
                    "public_key": info.get("public_key"),
                    "freq": info.get("radio_freq"),
                    "channels_before": before,
                    "iptest": created,
                    "channels_after": after,
                },
                indent=2,
            )
        )
    finally:
        await mc.disconnect()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
