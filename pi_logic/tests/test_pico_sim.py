"""The Pico front end's session code (built for Linux as lt_sim, with a
simulated signal) driven through PicoLink and PicoAnalyzer, as on the Pi."""
import asyncio
import subprocess
import threading
from pathlib import Path

import pytest
from hamcrest import assert_that, close_to, equal_to, has_entries

from pi_logic.analyzer import LogicAnalyzerError
from pi_logic.pico_analyzer import PicoAnalyzer
from pi_logic.pico_link import PicoLink

SIM = Path(__file__).resolve().parent.parent / 'build' / 'lt_sim'
RATE = 1_000_000  # one sample per microsecond


class Bench:
    def __init__(self):
        proc = subprocess.Popen([str(SIM)], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.link = PicoLink.from_process(proc)
        self.done = threading.Event()
        self.completed, self.failed = [], []
        self.analyzer = PicoAnalyzer(self.link, on_complete=self._complete,
                                     on_failed=self._failed, sample_rate_hz=RATE)

    def _complete(self, capture):
        self.completed.append(capture)
        self.done.set()

    def _failed(self, reason):
        self.failed.append(reason)
        self.done.set()

    def signal(self, waves=(), pulses=(), step=1000):
        self.link.request('sim', waves=list(waves), pulses=list(pulses), step=step)

    def wait(self):
        assert self.done.wait(10), 'no capture event'


@pytest.fixture
def bench():
    b = Bench()
    yield b
    b.analyzer.close()


SQUARE = {'channel': 0, 'period': 100, 'high': 50}   # 10 kHz at 1 MHz


def test_reports_front_end_config(bench):
    assert_that(bench.analyzer.config(), has_entries({
        'front_end': 'linux-sim', 'pins': [2, 3, 4, 5, 6, 7, 8, 9], 'channels': 8,
        'actual_rate_hz': 1_000_000, 'max_rate_hz': 75_000_000, 'buffer_samples': 393216,
        'max_capture_samples': 344064,
    }))


def test_pins_must_be_consecutive(bench):
    with pytest.raises(LogicAnalyzerError, match='consecutive'):
        bench.analyzer.configure(pins=[2, 4])
    assert_that(bench.analyzer.configure(pins=[10, 11, 12])['pins'], equal_to([10, 11, 12]))


def test_rejects_rate_above_max_and_pins_too_high(bench):
    with pytest.raises(LogicAnalyzerError):
        bench.analyzer.configure(sample_rate_hz=100_000_000)
    with pytest.raises(LogicAnalyzerError, match='first_pin'):
        bench.analyzer.configure(pins=[20, 21])


def test_rate_snaps_to_whole_clock_divider(bench):
    config = bench.analyzer.configure(sample_rate_hz=24_000_000)
    assert_that(config['actual_rate_hz'], close_to(25_000_000, 1))


def test_glitch_trigger_end_to_end(bench):
    bench.signal(waves=[SQUARE], pulses=[{'channel': 1, 'at': 20000, 'width': 3}])
    bench.analyzer.arm([{'pulse': {'channel': 1, 'level': 1, 'max_us': 5}}],
                       pre_samples=1000, post_samples=1000)
    bench.wait()
    capture = bench.completed[0]
    assert_that(capture.trigger_index, equal_to(1000))
    assert_that(len(capture.samples), equal_to(2001))
    ch1 = [s >> 1 & 1 for s in capture.samples[995:1002]]
    assert_that(ch1, equal_to([0, 0, 1, 1, 1, 0, 0]))
    assert_that(capture.source, equal_to('linux-sim'))


def test_sequence_with_deadline(bench):
    # ch0 rises every 100 samples; ch2 pulses at 5030 (30 after a rise) and at
    # 9005 (5 after a rise). Only the second is within 10 us.
    bench.signal(waves=[SQUARE], pulses=[{'channel': 2, 'at': 5030, 'width': 2},
                                         {'channel': 2, 'at': 9005, 'width': 2}])
    bench.analyzer.arm([{'match': 'r'}, {'match': 'xxr', 'within_us': 10}],
                       pre_samples=100, post_samples=10)
    bench.wait()
    capture = bench.completed[0]
    assert_that(capture.samples[100] >> 2 & 1, equal_to(1))
    assert_that(capture.samples[99] >> 2 & 1, equal_to(0))
    # the trigger rise is 5 samples after a ch0 rise
    assert_that([s & 1 for s in capture.samples[94:96]], equal_to([0, 1]))


def test_count_trigger(bench):
    bench.signal(waves=[SQUARE])
    bench.analyzer.arm([{'match': 'r', 'count': 5}], pre_samples=0, post_samples=0)
    bench.wait()
    assert_that(bench.completed[0].samples, equal_to(b'\x01'))


def test_timeout_reports_failure(bench):
    bench.signal(waves=[SQUARE])
    bench.analyzer.arm('xr', timeout_s=0.05)
    bench.wait()
    assert_that(bench.failed, equal_to(['timeout: no trigger']))
    assert_that(bench.analyzer.status(), has_entries({'state': 'idle',
                                                      'last_error': 'timeout: no trigger'}))


def test_overrun_when_search_falls_behind(bench):
    bench.signal(waves=[SQUARE], step=500_000)
    bench.analyzer.arm('xr')
    bench.wait()
    assert_that(bench.failed[0], equal_to(
        'overrun: trigger search fell behind sampling; lower the rate or simplify the trigger'))


def test_status_while_armed(bench):
    bench.signal(waves=[SQUARE])
    bench.analyzer.arm([{'match': 'r'}, {'match': 'xr'}], pre_samples=0)
    for _ in range(100):   # the first rising edge comes within a few polls
        status = bench.analyzer.status()
        if status['trigger_stage'] == 1:
            break
    assert_that(status, has_entries({'state': 'armed', 'trigger_stage': 1}))
    bench.analyzer.stop()
    assert_that(bench.analyzer.status()['state'], equal_to('idle'))


def test_snapshot_while_running(bench):
    bench.signal(waves=[SQUARE])
    bench.analyzer.run()
    capture = bench.analyzer.snapshot(500)
    assert_that(len(capture.samples), equal_to(500))
    assert_that(capture.trigger_index, equal_to(None))
    assert_that(sum(s & 1 for s in capture.samples), equal_to(250))


def test_unused_channels_are_masked(bench):
    bench.signal(waves=[SQUARE, {'channel': 5, 'period': 10, 'high': 5}])
    bench.analyzer.configure(pins=[2, 3])
    bench.analyzer.run()
    capture = bench.analyzer.snapshot(1000)
    assert_that(max(capture.samples), equal_to(1))


def test_driver_on_pico_front_end(bench):
    pytest.importorskip('device_connect_edge')
    from pi_logic.driver import LogicAnalyzerDriver

    driver = LogicAnalyzerDriver(bench.analyzer)
    emitted = []

    async def record(name, payload):
        emitted.append(name)
    driver._emit_event_internal = record

    async def scenario():
        driver._loop = asyncio.get_running_loop()
        bench.signal(waves=[SQUARE])
        armed = await driver.arm(stages=[{'match': 'r', 'count': 2}], pre_samples=100,
                                 post_samples=5000)
        for _ in range(500):
            if emitted:
                break
            await asyncio.sleep(0.01)
        return armed, await driver.get_capture(format='summary', channels=[0])

    armed, summary = asyncio.run(scenario())
    assert_that(armed['ok'], equal_to(True))  # the simulator may finish before status
    assert_that(emitted, equal_to(['capture_complete']))
    assert_that(summary['channels'][0], has_entries({'frequency_hz': 10000.0,
                                                     'high_fraction': close_to(0.5, 0.01)}))


def test_read_pins_follows_pull_on_undriven_channels(bench):
    bench.signal(waves=[{'channel': 0, 'period': 10, 'high': 10}])   # ch0 held high
    assert_that(bench.analyzer.read_pins(), has_entries({
        'pull': 'none', 'levels': has_entries({'gpio2': 1, 'gpio3': 0})}))
    bench.analyzer.configure(pull='up')
    assert_that(bench.analyzer.config()['pull'], equal_to('up'))
    assert_that(bench.analyzer.read_pins()['levels'], has_entries({'gpio2': 1, 'gpio9': 1}))


def test_pull_applies_to_captures(bench):
    bench.analyzer.configure(pull='up')
    bench.analyzer.run()
    assert_that(set(bench.analyzer.snapshot(100).samples), equal_to({0xFF}))


def test_rejects_bad_pull(bench):
    with pytest.raises(LogicAnalyzerError):
        bench.analyzer.configure(pull='sideways')


def test_test_signal_appears_on_a_capture_pin(bench):
    with pytest.raises(LogicAnalyzerError, match='capture pin'):
        bench.analyzer.test_signal(1000, pin=2)
    out = bench.analyzer.test_signal(1000, pin=2, duty=0.25, allow_capture_pin=True)
    assert_that(out, equal_to({'pin': 2, 'freq_hz': 1000.0, 'duty': 0.25}))
    bench.analyzer.run()
    import time
    time.sleep(0.05)
    capture = bench.analyzer.snapshot(10000)    # 10 ms at 1 MHz: ten periods
    from pi_logic import formats
    ch0 = formats.summary(capture, channels=[0])['channels'][0]
    assert_that(ch0, has_entries({'frequency_hz': 1000.0, 'high_fraction': close_to(0.25, 0.01)}))
    assert_that(bench.analyzer.test_signal(0, pin=2), equal_to({'pin': 2, 'freq_hz': 0}))


def test_check_script_test_signal_routine(capsys):
    import queue
    from pi_logic.check import check_test_signal
    results = queue.Queue()
    b = Bench()
    b.analyzer.on_complete = results.put
    b.analyzer.on_failed = results.put
    try:
        b.analyzer.configure(sample_rate_hz=10_000_000)
        check_test_signal(b.analyzer, results, out_pin=2, allow_capture_pin=True)
    finally:
        b.analyzer.close()
    out = capsys.readouterr().out
    assert 'all test-signal checks passed' in out, out


def test_check_refuses_when_input_is_already_driven(capsys):
    import queue
    from pi_logic.check import check_test_signal
    b = Bench()
    try:
        b.signal(waves=[{'channel': 0, 'period': 10, 'high': 10}])   # GP2 tied high
        assert_that(check_test_signal(b.analyzer, queue.Queue()), equal_to(False))
    finally:
        b.analyzer.close()
    assert 'STOP: GP2 reads high whatever the pull' in capsys.readouterr().out
