#!/usr/bin/env python3
"""Power a JMGO projector off (sleep) via its plaintext TCP control channel.

Connects to port 9005 on the beamer and replays a three-key navigation
macro — MENU, DOWN, OK — which opens the power menu and confirms the
shutdown. Frame bytes and timings are measured on a JMGO IRIS Ultra;
keep them as-is. See docs/sleep.md.

Boot-timing trap: while the beamer is still booting it silently ignores
control keys. Fire this macro from the home screen, or at least 60–90 s
after a wake — otherwise the beamer stays on.
"""

import argparse
import socket
import sys
import time
import tomllib
from pathlib import Path

PROG = "jmgo_sleep.py"
DEFAULT_CONFIG = Path("config.toml")
DEFAULT_PORT = 9005

CONNECT_TIMEOUT = 5.0   # seconds to establish the control connection
TAP_HOLD = 0.12         # seconds between a key's press and release frame
GAP_AFTER_MENU = 0.8    # pause after MENU, before DOWN
GAP_AFTER_DOWN = 0.5    # pause after DOWN, before OK
VERIFY_POLL = 1.0       # seconds between verify probes
DEFAULT_VERIFY_TIMEOUT = 30.0   # shutdown takes ~10-20 s

# Key frames: (press frame, release frame), hex strings.
KEY_MENU = ("0912070a0508db0f1001", "0912070a0508db0f1000")
KEY_DOWN = ("0812060a0408141001", "0812060a0408141000")
KEY_OK = ("0812060a0408171001", "0812060a0408171000")

# The macro in order: (key name, frames, pause after the tap in seconds).
MACRO = (
    ("MENU", KEY_MENU, GAP_AFTER_MENU),
    ("DOWN", KEY_DOWN, GAP_AFTER_DOWN),
    ("OK", KEY_OK, 0.0),
)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        prog=PROG,
        usage="%(prog)s [-h] [--config PATH] [--host IP] [--port PORT] "
              "[--verify] [--verify-timeout SECONDS]",
        description="Power a JMGO projector off by sending the MENU, DOWN, OK "
                    "navigation macro over TCP port 9005 (see docs/sleep.md).",
    )
    parser.add_argument("--config", metavar="PATH", type=Path,
                        help=f"config file (default: {DEFAULT_CONFIG})")
    parser.add_argument("--host", metavar="IP",
                        help="beamer LAN IP (overrides [beamer] ip in the config)")
    parser.add_argument("--port", metavar="PORT", type=int,
                        help=f"control port (default: {DEFAULT_PORT})")
    parser.add_argument("--verify", action="store_true",
                        help="poll until port 9005 stops accepting connections")
    parser.add_argument("--verify-timeout", metavar="SECONDS", type=float,
                        default=DEFAULT_VERIFY_TIMEOUT,
                        help=f"give up verifying after this long "
                             f"(default: {DEFAULT_VERIFY_TIMEOUT:g})")
    return parser.parse_args(argv)


def load_config(path):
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
          "  config.toml and fill in your beamer's values, or pass --host.",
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


def run_macro(sock):
    for name, (press, release), gap_after in MACRO:
        sock.sendall(bytes.fromhex(press))
        time.sleep(TAP_HOLD)
        sock.sendall(bytes.fromhex(release))
        print(f"sent {name}")
        if gap_after:
            time.sleep(gap_after)


def verify_closed(host, port, timeout):
    """Poll until the control port stops accepting; shutdown takes ~10-20 s."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=VERIFY_POLL):
                pass
        except OSError:
            print("power-off confirmed")
            return 0
        time.sleep(VERIFY_POLL)
    print(f"{port} still open after {timeout:g}s")
    return 1


def main(argv=None):
    args = parse_args(argv)
    config = load_config(args.config)
    beamer_cfg = section(config, "beamer")

    host = args.host if args.host is not None \
        else as_str(beamer_cfg.get("ip"), "[beamer] ip")
    if not host:
        missing_setting("host (--host or [beamer] ip)")
    port = args.port if args.port is not None \
        else as_int(beamer_cfg.get("port"), "[beamer] port", DEFAULT_PORT)

    try:
        sock = socket.create_connection((host, port), timeout=CONNECT_TIMEOUT)
    except OSError:
        print(f"already asleep ({port} closed)")
        return 0

    with sock:
        try:
            run_macro(sock)
        except OSError as exc:
            print(f"{PROG}: connection lost mid-macro ({exc}) — "
                  "beamer already asleep?", file=sys.stderr)
            return 1

    if args.verify:
        return verify_closed(host, port, args.verify_timeout)
    print("macro sent — shutdown takes ~10-20 s (use --verify to confirm)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
