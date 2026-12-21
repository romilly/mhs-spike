"""First hardware check: sample for a moment and report what the DMA did.

    sudo ~/.venv/bin/python -m pi_logic.check [--rate 1000000] [--pins 20,21,...]

Prints the measured sample rate (from the DMA write position against the wall
clock) and a summary of each channel, so you can see whether pacing works and
whether a known signal on a pin shows up.
"""
import argparse
import json
import time

from pi_logic import formats
from pi_logic.analyzer import DEFAULT_PINS, LogicAnalyzer
from pi_logic.sampler import DmaSampler


def main(argv=None):
    p = argparse.ArgumentParser(description='pi_logic hardware check')
    p.add_argument('--rate', type=int, default=1_000_000)
    p.add_argument('--buffer', type=int, default=65536)
    p.add_argument('--pins', default=','.join(map(str, DEFAULT_PINS)))
    p.add_argument('--dma-channel', type=int, default=10)
    args = p.parse_args(argv)

    pins = [int(x) for x in args.pins.split(',')]
    analyzer = LogicAnalyzer(lambda n: DmaSampler(n, dma_channel=args.dma_channel),
                             pins=pins, sample_rate_hz=args.rate, buffer_samples=args.buffer)
    try:
        analyzer.run()
        sampler = analyzer._sampler
        n = args.buffer
        total, last = 0, sampler.position()
        t0 = time.monotonic()
        while time.monotonic() - t0 < 1.0:
            time.sleep(0.001)
            pos = sampler.position()
            total += (pos - last) % n
            last = pos
        elapsed = time.monotonic() - t0
        print(f'requested {args.rate} Hz, pacing gives {analyzer.actual_rate_hz:.1f} Hz, '
              f'measured {total / elapsed:.1f} Hz')
        capture = analyzer.snapshot()
        print(json.dumps(formats.summary(capture), indent=2))
        print(formats.text(capture, width=100)['timeline'])
    finally:
        analyzer.close()


if __name__ == '__main__':
    main()
