# Experiment: unprivileged wake via BlueZ D-Bus advertising

> **Status: VALIDATED on the reference unit (2026-12-19).** A single `--once`
> press woke the beamer from deep standby, and a full hands-free
> sleep → wake cycle succeeded — unprivileged, no `sudo` anywhere (details in
> [Results](#results)). Still on the branch `experiment/dbus-advertising`,
> pending the merge decision; the proven raw-HCI path
> ([`tools/jmgo_wake.py`](../tools/jmgo_wake.py)) remains the default.
> Started and validated 2026-12-19. One experimental dependency: jeepney
> (pure-Python D-Bus client — the default backend stays stdlib-only). The
> tool is [`tools/jmgo_wake_dbus.py`](../tools/jmgo_wake_dbus.py); background
> in [wake.md](wake.md), section "Privileges", Tier 3.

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

Two runs on the reference unit (BlueZ 5.82, kernel 6.18), beamer in deep
standby, counter chain seeded from the proven tool's state file (last
accepted `0x6B`). btmon on the Pi provided ground truth; the beamer MAC below
is the documentation placeholder in wire order.

### Run 1 — single press (`--once`, counter `0x6C` = last accepted + 1)

Registration succeeded (after the ObjectManager fix — see the debugging note
above). btmon ground truth of what BlueZ and the kernel put on air:

- **Flags `0x05`** (LE Limited Discoverable + BR/EDR Not Supported) carried
  by the MGMT Add-Advertising command — **added by the kernel/bluetoothd
  side, not from our properties**. The feared General Discoverable `0x06`
  did not materialize: this matches the real remote exactly.
- The HCI `LE Set Advertising Data` command carried **28 bytes**: complete
  16-bit Service UUIDs (HID `0x1812`), manufacturer data cid `0x0046`
  (MediaTek) with the 16-byte payload (`<cnt> bc9a78563412 ff ff ff ff
  43 52 4b 54 4d`), and Appearance `0x0180` (Remote Control). The kernel
  composes these 28 plus the 3-byte flags = **31 bytes on air — the same
  total size as the proven clone**.
- **Structure order differs** from the proven clone: BlueZ orders
  UUIDs → MFG → Appearance; the remote sends Appearance → UUIDs → MFG. The
  beamer **accepted it anyway** — new mechanism data point: the host gate
  cares about completeness/content, not AD-structure order.
- Parameters decoded by btmon: min = max **20.000 msec**, type **ADV_IND**
  (connectable, undirected), own address **public**, channel map 37/38/39,
  filter policy allow-any, **no scan response**. Hold measured
  enable→disable ≈ **1.2 s** — all matching the proven path's air parameters.
- **Outcome: the single press woke the beamer** — 9005 open seconds after
  the press, ping OK, fully awake.

### Run 2 — full hands-free cycle (normal mode, `--max-presses 12`)

1. Proven sleep macro (MENU/DOWN/OK over 9005) → power-off confirmed.
2. 90 s wait for the settling window.
3. D-Bus presses with the +1 chain from the state file: `0x6C` (press 1) …
   `0x70` (press 5) → no wake; **press 6 (`0x71`) → `WAKE OK`**; the state
   file persisted `0x71` (= 113 decimal). Beamer fully awake afterwards.

### Summary

| Check | Expected (proven clone) | Observed (D-Bus) | Verdict |
|---|---|---|---|
| flags byte | `05` (Limited Discoverable) | MGMT Add-Advertising carried **Flags `0x05`** — added by the kernel/bluetoothd, not from our properties | **match — the feared `0x06` did not materialize** |
| AD-structure layout | `02 01 05`, `03 19 80 01`, `03 03 12 18`, `13 FF 46 00 …` (Appearance → UUIDs → MFG) | 28-byte data command: UUIDs → MFG → Appearance, plus 3 flag bytes from the kernel = **31 bytes total** — same size, **different order** | **accepted anyway — the host gate cares about completeness/content, not order** |
| manufacturer payload | `46 00 <cnt> <mac wire> FF FF FF FF 43 52 4B 54 4D` | cid `0x0046` + the exact 16 bytes (`<cnt> bc9a78563412 ff ff ff ff 43 52 4b 54 4d`) | **byte-identical** |
| air parameters | 20 ms fixed, ADV_IND, public address, 3 channels, no scan response | btmon: min = max 20.000 msec, ADV_IND, public, 37/38/39, allow-any, no scan response; hold ≈ 1.2 s | **match** |
| payload splitting | none (single 31-byte burst) | single legacy burst (28 + 3 = 31 bytes — no room for extras), no extended advertising | **match** |
| wake outcome | 9005 opens within ~2 s of an in-window press | run 1: single press (`0x6C`) woke the beamer; run 2: press 6 (`0x71`) → `WAKE OK` | **wake achieved, both modes** |

### Counter observations

- Counter **equal** to the last accepted value (`0x6C` as run 2's first
  press) → rejected. Consistent with the strictly-ahead rule in
  [advertisement.md](advertisement.md).
- Presses +1 … +4 ahead (`0x6D`–`0x70`) → rejected; **+5 ahead (`0x71`) →
  accepted**. That is narrower than the original 7–11 window estimate — or
  the rejections were timing artifacts, not window rejections:
  - **Hypothesis A:** press 1's equal-counter value passed the chip gate
    (which ignores the counter) and triggered a resume-abort/re-sleep cycle
    whose own re-settling swallowed presses 2–5.
  - **Hypothesis B:** the window estimate needs revision after an emulated
    wake.
  - Open question for further runs; neither is settled.

## Conclusion

The D-Bus path is a **working unprivileged alternative** on the reference
unit: a single `--once` press woke the beamer, and a full hands-free
sleep → wake cycle succeeded with the same counter-chain semantics as the
proven tool — with no `sudo` anywhere.

- **Flags byte matches the remote exactly** (`0x05`, added by the
  kernel/bluetoothd — not the feared BlueZ `0x06`).
- **AD-structure order is a don't-care for the host gate** — BlueZ's
  UUIDs → MFG → Appearance order was accepted. New data point for
  [mechanism.md](mechanism.md): the gate checks completeness/content, not
  structure order.
- Trade-offs vs the proven default ([`tools/jmgo_wake.py`](../tools/jmgo_wake.py)):
  - one extra dependency (jeepney — the default backend is stdlib-only);
  - bluetoothd must be running with a powered adapter (the raw-HCI path needs
    neither);
  - BlueZ owns the payload composition — verified benign here (flags `0x05`,
    31 bytes total, byte-identical manufacturer data), but it is behaviour we
    do not control across BlueZ versions.

Honest scope: **one unit, one firmware, one evening** of testing. The proven
raw-HCI path remains the default until this branch is merged.

## Open questions

- **Counter window**: equal and +1 … +4 rejected, +5 accepted (run 2) is
  narrower than the original 7–11 estimate from
  [advertisement.md](advertisement.md). Timing artifacts (hypothesis A:
  resume-abort/re-sleep after the equal-counter press swallowed presses 2–5)
  or a genuinely narrower window after an emulated wake (hypothesis B)?
  Needs further runs — see the counter observations above.
- **Flags-byte provenance**: the kernel/bluetoothd composed flags `0x05` for
  our peripheral instance on BlueZ 5.82 — is that always the case, or
  BlueZ-version-dependent (does some version emit `0x06` General
  Discoverable)? Worth checking when porting to other machines
  ([portability.md](portability.md)).

## Rollback

- The experiment **succeeded on the reference unit** (single-press wake +
  full hands-free sleep → wake cycle). The branch stays open **pending the
  merge decision**.
- `main` is unaffected either way: the proven `tools/jmgo_wake.py` (raw HCI
  via `sudo -n hcitool cmd`) remains the default backend; nothing on this
  branch changes it.
- If the merge is declined, this document is the record: the results above
  (with the trade-offs in the conclusion) are the evidence; the branch can
  then be archived or deleted without losing anything.
