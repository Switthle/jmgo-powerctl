# Sleep procedure (port 9005 control channel)

The projector exposes a plaintext control channel on **TCP port 9005** while it
is awake. A short navigation macro over this channel triggers the power-off
sequence: open the OSD menu, move one entry down, confirm — which lands on the
"power off" action.

These frames are **public protocol knowledge**, not captured secrets: they are
byte-identical to the open-source JMGO control projects
([akantifirst/JMGO-MQTT-Remote](https://github.com/akantifirst/JMGO-MQTT-Remote),
[monotykamary/jmgo-controller](https://github.com/monotykamary/jmgo-controller)),
which drive the same power-menu navigation (and many more keys) over the same
port.

## The macro

Three key taps, each a press frame followed by its release frame, sent as raw
hex over the socket:

| Key | Press frame | Release frame |
|---|---|---|
| MENU | `0912070a0508db0f1001` | `0912070a0508db0f1000` |
| DOWN | `0812060a0408141001` | `0812060a0408141000` |
| OK | `0812060a0408171001` | `0812060a0408171000` |

Frame anatomy (inferred from the byte patterns, not from documentation): first
byte = remaining length, then a per-key payload whose last two bytes are the
2-byte key code (`0FDB` = menu, `14` = down, `17` = ok — only the down and ok
codes are single-byte) followed by `10` and a press/release flag (`01`/`00`).
The exact bytes are what matter; they are reproduced verbatim from a working
implementation.

Timing inside a tap: press frame → 0.12 s → release frame. Between keys:
0.8 s after menu, 0.5 s after down, then ok.

> **Boot-timing trap:** the keys are ignored while the beamer is still
> booting. A macro fired ~30 s after a wake did nothing (no menu appeared);
> fired ≥60–90 s after wake, or from the home screen, it works every time.
> If in doubt, check the screen state first — a mis-timed macro navigates
> *something*, just not the power menu.

## The sleep tool

The canonical implementation is [`tools/jmgo_sleep.py`](../tools/jmgo_sleep.py)
— stdlib-only Python (≥ 3.11) that reads the beamer's IP from `config.toml`
and sends exactly the frames and timing described above. With `--verify` it
waits until port 9005 stops accepting connections (up to `--verify-timeout`,
default 30 s) before reporting:

```bash
python3 tools/jmgo_sleep.py --verify
```

`--verify` confirms the shutdown, not deep standby: afterwards confirm the
full power-down (ping dead *and* 9005 closed) with
`python3 tools/jmgo_status.py` — see "Verification" below.

## Verification

Sleep takes ~10–20 s after the macro:

```bash
ping -c1 -W1 192.0.2.50            # goes dead
timeout 1 bash -c "exec 3<>/dev/tcp/192.0.2.50/9005"   # port closes
```

Note the ordering pitfall: right after sending the macro the beamer is still
shutting down — ping may still answer while 9005 already refuses connections.
Wait for *both* to be down before assuming deep standby.

## Full hands-free power cycle

```text
awake ──(9005 macro)──▶ shutting down ──(~20 s)──▶ deep standby
deep standby ──(~60–85 s settle)──▶ filter armed ──(BLE press, docs/wake.md)──▶ awake
```

Sleep, wait ~90 s (settling window plus margin) for the wake filter to arm,
then run the wake tool — `python3 tools/jmgo_wake_dbus.py` (D-Bus backend,
no root; or `tools/jmgo_wake.py` given privileges, see
[wake.md](wake.md)). The
result is a fully unattended power cycle — validated end-to-end on the
reference setup.
