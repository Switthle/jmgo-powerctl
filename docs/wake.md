# Wake procedure

Proven end-to-end, repeatedly, unattended: the projector woke to a full screen
with no user input. **No address spoofing, no bond, no keys, no knowledge of
the remote** — the burst is sent from the waking machine's own Bluetooth
address.

Waking is implemented by **two backends** that share everything that matters —
the counter chain, the state file, the TCP 9005 success probe and the config
keys — and differ only in how the advertisement reaches the air:

| Backend | Tool | Privileges | Trade-off |
|---|---|---|---|
| **D-Bus** (default) | [`tools/jmgo_wake_dbus.py`](../tools/jmgo_wake_dbus.py) | **none** | BlueZ composes the on-air payload (validated as accepted — see [experiment-dbus-advertising.md](experiment-dbus-advertising.md)); needs bluetoothd + `jeepney` |
| **direct HCI** (simpler) | [`tools/jmgo_wake.py`](../tools/jmgo_wake.py) | privileged raw-HCI access (`CAP_NET_ADMIN`) | stdlib-only, byte-exact payload control |

## Preconditions

- A Linux machine with a Bluetooth adapter (reference: Raspberry Pi 4,
  Cypress CYW43455). The direct-HCI backend additionally needs `hcitool`
  (package `bluez`).
- The beamer is in deep standby (asleep for more than ~1½ minutes, network
  dead: ping fails, port 9005 closed).
- You know the beamer's Bluetooth address (one-time setup,
  [portability.md](portability.md)).
- The counter chain position — on the first run, unknown: both tools sweep
  (see the counter note below).

## Backend 1 — D-Bus (no root)

```bash
pip install jeepney          # the one dependency (pure Python, no GLib)
python3 tools/jmgo_wake_dbus.py
```

Requirements: `bluetoothd` running and the adapter powered. Unprivileged
users usually cannot power an adapter on — run `bluetoothctl power on` once
from a privileged/active session if needed. Useful flags: `--adapter hci0`
(select the adapter), `--once` (single press for on-air inspection under
btmon; skips the already-awake short-circuit), `--dry-run` (print the
advertisement properties and the manufacturer bytes for the current
counter). Counter chain, state file and output are identical to the HCI
backend.

The validation record — the on-air ground truth (kernel-composed Flags
`0x05` matching the remote, 31 bytes total, BlueZ's structure order accepted)
and the BlueZ integration notes (`RegisterAdvertisement` drives an
ObjectManager proxy watch on the client connection) — lives in
[experiment-dbus-advertising.md](experiment-dbus-advertising.md).

## Backend 2 — direct HCI (simpler, requires privileges)

The implementation is [`tools/jmgo_wake.py`](../tools/jmgo_wake.py) —
a stdlib-only Python script (≥ 3.11) that reads `config.toml` (copy it from
`config.example.toml`). It takes the beamer's Bluetooth address in device
order and converts it to wire order itself, sweeps the counter automatically
on the first run, and persists the accepted value in a state file so later
wakes start one past it.

```bash
python3 tools/jmgo_wake.py
```

### Privileges (HCI backend only)

These requirements apply **only** to the direct-HCI backend; the D-Bus
backend above needs no privileges at all.

**Why any privilege at all:** the four `hcitool cmd` calls talk to the
controller over a raw HCI socket, and the kernel requires `CAP_NET_ADMIN` for
that. There is no unprivileged API that sends a byte-exact advertisement.
Everything else runs unprivileged: the D-Bus backend, the counter state file,
the TCP 9005 probe, and the sleep and status tools (plain TCP and ping).

**Tier 1 — passwordless sudo for `hcitool` (recommended).** One line, once,
via `sudo visudo -f /etc/sudoers.d/jmgo-hcitool`:

```bash
youruser ALL=(root) NOPASSWD: /usr/bin/hcitool
```

The tool already calls `sudo -n hcitool`, so with this rule it runs with no
prompts and no root shell. (Beware: under `sudo`, `HOME` becomes `/root`, so
the default state file (`~/.cache/jmgo-powerctl/wake-counter`) lands in
root's home and later non-root runs cannot see it — every invocation
re-sweeps (~12 min). If you run the whole tool under sudo (HCI backend
only), set `[wake] state_path` in `config.toml` to an absolute, user-owned
path.)

**Tier 2 — filesystem capability on `hcitool` (no sudo at runtime).** Grant
the capability to the binary once:

```bash
sudo setcap cap_net_admin+ep /usr/bin/hcitool
```

Plain `hcitool cmd` then works from any account, and the same proven bytes go
on air. Two caveats, stated honestly: (a) the capability is wiped whenever
the `bluez` package is updated — re-apply after upgrades (keep a post-upgrade
note, or add a small systemd oneshot if you want it automatic); (b) it grants
raw HCI access to every local user through that binary — fine for a
single-user Pi, think twice on multi-user boxes.

**Tier 3 — the unprivileged route (implemented as the D-Bus backend above).**
BlueZ's `LEAdvertisement1` D-Bus API is the upstream-blessed unprivileged
route (and `hcitool` is deprecated in newer BlueZ). It trades byte-exact
payload control for unprivileged operation: BlueZ owns the flags byte and
the AD-structure layout, and it arranges the structures itself. The beamer's
host-side acceptance gate demands a complete, well-formed advertisement (see
[mechanism.md](mechanism.md)) — and that gate was validated with BlueZ's own
composition: on the reference unit the kernel composed Flags `0x05` matching
the remote, and the beamer accepted BlueZ's structure order. Implemented as
the D-Bus backend above; the full record is in
[experiment-dbus-advertising.md](experiment-dbus-advertising.md).

Nothing needs restoring afterwards: the adapter's address was never changed,
and advertising is switched off after every press.

For readers who want to see what goes on air, the core of the procedure is a
single `LE Set Advertising Data` command — the 31-byte press fingerprint
(`1F` = length 31, then flags, appearance, HID service UUID list, and the
manufacturer data with counter `0x55` and the beamer's address in wire order;
here with the placeholder address):

```bash
sudo hcitool cmd 0x08 0x0008 1F 02 01 05 03 19 80 01 03 03 12 18 13 FF 46 00 55 BC 9A 78 56 34 12 FF FF FF FF 43 52 4B 54 4D
```

The surrounding advertisement setup (advertising parameters at 20 ms,
scan-response clearing, enable/disable, the OCF `0x0005` trap) is documented
in [advertisement.md](advertisement.md).

### Counter note

The host validates the counter against a bounded window ahead of the last
accepted value — measured: `+1`-per-press continuation of the chain wakes;
a fixed fresh value ~12 ahead was rejected 14+ times; far-below values are
rejected. The rules and the full test table are in
[advertisement.md](advertisement.md). Consequences for both backends:

- **Every press advances the counter by exactly 1.** That keeps every press
  inside the acceptance window once the sweep reaches it, and mimics the real
  remote's behaviour.
- **First run / unknown position:** the sweep from 0 is the brute force —
  each press is the next candidate value, and the sweep must cross the
  window, so it hits within ≤256 presses. At ~2.7 s per press (1.2 s burst +
  1.5 s gap) that is **~12 min worst case for the sweep alone** — the
  settling window (up to ~85 s) adds on top. Typical runs are far shorter.
- **After a success** the accepted value is persisted in the state file and
  the next wake continues from it — no discovery needed again. (If the
  physical remote has pressed in the meantime, its presses advanced the chain
  further; the sweep self-corrects — delete the state file or just let it
  sweep.)
- Alternative discovery without sweeping: press the physical remote once while
  any BLE scanner app runs, and read the first byte of the `0x0046`
  manufacturer payload — that is the remote's current counter; start one above
  it.

## What to expect

| When | What |
|---|---|
| first ~60–85 s after the beamer went to sleep | presses are dropped — the beamer is still settling into deep suspend; the wake tool keeps sweeping harmlessly |
| first press after settling, with an in-window counter | host resumes; network up within ~2 s |
| +2 s | control port 9005 opens, **screen lights** — fully awake |
| tool exit | nothing to clean up |

Both backends cap a run at 300 presses (~13½ min at the ~2.7 s press cycle)
— enough for the settling window plus a full 256-value sweep; they exit
early on success. When the counter position is already known (state file),
the wake typically completes on the **first or second press after the
settling window**.

## Verification

```bash
python3 tools/jmgo_status.py
# or directly, against your beamer's IP:
timeout 1 bash -c "exec 3<>/dev/tcp/192.0.2.50/9005" && echo "9005 open — awake"
```

Full ground-truth observation with btmon (run during the wake):

```bash
sudo btmon
```

Look for `LE Set Advertise Enable … Advertising: Enabled` and the 31-byte
`LE Set Advertising Data`. Under the D-Bus backend, btmon instead shows the
MGMT Add-Advertising flow with the kernel-composed flags — the on-air ground
truth for that path is recorded in
[experiment-dbus-advertising.md](experiment-dbus-advertising.md). (A passive
scanner on the same radio can never hear the machine's own transmissions —
see [monitoring-and-troubleshooting.md](monitoring-and-troubleshooting.md).)
