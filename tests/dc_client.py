"""Device Connect client used by the dc_pico interop tests.

Runs in its own process because a zenoh session can hang interpreter exit.
Prints one JSON line per result and leaves with os._exit().

    python dc_client.py discover 'device(category:demo)'
    python dc_client.py invoke 'device(c-demo).function(increment)' '{"by": 2}'
    python dc_client.py events c-demo 'device(c-demo).function(increment)' '{}'
    python dc_client.py presence c-demo
    python dc_client.py raw c-demo '{"jsonrpc": "2.0", "id": "1", "method": "x"}'

The endpoint comes from ZENOH_CONNECT, as for the MCP bridge.
"""
import json
import os
import sys
import time


def _out(obj):
    print(json.dumps(obj, default=str), flush=True)


def _raw_session():
    import zenoh

    conf = zenoh.Config()
    conf.insert_json5("mode", '"client"')
    conf.insert_json5("connect/endpoints", json.dumps(os.environ["ZENOH_CONNECT"].split(",")))
    conf.insert_json5("scouting/multicast/enabled", "false")
    return zenoh.open(conf)


def main(argv):
    cmd = argv[1]
    if cmd == "presence":
        # Collect raw presence messages for a few seconds.
        session = _raw_session()
        seen = []
        key = f"device-connect/default/{argv[2]}/presence"
        session.declare_subscriber(key, lambda s: seen.append(json.loads(bytes(s.payload))))
        time.sleep(float(argv[3]) if len(argv) > 3 else 3.0)
        _out(seen)
        return

    if cmd == "raw":
        # Send a JSON-RPC request straight to the device's cmd queryable.
        session = _raw_session()
        time.sleep(1)
        replies = session.get(f"device-connect/default/{argv[2]}/cmd", payload=argv[3].encode(), timeout=5)
        _out([json.loads(bytes(r.ok.payload)) for r in replies if r.ok is not None])
        return

    from device_connect_agent_tools import connect, discover, invoke

    connect()
    if cmd == "discover":
        time.sleep(3)  # let presence arrive
        _out(discover(argv[2]))
    elif cmd == "invoke":
        _out(invoke(argv[2], json.loads(argv[3])))
    elif cmd == "events":
        session = _raw_session()
        events = []
        key = f"device-connect/default/{argv[2]}/event/**"
        session.declare_subscriber(
            key, lambda s: events.append({"key": str(s.key_expr), "payload": json.loads(bytes(s.payload))})
        )
        time.sleep(1)
        result = invoke(argv[3], json.loads(argv[4]))
        time.sleep(1)
        _out({"result": result, "events": events})
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    try:
        main(sys.argv)
    finally:
        os._exit(0)
