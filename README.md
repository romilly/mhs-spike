# mhs-spike

Workstation side of experiments with MHS and Arm's open-source
[Device Connect](https://github.com/arm/device-connect).

The first experiment lets Claude Code read the state of
[lazydoro](https://github.com/romilly/tdd-lazydoro), a Raspberry Pi pomodoro timer, over
the Device Connect MCP bridge. See
[docs/lazydoro-device-connect.md](docs/lazydoro-device-connect.md) for what was built,
how to set it up, and the problems we hit along the way.

The second experiment, in [pico/](pico/README.md), is `dc_pico`: a small C library on
zenoh-pico that makes a Raspberry Pi Pico 2 W a Device Connect device. It is tested on
Linux against the real Device Connect packages and the MCP bridge. Its Pico 2 W demo
firmware builds but hasn't been run on a board yet.

The third experiment, in [pi_logic/](pi_logic/README.md), is an 8-channel logic analyzer
for a Raspberry Pi Zero 2 W. C code samples the GPIO pins by DMA into a ring buffer, Python
sets triggers and cuts out captures, and a Device Connect driver lets Claude configure it
and read the results. Its logic is tested on Linux; the DMA code hasn't been run on a Pi
yet.

## Installation

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
pip install -e .
```

`.mcp.json` registers the Device Connect MCP bridge with Claude Code when it is started in
this directory.

## Development

```bash
pip install -e .[test]
pytest
```