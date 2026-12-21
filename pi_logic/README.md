# pi_logic: a Pi Zero 2 W logic analyzer that Claude can drive

`pi_logic` turns a Raspberry Pi Zero 2 W into an 8-channel logic analyzer. DMA copies the
GPIO level register into a ring buffer at a steady rate (up to 1 MHz). Python, calling the
C code through `ctypes`, sets triggers, watches the ring, and cuts out the window around
the trigger. A Device Connect driver makes the analyzer discoverable, so Claude can
configure it, arm triggers and read captures through the Device Connect MCP bridge (see
[../docs/lazydoro-device-connect.md](../docs/lazydoro-device-connect.md) for the bridge).

**Status:** the trigger, ring and capture logic, the output formats and the Device Connect
driver are tested on Linux with a fake sampler. The DMA code (`c/la_dma.c`) builds but has
not yet been run on a Pi. Start with `python -m pi_logic.check` (below).

## How it works

```
GPIO pins ──► GPLEV0 ──DMA──► ring of 32-bit words (uncached, from the VideoCore mailbox)
                ▲                     │
     PWM FIFO DREQ paces each sample   │  la_find_trigger / la_pack  (C, via ctypes)
                                      ▼
                         LogicAnalyzer.poll()  (Python thread, every 2 ms)
                                      │
                         Capture: 1 byte per sample, bit n = channel n
                                      │
                         LogicAnalyzerDriver  ──Device Connect──►  MCP bridge  ──►  Claude
```

- **Capture (C, `c/la_dma.c`).** Two DMA control blocks per sample. The first writes a
  dummy word into the PWM FIFO and waits for the PWM DREQ, so the PWM clock sets the pace
  (PLLD 500 MHz / 50 = 10 MHz, one FIFO word per `range` clocks). The second copies
  `GPLEV0` into the next ring slot. The last block links to the first, so the ring runs
  until stopped. The write position comes from the channel's `CONBLK_AD` register.
- **Trigger search and packing (C, `c/la_core.c`).** Hardware-free functions that pack raw
  GPIO words into channel bits and search a ring range for a trigger. They run at C speed,
  and they are what the tests exercise.
- **Control (Python, `src/pi_logic/analyzer.py`).** Follows the DMA write position, scans
  new samples for the trigger, waits for the post-trigger samples, stops the DMA and copies
  the window out. It reports overruns and timeouts instead of returning bad data.
- **Agent interface (Python, `src/pi_logic/driver.py`).** Device Connect RPCs and events.

## Device Connect interface

Device type `logic_analyzer`, labels `category: [instrument, sensor]`, `modality: logic`.
The device id defaults to `<hostname>-logic`.

| RPC | What it does |
|---|---|
| `get_config()` | Pin map, requested and actual sample rate, buffer size, largest capture |
| `configure(pins, sample_rate_hz, buffer_samples)` | Only while idle. Defaults: GPIO 20–27, 1 MHz, 65536 samples |
| `arm(trigger, pre_samples, post_samples, timeout_s)` | Start sampling and wait for the trigger |
| `run()` / `snapshot(samples, format)` | Sample continuously, then grab the latest samples |
| `stop()` | Stop sampling; a finished capture is kept |
| `get_status()` | `idle`, `running`, `armed` or `triggered`, plus the last error |
| `get_capture(format, start, count, channels, max_edges, width)` | Read the last capture |

Events: `capture_complete(samples, trigger_index, sample_rate_hz)` and
`capture_failed(reason)`.

**Triggers** are one character per channel, channel 0 first: `x` any, `0` low, `1` high,
`r` rising, `f` falling. `"r"` fires when channel 0 rises; `"xf1"` fires when channel 1
falls while channel 2 is high; `""` fires at once. Triggers are only looked for once
`pre_samples` samples are in, so the pre-trigger part of a capture is always real data.

**Capture formats**, all with times in µs from the trigger (negative before it):

- `summary`: per channel, the initial and final level, number of transitions, fraction of
  time high, frequency from the rising edges, and the shortest pulse. Start here.
- `edges`: per channel, the initial level and the times of each edge (levels alternate),
  capped at `max_edges`.
- `text`: a drawn timeline, `-` high, `_` low, `|` one or more edges in that column, with
  a `^ trigger` marker.
- `raw`: the bytes, base64, one byte per sample.

A typical session from Claude: `configure(pins=[17, 27], sample_rate_hz=200000)`, then
`arm(trigger="f", pre_samples=1000, post_samples=20000, timeout_s=10)`, wait for
`capture_complete` (or poll `get_status`), then `get_capture(format="summary")` followed by
`get_capture(format="edges", start=..., count=...)` to zoom in.

## On the Pi

Inputs are **3.3 V only**. Do not connect 5 V signals without a level shifter, and share
ground with the circuit under test.

```bash
sudo apt install build-essential
cd ~/git/active/mhs-spike/pi_logic
make                                  # builds src/pi_logic/liblogic.so
~/.venv/bin/pip install -e '.[dc]'    # or uv pip install, in the Device Connect venv
sudo ~/.venv/bin/python -m pi_logic.check --rate 1000000
```

`check` samples for a second, prints the requested and measured sample rates, and shows a
summary and timeline of each channel. Wire a known signal to GPIO 20 (for example a PWM
output from another pin) to see it.

Then run the analyzer as a Device Connect device:

```bash
sudo ZENOH_LISTEN=tcp/0.0.0.0:7447 DEVICE_CONNECT_ALLOW_INSECURE=true \
    ~/.venv/bin/python -m pi_logic.runner --location bench
```

`scripts/pi-logic.service` is a systemd unit for the same thing. On the workstation, point
an MCP bridge at it the way `.mcp.json` does for lazydoro, with
`ZENOH_CONNECT=tcp/<pi-hostname>.local:7447`.

### Things that may need adjusting on real hardware

- **Root.** `/dev/mem` and `/dev/vcio` need it.
- **PWM is taken over.** Analogue audio uses the PWM, so set `dtparam=audio=off` in
  `/boot/firmware/config.txt` if audio is on. PWM pins are not driven; only the clock and
  FIFO are used.
- **DMA channel.** The default is 10, which other DMA projects use safely on the BCM2837.
  If the kernel or another program uses it, pick another with `--dma-channel`.
- **Memory.** Each sample needs 68 bytes of VideoCore memory (two 32-byte control blocks
  and the 4-byte sample), so the default 65536-sample ring takes about 4.3 MB. If the
  mailbox refuses, use a smaller buffer or raise `gpu_mem`.
- **Rate.** The design follows pigpio's DMA sampling, which manages 1 µs. The first ~16
  samples after a start come quickly while the PWM FIFO fills, so they are not evenly
  spaced; this only affects the start of the ring.
- **Poll latency.** The ring holds `buffer_samples / rate` seconds (65 ms at 1 MHz). The
  capture window can use 7/8 of the ring, leaving the rest as slack for the Python poller.
  If the poller falls behind, the capture fails with an overrun message instead of
  returning damaged data.

## Development

Tests run on any Linux host, without a Pi. They build the library with `make` first.

```bash
cd pi_logic
pip install -e '.[dc,test]'
pytest
```

The driver tests are skipped when `device-connect-edge` is not installed.
