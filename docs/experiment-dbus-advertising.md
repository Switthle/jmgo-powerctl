# Experiment: unprivileged wake via BlueZ D-Bus advertising

> **Status: EXPERIMENT — unvalidated.** This lives on the branch
> `experiment/dbus-advertising`; it is **not merged** into `main`, and the
> proven raw-HCI path ([`tools/jmgo_wake.py`](../tools/jmgo_wake.py)) remains
> the default. Started 2026-12-19. The tool is
> [`tools/jmgo_wake_dbus.py`](../tools/jmgo_wake_dbus.py); background in
> [wake.md](wake.md), section "Privileges", Tier 3.

## Motivation

The proven wake path needs exactly one privileged thing: raw HCI access
(`CAP_NET_ADMIN`) for the four `hcitool cmd` calls. An unprivileged wake would
simplify deployments (cron, systemd user units, restricted boxes), and
`hcitool` is deprecated upstream — BlueZ's supported API is D-Bus.

The catch: the proven clone is **byte-exact** — flags `02 01 05` (LE
*Limited* Discoverable, `0x05`), a hand-built AD-structure layout (see
[advertisement.md](advertisement.md)). BlueZ owns both: the `LEAdvertisement1`
API emits **General** Discoverable (`0x06`) where the real remote emits
Limited (`0x05`), and it arranges the AD structures itself. The beamer's
host-side acceptance gate demands a complete, well-formed advertisement
([mechanism.md](mechanism.md)) — whether it tolerates BlueZ's version is the
**open question this experiment answers**.

## Method

On the reference Raspberry Pi 4 (BlueZ 5.82, Cypress CYW43455, beamer in deep
standby):

1. Install the one experimental dependency (pure Python, no GLib, no asyncio):
   the default backend stays stdlib-only.
   ```bash
   python3 -m venv ~/.venvs/jmgo-dbus
   ~/.venvs/jmgo-dbus/bin/pip install jeepney
   ```
2. Watch the air in a second terminal:
   ```bash
   sudo btmon
   ```
3. One press, for inspection only (no state write unless 9005 opens):
   ```bash
   python3 tools/jmgo_wake_dbus.py --once --mac 12:34:56:78:9A:BC
   ```
   Compare btmon's advertising-data / advertising-parameters commands against
   the proven 31 bytes. (`--once` deliberately skips the already-awake
   short-circuit, so the press always reaches the air — the short-circuit
   would exit before emitting anything if the beamer happens to be awake.)
4. Full wake attempt (same counter chain and state file as the proven tool):
   ```bash
   python3 tools/jmgo_wake_dbus.py
   ```

If `RegisterAdvertisement` fails with `org.bluez.Error.NotReady`/`Failed`, the
adapter is probably powered off — unprivileged users usually cannot power it
on; run `bluetoothctl power on` once from a privileged/active session first.

**Debugging note (reference Pi, BlueZ 5.82):** `RegisterAdvertisement` is not
a single call. bluetoothd's gdbus client-watch AddMatches on the client and
then calls `org.freedesktop.DBus.ObjectManager.GetManagedObjects` on the
*client's own connection* (at the root path `/`), building the
LEAdvertisement1 proxy from that tree — or from an `InterfacesAdded` signal —
before it parses properties, programs the controller and only then replies to
the original call. A client that serves only `Properties.Get`/`GetAll` never
gets a proxy; its pending `GetManagedObjects` is answered with NoReply when
the client gives up, and bluetoothd replies `org.bluez.Error.Failed` to the
already-abandoned `RegisterAdvertisement` (observed at ~2.01 s). The tool
therefore answers `GetManagedObjects` (at `/` and its own object path, always
with the current counter payload) and emits `InterfacesAdded` itself, and
waits up to 5 s for the registration reply.

## Observation checklist

- **Flags byte**: `0x06` (General Discoverable — expected from BlueZ) or
  `0x05` (Limited, like the remote)?
- **AD-structure order/sizes**: what BlueZ composes (flags / appearance /
  service UUIDs / manufacturer data) vs the proven
  `02 01 05 | 03 19 80 01 | 03 03 12 18 | 13 FF 46 00 …`.
- **Manufacturer payload**: company id `0x0046` + the exact 16 bytes
  (`<cnt> <mac wire> FF FF FF FF 43 52 4B 54 4D`)?
- **Actual interval**: does BlueZ honour 20 ms (`MinInterval`/`MaxInterval`
  in ms need BlueZ ≥ 5.65)?
- **Payload splitting**: single legacy 31-byte burst, or does BlueZ switch to
  extended advertising / auxiliary packets?
- **Extras**: does BlueZ add anything the remote never sends (local name, TX
  power) despite `Includes = []`?
- **Wake outcome + timing**: 9005 opens within ~2 s of a press? counter
  acceptance follows the chain rules?

## Results

| Check | Expected (proven clone) | Observed (D-Bus) | Verdict |
|---|---|---|---|
| flags byte | `05` (Limited Discoverable) | PENDING — to be filled from the on-hardware run | PENDING |
| AD-structure layout | `02 01 05`, `03 19 80 01`, `03 03 12 18`, `13 FF 46 00 …` | PENDING — to be filled from the on-hardware run | PENDING |
| manufacturer payload | `46 00 <cnt> <mac wire> FF FF FF FF 43 52 4B 54 4D` | PENDING — to be filled from the on-hardware run | PENDING |
| advertising interval | 20 ms fixed | PENDING — to be filled from the on-hardware run | PENDING |
| payload splitting | none (single 31-byte burst) | PENDING — to be filled from the on-hardware run | PENDING |
| wake outcome | 9005 opens within ~2 s of an in-window press | PENDING — to be filled from the on-hardware run | PENDING |

## Conclusion

PENDING — to be written after the on-hardware run.

## Rollback

- This branch is **not merged** unless a full wake from deep standby is
  proven on hardware.
- `main` is unaffected: the proven `tools/jmgo_wake.py` (raw HCI via
  `sudo -n hcitool cmd`) remains the default backend; nothing on this branch
  changes it.
- If the experiment fails, record the btmon evidence in the table above and
  delete the branch — the byte-exact flags/layout requirement then stands as
  the documented reason D-Bus is not viable for this wake.
