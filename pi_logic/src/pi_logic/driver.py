"""Device Connect driver: makes the logic analyzer discoverable and lets an
agent such as Claude configure it, set triggers and read captures."""
import asyncio
import logging
from typing import Any, Dict, List, Optional, Union

from device_connect_edge.drivers import DeviceDriver, emit, rpc
from device_connect_edge.types import DeviceIdentity, DeviceStatus

from pi_logic import formats
from pi_logic.analyzer import LogicAnalyzerError

log = logging.getLogger(__name__)

Labels = Dict[str, Union[str, List[str]]]
READ: Labels = {'direction': 'read'}
WRITE: Labels = {'direction': 'write'}
EVENT_LABELS: Labels = {'modality': 'logic', 'safety': 'informational'}


def _error(e):
    return {'ok': False, 'error': str(e)}


class LogicAnalyzerDriver(DeviceDriver):
    """Up to 8 logic channels, sampled by a Pico front end (or by the Pi's own DMA)."""

    device_type = 'logic_analyzer'
    labels = {
        'category': ['instrument', 'sensor'],
        'modality': 'logic',
    }

    def __init__(self, analyzer, location: str = 'bench'):
        super().__init__()
        self.analyzer = analyzer
        self.location = location
        self._loop = None
        self._pending = set()
        analyzer.on_complete = self._completed_from_poller
        analyzer.on_failed = self._failed_from_poller

    @property
    def identity(self) -> DeviceIdentity:
        return DeviceIdentity(
            device_type=self.device_type,
            manufacturer='romilly',
            model='pi_logic on Pi Zero 2 W',
            description='8-channel logic analyzer: a Pico samples by PIO and DMA into a ring '
                        'buffer, with pattern, edge, sequence and pulse-width triggers',
        )

    @property
    def status(self) -> DeviceStatus:
        return DeviceStatus(location=self.location, availability='available')

    async def connect(self) -> None:
        self._loop = asyncio.get_running_loop()
        self.analyzer.start_polling()

    async def disconnect(self) -> None:
        self.analyzer.close()

    # ---- RPCs ----

    @rpc(labels=READ)
    async def get_config(self) -> dict:
        """Return the channel-to-GPIO pin map, sample rate and buffer size."""
        return self.analyzer.config()

    @rpc(labels=WRITE)
    async def configure(self, pins: Optional[List[int]] = None,
                        sample_rate_hz: Optional[int] = None,
                        buffer_samples: Optional[int] = None,
                        pull: Optional[str] = None) -> dict:
        """Choose pins and sample rate. Only while idle. get_config shows the limits.

        Args:
            pins: GPIO numbers for channels 0 upwards, 1 to 8 of them; consecutive with a Pico front end
            sample_rate_hz: Samples per second, up to max_rate_hz from get_config (75 MHz on a Pico 2)
            buffer_samples: Ring length; only adjustable without a Pico
            pull: Pico only: none, up or down, the internal resistor on every input
        """
        try:
            return {'ok': True, **self.analyzer.configure(pins, sample_rate_hz, buffer_samples,
                                                          pull)}
        except LogicAnalyzerError as e:
            return _error(e)

    @rpc(labels=WRITE)
    async def arm(self, trigger: str = '', stages: Optional[List[Dict[str, Any]]] = None,
                  pre_samples: Optional[int] = None, post_samples: Optional[int] = None,
                  timeout_s: Optional[float] = None) -> dict:
        """Start sampling and wait for a trigger; capture_complete is emitted when done.

        Args:
            trigger: Simple trigger, one character per channel, channel 0 first: x any, 0 low, 1 high, r rising, f falling, e either edge. Empty fires at once
            stages: Instead of trigger, a sequence of up to 4 stages, each {"match": "xr"} or {"pulse": {"channel": 0, "level": 1, "min_us": 5, "max_us": 20, "outside": false}}, with optional "count" (hits needed) and "within_us" (deadline after the previous stage). A pulse stage fires at the end of a pulse whose width is in range (or outside it, with outside true)
            pre_samples: Samples to keep before the trigger (default a tenth of the window)
            post_samples: Samples to keep after the trigger (default the rest of the window)
            timeout_s: Give up after this many seconds without a trigger
        """
        try:
            self.analyzer.arm(stages if stages else trigger, pre_samples, post_samples, timeout_s)
        except (LogicAnalyzerError, ValueError) as e:
            return _error(e)
        return {'ok': True, **self.analyzer.status()}

    @rpc(labels=WRITE)
    async def run(self) -> dict:
        """Sample continuously into the ring with no trigger, for snapshot."""
        try:
            self.analyzer.run()
        except LogicAnalyzerError as e:
            return _error(e)
        return {'ok': True, **self.analyzer.status()}

    @rpc(labels=WRITE)
    async def stop(self) -> dict:
        """Stop sampling. A completed capture is kept."""
        self.analyzer.stop()
        return {'ok': True, **self.analyzer.status()}

    @rpc(labels=READ)
    async def read_pins(self) -> dict:
        """Read the input pins' levels now, bypassing capture (Pico only). For checking wiring."""
        if not hasattr(self.analyzer, 'read_pins'):
            return _error('read_pins needs a Pico front end')
        try:
            return {'ok': True, **self.analyzer.read_pins()}
        except LogicAnalyzerError as e:
            return _error(e)

    @rpc(labels=WRITE)
    async def test_signal(self, freq_hz: float = 1000, pin: int = 0, duty: float = 0.5,
                          allow_capture_pin: bool = False) -> dict:
        """Drive a square wave on a spare Pico pin, to jumper to a capture pin for testing (Pico only).

        Args:
            freq_hz: Frequency, about 8 Hz up to a quarter of the Pico's clock; 0 stops it
            pin: GPIO to drive. It becomes an output: only use a pin nothing else drives
            duty: Fraction of each period spent high, between 0 and 1
            allow_capture_pin: Allow driving one of the capture pins directly (no jumper), only if nothing is wired to it
        """
        if not hasattr(self.analyzer, 'test_signal'):
            return _error('test_signal needs a Pico front end')
        try:
            return {'ok': True, **self.analyzer.test_signal(freq_hz, pin, duty, allow_capture_pin)}
        except LogicAnalyzerError as e:
            return _error(e)

    @rpc(labels=READ)
    async def get_status(self) -> dict:
        """Return idle, running, armed or triggered, and whether a capture is ready."""
        return self.analyzer.status()

    @rpc(labels=READ)
    async def snapshot(self, samples: Optional[int] = None, format: str = 'summary') -> dict:
        """While running, capture the latest samples and return them like get_capture.

        Args:
            samples: How many of the latest samples to take (default the largest window)
            format: summary, edges, text or raw
        """
        try:
            capture = self.analyzer.snapshot(samples)
            return formats.render(capture, format)
        except (LogicAnalyzerError, ValueError) as e:
            return _error(e)

    @rpc(labels=READ)
    async def get_capture(self, format: str = 'summary', start: Optional[int] = None,
                          count: Optional[int] = None, channels: Optional[List[int]] = None,
                          max_edges: int = 100, width: int = 100) -> dict:
        """Return the last capture. Times are microseconds from the trigger.

        Args:
            format: summary (per-channel stats), edges (edge times), text (drawn timeline) or raw (base64 bytes, bit n = channel n)
            start: First sample index of the window to return (default 0)
            count: Number of samples in the window (default all)
            channels: Channel numbers to include (default all)
            max_edges: Most edges listed per channel in edges format
            width: Columns in the text timeline
        """
        capture = self.analyzer.capture
        if capture is None:
            return _error('no capture yet; call arm or snapshot first')
        try:
            return formats.render(capture, format, start, count, channels, max_edges, width)
        except ValueError as e:
            return _error(e)

    # ---- events ----

    @emit(labels=EVENT_LABELS)
    async def capture_complete(self, samples: int, trigger_index: int, sample_rate_hz: float):
        """A triggered capture finished and can be read with get_capture.

        Args:
            samples: Number of samples captured
            trigger_index: Index of the trigger sample within the capture
            sample_rate_hz: Actual sample rate
        """

    @emit(labels=EVENT_LABELS)
    async def capture_failed(self, reason: str):
        """An armed capture stopped without a result.

        Args:
            reason: Why it stopped, for example a timeout or an overrun
        """

    # ---- poller thread -> event loop ----

    def _completed_from_poller(self, capture):
        self._schedule(self.capture_complete(samples=len(capture.samples),
                                             trigger_index=capture.trigger_index,
                                             sample_rate_hz=capture.sample_rate_hz))

    def _failed_from_poller(self, reason):
        self._schedule(self.capture_failed(reason=reason))

    def _schedule(self, coroutine):
        loop = self._loop
        if loop is None or loop.is_closed():
            coroutine.close()
            return
        future = asyncio.run_coroutine_threadsafe(self._emit(coroutine), loop)
        self._pending.add(future)
        future.add_done_callback(self._pending.discard)

    @staticmethod
    async def _emit(coroutine):
        try:
            await coroutine
        except Exception:
            log.exception('could not emit event')
