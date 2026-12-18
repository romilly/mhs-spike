# mhs-spike

Workstation side of experiments with MHS and Arm's open-source
[Device Connect](https://github.com/arm/device-connect).

The first experiment lets Claude Code read the state of
[lazydoro](https://github.com/romilly/tdd-lazydoro), a Raspberry Pi pomodoro timer, over
the Device Connect MCP bridge. See
[docs/lazydoro-device-connect.md](docs/lazydoro-device-connect.md) for what was built,
how to set it up, and the problems we hit along the way.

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