# Wake procedure

Proven end-to-end, repeatedly, unattended: the projector woke to a full screen
with no user input. **No address spoofing, no bond, no keys, no knowledge of
the remote** — the burst is sent from the waking machine's own Bluetooth
address.

## Preconditions

- A Linux machine with a Bluetooth adapter that can run raw HCI commands
  (`hcitool`). The reference implementation is a Raspberry Pi 4 (Cypress
  CYW43455).
- The beamer is in deep standby (asleep for more than ~1½ minutes, network
  dead: ping fails, port 9005 closed).
- You know the beamer's Bluetooth address (one-time setup,
  [portability.md](portability.md)).
- The counter chain position — on the first run, unknown: the tool sweeps
  (see the counter note below).

## The wake tool

The canonical implementation is [`tools/jmgo_wake.py`](../tools/jmgo_wake.py) —
a stdlib-only Python script (≥ 3.11) that reads `config.toml` (copy it from
`config.example.toml`). It takes the beamer's Bluetooth address in device
order and converts it to wire order itself, sweeps the counter automatically
on the first run, and persists the accepted value in a state file so later
wakes start one past it.

```bash
python3 tools/jmgo_wake.py
```

**Privileges:** the tool calls `sudo -n hcitool` internally — configure
passwordless sudo for `hcitool` (preferred), or run the tool itself under
`sudo`. Beware: under `sudo`, `HOME` becomes `/root`, so the default state
file (`~/.cache/jmgo-powerctl/wake-counter`) lands in root's home and later
non-root runs cannot see it — every invocation re-sweeps (~12 min). If you
run the whole tool under sudo, set `[wake] state_path` in `config.toml` to an
absolute, user-owned path.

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
[advertisement.md](advertisement.md). Consequences for the tool:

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
| first ~60–85 s after the beamer went to sleep | presses are dropped — the beamer is still settling into deep suspend; the tool keeps sweeping harmlessly |
| first press after settling, with an in-window counter | host resumes; network up within ~2 s |
| +2 s | control port 9005 opens, **screen lights** — fully awake |
| tool exit | nothing to clean up |

The tool's default loop of 300 presses at ~2.7 s each (≈ 13½ min) covers a
full 256-value sweep *plus* the settling window with margin; the tool exits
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
`LE Set Advertising Data`. (A passive scanner on the same radio can never hear
the machine's own transmissions — see
[monitoring-and-troubleshooting.md](monitoring-and-troubleshooting.md).)
