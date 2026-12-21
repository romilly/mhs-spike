"""Views of a capture that fit in an RPC reply and that Claude can read.

Times are in microseconds relative to the trigger sample (or to the first
sample when there was no trigger), so pre-trigger edges have negative times.
"""
import base64
from collections import Counter

FORMATS = ('summary', 'edges', 'text', 'raw')


def _window(capture, start, count):
    n = len(capture.samples)
    start = 0 if start is None else max(0, min(int(start), n))
    count = n - start if count is None else max(0, min(int(count), n - start))
    return start, count


def _channels(capture, channels):
    if channels is None:
        return list(range(capture.channels))
    bad = [c for c in channels if not 0 <= c < capture.channels]
    if bad:
        raise ValueError(f'no such channels {bad}; capture has {capture.channels}')
    return list(channels)


def _origin(capture):
    return capture.trigger_index or 0


def _time_us(capture, index):
    return round((index - _origin(capture)) * 1e6 / capture.sample_rate_hz, 3)


def _changes(samples, start, count):
    """Yield (index, previous, current) wherever any channel changes."""
    end = start + count
    prev = samples[start] if count else 0
    for i in range(start + 1, end):
        cur = samples[i]
        if cur != prev:
            yield i, prev, cur
            prev = cur


def _header(capture, start, count):
    return {
        'sample_rate_hz': capture.sample_rate_hz,
        'sample_period_us': round(1e6 / capture.sample_rate_hz, 6),
        'trigger': capture.trigger,
        'trigger_index': capture.trigger_index,
        'start_index': start,
        'samples': count,
        'start_us': _time_us(capture, start),
        'end_us': _time_us(capture, start + count - 1) if count else _time_us(capture, start),
        'pins': capture.pins,
    }


def edges(capture, start=None, count=None, channels=None, max_edges=100):
    start, count = _window(capture, start, count)
    chans = _channels(capture, channels)
    result = {ch: {'channel': ch, 'pin': capture.pins[ch],
                   'initial': (capture.samples[start] >> ch) & 1 if count else None,
                   'edges_us': [], 'truncated': False} for ch in chans}
    for i, prev, cur in _changes(capture.samples, start, count):
        diff = prev ^ cur
        for ch in chans:
            if diff >> ch & 1:
                entry = result[ch]
                if len(entry['edges_us']) < max_edges:
                    entry['edges_us'].append(_time_us(capture, i))
                else:
                    entry['truncated'] = True
    out = _header(capture, start, count)
    out['note'] = 'levels alternate from initial at each time in edges_us'
    out['channels'] = [result[ch] for ch in chans]
    return out


def summary(capture, start=None, count=None, channels=None):
    start, count = _window(capture, start, count)
    chans = _channels(capture, channels)
    period_us = 1e6 / capture.sample_rate_hz
    stats = {}
    for ch in chans:
        stats[ch] = {'rises': [], 'transitions': 0, 'last_edge': start, 'min_run': None,
                     'high': 0}
    samples = capture.samples
    for value, n in Counter(samples[start:start + count]).items():
        for ch in chans:
            if value >> ch & 1:
                stats[ch]['high'] += n
    for i, prev, cur in _changes(samples, start, count):
        diff = prev ^ cur
        for ch in chans:
            if diff >> ch & 1:
                s = stats[ch]
                if s['transitions'] > 0:
                    run = i - s['last_edge']
                    s['min_run'] = run if s['min_run'] is None else min(s['min_run'], run)
                s['transitions'] += 1
                s['last_edge'] = i
                if cur >> ch & 1:
                    s['rises'].append(i)
    channels_out = []
    for ch in chans:
        s = stats[ch]
        rises = s['rises']
        freq = None
        if len(rises) >= 2:
            freq = round((len(rises) - 1) * 1e6 / ((rises[-1] - rises[0]) * period_us), 3)
        channels_out.append({
            'channel': ch,
            'pin': capture.pins[ch],
            'initial': (samples[start] >> ch) & 1 if count else None,
            'final': (samples[start + count - 1] >> ch) & 1 if count else None,
            'transitions': s['transitions'],
            'high_fraction': round(s['high'] / count, 4) if count else None,
            'frequency_hz': freq,
            'shortest_pulse_us': round(s['min_run'] * period_us, 3) if s['min_run'] else None,
        })
    out = _header(capture, start, count)
    out['channels'] = channels_out
    return out


def text(capture, start=None, count=None, channels=None, width=100):
    """A drawn timeline: '-' high, '_' low, '|' one or more edges in the column."""
    start, count = _window(capture, start, count)
    chans = _channels(capture, channels)
    width = max(1, min(int(width), count or 1))
    per_col = count / width if count else 1
    samples = capture.samples
    lines = []
    for ch in chans:
        row = []
        for col in range(width):
            a = start + int(col * per_col)
            b = start + max(int((col + 1) * per_col), int(col * per_col) + 1)
            seen = 0
            for i in range(a, min(b, start + count)):
                seen |= 1 << ((samples[i] >> ch) & 1)
            row.append({1: '_', 2: '-', 3: '|'}.get(seen, ' '))
        lines.append(f'ch{ch} gpio{capture.pins[ch]:<2} ' + ''.join(row))
    if capture.trigger_index is not None and start <= capture.trigger_index < start + count:
        col = int((capture.trigger_index - start) / per_col)
        lines.append(' ' * 11 + ' ' * col + '^ trigger')
    out = _header(capture, start, count)
    out['us_per_column'] = round(per_col * 1e6 / capture.sample_rate_hz, 3)
    out['timeline'] = '\n'.join(lines)
    return out


def raw(capture, start=None, count=None):
    start, count = _window(capture, start, count)
    out = _header(capture, start, count)
    out['encoding'] = 'base64, one byte per sample, bit n = channel n'
    out['data'] = base64.b64encode(capture.samples[start:start + count]).decode()
    return out


def render(capture, fmt='summary', start=None, count=None, channels=None, max_edges=100,
           width=100):
    if fmt == 'summary':
        return summary(capture, start, count, channels)
    if fmt == 'edges':
        return edges(capture, start, count, channels, max_edges)
    if fmt == 'text':
        return text(capture, start, count, channels, width)
    if fmt == 'raw':
        return raw(capture, start, count)
    raise ValueError(f'format must be one of {FORMATS}')
