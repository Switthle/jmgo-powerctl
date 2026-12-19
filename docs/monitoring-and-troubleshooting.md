# Monitoring, verification and troubleshooting

## Watching the air (passive)

A passive BLE watcher on the Pi logs every advertisement in the open,
including the real remote's presses (which carry the counter):

```text
2026-12-19T13:20:38.256 MFG AA:BB:CC:DD:EE:FF rssi=-65 cid=0x0046 data=46bc9a78563412ffffffff43524b544d
```

`data` = manufacturer payload: counter `46`, then beamer MAC `bc9a78563412`,
`ffffffff`, `43524b544d`. This is how the counter chain is tracked for
automation (see the counter rules in [advertisement.md](advertisement.md)) —
it is also the easiest way to read the current chain position without
sweeping.

Implementation sketch (BlueZ/Bleak, detection callback on manufacturer data):
scan continuously, log `manufacturer_data` and `service_data` per device.
Two operational requirements learned the hard way:

- **Self-heal after adapter bounces.** A scanner started before a bluetoothd
  restart goes silently deaf — the process looks alive but never sees a frame
  again. Add a staleness watchdog: if no frame for ~45 s (this air is never
  truly quiet), tear the scanner down and reopen it. Bleak's callback-driven
  scanner hangs rather than errors in this case, so a timeout-based restart is
  the only reliable remedy.
- **The watcher can never hear the Pi's own transmissions** — one radio cannot
  receive itself. Verifying own on-air presence requires `btmon` (below),
  never the watcher.

## Verifying what goes on air

```bash
sudo btmon
```

What to look for during a wake:

- `LE Set Advertise Enable … Advertising: Enabled` — the advertiser is on.
  **Grep trap:** btmon names it "Set Advertise **Enable**" (OCF 0x000A);
  searching for "Advertising Enable" finds nothing.
- `LE Set Advertising Data` with the 31 bytes; btmon decodes the structures
  (Flags 0x05, Appearance Remote Control, HID service UUID, MediaTek company
  data) — a handy visual check that the payload is complete.

Under the **D-Bus wake backend**, btmon shows a different flow — the MGMT
Add-Advertising command with kernel-composed flags instead of the raw HCI
sequence; the on-air ground truth for that path is recorded in
[experiment-dbus-advertising.md](experiment-dbus-advertising.md).

There is no adapter-identity bookkeeping any more: the burst uses the
adapter's own address, so `hciconfig` / `Read BD_ADDR` checks are only
relevant to the (unnecessary) spoofing route.

## Beamer-side status

```bash
python3 tools/jmgo_status.py
```

or the raw one-liners (substitute your beamer's IP):

```bash
ping -c1 -W1 192.0.2.50                                        # network up?
timeout 1 bash -c "exec 3<>/dev/tcp/192.0.2.50/9005" && echo open   # awake?
```

Port 9005 is open **only while fully awake** — it is the definitive
wake-success signal (a resume without completion opens nothing).

## Symptom → cause → fix

| Symptom | Cause | Fix |
|---|---|---|
| No resume at all | advertising never enabled | btmon must show `Advertise Enable → Enabled`; the classic bug is using OCF `0x0005` (Random Address) instead of `0x000A` — it fails silently with a 1-byte parameter |
| No resume, advertising verified on air | still inside the settling window (~60–85 s after sleep entry) | keep pressing — the wake filter only exists once deep suspend completes |
| Resume happens (network up briefly) but screen stays dark, re-sleeps | **incomplete payload**: MFG-only 19-byte advertisement passes the radio filter but the host rejects it | use the full 31-byte clone (flags + appearance + HID UUID + MFG) — this converted a day of flaky "transients" into a deterministic wake |
| No wake with the full payload, repeated | **counter outside the acceptance window** — fixed value, or far ahead of the chain (measured: ~+12 rejected, +1-per-press accepted) | advance the counter by exactly 1 per press; on first run let the sweep run (≤256 presses); see [advertisement.md](advertisement.md) |
| No wake, payload and counter verified correct | counter chain desynced by the physical remote's presses in the meantime | delete the counter state file and let the sweep rediscover; it self-corrects |
| Counters on air look wrong (`2f` instead of `47`) | `printf "%02x" "47"` parses the string as **decimal** → hex `2f` | use literal hex strings in loops, or pass true integers to `printf` |
| Sleep macro does nothing (no menu appears) | beamer was still booting — the 9005 keys are ignored before the UI is up (observed when fired ~30 s after a wake) | fire the macro ≥60–90 s after the wake / from the home screen; verify the screen state first |
| Watcher blind after a hunt | bluetoothd stop/start kills its scan without killing the process | staleness watchdog in the watcher (reopen after ~45 s of silence); or restart your watcher service |
| Beamer deaf even to the real remote | deep standby state wedged | let it settle (~1 min); worst case unplug from mains ~10 s — validated as the reset of last resort |
| `hcitool cmd` hangs the whole script | adapter mid-restart | call with output redirected and after a settle delay; avoid running HCI commands concurrently with bluetoothd restarts |
| `sudo -n hcitool` fails (permission denied / a password is demanded) | no passwordless-sudo rule for `hcitool` | add the sudoers drop-in from [wake.md](wake.md) (Tier 1) or apply the `setcap` alternative (Tier 2) |
| D-Bus wake: `org.bluez is not on the system bus` | bluetoothd not running | `systemctl status bluetooth`; start it, verify the adapter is powered |
| D-Bus wake: `org.bluez.Error.NotReady` | adapter down | `bluetoothctl power on` (may need a privileged session once) |
| D-Bus wake: `org.bluez.Error.NotPermitted` | advertising-instance limit reached / stale registration | restart bluetoothd to clear stale instances |

## Safety notes

- Run one wake at a time; concurrent bursts from two script instances
  interleave HCI state and race each other's cleanup.
- The wake burst is connectable (`ADV_IND`): an awake beamer may briefly
  attempt to connect to the advertiser during its resume. That is harmless —
  the wake completes without any connection being served.
