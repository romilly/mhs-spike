# dc_pico: Device Connect on a Raspberry Pi Pico 2 W

`dc_pico` is a small C library that lets a microcontroller join a
[Device Connect](https://github.com/arm/device-connect) mesh as a device, in the same
brokerless D2D mode that lazydoro uses. It sits on
[zenoh-pico](https://github.com/eclipse-zenoh/zenoh-pico), which supports the Pico W and
Pico 2 W, and speaks the wire format that `device-connect-edge` 0.2.5 uses. The
`device-connect-agent-tools` MCP bridge and `discover()` / `invoke()` therefore see it as
an ordinary device.

| Path | What it is |
| --- | --- |
| `dc_pico/` | The library: `dc_pico.h`, `dc_pico.c` (about 350 lines) |
| `third_party/cJSON/` | cJSON 1.7.19 (MIT), vendored |
| `linux_demo/` | A counter device that runs on Linux, for testing without hardware |
| `pico2w_demo/` | Pico 2 W firmware: temperature, on-board LED, uptime |
| `../tests/test_dc_pico_interop.py` | Tests of the Linux demo against the real Python packages |

## What a device has to do

Everything is JSON on Zenoh keys under `device-connect/<tenant>/` (the tenant is `default`):

| Key | Direction | Content |
| --- | --- | --- |
| `<id>/presence` | put, 2 Hz for 10 s then every 5 s | device id, capabilities, identity, status, `"d2d": true` |
| `discovery/probe` | subscribe | reply with an immediate presence |
| `<id>/cmd` | queryable | JSON-RPC 2.0 request in, response out |
| `<id>/event/<name>` | put | JSON-RPC 2.0 notification |
| `<id>/heartbeat` | put, every 5 s | `{"device_id", "ts"}` |
| `<id>/presence` with `"departing": true` | put, on stop | removes the device from peers at once |

Peers drop a device after 30 s without presence. The capabilities object has the same
shape as `DeviceCapabilities.model_dump()`. The library builds it from what you register.

## Using the library

```c
static cJSON *get_temperature(const cJSON *params, void *user, const char **error) {
    cJSON *r = cJSON_CreateObject();
    cJSON_AddNumberToObject(r, "celsius", read_temp());
    return r;                      /* or: *error = "sensor busy"; return NULL; */
}

dc_device_init(&dev, "pico-1", "pico2w_demo");
dc_set_labels(&dev, "{\"category\": [\"sensor\"]}");
dc_add_rpc(&dev, "get_temperature", "Read the chip temperature", NULL, get_temperature, NULL);
dc_add_event(&dev, "led_changed", "The LED was switched", "{\"type\":\"object\", ...}");
dc_start(&dev, z_loan(session));   /* your app opens the zenoh session */
for (;;) { dc_poll(&dev); sleep_ms(100); }
...
dc_emit(&dev, "led_changed", payload);
```

Parameter and payload schemas are JSON Schema strings. RPC handlers run on zenoh-pico's read
task, so keep them short.

## Trying it on Linux

```bash
cmake -S pico/linux_demo -B build/linux_demo && cmake --build build/linux_demo
build/linux_demo/dc_linux_demo -i c-demo            # listens on tcp/0.0.0.0:7447
```

Then, from the workstation venv:

```bash
ZENOH_CONNECT=tcp/localhost:7447 DEVICE_CONNECT_DISCOVERY_MODE=d2d pytest tests/test_dc_pico_interop.py
```

The tests start their own copy of the demo on port 7457. They cover discovery with labels and
location, invoke, handler errors, unknown methods, `_dc_meta` stripping, events, presence and
departure. The MCP bridge (`fastmcp==3.4.16`, `mcp==1.30.0`) was also checked by hand: with
`ZENOH_CONNECT` pointing at the demo, `list_devices`, `invoke_device` and `wait_for_event`
all work.

## Building the Pico 2 W firmware

You need `gcc-arm-none-eabi`, the [Pico SDK](https://github.com/raspberrypi/pico-sdk) and the
[FreeRTOS kernel](https://github.com/FreeRTOS/FreeRTOS-Kernel), as in zenoh-pico's
[Pico instructions](https://github.com/eclipse-zenoh/zenoh-pico#226-raspberry-pi-pico).

```bash
sudo apt install -y cmake gcc-arm-none-eabi libnewlib-arm-none-eabi libstdc++-arm-none-eabi-newlib
git clone https://github.com/raspberrypi/pico-sdk.git ~/src/pico-sdk && (cd ~/src/pico-sdk && git submodule update --init)
git clone https://github.com/FreeRTOS/FreeRTOS-Kernel.git ~/src/FreeRTOS-Kernel && (cd ~/src/FreeRTOS-Kernel && git submodule update --init)
export PICO_SDK_PATH=~/src/pico-sdk FREERTOS_KERNEL_PATH=~/src/FreeRTOS-Kernel

cmake -S pico/pico2w_demo -B build/pico2w -DWIFI_SSID='my-wifi' -DWIFI_PASSWORD='secret' \
      -DDC_DEVICE_ID=pico2w -DDC_LOCATION=home/office/desk
cmake --build build/pico2w -j
```

Hold BOOTSEL, plug the board in, and copy `build/pico2w/dc_pico2w_demo.uf2` to the drive
that appears. `screen /dev/ttyACM0` shows the IP address. Point the bridge at it the same
way as lazymk4:

```bash
ZENOH_CONNECT=tcp/<pico-ip>:7447 DEVICE_CONNECT_DISCOVERY_MODE=d2d python -m device_connect_agent_tools.mcp
```

`-DPICO_BOARD=pico_w` builds for the original Pico W. The build uses about 490 KB of flash
and 183 KB of static RAM, which includes a 128 KB FreeRTOS heap.

**Status:** the firmware compiles cleanly, but it has not yet been run on a board. The library
code it uses is the same code that passes the Linux tests.

## Limits

- No TLS. zenoh-pico on the Pico has no TLS link, so the bridge needs
  `DEVICE_CONNECT_ALLOW_INSECURE=true`, as lazymk4 does today.
- D2D only. There is no registry registration, so this won't work with a
  `device-connect-server` deployment yet.
- The device doesn't track other devices' presence, so it can't call other devices.
- Wi-Fi and the endpoint are fixed at build time.
- The firmware raises zenoh-pico's `FRAG_MAX_SIZE` to 8 KB so that larger capability
  descriptions still fit in one presence message.

## Could it be a MicroPython `.mpy`?

Not as a dynamic native module (`.mpy` built with `natmod`), at least not without a lot of
work. Native modules can only call MicroPython functions that are listed in its fixed
`mp_fun_table`. They have no data sections, and they cannot call arbitrary firmware or OS
functions ([docs](https://docs.micropython.org/en/latest/develop/natmod.html)). zenoh-pico
needs sockets, timers and threads from lwIP and FreeRTOS. The MicroPython rp2 port doesn't
use FreeRTOS, and its lwIP is built without the sockets API. None of that is reachable from a
`.mpy`.

Two routes are realistic:

1. **Custom MicroPython firmware.** Build zenoh-pico and dc_pico into the firmware as a
   `USER_C_MODULES` module, with a thin Python API (for example a `@device.rpc` decorator and
   `device.poll()` called from asyncio). The new work is a zenoh-pico platform layer for
   MicroPython's rp2 port: zenoh-pico in single-thread mode (`Z_FEATURE_MULTI_THREAD=0`,
   driven by `zp_read()`), plus a TCP link written against lwIP's raw API. This is probably
   1–2 weeks of work, and users then flash a custom `.uf2` instead of stock MicroPython.
2. **Pure MicroPython.** Implement only the part of the Zenoh 1.x wire protocol that a single
   TCP peer needs (session open, keep-alive, declare subscriber and queryable, put,
   request/reply) and port `dc_pico`'s logic to Python. It runs on stock firmware and installs
   with `mip`, but it means reimplementing and testing a binary protocol. The effort is similar
   or a bit more.
