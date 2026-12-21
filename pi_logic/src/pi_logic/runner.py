"""Run the logic analyzer as a discoverable Device Connect device (D2D mode).

    sudo ~/.venv/bin/python -m pi_logic.runner [--dma-channel 10] [--location bench]

Root is needed for /dev/mem and the VideoCore mailbox.
"""
import argparse
import asyncio
import logging
import signal
import socket

from device_connect_edge import DeviceRuntime

from pi_logic.analyzer import LogicAnalyzer
from pi_logic.driver import LogicAnalyzerDriver
from pi_logic.sampler import DmaSampler


async def main(args):
    analyzer = LogicAnalyzer(lambda n: DmaSampler(n, dma_channel=args.dma_channel))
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
    p.add_argument('--dma-channel', type=int, default=10)
    p.add_argument('--location', default='bench')
    p.add_argument('--device-id', default=socket.gethostname() + '-logic')
    return p.parse_args(argv)


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main(parse_args()))
