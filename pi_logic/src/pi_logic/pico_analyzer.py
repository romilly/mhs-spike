"""The logic analyzer with a Pico as its front end.

Same interface as LogicAnalyzer (configure, arm, run, snapshot, stop, status,
capture), so the Device Connect driver works with either. Sampling, the ring
and the trigger engine all run on the Pico; this class translates triggers
into samples, follows the Pico's events and fetches captures.
"""
import threading
from typing import Optional

from pi_logic.analyzer import Capture, LogicAnalyzerError
from pi_logic.clib import rle_decode
from pi_logic.pico_link import LinkError
from pi_logic.trigger import describe, to_wire

DEFAULT_RATE_HZ = 10_000_000
PULLS = ('none', 'up', 'down')


class PicoAnalyzer:
    def __init__(self, link, on_complete=None, on_failed=None, first_pin=None, channels=8,
                 sample_rate_hz=DEFAULT_RATE_HZ):
        self.link = link
        self.on_complete = on_complete or (lambda capture: None)
        self.on_failed = on_failed or (lambda reason: None)
        self.capture: Optional[Capture] = None
        self.last_error: Optional[str] = None
        self._trigger_spec = ''
        self._lock = threading.RLock()
        self.info = self._req('info')
        self.channels = channels
        link.on_event = self._on_event
        self.configure(pins=None if first_pin is None else list(range(first_pin, first_pin + channels)),
                       sample_rate_hz=sample_rate_hz)

    # ---- helpers ----

    def _req(self, cmd, **params):
        try:
            reply = self.link.request(cmd, **params)
        except LinkError as e:
            raise LogicAnalyzerError(f'Pico link: {e}') from None
        if not reply.get('ok'):
            raise LogicAnalyzerError(reply.get('error', 'Pico refused the command'))
        return reply

    @property
    def pins(self):
        return list(range(self.first_pin, self.first_pin + self.channels))

    @property
    def max_capture_samples(self):
        return self.info['max_window']

    # ---- configuration ----

    def configure(self, pins=None, sample_rate_hz=None, buffer_samples=None, pull=None):
        with self._lock:
            params = {}
            if pull is not None:
                if pull not in PULLS:
                    raise LogicAnalyzerError('pull must be none, up or down')
                params['pull'] = pull
            channels = self.channels
            if pins is not None:
                pins = [int(p) for p in pins]
                if not 1 <= len(pins) <= 8:
                    raise LogicAnalyzerError('choose 1 to 8 pins')
                if pins != list(range(pins[0], pins[0] + len(pins))):
                    raise LogicAnalyzerError('with a Pico front end the pins must be consecutive '
                                             'GPIOs in rising order, e.g. [2, 3, 4, 5]')
                params['first_pin'] = pins[0]
                channels = len(pins)
            if sample_rate_hz is not None:
                if not 1 <= sample_rate_hz <= self.info['max_rate_hz']:
                    raise LogicAnalyzerError(
                        f"sample rate must be 1-{self.info['max_rate_hz']:.0f} Hz")
                params['rate_hz'] = int(sample_rate_hz)
            if buffer_samples is not None and buffer_samples != self.info['ring_samples']:
                raise LogicAnalyzerError(
                    f"the Pico's ring is fixed at {self.info['ring_samples']} samples")
            reply = self._req('configure', **params)
            self.channels = channels
            self.first_pin = reply['first_pin']
            self.actual_rate_hz = reply['rate_hz']
            self.pull = reply.get('pull', 'none')
            if sample_rate_hz is not None:
                self.sample_rate_hz = int(sample_rate_hz)
            elif not hasattr(self, 'sample_rate_hz'):
                self.sample_rate_hz = round(self.actual_rate_hz)
            return self.config()

    def config(self):
        return {
            'front_end': self.info['board'],
            'pins': self.pins,
            'channels': self.channels,
            'pull': self.pull,
            'sample_rate_hz': self.sample_rate_hz,
            'actual_rate_hz': self.actual_rate_hz,
            'max_rate_hz': self.info['max_rate_hz'],
            'buffer_samples': self.info['ring_samples'],
            'max_capture_samples': self.max_capture_samples,
        }

    def read_pins(self):
        """Levels on the input pins right now, read directly rather than through PIO."""
        reply = self._req('pins')
        return {'pull': reply['pull'],
                'levels': {f'gpio{self.first_pin + ch}': reply['levels'] >> ch & 1
                           for ch in range(self.channels)}}

    def test_signal(self, freq_hz=1000, pin=0, duty=0.5, allow_capture_pin=False):
        """Drive a square wave on a Pico pin (freq_hz 0 stops it).

        The pin becomes an output, so nothing else may drive it. Capture pins
        are refused unless allow_capture_pin, since they are usually wired to
        the circuit under test.
        """
        pin = int(pin)
        if freq_hz and pin in self.pins and not allow_capture_pin:
            raise LogicAnalyzerError(
                f'GPIO {pin} is a capture pin and may be wired to a circuit; pick another pin '
                'and jumper it to a capture pin, or pass allow_capture_pin')
        if freq_hz and not 0 < duty < 1:
            raise LogicAnalyzerError('duty must be between 0 and 1')
        reply = self._req('testsignal', pin=pin, freq_hz=int(round(freq_hz)), duty=duty)
        return {k: reply[k] for k in ('pin', 'freq_hz', 'duty') if k in reply}

    # ---- control ----

    def arm(self, trigger='', pre_samples=None, post_samples=None, timeout_s=None):
        with self._lock:
            try:
                stages = to_wire(trigger, self.channels, self.actual_rate_hz)
            except ValueError as e:
                raise LogicAnalyzerError(str(e)) from None
            params = {'stages': stages}
            if pre_samples is not None:
                params['pre'] = int(pre_samples)
            if post_samples is not None:
                params['post'] = int(post_samples)
            if timeout_s:
                params['timeout_ms'] = max(1, round(timeout_s * 1000))
            self.last_error = None
            self._trigger_spec = describe(trigger or '')
            self._req('arm', **params)

    def run(self):
        self._req('run')

    def stop(self):
        self._req('stop')

    def snapshot(self, samples=None):
        with self._lock:
            params = {} if samples is None else {'samples': int(samples)}
            self._req('snapshot', **params)
            self.capture = self._fetch('')
            return self.capture

    def status(self):
        s = self._req('status')
        out = {'state': s['state'], 'has_capture': self.capture is not None,
               'last_error': self.last_error or s.get('error'), 'front_end': self.info['board']}
        if s['state'] in ('armed', 'triggered'):
            out['samples_seen'] = s['samples_seen']
            out['trigger'] = self._trigger_spec
            out['trigger_stage'] = s['stage']
        if self.capture is not None:
            out['capture_samples'] = len(self.capture.samples)
            out['capture_trigger_index'] = self.capture.trigger_index
        return out

    def start_polling(self, interval_s=None):
        """Nothing to poll: the Pico sends events."""

    def stop_polling(self):
        pass

    def close(self):
        try:
            self._req('stop')
        except LogicAnalyzerError:
            pass
        self.link.close()

    # ---- captures ----

    def _fetch(self, trigger_spec):
        reply = self._req('read')
        samples = rle_decode(reply['data'], reply['samples'])
        mask = (1 << self.channels) - 1
        if mask != 0xFF:
            samples = samples.translate(bytes(v & mask for v in range(256)))
        return Capture(samples, reply['rate_hz'], self.pins, reply['trigger_index'],
                       trigger_spec, source=self.info['board'])

    def _on_event(self, event):
        # Called on the link's reader thread, which must not wait for replies.
        threading.Thread(target=self._handle_event, args=(event,), daemon=True).start()

    def _handle_event(self, event):
        if event.get('event') == 'complete':
            try:
                with self._lock:
                    self.capture = self._fetch(self._trigger_spec)
            except LogicAnalyzerError as e:
                self.last_error = str(e)
                self.on_failed(self.last_error)
                return
            self.on_complete(self.capture)
        elif event.get('event') == 'failed':
            self.last_error = event.get('reason', 'failed')
            self.on_failed(self.last_error)
