"""Trigger specs: one character per channel, channel 0 first.

    x  don't care        0  low         1  high
    r  rising edge       f  falling edge

"xxr1" fires when channel 2 rises while channel 3 is high. An empty spec fires
on the first sample. Channels beyond the end of the spec are don't care.
"""
from pi_logic.clib import CTrigger

VALID = set('x01rf')


def parse_trigger(spec, channels):
    spec = (spec or '').strip().lower().replace(' ', '').replace('_', '')
    if len(spec) > channels:
        raise ValueError(f'trigger {spec!r} has {len(spec)} characters but only {channels} channels')
    bad = set(spec) - VALID
    if bad:
        raise ValueError(f'trigger {spec!r} has invalid characters {sorted(bad)}; use x, 0, 1, r, f')
    t = CTrigger()
    for ch, c in enumerate(spec):
        bit = 1 << ch
        if c in '01':
            t.level_mask |= bit
            if c == '1':
                t.level_value |= bit
        elif c == 'r':
            t.rise_mask |= bit
        elif c == 'f':
            t.fall_mask |= bit
    return t
