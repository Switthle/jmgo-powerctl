#!/usr/bin/env python3
"""Report whether the JMGO projector is awake, asleep, or in between.

Probes the beamer with ICMP ping and a TCP connect to the control port
(9005, plaintext channel — open only while fully awake) and prints exactly
one line of diagnosis. Exit code 0 iff port 9005 is open: the control port
is the definitive wake-success signal, ping alone is not.
"""

import argparse
import socket
import subprocess
import sys
import tomllib
from pathlib import Path

PROG = "jmgo_status.py"
DEFAULT_CONFIG = Path("config.toml")
DEFAULT_PORT = 9005
PROBE_TIMEOUT = 1.0   # seconds for the TCP probe


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        prog=PROG,
        usage="%(prog)s [-h] [--config PATH] [--host IP] [--port PORT] [--no-ping]",
        description="Check whether the JMGO beamer is awake (port 9005 open) "
                    "or in deep standby; prints one line, exit 0 iff awake.",
    )
    parser.add_argument("--config", metavar="PATH", type=Path,
                        help=f"config file (default: {DEFAULT_CONFIG})")
    parser.add_argument("--host", metavar="IP",
                        help="beamer LAN IP (overrides [beamer] ip in the config)")
    parser.add_argument("--port", metavar="PORT", type=int,
                        help=f"control port (default: {DEFAULT_PORT})")
    parser.add_argument("--no-ping", action="store_true",
                        help="skip ICMP ping, decide on the TCP port alone")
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


def ping_ok(host):
    """One ICMP echo with a 1 s budget (linux ping)."""
    try:
        return subprocess.run(["ping", "-c1", "-W1", host],
                              capture_output=True).returncode == 0
    except FileNotFoundError:
        print(f"{PROG}: ping not found, treating as dead", file=sys.stderr)
        return False


def port_open(host, port):
    try:
        with socket.create_connection((host, port), timeout=PROBE_TIMEOUT):
            return True
    except OSError:
        return False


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

    open_ = port_open(host, port)

    if args.no_ping:
        if open_:
            print(f"awake (port {port} open)")
            return 0
        print(f"asleep or transitioning (port {port} closed)")
        return 1

    alive = ping_ok(host)
    if alive and open_:
        print(f"awake (ping OK, port {port} open)")
        return 0
    if alive:
        print(f"transitioning or sleep (ping OK, {port} closed)")
        return 1
    if open_:
        print(f"waking or network glitch (ping dead, {port} open)")
        return 0
    print(f"deep standby (ping dead, {port} closed)")
    return 1


if __name__ == "__main__":
    sys.exit(main())
