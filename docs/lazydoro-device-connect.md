# Making lazydoro discoverable with Device Connect

*18 December 2026*

This records how [lazydoro](https://github.com/romilly/tdd-lazydoro), a Raspberry Pi
pomodoro timer, became a device on Arm's open-source
[Device Connect](https://github.com/arm/device-connect) mesh, and how Claude Code was then
able to ask it what state it is in.

## What we ended up with

```
 lazymk4 (Pi Zero 2 W)                trend (Ubuntu laptop)
 ┌──────────────────────┐   Zenoh    ┌────────────────────────────┐
 │ tdd-lazydoro         │  tcp/7447  │ device-connect MCP bridge  │
 │ LazydoroDriver       │◄──────────►│ (device_connect_agent_tools│
 │ device-connect-edge  │    D2D     │  .mcp, stdio)              │
 └──────────────────────┘            │          ▲                 │
                                     │          │ MCP             │
                                     │     Claude Code            │
                                     └────────────────────────────┘
```

* No broker or registry. The Pi runs in device-to-device (D2D) mode.
* Claude Code sees four meta-tools (`describe_fleet`, `list_devices`,
  `get_device_functions`, `invoke_device`) and can call lazydoro's RPCs.

## The lazydoro device

Code: [tdd-lazydoro PR #1](https://github.com/romilly/tdd-lazydoro/pull/1).

| Item | Value |
| --- | --- |
| `device_type` | `pomodoro_timer` |
| device id | the Pi's hostname, `lazymk4` |
| labels | `category: [timer, sensor]`, `location: home/office/desk`, `modality: presence` |
| RPCs (`direction: read`) | `get_state`, `get_settings`, `get_distance` |
| events (`safety: informational`) | `presence_changed`, `pomodoro_started`, `pomodoro_abandoned`, `break_due`, `break_started`, `break_over` |

The driver runs the existing `ClockWatcher.tick()` from a `@periodic(1s)` routine. A
`PomodoroListener` turns each state transition into an `@emit` event. MQTT was removed.
The work also fixed a bug where breaks always lasted 5 minutes.

## Setting up the Pi (32-bit Raspberry Pi OS, Python 3.9)

`device-connect-edge` needs Python 3.11 or later, so we used a uv-managed Python 3.12:

```bash
uv venv --python 3.12            # creates ~/.venv
source ~/.venv/bin/activate
sudo apt install -y build-essential libffi-dev libsodium-dev   # cffi/pynacl build from source on armv7
cd ~/git/active/tdd-lazydoro
SODIUM_INSTALL=system uv pip install -r requirements-dc.txt    # includes gpiod for Blinka
cd src
ZENOH_LISTEN=tcp/0.0.0.0:7447 DEVICE_CONNECT_ALLOW_INSECURE=true python runner.py
```

Zenoh publishes `armv7l` wheels, so only `cffi` and `pynacl` needed compiling.

## Setting up the workstation

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
```

`.mcp.json` in this repo registers the bridge for Claude Code. Start Claude Code in this
directory and check `/mcp`.

Quick check without Claude:

```python
from device_connect_agent_tools import connect, discover, invoke
connect()
print(discover('device(category:timer)'))
print(invoke('device(lazymk4).function(get_state)', {}))
```

## Gotchas we hit

1. **The MCP bridge ignores D2D scouting.** `connect()` in agent-tools uses multicast
   scouting when no endpoint is set, but the bridge defaults to `tcp/localhost:7447` and
   fails when no router is running. Fix: the Pi listens on a fixed port (`ZENOH_LISTEN`),
   and the bridge gets `ZENOH_CONNECT=tcp/lazymk4.local:7447` and
   `DEVICE_CONNECT_DISCOVERY_MODE=d2d`.
2. **The bridge crashes with `mcp` 2.x.** The `[mcp]` extra only asks for `fastmcp>=1.0`,
   which today resolves to fastmcp 4.2.10 and mcp 2.3.0. The bridge then fails with
   `'LowLevelServer' object has no attribute 'subscribe_resource'`. Pinning
   `fastmcp==3.4.16` and `mcp==1.30.0` works. An upstream issue is to be filed.
3. **Blinka can't install `gpiod` itself into a uv venv** (uv venvs have no pip). Install
   `gpiod>=2.2.2,<3` explicitly.
4. **`Errno 121` from the VL53L0X at startup** happened when a previous `runner.py` was still
   running and holding the sensor. Stop the old process first.
5. `discover_devices()` and `invoke_device()` still work but are deprecated in favour of
   selector-based `discover()` and `invoke()`.
