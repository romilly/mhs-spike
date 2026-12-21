# pi_logic: a logic analyzer that Claude can drive

`pi_logic` is an 8-channel logic analyzer built from a Raspberry Pi Pico W and a Raspberry
Pi Zero 2 W. The Pico samples by PIO and DMA, with no jitter, at up to 25 MHz into a 128 KB
ring and runs the trigger engine. The Pi talks to it over USB and runs a Device Connect
driver, so Claude can discover the analyzer, configure it, set triggers and read captures
through the Device Connect MCP bridge (see
[../docs/lazydoro-device-connect.md](../docs/lazydoro-device-connect.md)).

Without a Pico, the Pi can also sample by itself, using its own DMA (`--direct`). That path
manages 1 MHz and has more jitter.

**Status:** the trigger engine, the Pico's command protocol and the Pi side are tested on
Linux (98 tests). Those tests include the firmware's session code, built for Linux with a
simulated signal. The Pico firmware builds (`pi_logic_pico.uf2`), but neither it nor the
Pi DMA code has run on hardware yet.

## Architecture

```
 signals ─► Pico W (RP2040)                              Pi Zero 2 W
            PIO: in pins, 8  ──DMA──► 128 KB ring         PicoLink (USB serial)
            2nd DMA channel restarts the ring             PicoAnalyzer
            lt_session: commands + trigger engine ─USB─►  LogicAnalyzerDriver ─Device Connect─► MCP bridge ─► Claude
```

| Path | What it is |
|---|---|
| `c/lt_trigger.[ch]` | Trigger engine: patterns, edges, sequences, counts, pulse width. Shared by the Pico and the Pi |
| `c/lt_rle.[ch]` | Run-length encoding for sending captures over USB |
| `c/lt_session.[ch]` | The front end's JSON-lines protocol and capture state machine, over a small hardware interface |
| `pico/` | Pico W firmware: PIO program, DMA ring, USB. Uses `lt_session` |
| `sim/sim_main.c` | `lt_session` on Linux with a simulated signal, for the tests |
| `c/la_core.[ch]`, `c/la_dma.[ch]` | Pi-only DMA sampler (`--direct`) |
| `src/pi_logic/` | Python: `pico_link`, `pico_analyzer`, `analyzer` (direct), `trigger`, `formats`, `driver`, `runner`, `check` |

**Capture on the Pico.** The PIO program is a single instruction, `in pins, 8`, run every
`clkdiv` system clocks: 125 MHz / 5 = 25 MHz at most, and always a whole divider, so
there is no fractional jitter. Autopush packs four samples per word. DMA writes words into
the ring. At the end of the ring it chains to a second channel, which writes the ring's start
address into the first channel's trigger register, so sampling never stops or gaps. A
lap-counting interrupt keeps the sample count exact.

**Triggers.** The main loop feeds new samples to the trigger engine. The engine skips
runs of identical samples cheaply, so its speed depends on how busy the signals are, not on
the sample rate. It finds the exact trigger sample. If it falls more than a ring behind, or
the capture window is overwritten before sampling stops, the capture fails with an
overrun message instead of returning bad data.

## Triggers

A simple trigger is one character per channel, channel 0 first: `x` any, `0` low, `1` high,
`r` rising, `f` falling, `e` either edge. `"xf1"` fires when channel 1 falls while channel 2
is high. `""` fires at once.

A complex trigger is a list of up to four stages, each a `match` or a `pulse`:

```json
[{"match": "f"}, {"match": "xf", "within_us": 5}]
```
fires when channel 1 falls within 5 µs after channel 0 falls.

```json
[{"pulse": {"channel": 0, "level": 1, "max_us": 1}}]
```
fires on a glitch: a high pulse on channel 0 of at most 1 µs.

```json
[{"pulse": {"channel": 2, "level": 0, "min_us": 8.5, "max_us": 8.9, "outside": true}}]
```
fires on a timing violation: a low pulse that is not 8.5 to 8.9 µs long.

```json
[{"match": "r", "count": 9}]
```
fires on the ninth rising edge of channel 0.

Every stage can have `count` (hits needed) and, after the first, `within_us`. If a
stage isn't done within that deadline after the previous one, the sequence starts again.
A `match` stage hits when its condition becomes true. A `pulse` stage hits at the edge that
ends the pulse. Each stage only looks at samples after the previous stage completed.

## Device Connect interface

Device type `logic_analyzer`, labels `category: [instrument, sensor]`, `modality: logic`,
device id `<hostname>-logic`.

| RPC | What it does |
|---|---|
| `get_config()` | Front end, pins, requested and actual rate, max rate, ring size, largest capture |
| `configure(pins, sample_rate_hz)` | Only while idle. With a Pico, pins are consecutive (default GP2–GP9) and the rate is up to 25 MHz (default 10 MHz) |
| `arm(trigger \| stages, pre_samples, post_samples, timeout_s)` | Start sampling and wait for the trigger |
| `run()` / `snapshot(samples, format)` | Sample continuously, then grab the latest samples |
| `stop()` | Stop; a finished capture is kept |
| `get_status()` | `idle`, `running`, `armed` or `triggered`, the trigger stage reached, the last error |
| `get_capture(format, start, count, channels, max_edges, width)` | Read the last capture |

Events: `capture_complete(samples, trigger_index, sample_rate_hz)` and
`capture_failed(reason)`.

Capture formats, with times in µs from the trigger:

- `summary` gives per-channel levels, transitions, time spent high, frequency and the
  shortest pulse.
- `edges` gives edge times per channel.
- `text` gives a drawn timeline.
- `raw` gives base64 bytes, with bit n = channel n.

## Pico ↔ Pi protocol

JSON lines over USB CDC. The full list is in `c/lt_session.h`. Triggers go over the wire
in samples, and the Pi converts µs using the actual rate. `read` returns a header line with
`"bytes": M` followed by M bytes of RLE data: a sample byte, then the run length as a
LEB128 varint.

## Hardware

- **Pico W:** probe inputs on GP2–GP9 by default, any 8 consecutive GPIOs up to GP15–GP22
  (GP23–25 belong to the wireless chip). Inputs are **3.3 V only**; put a 74LVC245 (or
  similar 5 V tolerant buffer) and series resistors in front if you probe 5 V logic. Share
  ground with the circuit under test.
- **Link:** a USB cable from the Pico to the Pi Zero 2 W's data port (the inner micro-USB,
  through an OTG adapter). The Pico then shows up as `/dev/ttyACM0`, and the Pi powers it.

## Setting up

Flash the Pico: hold BOOTSEL, plug it in, and copy `pi_logic_pico.uf2` onto the drive
that appears. To build the firmware yourself:

```bash
export PICO_SDK_PATH=~/pico-sdk          # pico-sdk 2.x
cmake -S pi_logic/pico -B build/pico && cmake --build build/pico
```

On the Pi:

```bash
cd ~/git/active/mhs-spike/pi_logic
make                                       # builds the C library used through ctypes
~/.venv/bin/pip install -e '.[dc,pico]'    # or uv pip install
~/.venv/bin/python -m pi_logic.check       # Pico info, channel summary and timeline
```

Run it as a Device Connect device:

```bash
ZENOH_LISTEN=tcp/0.0.0.0:7447 DEVICE_CONNECT_ALLOW_INSECURE=true \
    ~/.venv/bin/python -m pi_logic.runner --location bench
```

`scripts/pi-logic.service` is a systemd unit for this. Add `--direct` to use the Pi's own
DMA. That needs root, and see the notes below. On the workstation, point an MCP bridge
at the Pi with `ZENOH_CONNECT=tcp/<pi-hostname>.local:7447`, as `.mcp.json` does for
lazydoro.

### Notes on the Pi-only DMA path (`--direct`)

This path paces a chain of DMA control blocks with the PWM FIFO, the way pigpio does, up
to 1 MHz on any 8 GPIOs (default 20–27). It needs root for `/dev/mem` and `/dev/vcio`. It
also needs audio off (`dtparam=audio=off`), because it uses the PWM. It uses DMA channel 10
(`--dma-channel`), and about 4.3 MB of VideoCore memory for the default 65,536-sample ring.

## Development

Tests run on any Linux host. They build the C library and the simulator with `make` first.

```bash
cd pi_logic
pip install -e '.[dc,pico,test]'
pytest
```

## Not done yet

Web GUI, protocol decoding (for example with `libsigrokdecode`), pattern generation and
fault injection on spare PIO state machines, and stimulus safety interlocks.
