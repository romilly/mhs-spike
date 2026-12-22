"""The logic analyzer: configuration, trigger arming and capture.

A sampler fills a ring of raw GPIO words. poll() follows the sampler's write
position, asks the C code to search new samples for the trigger, and, once
enough post-trigger samples are in, stops the sampler and copies the window
out as packed bytes (bit n = channel n). poll() runs on a background thread
started by start_polling(); tests call it directly.
"""
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional

from pi_logic import clib
from pi_logic.timing import MAX_RATE_HZ, MIN_RATE_HZ, pacing
from pi_logic.trigger import describe, to_ctrigger, to_wire

DEFAULT_PINS = [20, 21, 22, 23, 24, 25, 26, 27]
DEFAULT_RATE_HZ = 1_000_000
DEFAULT_BUFFER = 65536
MIN_BUFFER = 1024
MAX_BUFFER = 262144

IDLE, RUNNING, ARMED, TRIGGERED = 'idle', 'running', 'armed', 'triggered'


@dataclass
class Capture:
    samples: bytes
    sample_rate_hz: float
    pins: List[int]
    trigger_index: Optional[int]
    trigger: str = ''
    source: str = 'pi-dma'
    captured_at: float = field(default_factory=time.time)

    @property
    def channels(self):
        return len(self.pins)


class LogicAnalyzerError(Exception):
    pass


class LogicAnalyzer:
    def __init__(self, sampler_factory: Callable, pins=None, sample_rate_hz=DEFAULT_RATE_HZ,
                 buffer_samples=DEFAULT_BUFFER, clock=time.monotonic,
                 on_complete=None, on_failed=None):
        self._factory = sampler_factory
        self._clock = clock
        self._lock = threading.RLock()
        self._sampler = None
        self.on_complete = on_complete or (lambda capture: None)
        self.on_failed = on_failed or (lambda reason: None)
        self.state = IDLE
        self.capture: Optional[Capture] = None
        self.last_error: Optional[str] = None
        self.pins = list(DEFAULT_PINS)
        self.sample_rate_hz = DEFAULT_RATE_HZ
        self.buffer_samples = DEFAULT_BUFFER
        self._poller = None
        self._stop_polling = threading.Event()
        self.configure(pins=pins if pins is not None else DEFAULT_PINS,
                       sample_rate_hz=sample_rate_hz, buffer_samples=buffer_samples)

    # ---- configuration ----

    @property
    def actual_rate_hz(self):
        return pacing(self.sample_rate_hz)[2]

    def configure(self, pins=None, sample_rate_hz=None, buffer_samples=None, pull=None):
        with self._lock:
            if pull not in (None, 'none'):
                raise LogicAnalyzerError('pull is only supported with a Pico front end')
            if self.state != IDLE:
                raise LogicAnalyzerError(f'cannot configure while {self.state}; stop first')
            if pins is not None:
                pins = [int(p) for p in pins]
                if not 1 <= len(pins) <= 8:
                    raise LogicAnalyzerError('choose 1 to 8 pins')
                if len(set(pins)) != len(pins) or not all(0 <= p <= 27 for p in pins):
                    raise LogicAnalyzerError('pins must be distinct GPIO numbers 0-27')
                self.pins = pins
            if sample_rate_hz is not None:
                if not MIN_RATE_HZ <= sample_rate_hz <= MAX_RATE_HZ:
                    raise LogicAnalyzerError(f'sample rate must be {MIN_RATE_HZ}-{MAX_RATE_HZ} Hz')
                self.sample_rate_hz = int(sample_rate_hz)
            if buffer_samples is not None:
                if not MIN_BUFFER <= buffer_samples <= MAX_BUFFER:
                    raise LogicAnalyzerError(f'buffer must be {MIN_BUFFER}-{MAX_BUFFER} samples')
                if buffer_samples != self.buffer_samples:
                    self._close_sampler()
                self.buffer_samples = int(buffer_samples)
            return self.config()

    def config(self):
        return {
            'pins': list(self.pins),
            'channels': len(self.pins),
            'sample_rate_hz': self.sample_rate_hz,
            'actual_rate_hz': self.actual_rate_hz,
            'buffer_samples': self.buffer_samples,
            'max_capture_samples': self.max_capture_samples,
        }

    @property
    def max_capture_samples(self):
        """Pre + post + 1 must leave slack in the ring for poll latency."""
        return self.buffer_samples - self.buffer_samples // 8

    # ---- control ----

    def run(self):
        """Sample continuously into the ring, with no trigger; see snapshot()."""
        with self._lock:
            self._start_sampler()
            self.state = RUNNING
            self._run_started = self._clock()

    def arm(self, trigger='', pre_samples=None, post_samples=None, timeout_s=None):
        with self._lock:
            if self.state not in (IDLE, RUNNING):
                raise LogicAnalyzerError(f'already {self.state}; stop first')
            try:
                wire = to_wire(trigger, len(self.pins), self.actual_rate_hz)
            except ValueError as e:
                raise LogicAnalyzerError(str(e)) from None
            if pre_samples is None:
                pre_samples = self.max_capture_samples // 10
            if post_samples is None:
                post_samples = self.max_capture_samples - pre_samples - 1
            if pre_samples < 0 or post_samples < 0:
                raise LogicAnalyzerError('pre_samples and post_samples must be >= 0')
            if pre_samples + post_samples + 1 > self.max_capture_samples:
                raise LogicAnalyzerError(
                    f'pre_samples + post_samples + 1 must be <= {self.max_capture_samples}')
            self._engine = clib.Engine(to_ctrigger(wire, len(self.pins)), int(pre_samples))
            self._trigger_spec = describe(trigger or '')
            self._pre, self._post = int(pre_samples), int(post_samples)
            self._timeout = timeout_s
            self._start_sampler()
            self._armed_at = self._clock()
            self._total = 0
            self._last_pos = 0
            self._scanned = self._pre
            self._trigger_at = None
            self.last_error = None
            self.state = ARMED

    def stop(self):
        with self._lock:
            if self._sampler is not None and self.state != IDLE:
                self._sampler.stop()
            self.state = IDLE

    def snapshot(self, samples=None):
        """Copy the latest samples out of the ring while running."""
        with self._lock:
            if self.state != RUNNING:
                raise LogicAnalyzerError('snapshot needs the analyzer running; call run() first')
            n = self.buffer_samples
            samples = self.max_capture_samples if samples is None else int(samples)
            if not 1 <= samples <= self.max_capture_samples:
                raise LogicAnalyzerError(f'samples must be 1-{self.max_capture_samples}')
            pos = self._sampler.position()
            start = (pos - samples) % n
            data = clib.pack(self._sampler.ring, n, start, samples, self.pins)
            self.capture = Capture(data, self.actual_rate_hz, list(self.pins), None)
            return self.capture

    def status(self):
        with self._lock:
            s = {'state': self.state, 'has_capture': self.capture is not None,
                 'last_error': self.last_error}
            if self.state in (ARMED, TRIGGERED):
                s['samples_seen'] = self._total
                s['armed_for_s'] = round(self._clock() - self._armed_at, 3)
                s['trigger'] = self._trigger_spec
            if self.capture is not None:
                s['capture_samples'] = len(self.capture.samples)
                s['capture_trigger_index'] = self.capture.trigger_index
            return s

    # ---- polling ----

    def poll(self):
        with self._lock:
            if self.state not in (ARMED, TRIGGERED):
                return
            n = self.buffer_samples
            pos = self._sampler.position()
            delta = (pos - self._last_pos) % n
            self._last_pos = pos
            self._total += delta
            if delta > self.max_capture_samples:
                self._fail('overrun: samples arrived faster than they were scanned; '
                           'lower the sample rate or enlarge the buffer')
                return
            if self.state == ARMED:
                self._scan()
            if self.state == ARMED and self._timeout is not None \
                    and self._clock() - self._armed_at > self._timeout:
                self._fail(f'no trigger within {self._timeout} s')
                return
            if self.state == TRIGGERED and self._total >= self._trigger_at + self._post + 1:
                self._finish()

    def start_polling(self, interval_s=0.002):
        if self._poller is not None:
            return
        self._stop_polling.clear()

        def loop():
            while not self._stop_polling.wait(interval_s):
                try:
                    self.poll()
                except Exception as e:  # keep the poller alive
                    self.last_error = repr(e)

        self._poller = threading.Thread(target=loop, name='pi_logic-poll', daemon=True)
        self._poller.start()

    def stop_polling(self):
        if self._poller is not None:
            self._stop_polling.set()
            self._poller.join()
            self._poller = None

    def close(self):
        self.stop_polling()
        self.stop()
        self._close_sampler()

    # ---- internals ----

    def _start_sampler(self):
        if self._sampler is None:
            self._sampler = self._factory(self.buffer_samples)
        divider, rng, _ = pacing(self.sample_rate_hz)
        self._sampler.start(divider, rng)

    def _close_sampler(self):
        if self._sampler is not None:
            self._sampler.close()
            self._sampler = None

    def _scan(self):
        n = self.buffer_samples
        if self._total <= self._scanned:
            return
        count = self._total - self._scanned
        chunk = clib.pack(self._sampler.ring, n, self._scanned % n, count, self.pins)
        fired = self._engine.feed(chunk)
        self._scanned = self._total
        if fired is not None:
            self._trigger_at = fired
            self.state = TRIGGERED

    def _finish(self):
        self._sampler.stop()
        n = self.buffer_samples
        pos = self._sampler.position()
        self._total += (pos - self._last_pos) % n
        self._last_pos = pos
        first = self._trigger_at - self._pre
        length = self._pre + self._post + 1
        if self._total - first > n:
            self._fail('overrun: the capture window was overwritten before sampling stopped')
            return
        data = clib.pack(self._sampler.ring, n, first % n, length, self.pins)
        self.capture = Capture(data, self.actual_rate_hz, list(self.pins), self._pre,
                               self._trigger_spec)
        self.state = IDLE
        self.on_complete(self.capture)

    def _fail(self, reason):
        self._sampler.stop()
        self.state = IDLE
        self.last_error = reason
        self.on_failed(reason)
