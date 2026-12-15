"""Quick companion appstart probe. Does not hold the port long."""
import asyncio
import sys

from meshcore import EventType, MeshCore
from meshcore.serial_cx import SerialConnection


async def try_port(port: str, dtr: bool, wait: float = 3.0) -> str:
    cx = SerialConnection(port, 115200, dtr=dtr, rts=False)
    mc = MeshCore(cx, debug=False, default_timeout=5)
    await mc.dispatcher.start()
    try:
        opened = await mc.connection_manager.connect()
        if opened is None:
            return f"{port} dtr={dtr} OPEN_FAIL"
        await asyncio.sleep(wait)
        res = await mc.commands.send_appstart(timeout=4)
        kind = getattr(res, "type", None)
        payload = getattr(res, "payload", None)
        name = None
        if isinstance(payload, dict):
            name = payload.get("name")
        return f"{port} dtr={dtr} {kind} name={name} payload={payload}"
    except Exception as exc:
        return f"{port} dtr={dtr} EXC {type(exc).__name__}: {exc}"
    finally:
        try:
            await mc.disconnect()
        except Exception:
            pass


async def main():
    ports = sys.argv[1:] or ["COM19", "COM20"]
    for port in ports:
        print(await try_port(port, dtr=False), flush=True)
        print(await try_port(port, dtr=True), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
