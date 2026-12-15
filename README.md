# Meshcore IP

IPv4 over a [MeshCore](https://meshcore.co/) **channel** — the same *role* as a Meshtastic TUN: a host virtual interface whose packets ride the **mesh**, not the USB cable.

```
host TUN  ↔  this Python process  ↔  meshcore (meshcore_py)  ↔  USB serial (companion control)
                                              ↓
                                    channel datagram on #iptest  (data_type 0xFF01)
                                              ↓
                                         LoRa / mesh
```

USB serial is **not** an IP pipe. Do not wrap COM as a raw TAP. IP is sent as MeshCore channel datagrams on a named channel (default `iptest`).

**Tested only on Windows 11.** Linux TUN code exists (`meshcore_ip/tun_linux.py`) but is untested.

## License

- **This project** is MIT (see `LICENSE`).
- **MeshCore** (firmware and the `meshcore` Python library) is MIT.
- **Wintun** is a separate WireGuard project. It is **not bundled**. Download a signed `wintun.dll` yourself from the official source: https://www.wintun.net/

This repository ships source only. No portable Python, no `.exe` / `.pyd`, no `Wintun.dll`, no zip packs.

## Hardware

A MeshCore **USB companion** radio on a serial COM port (firmware like `*_companion_radio_usb-*`).

BLE-only companion (`*_companion_radio_ble-*`) is **not** supported. It may still appear as a COM port, but `appstart` will time out (`no_event_received`). The USB cable looking like a COM port does not mean `meshcore` can drive it.

| Firmware role | Phone / MeshCore app | This project (`create_serial` / `appstart`) |
| --- | --- | --- |
| Companion USB | Desktop / CLI over USB | **Yes** |
| Companion Bluetooth (BLE-only) | Yes (BLE) | **No** |
| USB+BLE (if the flasher lists it) | BLE and USB | Yes |

Close MeshCore GUI / flasher / serial monitors before running — they exclusive-lock the port.

## Install (Windows 11)

1. **Python 3.11+** on PATH (`py -3` or `python`).
2. From this directory:

   ```text
   pip install -r requirements.txt
   ```

   That installs **`meshcore`** (the meshcore_py library) and `pyserial`. Equivalent: `pip install "meshcore>=2.3.22" pyserial`.

3. **Wintun** (not in this repo):
   - Download the official ZIP from https://www.wintun.net/
   - Place the signed AMD64 `wintun.dll` at `vendor\wintun.dll`, **or** set `MESHCORE_WINTUN_DLL` to the full path.
   - Creating the adapter requires **Administrator**. No TAP installer. No reboot.
   - Optional: if Tailscale is already installed, its `wintun.dll` can be used.

4. **Windows Firewall:** inbound ICMPv4 echo is often blocked, so pings *from other PCs* fail even when the tunnel is up. Enable **File and Printer Sharing (Echo Request - ICMPv4-In)** (or allow ICMPv4 type 8 inbound on `mcip0`). Setting the `mcip0` profile to Private helps.

## Config: `meshcore_ip.ini`

Copy `meshcore_ip.ini.example` to `meshcore_ip.ini` and edit **this host only**. Do not commit a file that has your real COM port.

```ini
[endpoint]
port = COM1
channel = iptest
ip = 10.91.0.1
netmask = 255.255.255.0
payload = 100
tun = mcip0
baud = 115200
```

| Key | Meaning |
| --- | --- |
| `port` | USB companion COM port (Device Manager → Ports) |
| `channel` | MeshCore channel name (`iptest` → `#iptest` on air) |
| `ip` | This node’s TUN address. Unique host on the same `/24` |
| `payload` | Channel datagram size in bytes (default **100**, max 163) |
| `tun` | Wintun adapter name (default `mcip0`) |

There is no `peer` key. `up` puts the whole `10.91.0.0/24` on `mcip0`.

**Channel secret:** MeshCore hashes the name **including `#`**. `SHA-256("#iptest")[:16]` starts `afc02715…`. Hashing `iptest` without `#` is `8652e406…` and will **not** join the app channel. This code always passes `#iptest` into `set_channel`.

CLI / env overrides: `--port`, `--channel`, `--ip`, `--payload`, `--config`, `MESHCORE_IP_*`, `MESHCORE_WINTUN_DLL`.

## How to run

Elevated (Wintun). From this directory, after `meshcore_ip.ini` exists:

```text
run_up.bat
```

That self-elevates (UAC), then runs `python -m meshcore_ip --no-nat up`.

Same thing from an **Administrator** prompt:

```text
copy meshcore_ip.ini.example meshcore_ip.ini
notepad meshcore_ip.ini

python -m meshcore_ip --config meshcore_ip.ini show-config
python -m meshcore_ip --config meshcore_ip.ini check
python -m meshcore_ip --config meshcore_ip.ini channel
python -m meshcore_ip --config meshcore_ip.ini --no-nat up
```

Create / realign `#iptest` on the radio (once per device):

```text
python add_channel.py --port COM1 --channel iptest
```

or `run_channel.bat`. Confirm with `run_check.bat` / `python -m meshcore_ip check --port COM1 --channel iptest`.

Two radios on **one** PC (same-host NAT so the stack does not hairpin):

```text
python -m meshcore_ip dual --a-port COMx --b-port COMy --channel iptest --a-ip 10.24.0.1 --b-ip 10.91.0.1
```

or `python run_dual.py --a-port COMx --b-port COMy` (`run_dual.bat` self-elevates).

Leave the `up` / `dual` window open.

### Channel and the MeshCore GUI

Set **`#iptest`** on the radio (MeshCore app or `add_channel.py`). IP frames are **binary datagrams** with `data_type=0xFF01` (testing/dev range). The phone/desktop GUI will **not** show them as chat text. That is expected.

### Multi-node

Same `/24` on every host (default `10.91.0.0/24`), **unique** host IPs (`.1`, `.2`, …). Ping **sourced from the tunnel IP**:

```text
ping -n 4 -l 32 -S 10.91.0.1 10.91.0.2
```

Keep `-l` small (32) so a ping fits in one 100-byte channel datagram (4-byte header + ≤96 bytes IP). Larger packets are fragmented and reassembled.

Linux (untested): `sudo python -m meshcore_ip --channel iptest --no-nat up --port /dev/ttyACM0 --ip 10.91.0.1` then `ping -c 4 -s 32 -I 10.91.0.1 10.91.0.2`.

## Troubleshooting

| Symptom | Likely cause |
| --- | --- |
| `WinError 5 Access is denied` / `WintunCreateAdapter` | Not running as Administrator. Use `run_up.bat` (UAC) or an elevated prompt. |
| `Could not load wintun.dll` | Download signed Wintun from https://www.wintun.net/ into `vendor\wintun.dll` or set `MESHCORE_WINTUN_DLL`. |
| `appstart` timeout / `no_event_received` | BLE-only companion, or MeshCore GUI holding the COM port. Need USB companion firmware; close other serial apps. |
| Ping from this PC works, ping **from another PC** fails | Windows Firewall inbound ICMPv4 echo. Enable Echo Request - ICMPv4-In; set `mcip0` to Private. |
| Nodes do not join the same channel | Secret must be SHA-256 of **`#iptest`**, not `iptest`. Run `python dump_channel.py --port COM1`. |
| Large pings drop / retries | Keep `payload=100` and small ICMP (`-l 32`). `meshcore` rejects payloads over 163 bytes. |
| Log says a hostname that is not the radio name | The log label is this PC’s **Windows hostname**. It is never written to the MeshCore device. `--label` only changes the log string. |

Probe whether a COM port is really USB companion:

```text
python probe_appstart.py COM1
```

Expect `SELF_INFO` / a node name. BLE-only ports fail here.

## Layout

| Path | Role |
| --- | --- |
| `meshcore_ip/` | Python package (`python -m meshcore_ip`) |
| `add_channel.py` | Create `#iptest` on a USB companion |
| `run_up.bat` | Elevated single-node `up` from `meshcore_ip.ini` |
| `run_check.bat` / `run_channel.bat` | Config dump, channel create |
| `run_dual.py` / `run_dual.bat` | Two radios on one host |
| `meshcore_ip.ini.example` | Placeholder config (`COM1`, unique `/24` IP) |
| `vendor/README.txt` | Where to put official `wintun.dll` |
| `requirements.txt` / `pyproject.toml` | `meshcore` + `pyserial` |
