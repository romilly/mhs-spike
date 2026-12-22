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

The third experiment, in [pi_logic/](pi_logic/README.md), is an 8-channel logic analyzer.
A Pico 2 samples by PIO and DMA at up to 75 MHz into a 384 KB ring and runs a trigger engine with pattern,
edge, sequence and pulse-width triggers. A Pi Zero 2 W talks to the Pico over USB and runs
a Device Connect driver that lets Claude set triggers and read captures. Its logic is tested
on Linux, including the firmware's protocol code run against a simulated signal. The
firmware builds but hasn't been run on a board yet.
