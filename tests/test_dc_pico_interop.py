"""Interop tests: the dc_pico C library against the real device-connect packages.

Builds nothing itself. Build the Linux demo first:

    cmake -S pico/linux_demo -B build/linux_demo && cmake --build build/linux_demo

Set DC_LINUX_DEMO to use a binary elsewhere. Skipped when the binary or the
device-connect packages are missing.
"""
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
DEMO = Path(os.environ.get("DC_LINUX_DEMO", REPO / "build" / "linux_demo" / "dc_linux_demo"))
CLIENT = Path(__file__).resolve().parent / "dc_client.py"
PORT = 7457
DEVICE_ID = "c-demo-test"

pytestmark = [
    pytest.mark.skipif(not DEMO.exists(), reason=f"dc_linux_demo not built at {DEMO}"),
    pytest.mark.skipif(
        importlib.util.find_spec("device_connect_agent_tools") is None,
        reason="device-connect-agent-tools not installed",
    ),
]


@pytest.fixture(scope="module")
def device():
    proc = subprocess.Popen(
        [str(DEMO), "-i", DEVICE_ID, "-l", f"tcp/127.0.0.1:{PORT}"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    assert "running" in proc.stdout.readline()
    yield proc
    proc.terminate()
    proc.wait(timeout=5)


def client(*args):
    env = dict(
        os.environ,
        ZENOH_CONNECT=f"tcp/127.0.0.1:{PORT}",
        DEVICE_CONNECT_DISCOVERY_MODE="d2d",
        DEVICE_CONNECT_ALLOW_INSECURE="true",
    )
    out = subprocess.run(
        [sys.executable, str(CLIENT), *args], env=env, capture_output=True, text=True, timeout=60
    ).stdout
    lines = [line for line in out.splitlines() if line.startswith(("{", "["))]
    assert lines, out
    return json.loads(lines[-1])


def target(fn):
    return f"device({DEVICE_ID}).function({fn})"


def test_device_is_discovered_with_its_functions_and_labels(device):
    found = client("discover", "device(category:demo)")
    assert found["matched"] == 1
    dev = found["results"][0]
    assert dev["device_id"] == DEVICE_ID
    assert dev["device_type"] == "c_demo_counter"
    assert dev["location"] == "lab/bench"
    assert dev["function_names"] == ["get_count", "increment"]
    increment = dev["functions"][1]
    assert increment["parameters"]["properties"]["by"]["type"] == "integer"


def test_invoke_returns_handler_result(device):
    before = client("invoke", target("get_count"), "{}")["result"]["count"]
    reply = client("invoke", target("increment"), '{"by": 3}')
    assert reply["success"] is True
    assert reply["result"] == {"count": before + 3}


def test_handler_error_is_reported(device):
    reply = client("invoke", target("increment"), '{"by": "lots"}')
    assert reply["success"] is False
    assert "'by' must be a number" in json.dumps(reply)


def test_unknown_method_gets_json_rpc_error(device):
    # agent-tools rejects unknown functions before sending, so talk to the device directly.
    replies = client("raw", DEVICE_ID, '{"jsonrpc": "2.0", "id": "abc", "method": "no_such_thing"}')
    assert replies == [
        {"jsonrpc": "2.0", "id": "abc", "error": {"code": -32601, "message": "Unknown method: no_such_thing"}}
    ]


def test_dc_meta_is_stripped_from_params(device):
    request = {"jsonrpc": "2.0", "id": 7, "method": "increment", "params": {"by": 0, "_dc_meta": {"x": 1}}}
    [reply] = client("raw", DEVICE_ID, json.dumps(request))
    assert reply["id"] == 7 and "count" in reply["result"]


def test_increment_emits_count_changed_event(device):
    out = client("events", DEVICE_ID, target("increment"), "{}")
    count = out["result"]["result"]["count"]
    assert out["events"] == [
        {
            "key": f"device-connect/default/{DEVICE_ID}/event/count_changed",
            "payload": {"jsonrpc": "2.0", "method": "count_changed", "params": {"count": count}},
        }
    ]


def test_presence_is_announced_in_d2d_format(device):
    seen = client("presence", DEVICE_ID, "6")  # steady interval is 5 s
    assert seen, "no presence seen"
    p = seen[-1]
    assert p["d2d"] is True
    assert p["identity"] == {"device_type": "c_demo_counter"}
    assert [e["name"] for e in p["capabilities"]["events"]] == ["count_changed"]


def test_departure_is_announced_on_stop():
    proc = subprocess.Popen(
        [str(DEMO), "-i", "c-demo-leaver", "-l", f"tcp/127.0.0.1:{PORT + 1}"],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert "running" in proc.stdout.readline()
    env = dict(os.environ, ZENOH_CONNECT=f"tcp/127.0.0.1:{PORT + 1}")
    watcher = subprocess.Popen(
        [sys.executable, str(CLIENT), "presence", "c-demo-leaver", "4"],
        env=env,
        stdout=subprocess.PIPE,
        text=True,
    )
    time.sleep(2)
    proc.terminate()
    proc.wait(timeout=5)
    seen = json.loads(watcher.communicate(timeout=30)[0].splitlines()[-1])
    assert seen[-1].get("departing") is True
