"""Samplers fill a ring of raw GPIO words. DmaSampler does it in hardware;
FakeSampler lets tests and demos feed words in by hand."""
import ctypes

from pi_logic.clib import lib


class DmaSampler:
    """Samples GPLEV0 by DMA on a Pi Zero 2 W or Pi 3. Needs root."""

    def __init__(self, ring_len, dma_channel=10):
        err = ctypes.create_string_buffer(256)
        self._handle = lib.la_dma_open(dma_channel, ring_len, err, len(err))
        if not self._handle:
            raise OSError(err.value.decode())
        self.ring_len = ring_len
        self.ring = lib.la_dma_ring(self._handle)

    def start(self, clock_divider, pwm_range):
        if lib.la_dma_start(self._handle, clock_divider, pwm_range) != 0:
            raise ValueError(f'bad pacing {clock_divider}/{pwm_range}')

    def position(self):
        return lib.la_dma_position(self._handle)

    def stop(self):
        lib.la_dma_stop(self._handle)

    def close(self):
        if self._handle:
            lib.la_dma_close(self._handle)
            self._handle = None


class FakeSampler:
    """A ring the caller writes into with feed(). Records start/stop calls."""

    def __init__(self, ring_len):
        self.ring_len = ring_len
        self._words = (ctypes.c_uint32 * ring_len)()
        self.ring = ctypes.cast(self._words, ctypes.POINTER(ctypes.c_uint32))
        self._pos = 0
        self.running = False
        self.pacing = None
        self.closed = False

    def start(self, clock_divider, pwm_range):
        ctypes.memset(self._words, 0, ctypes.sizeof(self._words))
        self._pos = 0
        self.pacing = (clock_divider, pwm_range)
        self.running = True

    def feed(self, words):
        """Append raw GPIO words as if the DMA had sampled them."""
        if not self.running:
            return
        for w in words:
            self._words[self._pos] = w
            self._pos = (self._pos + 1) % self.ring_len

    def position(self):
        return self._pos

    def stop(self):
        self.running = False

    def close(self):
        self.closed = True
