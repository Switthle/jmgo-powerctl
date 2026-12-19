# jmgo-powerctl

Hands-free power control (wake + sleep) for the **JMGO IRIS Ultra** projector
("the beamer") — from any Linux box (reference: Raspberry Pi 4). No vendor
app, no ADB, no bond keys, no captured frames — and no root needed for the
default wake path.

> Developed and validated **exclusively on the JMGO IRIS Ultra** (MTK MT7961
> standby chipset). Other JMGO models *may* work — the port-9005 control
> channel is shared protocol across JMGO generations (the N1-series projects
> use it), and the BLE-wake approach is demonstrated for the N1 series in the
> related projects below — but nothing in this repo is tested or guaranteed on
> any other model. If you verify it on another model, an issue reporting your
> results is welcome.

Two independent control paths, both proven end-to-end:

| Path | Transport | State needed | Doc |
|---|---|---|---|
| **Wake** from deep standby | BLE advertisement cloned from the remote's press fingerprint | your beamer's BT address (one-time pairing) | [docs/wake.md](docs/wake.md) |
| **Sleep** / power off | TCP 9005 control channel | beamer awake, network reachable | [docs/sleep.md](docs/sleep.md) |

The wake comes in **two backends** — D-Bus (default, **no root**) and direct
HCI (simpler, byte-exact, needs privileged raw-HCI access) — detailed in
[docs/wake.md](docs/wake.md).

## Quick start

```bash
cp config.example.toml config.toml
```

Then fill in two values:

- `[beamer] mac` — the beamer's Bluetooth address **in device order**, exactly
  as `bluetoothctl devices` shows it after a one-time pairing;
- `[beamer] ip` — the beamer's LAN IP (used by the sleep and status paths).

```bash
python3 -m pip install jeepney            # unprivileged wake backend
python3 tools/jmgo_wake_dbus.py           # wake from deep standby — no root
python3 tools/jmgo_sleep.py               # power off
python3 tools/jmgo_status.py              # awake? (ping + port 9005)
```

Alternative: `python3 tools/jmgo_wake.py` — the direct-HCI backend, simpler
and stdlib-only with byte-exact payload control — **but it requires
privileged raw-HCI access** (root, passwordless sudo for `hcitool`, or
`setcap`); see [docs/wake.md](docs/wake.md).

Python ≥ 3.11. Sleep and status are stdlib-only; the D-Bus wake backend adds
`jeepney` — the project's one dependency, needed for unprivileged operation.
The direct-HCI wake backend is stdlib-only too, but requires privileged
raw-HCI access ([docs/wake.md](docs/wake.md) explains the privilege tiers).

## Scope

This is **power control only**, not a full remote replacement: there is no key
surface, no volume control, and no voice channel. (For key navigation on an
*awake* beamer, see the related projects below.)

## What a new installation needs

Exactly **one per-unit parameter**: the beamer's Bluetooth address, obtained
by pairing your Linux box with the beamer once (Settings → Remote &
Accessories on the projector, or just accept the pairing, then read
`bluetoothctl devices`). Everything else self-discovers or is public:

- the **counter chain** self-discovers — the wake tool sweeps it automatically
  on first run and persists the accepted value;
- the **port-9005 frames** are public protocol, byte-identical to the
  open-source JMGO control projects;
- the advertisement layout and manufacturer constants are model constants of
  the IRIS Ultra generation.

No packet captures, no ADB, no bond keys, and no scanning of the remote
required (an optional scanner-app shortcut is noted in
[docs/portability.md](docs/portability.md)).

## Repository map

- [docs/mechanism.md](docs/mechanism.md) — why an advertisement wakes the
  beamer: the MediaTek WoBLE filter, chip vs host acceptance layers, why the
  payload must be complete, why the sender does not matter
- [docs/advertisement.md](docs/advertisement.md) — the 31-byte press
  fingerprint byte by byte, counter chain semantics, HCI command reference
- [docs/wake.md](docs/wake.md) — both wake backends (D-Bus, direct HCI),
  counter sweep semantics, timing, verification
- [docs/experiment-dbus-advertising.md](docs/experiment-dbus-advertising.md) —
  validation record of the D-Bus backend: on-air ground truth, BlueZ
  integration notes, debugging notes
- [docs/sleep.md](docs/sleep.md) — the port-9005 control channel and the
  power-off macro, boot-timing trap, full hands-free power cycle
- [docs/portability.md](docs/portability.md) — what is per-unit vs
  model-constant; setup for a new unit without any forensics
- [docs/monitoring-and-troubleshooting.md](docs/monitoring-and-troubleshooting.md) —
  verifying what goes on air, symptom → cause → fix table, hard-won traps
- [tools/](tools/) — four tools (Python ≥ 3.11, configured via `config.toml`):
  `jmgo_wake_dbus.py` (wake via BlueZ D-Bus — **no root**, needs `jeepney`),
  `jmgo_wake.py` (wake via direct HCI — stdlib-only, byte-exact, needs
  privileges), `jmgo_sleep.py` (power off over port 9005) and
  `jmgo_status.py` (ping + port-9005 check) — the last two stdlib-only

## Related projects & how this differs

- [akantifirst/JMGO-MQTT-Remote](https://github.com/akantifirst/JMGO-MQTT-Remote)
  — ESP32 firmware (NimBLE wake burst + 9005 key navigation) driven over
  MQTT/Home Assistant; targets JMGO N1/N1S/N1 Ultra; requires flashing an
  ESP32 and running an MQTT broker. *This repo*: pure Linux, no extra
  hardware, and focused on documenting *why* it works — the MediaTek WoBLE
  wake filter, the two-layer (chip vs host) acceptance, and the counter-chain
  semantics — validated on the IRIS Ultra generation.
- [monotykamary/jmgo-controller](https://github.com/monotykamary/jmgo-controller)
  — TypeScript CLI/library for JMGO projectors running Bonfire OS (validated
  on S901): LAN 9005 remote keys, volume, discovery, ADB, scrcpy mirroring,
  Play delivery. It controls the *awake* beamer and has no BLE deep-standby
  wake path. *This repo*: the complementary hard problem — waking from deep
  standby — plus the standby-mechanism documentation.

Both are complementary prior art, and the source of the byte-identical 9005
key frames used here.

## Provenance

Reverse-engineered and validated 2026-12-19 against a JMGO IRIS Ultra (MTK
MT7961 standby chipset, "GoogleTV1234") and a Raspberry Pi 4 (Cypress CYW43455
BT, BlueZ 5.82, kernel 6.18). The advertisement fingerprint was captured raw
from a real remote press with btmon; wakes were then re-derived and validated
*without* any per-unit captured data — from the Pi's own address (no
spoofing), with a counter continued from the chain. The port-9005 frames are
public protocol, byte-identical to the open-source JMGO control projects
listed above.

## Disclaimer

Unofficial project — not affiliated with JMGO. Use it on your own hardware.
Provided under the MIT license.

## Note on identifiers

All identifiers in the docs are placeholders: the IP address is an RFC 5737
documentation address (`192.0.2.50`), the MAC addresses are dummies, and the
device names are invented. Substitute your own unit's values in `config.toml`.
