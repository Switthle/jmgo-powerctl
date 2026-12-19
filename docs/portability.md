# Portability: what a new installation actually needs

This implementation was deliberately reduced until every "secret" was either
eliminated or reclassified. The result: **one per-unit parameter and zero
captured knowledge.**

## The full inventory

| Ingredient | Class | Notes |
|---|---|---|
| Beamer's Bluetooth address | **per-unit parameter** | the only thing the chip's wake filter checks besides the company id; obtained in step 1 below |
| Counter chain position | **per-unit, self-discovering** | single byte; both wake backends sweep it automatically on first run |
| Advertisement layout (flags `0x05`, appearance `0x0180`, HID `0x1812`, MFG cid `0x0046`) | model constant | standard BLE identity structures of an HID remote |
| MFG trailing constants `FF FF FF FF` + `CRKTM` (byte-reversed `MTKRC`) | model constant | MediaTek Remote Control signature; required in practice (zeroed payloads were rejected), not secret |
| Port-9005 key frames | **public protocol** | byte-identical to the open-source JMGO control projects (`akantifirst/JMGO-MQTT-Remote`, `monotykamary/jmgo-controller`) |
| Remote's Bluetooth address | **not needed** | the sender address is a don't-care; the burst goes out from your own adapter |
| Address spoofing / Cypress `Write_BD_ADDR` | **not needed** | dropped after the sender-irrelevance was proven (see [mechanism.md](mechanism.md)) |
| Bond, LTK, GATT handle map | **not needed** | only relevant to full GATT remote emulation (voice channel, key reports) — out of scope for this repo |
| ADB | **not needed** | out of scope; the BLE wake path has no dependency on it |
| Packet captures of the real remote | **not needed** | everything above was derived once and is written down here; a new unit needs none |

## Setting up a new unit (no forensics)

1. **Get the beamer's Bluetooth address.** Pair your Linux box with the
   beamer once — on the projector: Settings → Remote & Accessories → Add
   accessory (or accept a pairing request), on the Linux side `bluetoothctl`
   → `scan on` → `pair XX:XX…`. The beamer appears as e.g. `GoogleTV1234`.
   Then:

   ```bash
   bluetoothctl devices | grep -i jmgo
   # Device 12:34:56:78:9A:BC GoogleTV1234
   ```

   Copy `config.example.toml` to `config.toml` and put the address into
   `[beamer] mac` **in device order, exactly as `bluetoothctl devices` shows
   it** — both wake backends convert to wire order themselves. Note the
   beamer's LAN IP for the sleep path. (A plain `hcitool scan` inquiry often
   finds nothing — the pairing route is the reliable one.)

2. **Let the counter sweep discover itself.** Run the wake tool once
   (`python3 tools/jmgo_wake_dbus.py` — the default, no root needed; the
   direct-HCI `tools/jmgo_wake.py` works the same given privileges, see
   [wake.md](wake.md)); the first run sweeps upward through all
   256 counter values (~12 min worst case) and persists the accepted value.
   Subsequent wakes start one past it. Alternatively read a single press of
   the physical remote in any BLE scanner app (first byte of the `0x0046`
   manufacturer payload) and start one above it — but this is optional, not
   required.

3. **Set the beamer's IP** as `[beamer] ip` in `config.toml` for the sleep
   path. Nothing else.

That is the whole setup: one pairing, two config values, one optional
automated sweep. No scanning sessions to analyse, no ADB, no vendor apps, no
keys.

## Hardware requirements

- **Wake:** any Linux box with BlueZ ≥ 5.65 for the default D-Bus backend
  (unprivileged); the direct-HCI alternative needs raw-HCI access
  (`hcitool cmd` + privileges). Either way the controller must accept
  public-address ADV_IND advertising at a fixed 20 ms interval. Validated on
  a Raspberry Pi 4's Cypress CYW43455.
- **Sleep:** any machine on the same network as the beamer (the 9005 channel
  is plain TCP).
- Both roles were filled by one Raspberry Pi in the reference setup.

## Open caveats across units

Validated end-to-end on a single unit (JMGO IRIS Ultra, "GoogleTV1234"). The
model constants (payload layout, trailing constants, 9005 frames) are assumed
identical across units of the same model generation — they are firmware
constants, not paired state, and the older N1/N3 generation's equivalents are
visible in public projects. The counter window is estimated from the field
tests ([advertisement.md](advertisement.md)); the +1-per-press rule is safe
under any window of width ≥ 1. If a unit ever rejects the standard payload,
the debug path in
[monitoring-and-troubleshooting.md](monitoring-and-troubleshooting.md) applies
unchanged.
