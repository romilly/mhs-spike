"""Trigger specs, as Claude writes them, and their conversion for the engine.

A trigger is either a string or a list of up to four stages.

The string is one character per channel, channel 0 first:

    x  don't care     0  low     1  high
    r  rising edge    f  falling edge     e  either edge

"xxr1" fires when channel 2 rises while channel 3 is high. "" fires at once.

A stage is a dict with either "match" (a string as above) or "pulse":

    {"match": "xr", "count": 3}
        the third time channel 1 rises
    {"pulse": {"channel": 0, "level": 1, "min_us": 5, "max_us": 20}}
        at the end of a high pulse on channel 0 lasting 5 to 20 us
    {"pulse": {"channel": 0, "level": 1, "max_us": 1}}
        a glitch: a high pulse of at most 1 us
    {"pulse": {"channel": 0, "level": 0, "min_us": 10, "max_us": 12, "outside": true}}
        a low pulse that is NOT 10-12 us long (a timing violation)

and optionally "count" (hits needed, default 1) and "within_us" (the stage must
complete within this long after the previous one, or the sequence restarts).
For example [{"match": "f"}, {"match": "xf", "within_us": 5}] fires when
channel 1 falls within 5 us after channel 0 falls.

to_wire() turns a spec into stages in samples, the form the Pico firmware
takes; to_ctrigger() builds the C struct for the engine on the Pi.
"""
import ctypes

from pi_logic.clib import LT_MATCH, LT_PULSE, MAX_STAGES, CStage, CTrigger, lib


def _samples(us, rate_hz, minimum=0):
    return max(minimum, round(float(us) * rate_hz / 1e6))


def to_wire(spec, channels, rate_hz):
    """Validate a trigger spec and return a list of stage dicts in samples."""
    if spec is None or isinstance(spec, str):
        stages = [] if not (spec or '').strip() else [{'match': spec}]
    elif isinstance(spec, (list, tuple)):
        stages = list(spec)
    elif isinstance(spec, dict):
        stages = [spec]
    else:
        raise ValueError('trigger must be a string or a list of stages')
    if len(stages) > MAX_STAGES:
        raise ValueError(f'at most {MAX_STAGES} stages')
    wire = []
    for i, st in enumerate(stages):
        if not isinstance(st, dict):
            raise ValueError(f'stage {i} must be a dict')
        unknown = set(st) - {'match', 'pulse', 'count', 'within_us'}
        if unknown:
            raise ValueError(f'stage {i} has unknown keys {sorted(unknown)}')
        out = {}
        if ('match' in st) == ('pulse' in st):
            raise ValueError(f'stage {i} needs exactly one of match or pulse')
        if 'match' in st:
            _check_match(st['match'], channels)
            out['match'] = st['match']
        else:
            p = st['pulse']
            unknown = set(p) - {'channel', 'level', 'min_us', 'max_us', 'outside'}
            if unknown:
                raise ValueError(f'stage {i} pulse has unknown keys {sorted(unknown)}')
            ch = int(p.get('channel', 0))
            if not 0 <= ch < channels:
                raise ValueError(f'stage {i} pulse channel must be 0-{channels - 1}')
            if 'min_us' not in p and 'max_us' not in p:
                raise ValueError(f'stage {i} pulse needs min_us or max_us')
            mn = _samples(p.get('min_us', 0), rate_hz)
            mx = _samples(p['max_us'], rate_hz, 1) if p.get('max_us') is not None else 0
            if mx and mn > mx:
                raise ValueError(f'stage {i} pulse min_us is above max_us')
            out['pulse'] = {'channel': ch, 'level': 1 if p.get('level', 1) else 0,
                            'min': mn, 'max': mx, 'outside': bool(p.get('outside', False))}
        count = int(st.get('count', 1))
        if count < 1:
            raise ValueError(f'stage {i} count must be at least 1')
        out['count'] = count
        within = st.get('within_us')
        if within is not None and i == 0:
            raise ValueError('within_us applies to stages after the first')
        out['within'] = _samples(within, rate_hz, 1) if within is not None else 0
        wire.append(out)
    return wire


MATCH_CHARS = set('x01rfeXRFE')


def _check_match(spec, channels):
    """Same rules as lt_parse_match, in Python so the Pico route needs no C library."""
    chars = spec.replace(' ', '').replace('_', '') if isinstance(spec, str) else None
    if chars is None or len(chars) > channels or set(chars) - MATCH_CHARS:
        raise ValueError(f'bad match {spec!r}: use x 0 1 r f e, one per channel '
                         f'(up to {channels})')


def _parse_match(spec, channels):
    stage = CStage()
    if lib.lt_parse_match(spec.encode(), channels, ctypes.byref(stage)) != 0:
        raise ValueError(f'bad match {spec!r}')
    return stage


def to_ctrigger(wire, channels):
    """Build the C trigger struct from stages in samples (see to_wire)."""
    t = CTrigger()
    t.n = len(wire)
    for i, st in enumerate(wire):
        if 'match' in st:
            s = _parse_match(st['match'], channels)
            s.kind = LT_MATCH
        else:
            p = st['pulse']
            s = CStage(kind=LT_PULSE, channel=p['channel'], level=p['level'],
                       outside=int(p['outside']), min_width=p['min'], max_width=p['max'])
        s.count = st.get('count', 1)
        s.within = st.get('within', 0)
        t.stage[i] = s
    return t


def describe(spec):
    """A short human-readable form for status replies."""
    return spec if isinstance(spec, str) else repr(spec)
