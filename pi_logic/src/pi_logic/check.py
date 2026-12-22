"""First hardware check: sample for a moment and show what came in.

    ~/.venv/bin/python -m pi_logic.check [--port /dev/ttyACM0] [--rate 10000000]

talks to a Pico front end and prints its info, a summary of each channel and
a timeline of the latest samples.

    sudo ~/.venv/bin/python -m pi_logic.check --direct [--rate 1000000]

checks the Pi's own DMA sampler instead, and also prints the measured
sample rate (from the DMA write position against the wall clock).
"""
import argparse
import json
import time

from pi_logic import formats


def check_pico(args):
    from pi_logic.pico_analyzer import PicoAnalyzer
    from pi_logic.pico_link import PicoLink

    pins = [int(x) for x in args.pins.split(',')] if args.pins else None
    analyzer = PicoAnalyzer(PicoLink.open_serial(args.port), sample_rate_hz=args.rate or 10_000_000)
    try:
        if pins:
            analyzer.configure(pins=pins)
        print(json.dumps(analyzer.info, indent=2))
        print(json.dumps(analyzer.config(), indent=2))
        analyzer.run()
        time.sleep(0.05)
        capture = analyzer.snapshot()
        report(capture)
    finally:
        analyzer.close()


def check_direct(args):
    from pi_logic.analyzer import DEFAULT_PINS, LogicAnalyzer
    from pi_logic.sampler import DmaSampler

    pins = [int(x) for x in args.pins.split(',')] if args.pins else DEFAULT_PINS
    rate = args.rate or 1_000_000
    analyzer = LogicAnalyzer(lambda n: DmaSampler(n, dma_channel=args.dma_channel),
                             pins=pins, sample_rate_hz=rate, buffer_samples=args.buffer)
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
        print(f'requested {rate} Hz, pacing gives {analyzer.actual_rate_hz:.1f} Hz, '
              f'measured {total / elapsed:.1f} Hz')
        report(analyzer.snapshot())
    finally:
        analyzer.close()


def report(capture):
    print(json.dumps(formats.summary(capture), indent=2))
    print(formats.text(capture, width=100)['timeline'])


def main(argv=None):
    p = argparse.ArgumentParser(description='pi_logic hardware check')
    p.add_argument('--direct', action='store_true', help="check the Pi's DMA sampler, no Pico")
    p.add_argument('--port', help='Pico serial port (default: find it)')
    p.add_argument('--rate', type=int)
    p.add_argument('--pins', help='comma-separated GPIOs')
    p.add_argument('--buffer', type=int, default=65536, help='ring size (--direct only)')
    p.add_argument('--dma-channel', type=int, default=10)
    args = p.parse_args(argv)
    (check_direct if args.direct else check_pico)(args)


if __name__ == '__main__':
    main()
