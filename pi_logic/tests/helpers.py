from pi_logic.analyzer import LogicAnalyzer
from pi_logic.sampler import FakeSampler

PINS = [20, 21, 22, 23, 24, 25, 26, 27]


def word(channels, pins=PINS):
    """Raw GPLEV0 word with the given packed channel bits set."""
    w = 0
    for ch, pin in enumerate(pins):
        if channels >> ch & 1:
            w |= 1 << pin
    return w


def words(packed, pins=PINS):
    return [word(p, pins) for p in packed]


class Rig:
    """A LogicAnalyzer on a FakeSampler, with records of what it reported."""

    def __init__(self, buffer_samples=1024, rate=1_000_000, pins=PINS):
        self.samplers = []
        self.completed = []
        self.failed = []
        self.now = 0.0

        def factory(n):
            s = FakeSampler(n)
            self.samplers.append(s)
            return s

        self.analyzer = LogicAnalyzer(factory, pins=pins, sample_rate_hz=rate,
                                      buffer_samples=buffer_samples, clock=lambda: self.now,
                                      on_complete=self.completed.append,
                                      on_failed=self.failed.append)

    @property
    def sampler(self):
        return self.samplers[-1]

    def feed(self, packed, poll_every=None):
        """Feed packed samples, polling after each chunk of poll_every."""
        packed = list(packed)
        step = poll_every or len(packed) or 1
        for i in range(0, len(packed), step):
            self.sampler.feed(words(packed[i:i + step]))
            self.analyzer.poll()
