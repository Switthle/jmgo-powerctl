# The advertisement: exact fingerprint of a real press

Captured raw (btmon) from a real JMGO remote power press. This is the
advertisement the beamer's standby accepts and completes a wake on.

## Air parameters

| Parameter | Value |
|---|---|
| Type | `ADV_IND` — connectable, undirected |
| Address | public — **any sender works** (tested from the advertiser's own address; see [mechanism.md](mechanism.md)) |
| Interval | **20 ms** (frames observed 20–23 ms apart) |
| Frames per press | ~60 over ~1.2 s, then off-air |
| Scan response | **none** (clear it on the advertiser) |

## The 31 bytes

```
02 01 05
03 19 80 01
03 03 12 18
13 FF 46 00 <cnt> BC 9A 78 56 34 12 FF FF FF FF 43 52 4B 54 4D
```

AD structure by structure (each structure = length byte, then AD type, then
data; the length byte counts type + data):

| Bytes | Structure | Meaning |
|---|---|---|
| `02 01 05` | Flags | LE **Limited Discoverable** (0x04) + BR/EDR Not Supported (0x01). Note: *Limited*, not the usual General Discoverable `0x06`. |
| `03 19 80 01` | Appearance | `0x0180` = **Remote Control** |
| `03 03 12 18` | Complete 16-bit Service UUIDs | `0x1812` = **Human Interface Device** |
| `13 FF 46 00 …` | Manufacturer data | company id `0x0046` (MediaTek, little-endian), then 16 bytes of payload |

The 16-byte manufacturer payload:

| Offset | Bytes | Meaning |
|---|---|---|
| 0 | `<cnt>` | 1-byte counter — **chain-validated by the host**, see below |
| 1–6 | `BC 9A 78 56 34 12` | the **beamer's** Bluetooth address in wire order (LSB-first: `12:34:56:78:9A:BC`) — the only per-unit field; the chip filter checks exactly this |
| 7–10 | `FF FF FF FF` | constant; function unknown (never varied in any capture) |
| 11–15 | `43 52 4B 54 4D` | ASCII `CRKTM` — byte-reversed **`MTKRC` = "MediaTek Remote Control"**, a signature string |

Everything except the counter and the beamer address is a **model constant** —
the same for every unit of this generation.

## Counter semantics (measured)

The counter is validated by the **host**, within a bounded window ahead of the
last accepted value. Observed on the reference unit:

| Test | Counter behaviour | Result |
|---|---|---|
| real remote presses | `+1` per press | accepted (as designed) |
| wake burst starting at the real remote's next value, `+1` per press | `0x4e → 0x54` | **wake on the first press after the settling window** (press 7 of the burst; presses 1–6 fell in the settling window and were dropped by the not-yet-armed chip filter) |
| fixed fresh value `0x60` (~+12 ahead of the chain), repeated | identical payload every press | **rejected, 14+ presses, no wake** |
| fixed `0x01` (far below the chain), repeated, with zeroed constants | identical payload every press | rejected (confounded with the zeroed constants) |

Consistent model: a press is accepted only while its counter lies in a bounded
window `(last_accepted, last_accepted + W]` with `W` somewhere around 7–11 —
an anti-replay window. Far-ahead and below-chain values are rejected;
rejections do not advance the chain.

**Operational rules for automation:**

- Advance the counter by exactly **1 per press**, starting from the last known
  accepted value. This is always inside any plausible window.
- The emulated chain runs *ahead of* the physical remote's without harm
  (accepted presses advance the shared chain; the remote's next press continues
  from there, as observed in the field).
- **Discovery for a new installation** (last accepted value unknown): sweep
  upward with `+1` steps from any starting point. The sweep must pass through
  the acceptance window, so it is guaranteed to hit within ≤256 presses
  (~12 min including the settling window). Alternatively, read one real press
  of the physical remote with any BLE scanner app: the counter is the first
  byte of the `0x0046` manufacturer payload.
- After the first success, persist the last used value and continue from it on
  subsequent wakes — no further discovery needed.

## Complete `hcitool` incantation

`LE Set Advertising Data` (OCF `0x0008`) takes the total length (31 = `1F`)
followed by the 31 bytes. With counter `0x55`:

```bash
sudo hcitool cmd 0x08 0x0008 1F 02 01 05 03 19 80 01 03 03 12 18 13 FF 46 00 55 BC 9A 78 56 34 12 FF FF FF FF 43 52 4B 54 4D
```

No scan response (the real remote has none):

```bash
sudo hcitool cmd 0x08 0x0009 00
```

Advertising parameters — connectable undirected, public address, 20 ms fixed
interval, all three channels. The address type `00` (public) works for the
advertiser's own public address; no per-target address is written:

```bash
sudo hcitool cmd 0x08 0x0006 20 00 20 00 00 00 00 00 00 00 00 00 00 00 07 00
```

Enable / disable advertising — **OCF 0x000A**:

```bash
sudo hcitool cmd 0x08 0x000a 01    # on
sudo hcitool cmd 0x08 0x000a 00    # off
```

> **Trap:** OCF `0x0005` is `LE Set Random Address`, *not* the enable command.
> It fails silently with a wrong parameter length and the advertiser never goes
> on air. This bug cost an afternoon: btmon names the two commands
> "LE Set Random Address" vs "LE Set Advertise Enable" — grep carefully.

Because the controller re-transmits the *current* data at its interval, one
data-set + enable produces the whole ~60-frame press burst; there is no need to
rewrite the data per frame — but the counter must be rewritten (and the burst
repeated) when advancing the chain.
