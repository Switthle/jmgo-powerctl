# Mechanism: why an advertisement wakes the projector

## The standby architecture

When the beamer sleeps, it does not power its Bluetooth host stack down
completely. The wireless combo chip (MediaTek MT7961) stays partially alive
with a hardware **wake filter** programmed by the host before suspending
(MediaTek calls this WoBLE — Wake on BLE).

The filter programming was observed directly in the beamer's own bugreport
(`btmtk_set_Woble_APCF` at suspend). Decoded, each wake filter is a
**content + mask** pair over the received manufacturer data:

```text
content:  46 00 | 00 | BC 9A 78 56 34 12 | 00 ...      (cid, then payload bytes)
mask:     FF FF | 00 | FF FF FF FF FF FF | 00 ...      (FF = must match, 00 = don't care)
```

So at the radio level the filter checks exactly two things:

1. **Manufacturer data with company id `0x0046` (MediaTek)**, and
2. **the beamer's own Bluetooth address** at the fixed position right after
   the 1-byte counter.

The counter byte, the trailing constants, the flags/appearance/service-UUID
structures, and — importantly — **the sender's address are all don't-care**
for the chip. There is no sender-address term in the filter at all: the
beamer does not care *who* advertises, only *what*.

On a filter match the chip raises the host wake input; Android resumes.

## The two-layer acceptance

A filter match alone is not the whole story — there are two gates:

1. **Chip gate (radio):** MFG `0x0046` + beamer MAC, as decoded above.
2. **Host gate (stack):** after resume, the host validates the advertisement.
   A **complete, well-formed advertisement** — flags, appearance, HID service
   UUID list, and the manufacturer data — is accepted and *completes* the wake
   (the projector powers on and stays on). An incomplete one (manufacturer data
   only) makes the host resume, find nothing valid, and **re-sleep within
   seconds** with the screen never lighting.

This distinction was the single largest debugging hurdle: partial-payload
bursts produced intermittent "phantom" resumes that looked like timing,
sender-identity, or counter problems. The complete 31-byte payload is what
turns a resume into a full wake. See [advertisement.md](advertisement.md).

Within the complete payload, the **counter byte is validated by the host**
(see [advertisement.md](advertisement.md) for the observed rules), and the
trailing manufacturer constants are required in practice (bursts with them
zeroed were not accepted) — they are model constants, not secrets.

## The sender does not matter

An earlier hypothesis held that the burst must be sent from the **bonded
remote's address** (`AA:BB:CC:DD:EE:FF`), because early A/B tests appeared to
show bursts from the Pi's own address doing nothing. That evidence was an
artifact: those tests all used the incomplete (manufacturer-data-only) payload,
which the host rejects regardless of sender. Once the full 31-byte payload was
used, **the wake worked from the Pi's own address** — repeatedly, unattended,
with no spoofing.

Consequences:

- **No address spoofing** — no Cypress `Write_BD_ADDR` vendor command, no
  identity restore discipline, no risk of leaving the adapter masquerading as
  the remote.
- **No need to know the remote's address at all.** The only per-unit parameter
  is the beamer's own Bluetooth address, which the host itself programs into
  the wake filter (see [portability.md](portability.md)).

## Timing

Measured on the reference setup:

| Phase | Duration |
|---|---|
| Sleep entry → deep suspend, wake filter armed | ~60–85 s (presses in this window are dropped, harmlessly) |
| First accepted press → host resume (network up) | ~2 s |
| Resume → fully awake (control port open, screen on) | ~2 s |
| One "press" advertisement burst | ~60 frames over ~1.2 s at a 20 ms interval |

A wake therefore needs presses spanning the settling window: keep advertising
presses for ~40–60 s after the settling window and expect the wake to complete
on the first press after the filter arms.

## What the wake does *not* need

- **No GATT connection.** The beamer never has to connect to the advertiser.
  A full wake completes from the advertisement alone.
- **No bond or encryption.** The bond keys recovered from the beamer's
  bugreport are only relevant to *full GATT remote emulation* (voice channel,
  key reports) — out of scope for this repo.
- **No ADB.** A network-ADB fallback was validated as a diagnostic, but it
  depends on the Network-ADB developer toggle surviving cold power cycles and
  loses a timing race against the resume-abort window. The BLE path has
  neither problem.
- **No knowledge of the remote.** Its address, its bond, its firmware — none
  of it is used. The beamer's own address and the model-constant payload are
  sufficient.
