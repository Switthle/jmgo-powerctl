#!/usr/bin/env python3
"""Wake a JMGO projector via BlueZ's D-Bus advertising API — no root needed.

The unprivileged wake backend: instead of raw HCI commands (`sudo -n hcitool
cmd`), the press fingerprint is advertised through BlueZ's
org.bluez.LEAdvertisement1 API on the system bus, using jeepney (pure-Python
D-Bus client, blocking I/O — no GLib, no asyncio). Requirements: bluetoothd
running, adapter powered, `pip install jeepney`.

On-air composition is owned by BlueZ, not this script — validated on the
reference unit (2026-12-19): the kernel composed Flags 0x05, matching the
real remote exactly, and the beamer accepted BlueZ's structure order, which
differs from the clone's (Appearance → UUIDs → MFG there). Proven as a
single-press wake and as a full hands-free sleep → wake cycle. For byte-exact
payload control, use the direct-HCI backend (tools/jmgo_wake.py) instead —
it requires privileged raw-HCI access (CAP_NET_ADMIN).

Both backends share the counter chain, state file, TCP 9005 success probe and
config keys: counter/state/probe helpers are imported from jmgo_wake (this
file replaces only the transport layer).

Transport detail that cost a debugging session (see
docs/experiment-dbus-advertising.md): BlueZ's RegisterAdvertisement drives a
gdbus proxy watch on the *client* connection — it calls
org.freedesktop.DBus.ObjectManager.GetManagedObjects (root path) and expects
InterfacesAdded/Properties queries to be answered before it builds the
advertisement and replies. This tool therefore serves the ObjectManager tree
and emits InterfacesAdded itself, per press.

Docs: docs/wake.md (both backends, config, counter chain) and
docs/experiment-dbus-advertising.md (validation record, on-air ground truth,
debugging notes).

Requires: jeepney (`pip install jeepney`) — the one dependency of this
backend. BlueZ >= 5.65 for MinInterval/MaxInterval in milliseconds (the
reference Pi runs 5.82).
"""

import argparse
import sys
import time
from itertools import count
from pathlib import Path

PROG = "jmgo_wake_dbus.py"
DEFAULT_ADAPTER = "hci0"
ADV_PATH = "/jmgo/powerctl/adv"
ADV_INTERVAL_MS = 20   # LEAdvertisement1 Min/MaxInterval ('u'), milliseconds
LE_ADV_IFACE = "org.bluez.LEAdvertisement1"
PROPS_IFACE = "org.freedesktop.DBus.Properties"
OBJ_MGR_IFACE = "org.freedesktop.DBus.ObjectManager"
INVALID_ARGS = "org.freedesktop.DBus.Error.InvalidArgs"
REGISTER_TIMEOUT = 5.0   # bluetoothd may legitimately take > 2 s under load

# Reuse the proven tool's helpers (payload constants, counter state, config
# handling, port probe). Its user-facing warnings carry its own PROG prefix,
# so point that at this tool's name after importing.
import jmgo_wake
jmgo_wake.PROG = PROG
from jmgo_wake import (CONTROL_PORT, DEFAULT_CONFIG, DEFAULT_INTERVAL,          # noqa: E402
                       DEFAULT_MAX_PRESSES, DEFAULT_STATE, PRESS_GAP, as_float,
                       as_int, as_str, build_payload, load_config, parse_mac,
                       port_open, read_last_accepted, save_counter, section)

# jeepney is imported lazily (see _load_jeepney): --dry-run must work without
# it. These globals are jeepney 0.9's public API, bound by _load_jeepney().
DBusAddress = new_method_call = new_method_return = new_error = new_signal = None
DBusErrorResponse = MessageType = HeaderFields = None

_serial = count(0x1000)  # explicit serials; never clash with jeepney's Hello


def fail(message):
    print(f"{PROG}: {message}", file=sys.stderr)
    sys.exit(1)


def banner():
    print("""\
======================================================================
D-Bus advertising backend — wake WITHOUT root privileges.
On-air payload is composed by BlueZ (validated on the reference unit:
docs/experiment-dbus-advertising.md). For a byte-exact clone you need
the direct-HCI backend (tools/jmgo_wake.py), which requires
privileged raw-HCI access (CAP_NET_ADMIN).
======================================================================""",
          file=sys.stderr)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        prog=PROG,
        usage="%(prog)s [-h] [--config PATH] [--mac MAC] [--ip IP] [--state PATH] "
              "[--max-presses N] [--interval SECONDS] [--adapter NAME] [--once] "
              "[--dry-run]",
        description="Wake a JMGO projector from deep standby via BlueZ D-Bus "
                    "advertising — unprivileged (no root). See docs/wake.md.",
    )
    parser.add_argument("--config", metavar="PATH", type=Path,
                        help=f"config file (default: {DEFAULT_CONFIG})")
    parser.add_argument("--mac", metavar="MAC",
                        help="beamer Bluetooth address, device order (e.g. 12:34:56:78:9A:BC)")
    parser.add_argument("--ip", metavar="IP",
                        help="beamer LAN IP, used for the port-9005 probe")
    parser.add_argument("--state", metavar="PATH", type=Path,
                        help=f"counter state file (default: {DEFAULT_STATE})")
    parser.add_argument("--max-presses", metavar="N", type=int,
                        help=f"presses per invocation (default: {DEFAULT_MAX_PRESSES})")
    parser.add_argument("--interval", metavar="SECONDS", type=float,
                        help=f"advertise duration per press (default: {DEFAULT_INTERVAL})")
    parser.add_argument("--adapter", metavar="NAME", default=DEFAULT_ADAPTER,
                        help=f"Bluetooth adapter (default: {DEFAULT_ADAPTER})")
    parser.add_argument("--once", action="store_true",
                        help="single press for on-air inspection under btmon; "
                             "skips the already-awake short-circuit")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the advertisement properties and the 16 "
                             "manufacturer bytes for the current counter, exit")
    return parser.parse_args(argv)


def mfg_payload(counter, mac_wire):
    """The 16 manufacturer-data bytes (after company id 0x0046): counter,
    beamer MAC in wire order (LSB-first), four FF bytes, ASCII 'CRKTM'.
    Identical to jmgo_wake.build_payload(...)[15:] (asserted in dry-run)."""
    data = bytes([counter & 0xFF, *mac_wire, 0xFF, 0xFF, 0xFF, 0xFF,
                  ord("C"), ord("R"), ord("K"), ord("T"), ord("M")])
    assert len(data) == 16
    return data


def advertisement_spec(mfg):
    """org.bluez.LEAdvertisement1 properties as {name: (signature, value)}.

    The (signature, value) tuples are exactly jeepney's wire representation
    of a 'v' variant, so this dict doubles as the marshalled body content.
    """
    return {
        "Type": ("s", "peripheral"),
        "ServiceUUIDs": ("as", ["1812"]),            # HID
        "Appearance": ("q", 0x0180),                 # Remote Control
        "ManufacturerData": ("a{qv}", {0x0046: ("ay", mfg)}),  # MediaTek cid
        "Includes": ("as", []),                      # no local name, no TX power
        "MinInterval": ("u", ADV_INTERVAL_MS),       # ms; BlueZ >= 5.65
        "MaxInterval": ("u", ADV_INTERVAL_MS),
    }


def obj_tree(props):
    """The client-side ObjectManager tree BlueZ's gdbus proxy watch expects:
    our one advertisement object with the current properties."""
    return {ADV_PATH: {LE_ADV_IFACE: props}}


def interfaces_added_signal(props):
    """Build the ObjectManager.InterfacesAdded signal for the advertisement
    (belt & suspenders for BlueZ proxy paths that build from signals)."""
    return new_signal(DBusAddress(ADV_PATH, interface=OBJ_MGR_IFACE),
                      "InterfacesAdded", "oa{sa{sv}}",
                      (ADV_PATH, {LE_ADV_IFACE: props}))


def _load_jeepney():
    global DBusAddress, new_method_call, new_method_return, new_error, new_signal
    global DBusErrorResponse, MessageType, HeaderFields
    try:
        from jeepney import (DBusAddress, DBusErrorResponse, HeaderFields,
                             MessageType, new_error, new_method_call,
                             new_method_return, new_signal)
    except ImportError:
        fail("jeepney is missing — pip install jeepney (the one dependency of "
             "this backend; the direct-HCI backend tools/jmgo_wake.py is "
             "stdlib-only)")


def open_system_bus():
    _load_jeepney()
    from jeepney.io.blocking import open_dbus_connection
    try:
        return open_dbus_connection(bus="SYSTEM")
    except OSError as exc:
        fail(f"cannot reach the D-Bus system bus: {exc}")
    except Exception as exc:
        fail(f"cannot reach the D-Bus system bus: {type(exc).__name__}: {exc}")


def send(conn, msg):
    serial = next(_serial)
    conn.send_message(msg, serial=serial)
    return serial


def call(conn, msg, timeout=5.0):
    """Send a method call and wait for its reply (preflight; no serving)."""
    member = msg.header.fields.get(HeaderFields.member)
    serial = send(conn, msg)
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            fail(f"no reply to {member} within {timeout:g} s")
        try:
            reply = conn.receive(timeout=remaining)
        except TimeoutError:
            continue
        if reply.header.fields.get(HeaderFields.reply_serial) == serial:
            if reply.header.message_type == MessageType.error:
                raise DBusErrorResponse(reply)
            return reply


def bluez_available(conn):
    import jeepney.bus_messages as message_bus
    reply = call(conn, new_method_call(message_bus.message_bus, "NameHasOwner",
                                       "s", ("org.bluez",)))
    return bool(reply.body[0])


def check_adapter(conn, manager):
    """Fail early (with a hint) if the adapter object is missing or powered
    off; unprivileged users cannot power it on themselves."""
    props = DBusAddress(manager.object_path, bus_name="org.bluez",
                        interface=PROPS_IFACE)
    try:
        reply = call(conn, new_method_call(props, "Get", "ss",
                                           ("org.bluez.Adapter1", "Powered")))
    except Exception:
        return  # let RegisterAdvertisement produce the definitive error
    if reply.body[0][1] is False:
        fail("adapter is powered off — unprivileged users usually cannot power "
             "it on; run `bluetoothctl power on` once from a privileged/active "
             "session, then retry")


def register_error_hint(name, manager):
    if name in ("org.bluez.Error.NotReady", "org.bluez.Error.Failed"):
        return ("adapter likely down — unprivileged users usually cannot power "
                "it on; run `bluetoothctl power on` once from a privileged/"
                "active session, then retry")
    if name == "org.bluez.Error.InvalidArguments":
        return ("BlueZ rejected a property — MinInterval/MaxInterval in "
                "milliseconds need BlueZ >= 5.65; check version and types")
    if name == "org.bluez.Error.AlreadyExists":
        return f"an advertisement is already registered at {ADV_PATH}"
    if name == "org.bluez.Error.InvalidLength":
        return ("payload too long for the controller — BlueZ may append "
                "structures to the 31 bytes; check the on-air size with btmon")
    if name == "org.bluez.Error.NotPermitted":
        return ("max concurrent advertising instances reached — look for a "
                f"stale registration at {ADV_PATH} (restart bluetoothd)")
    if name in ("org.bluez.Error.DoesNotExist",
                "org.freedesktop.DBus.Error.UnknownObject"):
        return (f"adapter object {manager.object_path} not found — check the "
                "name with `bluetoothctl list` (--adapter)")
    return None


def serve_calls(conn, msg, props):
    """Answer the queries BlueZ's proxy watch makes on our connection:
    Properties.Get/GetAll on the advertisement object, and
    ObjectManager.GetManagedObjects — BlueZ asks at the root path '/' (and
    re-calls it at any time), so always answer with the CURRENT props."""
    fields = msg.header.fields
    path = fields.get(HeaderFields.path)
    interface = fields.get(HeaderFields.interface)
    member = fields.get(HeaderFields.member)

    def reply(signature, body):
        conn.send_message(new_method_return(msg, signature, body),
                          serial=next(_serial))

    def invalid(text):
        conn.send_message(new_error(msg, INVALID_ARGS, "s", (text,)),
                          serial=next(_serial))

    if interface == PROPS_IFACE and path == ADV_PATH:
        if member == "Get":
            _iface, name = msg.body
            if name in props:
                reply("v", (props[name],))
            else:
                invalid(f"No such property '{name}'")
        elif member == "GetAll":
            if msg.body[0] == LE_ADV_IFACE:
                reply("a{sv}", (props,))
            else:
                invalid(f"No such interface '{msg.body[0]}'")
    elif interface == OBJ_MGR_IFACE and member == "GetManagedObjects" \
            and path in ("/", ADV_PATH):
        reply("a{oa{sa{sv}}}", (obj_tree(props),))


def unregister(conn, manager):
    """Best-effort unregister; LEDeviceNotRegistered/DoesNotExist are normal."""
    serial = send(conn, new_method_call(manager, "UnregisterAdvertisement",
                                        "o", (ADV_PATH,)))
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        try:
            reply = conn.receive(timeout=deadline - time.monotonic())
        except TimeoutError:
            return
        if reply.header.fields.get(HeaderFields.reply_serial) != serial:
            continue
        name = reply.header.fields.get(HeaderFields.error_name, "")
        if reply.header.message_type == MessageType.error and name \
                and not any(part in name for part in
                            ("LEDeviceNotRegistered", "DoesNotExist")):
            print(f"{PROG}: unregister failed: {name} (continuing)",
                  file=sys.stderr)
        return


def press(conn, manager, mfg, interval):
    """One press: fresh registration (carries the updated payload), hold for
    `interval` seconds while serving BlueZ's proxy watch (GetManagedObjects,
    InterfacesAdded/Properties queries — see serve_calls), then unregister."""
    props = advertisement_spec(mfg)
    reg_serial = send(conn, new_method_call(manager, "RegisterAdvertisement",
                                            "oa{sv}", (ADV_PATH, props)))
    send(conn, interfaces_added_signal(props))
    reg_deadline = time.monotonic() + REGISTER_TIMEOUT
    registered = False
    while not registered:
        remaining = reg_deadline - time.monotonic()
        if remaining <= 0:
            unregister(conn, manager)
            fail(f"no reply to RegisterAdvertisement within "
                 f"{REGISTER_TIMEOUT:g} s")
        try:
            msg = conn.receive(timeout=remaining)
        except TimeoutError:
            continue
        reply_to = msg.header.fields.get(HeaderFields.reply_serial)
        if reply_to == reg_serial:
            if msg.header.message_type == MessageType.error:
                unregister(conn, manager)
                raise DBusErrorResponse(msg)
            registered = True
        elif msg.header.message_type == MessageType.method_call:
            serve_calls(conn, msg, props)

    deadline = time.monotonic() + interval
    while time.monotonic() < deadline:
        try:
            msg = conn.receive(timeout=deadline - time.monotonic())
        except TimeoutError:
            break
        if msg.header.message_type == MessageType.method_call:
            serve_calls(conn, msg, props)
    unregister(conn, manager)


def dry_run(mac_text, ip, state, interval):
    if not mac_text:
        jmgo_wake.missing_setting("mac (--mac or [beamer] mac)")
    try:
        mac_wire = parse_mac(mac_text)[::-1]
    except ValueError as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return 2
    last = read_last_accepted(state)
    counter = 0 if last is None else (last + 1) % 256
    mfg = mfg_payload(counter, mac_wire)
    spec = advertisement_spec(mfg)
    origin = "sweep (no usable state file)" if last is None \
        else f"chain, last accepted 0x{last:02X}"
    print("DRY RUN — no bus connection, nothing executed, state file untouched")
    print(f"counter for the first press: 0x{counter:02X} ({origin})")
    print(f"advertisement object: {ADV_PATH} "
          f"(org.bluez.LEAdvertisingManager1 on /org/bluez/{DEFAULT_ADAPTER})")
    print("\nLEAdvertisement1 properties:")
    for name, (sig, value) in spec.items():
        shown = {cid: (vsig, val.hex(" ").upper())
                 for cid, (vsig, val) in value.items()} \
            if name == "ManufacturerData" else value
        print(f"  {name} ({sig}) = {shown!r}")
    print("\nmanufacturer data (16 bytes, wire order):")
    print("  " + mfg.hex(" ").upper())
    proven = build_payload(counter, mac_wire)
    assert proven[15:] == mfg, "manufacturer slice diverged from proven payload"
    print("\nproven hcitool 31-byte payload for the same press "
          "(BlueZ composes its own layout from the properties above):")
    print("  " + proven.hex(" ").upper())
    if ip:
        print(f"\nthen probe port {CONTROL_PORT} on {ip}: open -> WAKE OK, "
              f"closed -> next press (+1 counter), sleep {PRESS_GAP:g} s")
    return 0


def main(argv=None):
    args = parse_args(argv)
    banner()
    config = load_config(args.config)
    beamer_cfg = section(config, "beamer")
    wake_cfg = section(config, "wake")

    ip = args.ip if args.ip is not None else as_str(beamer_cfg.get("ip"), "[beamer] ip")
    mac_text = args.mac if args.mac is not None \
        else as_str(beamer_cfg.get("mac"), "[beamer] mac")
    state_src = args.state if args.state is not None \
        else as_str(wake_cfg.get("state_path"), "[wake] state_path")
    state = Path(state_src or DEFAULT_STATE).expanduser()
    max_presses = 1 if args.once else (
        args.max_presses if args.max_presses is not None
        else as_int(wake_cfg.get("max_presses"), "[wake] max_presses",
                    DEFAULT_MAX_PRESSES))
    interval = args.interval if args.interval is not None \
        else as_float(wake_cfg.get("interval"), "[wake] interval", DEFAULT_INTERVAL)
    if max_presses < 1 or interval <= 0:
        print(f"{PROG}: --max-presses must be >= 1 and --interval > 0",
              file=sys.stderr)
        return 2

    if args.dry_run:
        return dry_run(mac_text, ip, state, interval)

    if not mac_text:
        jmgo_wake.missing_setting("mac (--mac or [beamer] mac)")
    try:
        mac_wire = parse_mac(mac_text)[::-1]
    except ValueError as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return 2

    # --once is for on-air inspection, so it skips the awake short-circuit;
    # without an IP configured there is nothing to probe.
    if not args.once:
        if not ip:
            jmgo_wake.missing_setting("ip (--ip or [beamer] ip)")
        if port_open(ip, CONTROL_PORT):
            print("beamer already awake")
            return 0

    last = read_last_accepted(state)
    counter = 0 if last is None else (last + 1) % 256
    origin = "sweep (no usable state file)" if last is None \
        else f"chain, last accepted 0x{last:02X}"
    print(f"starting counter 0x{counter:02X} ({origin}), "
          f"adapter {args.adapter}, hold {interval:g} s per press", flush=True)

    conn = manager = None
    try:
        conn = open_system_bus()
        if not bluez_available(conn):
            print(f"{PROG}: org.bluez is not on the system bus — is bluetoothd "
                  "running?", file=sys.stderr)
            return 1
        manager = DBusAddress(f"/org/bluez/{args.adapter}", bus_name="org.bluez",
                              interface="org.bluez.LEAdvertisingManager1")
        check_adapter(conn, manager)

        for press_no in range(1, max_presses + 1):
            print(f"press {press_no}/{max_presses}: counter 0x{counter:02X}",
                  flush=True)
            try:
                press(conn, manager, mfg_payload(counter, mac_wire), interval)
            except DBusErrorResponse as exc:
                print(f"{PROG}: RegisterAdvertisement failed: {exc.name}",
                      file=sys.stderr)
                hint = register_error_hint(exc.name or "", manager)
                if hint:
                    print(f"{PROG}: {hint}", file=sys.stderr)
                return 1
            if ip and port_open(ip, CONTROL_PORT):
                save_counter(state, counter)
                print(f"WAKE OK (counter 0x{counter:02X} accepted)", flush=True)
                print(f"state saved to {state}", flush=True)
                return 0
            counter = (counter + 1) % 256
            if press_no < max_presses:
                time.sleep(PRESS_GAP)
    except KeyboardInterrupt:
        if conn is not None and manager is not None:
            try:
                unregister(conn, manager)
            except Exception:
                pass
        print("\ninterrupted — counter NOT persisted unless a wake already "
              "succeeded", file=sys.stderr)
        return 130

    print(f"\nno wake after {max_presses} presses — giving up.", flush=True)
    print("See docs/wake.md (backends) and docs/experiment-dbus-advertising.md "
          "(validation record, debugging notes). The beamer needs a ~60-85 s "
          "settling window after sleep; delete the state file to force a "
          "full counter sweep.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
