"""First hardware check: sample for a moment and show what came in.

    ~/.venv/bin/python -m pi_logic.check [--port /dev/ttyACM0] [--rate 10000000]

talks to a Pico front end and prints its info, a wiring table, a summary of
each channel and a timeline of the latest samples.

    ~/.venv/bin/python -m pi_logic.check --test-signal

also drives a 1 kHz, 25% duty square wave on GP0 (wire GP0 to GP2 first, and
nothing else to GP0), then checks a capture of it and three triggers.

    sudo ~/.venv/bin/python -m pi_logic.check --direct [--rate 1000000]

checks the Pi's own DMA sampler instead, and also prints the measured
sample rate (from the DMA write position against the wall clock).
"""
import argparse
import json
import queue
import time

from pi_logic import formats


def check_pico(args):
    from pi_logic.pico_analyzer import PicoAnalyzer
    from pi_logic.pico_link import PicoLink

    pins = [int(x) for x in args.pins.split(',')] if args.pins else None
    results = queue.Queue()
    analyzer = PicoAnalyzer(PicoLink.open_serial(args.port), sample_rate_hz=args.rate or 10_000_000,
                            on_complete=results.put, on_failed=results.put)
    try:
        if pins:
            analyzer.configure(pins=pins)
        print(json.dumps(analyzer.info, indent=2))
        print(json.dumps(analyzer.config(), indent=2))
        report_pins(analyzer)
        analyzer.run()
        time.sleep(0.05)
        capture = analyzer.snapshot()
        report(capture)
        if args.test_signal:
            check_test_signal(analyzer, results)
    finally:
        analyzer.close()


def check_test_signal(analyzer, results, freq=1000, duty=0.25, out_pin=0,
                      allow_capture_pin=False):
    """Capture the Pico's own square wave through a jumper and test triggers on it."""
    from pi_logic.analyzer import Capture

    ch = 0
    in_pin = analyzer.pins[ch]
    print(f'\n--- test signal: {freq} Hz, {duty:.0%} high on GP{out_pin}; '
          f'jumper it to GP{in_pin} (channel {ch}) ---')
    if not allow_capture_pin:
        levels = []
        for pull in ('up', 'down'):
            analyzer.configure(pull=pull)
            levels.append(analyzer.read_pins()['levels'][f'gpio{in_pin}'])
        analyzer.configure(pull='none')
        if levels == [1, 1] or levels == [0, 0]:
            # GP0 idles as an input with a weak pull-down, which the Pico's own pulls overcome.
            print(f'STOP: GP{in_pin} reads {"high" if levels[0] else "low"} whatever the pull, '
                  f'so something other than GP{out_pin} drives it (a wire to '
                  f'{"3V3" if levels[0] else "GND"}?). Connect only GP{out_pin} to it and retry.')
            return False
    analyzer.test_signal(freq, pin=out_pin, duty=duty, allow_capture_pin=allow_capture_pin)
    period_us = 1e6 / freq
    high_us = period_us * duty
    pre = int(1.5 * period_us * analyzer.actual_rate_hz / 1e6)   # 1.5 periods before the trigger
    ok_all = True

    def rising_at_trigger(cap):
        return (cap.samples[cap.trigger_index] & 1, cap.samples[cap.trigger_index - 1] & 1) == (1, 0)

    def capture_with(trigger, label, post=None):
        analyzer.arm(trigger, pre_samples=pre, post_samples=post, timeout_s=2)
        try:
            result = results.get(timeout=10)
        except queue.Empty:
            result = 'no event from the Pico'
        if not isinstance(result, Capture):
            print(f'FAIL {label}: {result}')
            return None
        return result

    def verdict(ok, label, detail):
        nonlocal ok_all
        ok_all &= ok
        print(f'{"PASS" if ok else "FAIL"} {label}: {detail}')

    try:
        analyzer.run()
        time.sleep(0.02)
        seen = formats.summary(analyzer.snapshot(), channels=[ch])['channels'][0]
        analyzer.stop()
        if not seen['transitions']:
            print(f'STOP: no edges on GP{in_pin} with the test signal running: '
                  f'check the GP{out_pin} to GP{in_pin} jumper.')
            return False
        cap = capture_with('r', 'rising-edge trigger')
        if cap:
            s = formats.summary(cap, channels=[ch])['channels'][0]
            freq_ok = s['frequency_hz'] and abs(s['frequency_hz'] - freq) < freq * 0.01
            duty_ok = abs(s['high_fraction'] - duty) < 0.02
            edge_ok = rising_at_trigger(cap)
            verdict(bool(freq_ok and duty_ok and edge_ok), 'rising-edge trigger',
                    f"frequency {s['frequency_hz']} Hz, high {s['high_fraction']:.1%}, "
                    f'edge at trigger sample: {edge_ok}')
            print(formats.text(cap, channels=[ch], width=100)['timeline'])
        cap = capture_with([{'match': 'r', 'count': 5}], 'fifth rising edge', post=100)
        if cap:
            verdict(rising_at_trigger(cap), 'count trigger (5th rise)',
                    f'fired on a rising edge: {rising_at_trigger(cap)}')
        cap = capture_with([{'pulse': {'channel': ch, 'level': 1, 'min_us': high_us * 0.9,
                                       'max_us': high_us * 1.1}}], 'pulse-width trigger', post=100)
        if cap:
            e = formats.edges(cap, start=0, count=cap.trigger_index + 1, channels=[ch])['channels'][0]
            width = -e['edges_us'][-2] if len(e['edges_us']) >= 2 else None
            ok = width is not None and abs(width - high_us) < high_us * 0.1
            verdict(ok, 'pulse-width trigger', f'fired at the end of a {width} us high pulse '
                    f'(expected {high_us:.0f} us)')
        analyzer.arm([{'pulse': {'channel': ch, 'level': 1, 'max_us': high_us / 2}}],
                     pre_samples=100, post_samples=100, timeout_s=0.5)
        try:
            result = results.get(timeout=5)
        except queue.Empty:
            result = None
        timed_out = isinstance(result, str) and result.startswith('timeout')
        if timed_out:
            detail = 'timed out as expected'
        elif isinstance(result, str):
            detail = result
        elif result is None:
            detail = 'no event from the Pico'
        else:
            detail = 'fired, but there are no glitches in this signal'
        verdict(timed_out, 'no false glitch trigger', detail)
    finally:
        analyzer.test_signal(0, pin=out_pin)
    print('\nall test-signal checks passed' if ok_all else '\nsome test-signal checks failed')
    return ok_all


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


def report_pins(analyzer):
    """Read each pin with each internal pull, to tell wiring problems from capture ones.

    A pin wired to a signal or to ground/3V3 reads the same under every pull.
    An unconnected pin follows the pull (on the RP2350, erratum E9 can hold an
    unconnected pin high even with the pull-down).
    """
    rows = {}
    for pull in ('up', 'down', 'none'):
        analyzer.configure(pull=pull)
        time.sleep(0.01)
        for pin, level in analyzer.read_pins()['levels'].items():
            rows.setdefault(pin, []).append(level)
    print('pin      pull-up pull-down none   reading')
    for pin, (up, down, none) in rows.items():
        if up == down:
            verdict = 'driven low' if not up else (
                'high: driven, or unconnected (RP2350 erratum E9)'
                if analyzer.info['board'].startswith('pico2') else 'driven high')
        elif up and not down:
            verdict = 'unconnected (follows pull)'
        else:
            verdict = 'odd: check wiring'
        print(f'{pin:<8} {up:^7} {down:^9} {none:^6} {verdict}')


def report(capture):
    print(json.dumps(formats.summary(capture), indent=2))
    print(formats.text(capture, width=100)['timeline'])


def main(argv=None):
    p = argparse.ArgumentParser(description='pi_logic hardware check')
    p.add_argument('--direct', action='store_true', help="check the Pi's DMA sampler, no Pico")
    p.add_argument('--test-signal', action='store_true',
                   help='drive 1 kHz on GP0 (jumper it to GP2) and check captures and triggers')
    p.add_argument('--port', help='Pico serial port (default: find it)')
    p.add_argument('--rate', type=int)
    p.add_argument('--pins', help='comma-separated GPIOs')
    p.add_argument('--buffer', type=int, default=65536, help='ring size (--direct only)')
    p.add_argument('--dma-channel', type=int, default=10)
    args = p.parse_args(argv)
    (check_direct if args.direct else check_pico)(args)


if __name__ == '__main__':
    main()
