#!/usr/bin/env python3
"""Wake a JMGO projector from deep standby over Bluetooth Low Energy.

This is the direct-HCI backend — the simpler, stdlib-only variant with
byte-exact payload control — but it requires privileged raw-HCI access
(root, passwordless sudo for hcitool, or setcap; see docs/wake.md). For an
unprivileged wake, use tools/jmgo_wake_dbus.py (the D-Bus backend).

Validated on a JMGO IRIS Ultra (MediaTek SoC generation). This tool emits,
from the waking machine's *own* Bluetooth adapter, the exact 31-byte BLE
advertisement a press of the projector's physical remote emits. The
projector's Wireless-on-BLE wake filter matches it and boots the unit —
no address spoofing, no bond, no pairing keys and no knowledge of the
remote itself is required.

The advertisement is emitted with raw HCI commands via `sudo -n hcitool cmd`
(the proven method; deliberately no BlueZ/D-Bus glue, no raw HCI socket):

  1. 0x08 0x0006  LE_SET_ADV_PARAMETERS   ADV_IND, public, 20 ms, 3 channels
  2. 0x08 0x0009  LE_SET_SCAN_RESP_DATA   no scan response
  3. 0x08 0x0008  LE_SET_ADV_DATA         the 31-byte payload
  4. 0x08 0x000a  LE_SET_ADV_ENABLE       on for --interval seconds, off again

The payload contains a one-byte counter. The projector accepts a press only
inside a window ahead of the last accepted value, so every press advances
the counter by exactly +1 and the accepted value is persisted to the state
file — the next run continues the chain instead of sweeping from scratch.
Success is detected by probing TCP port 9005 on the beamer.

Configuration and the counter-chain rules are documented in docs/wake.md;
the protocol analysis behind the payload is in docs/mechanism.md.
"""

import argparse
import socket
import subprocess
import sys
import time
import tomllib
from pathlib import Path

PROG = "jmgo_wake.py"
DEFAULT_CONFIG = Path("config.toml")
DEFAULT_STATE = Path("~/.cache/jmgo-powerctl/wake-counter")
DEFAULT_MAX_PRESSES = 300
DEFAULT_INTERVAL = 1.2

CONTROL_PORT = 9005   # TCP control channel; open == beamer is awake
PROBE_TIMEOUT = 1.0   # seconds for the TCP 9005 probe
PRESS_GAP = 1.5       # seconds between failed presses

# Fixed LE_SET_ADV_PARAMETERS payload: ADV_IND, public address, 20 ms
# interval (fixed, no hopping), all three advertising channels (0x07).
ADV_PARAM_TOKENS = ["20", "00", "20", "00", "00", "00", "00", "00",
                    "00", "00", "00", "00", "00", "00", "07", "00"]


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        prog=PROG,
        usage="%(prog)s [-h] [--config PATH] [--mac MAC] [--ip IP] [--state PATH] "
              "[--max-presses N] [--interval SECONDS] [--dry-run]",
        description="Wake a JMGO projector from deep standby by advertising the "
                    "remote's WoBLE press fingerprint from this machine's own "
                    "Bluetooth address (raw HCI via sudo -n hcitool cmd).",
    )
    parser.add_argument("--config", metavar="PATH", type=Path,
                        help=f"config file (default: {DEFAULT_CONFIG})")
    parser.add_argument("--mac", metavar="MAC",
                        help="beamer Bluetooth address, device order "
                             "(e.g. 12:34:56:78:9A:BC)")
    parser.add_argument("--ip", metavar="IP",
                        help="beamer LAN IP, used for the port-9005 probe")
    parser.add_argument("--state", metavar="PATH", type=Path,
                        help=f"counter state file (default: {DEFAULT_STATE})")
    parser.add_argument("--max-presses", metavar="N", type=int,
                        help=f"presses per invocation (default: {DEFAULT_MAX_PRESSES})")
    parser.add_argument("--interval", metavar="SECONDS", type=float,
                        help=f"advertise duration per press (default: {DEFAULT_INTERVAL})")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the commands for one press and exit")
    return parser.parse_args(argv)


def load_config(path):
    """Load the TOML config. A missing default config is fine (flags may
    cover everything); an explicitly requested one must exist."""
    if path is None:
        path = DEFAULT_CONFIG
    if not path.is_file():
        if path != DEFAULT_CONFIG:
            print(f"{PROG}: config file not found: {path}", file=sys.stderr)
            sys.exit(2)
        return {}
    try:
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        print(f"{PROG}: cannot parse {path}: {exc}", file=sys.stderr)
        sys.exit(2)


def missing_setting(what):
    print(f"{PROG}: missing required setting: {what}\n"
          "  No usable config.toml was found. Copy config.example.toml to\n"
          "  config.toml and fill in your beamer's values, or pass the value\n"
          "  on the command line.",
          file=sys.stderr)
    sys.exit(2)


def cfg_error(message):
    print(f"{PROG}: config error: {message} (see config.example.toml)",
          file=sys.stderr)
    sys.exit(2)


def section(config, name):
    """A TOML section; a non-table value is a config error, not a crash."""
    value = config.get(name, {})
    if not isinstance(value, dict):
        cfg_error(f"[{name}] must be a table")
    return value


def as_str(value, key, default=None):
    if value is None:
        return default
    if not isinstance(value, str):
        cfg_error(f"{key} must be a string, got {value!r}")
    return value


def as_int(value, key, default=None):
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        cfg_error(f"{key} must be an integer, got {value!r}")
    return value


def as_float(value, key, default=None):
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        cfg_error(f"{key} must be a number, got {value!r}")
    return float(value)


def parse_mac(text):
    """Parse a Bluetooth address (device order); separators : - or none."""
    cleaned = text.strip().replace(":", "").replace("-", "").lower()
    if len(cleaned) != 12 or any(c not in "0123456789abcdef" for c in cleaned):
        raise ValueError(f"not a valid Bluetooth MAC: {text!r} "
                         "(expected e.g. 12:34:56:78:9A:BC)")
    return bytes.fromhex(cleaned)


def build_payload(counter, mac_wire):
    """Build the 31-byte advertisement payload (model-constant layout).

    Flags (LE Limited Discoverable | BR/EDR Not Supported), appearance
    0x0180 Remote Control, HID service UUID 0x1812, then manufacturer
    data: MediaTek cid 0x0046, counter byte, beamer MAC in wire order
    (LSB-first), four FF bytes and the ASCII model constant 'CRKTM'.
    """
    payload = bytes([
        0x02, 0x01, 0x05,              # flags
        0x03, 0x19, 0x80, 0x01,        # appearance 0x0180 (Remote Control)
        0x03, 0x03, 0x12, 0x18,        # HID service UUID 0x1812
        0x13, 0xFF, 0x46, 0x00,        # mfg data, MediaTek cid 0x0046
        counter & 0xFF,                # press counter
        *mac_wire,                     # beamer MAC, wire order (LSB-first)
        0xFF, 0xFF, 0xFF, 0xFF,        # model-constant padding
        ord("C"), ord("R"), ord("K"), ord("T"), ord("M"),
    ])
    assert len(payload) == 31
    return payload


def port_open(host, port):
    try:
        with socket.create_connection((host, port), timeout=PROBE_TIMEOUT):
            return True
    except OSError:
        return False


def read_last_accepted(state):
    """Last accepted counter from the state file, or None (sweep from 0)."""
    try:
        text = state.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        print(f"{PROG}: ignoring unusable state file {state}", file=sys.stderr)
        return None


def save_counter(state, value):
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(f"{value}\n", encoding="utf-8")


def hci_cmd(tokens):
    return subprocess.run(["sudo", "-n", "hcitool", "cmd", *tokens],
                          capture_output=True, text=True, check=False)


def report_hci_failure(proc, name):
    """Print a failed hcitool call's stderr; the loop continues regardless."""
    if proc.returncode == 0 and not proc.stderr.strip():
        return
    detail = proc.stderr.strip() or f"exit code {proc.returncode}"
    print(f"{PROG}: {name}: {detail} (continuing)", file=sys.stderr)


def advertise_once(payload, interval, first):
    """Run one press: set up advertising, emit the payload for `interval`
    seconds, switch advertising off. Returns False on a hard first failure."""
    data_tokens = payload.hex(" ").upper().split()
    proc = hci_cmd(["0x08", "0x0006", *ADV_PARAM_TOKENS])
    if first and proc.returncode != 0:
        detail = proc.stderr.strip() or f"exit code {proc.returncode}"
        print(f"{PROG}: LE_SET_ADV_PARAMETERS failed: {detail}", file=sys.stderr)
        print(f"{PROG}: is there a Bluetooth adapter, and does "
              "`sudo -n hcitool cmd` work without a password prompt?", file=sys.stderr)
        return False
    report_hci_failure(proc, "LE_SET_ADV_PARAMETERS")
    report_hci_failure(hci_cmd(["0x08", "0x0009", "00"]), "LE_SET_SCAN_RESP_DATA")
    report_hci_failure(hci_cmd(["0x08", "0x0008", "1F", *data_tokens]), "LE_SET_ADV_DATA")
    report_hci_failure(hci_cmd(["0x08", "0x000a", "01"]), "LE_SET_ADV_ENABLE")
    time.sleep(interval)
    report_hci_failure(hci_cmd(["0x08", "0x000a", "00"]), "LE_SET_ADV_DISABLE")
    return True


def dry_run(mac_text, ip, state, interval):
    if not mac_text:
        missing_setting("mac (--mac or [beamer] mac)")
    try:
        mac_wire = parse_mac(mac_text)[::-1]
    except ValueError as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return 2
    last = read_last_accepted(state)
    counter = 0 if last is None else (last + 1) % 256
    payload = build_payload(counter, mac_wire)
    data_tokens = payload.hex(" ").upper().split()
    origin = "sweep (no usable state file)" if last is None \
        else f"chain, last accepted 0x{last:02X}"
    print("DRY RUN — nothing is executed, the state file is untouched")
    print(f"counter for the first press: 0x{counter:02X} ({origin})")
    print("beamer MAC: device order "
          + " ".join(f"{b:02X}" for b in mac_wire[::-1])
          + ", wire order " + " ".join(f"{b:02X}" for b in mac_wire))
    print("\n31-byte payload:")
    print("  " + " ".join(data_tokens))
    print("\nhcitool sequence per press:")
    print("  sudo -n hcitool cmd 0x08 0x0006 " + " ".join(ADV_PARAM_TOKENS))
    print("  sudo -n hcitool cmd 0x08 0x0009 00")
    print("  sudo -n hcitool cmd 0x08 0x0008 1F " + " ".join(data_tokens))
    print(f"  sudo -n hcitool cmd 0x08 0x000a 01    # advertise for {interval:g} s")
    print("  sudo -n hcitool cmd 0x08 0x000a 00")
    if ip:
        print(f"\nthen probe port {CONTROL_PORT} on {ip}: open -> WAKE OK, "
              f"closed -> next press (+1 counter), sleep {PRESS_GAP:g} s")
    return 0


def main(argv=None):
    args = parse_args(argv)
    config = load_config(args.config)
    beamer_cfg = section(config, "beamer")
    wake_cfg = section(config, "wake")

    ip = args.ip if args.ip is not None else as_str(beamer_cfg.get("ip"), "[beamer] ip")
    mac_text = args.mac if args.mac is not None \
        else as_str(beamer_cfg.get("mac"), "[beamer] mac")
    state_src = args.state if args.state is not None \
        else as_str(wake_cfg.get("state_path"), "[wake] state_path")
    state = Path(state_src or DEFAULT_STATE).expanduser()
    max_presses = args.max_presses if args.max_presses is not None \
        else as_int(wake_cfg.get("max_presses"), "[wake] max_presses", DEFAULT_MAX_PRESSES)
    interval = args.interval if args.interval is not None \
        else as_float(wake_cfg.get("interval"), "[wake] interval", DEFAULT_INTERVAL)
    if max_presses < 1 or interval <= 0:
        print(f"{PROG}: --max-presses must be >= 1 and --interval > 0", file=sys.stderr)
        return 2

    if args.dry_run:
        return dry_run(mac_text, ip, state, interval)

    if not ip:
        missing_setting("ip (--ip or [beamer] ip)")
    if port_open(ip, CONTROL_PORT):
        print("beamer already awake")
        return 0
    if not mac_text:
        missing_setting("mac (--mac or [beamer] mac)")
    try:
        mac_wire = parse_mac(mac_text)[::-1]
    except ValueError as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return 2

    last = read_last_accepted(state)
    counter = 0 if last is None else (last + 1) % 256
    origin = "sweep (no usable state file)" if last is None \
        else f"chain, last accepted 0x{last:02X}"
    print(f"beamer {ip} not answering on port {CONTROL_PORT}; "
          f"starting counter 0x{counter:02X} ({origin})")

    try:
        for press_no in range(1, max_presses + 1):
            payload = build_payload(counter, mac_wire)
            print(f"press {press_no}/{max_presses}: counter 0x{counter:02X}")
            if not advertise_once(payload, interval, first=(press_no == 1)):
                return 1
            if port_open(ip, CONTROL_PORT):
                save_counter(state, counter)
                print(f"WAKE OK (counter 0x{counter:02X} accepted)")
                print(f"state saved to {state}")
                return 0
            counter = (counter + 1) % 256
            if press_no < max_presses:
                time.sleep(PRESS_GAP)
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130

    print(f"\nno wake after {max_presses} presses — giving up.")
    print("See docs/monitoring-and-troubleshooting.md. The beamer needs a "
          "~60-85 s settling window after sleep; delete the state file to "
          "force a full counter sweep.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
