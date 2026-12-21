"""Run the logic analyzer as a discoverable Device Connect device (D2D mode).

    ~/.venv/bin/python -m pi_logic.runner [--port /dev/ttyACM0] [--location bench]

uses a Pico front end on USB (found automatically if --port is left out).

    sudo ~/.venv/bin/python -m pi_logic.runner --direct [--dma-channel 10]

samples with the Pi's own DMA instead; root is needed for /dev/mem and the
VideoCore mailbox.
"""
import argparse
import asyncio
import logging
import signal
import socket

from device_connect_edge import DeviceRuntime

from pi_logic.driver import LogicAnalyzerDriver


def build_analyzer(args):
    if args.direct:
        from pi_logic.analyzer import LogicAnalyzer
        from pi_logic.sampler import DmaSampler
        return LogicAnalyzer(lambda n: DmaSampler(n, dma_channel=args.dma_channel))
    from pi_logic.pico_analyzer import PicoAnalyzer
    from pi_logic.pico_link import PicoLink
    return PicoAnalyzer(PicoLink.open_serial(args.port))


async def main(args):
    analyzer = build_analyzer(args)
    driver = LogicAnalyzerDriver(analyzer, location=args.location)
    runtime = DeviceRuntime(driver=driver, device_id=args.device_id)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    task = asyncio.create_task(runtime.run())
    try:
        await stop.wait()
    finally:
        analyzer.close()
        await runtime.stop()
        task.cancel()


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('--port', help='Pico serial port (default: find it)')
    p.add_argument('--direct', action='store_true', help="use the Pi's DMA, no Pico")
    p.add_argument('--dma-channel', type=int, default=10)
    p.add_argument('--location', default='bench')
    p.add_argument('--device-id', default=socket.gethostname() + '-logic')
    return p.parse_args(argv)


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main(parse_args()))
