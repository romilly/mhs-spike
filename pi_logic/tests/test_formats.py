import base64

import pytest
from hamcrest import assert_that, equal_to, has_entries

from pi_logic import formats
from pi_logic.analyzer import Capture

PINS = [20, 21]


def square(period, cycles, channel=0):
    half = period // 2
    return bytes(([0] * half + [1 << channel] * half) * cycles)


def capture_of(samples, trigger_index=None, rate=1_000_000):
    return Capture(bytes(samples), rate, PINS, trigger_index, 'r')


def test_edges_are_microseconds_from_trigger():
    c = capture_of([0, 0, 1, 1, 0, 3], trigger_index=2)
    out = formats.edges(c)
    assert_that(out['channels'][0], has_entries({'initial': 0, 'edges_us': [0.0, 2.0, 3.0],
                                                 'truncated': False}))
    assert_that(out['channels'][1], has_entries({'initial': 0, 'edges_us': [3.0]}))
    assert_that(out, has_entries({'start_us': -2.0, 'end_us': 3.0, 'samples': 6}))


def test_edges_are_truncated_at_max():
    out = formats.edges(capture_of(square(4, 10)), max_edges=3)
    assert_that(out['channels'][0], has_entries({'edges_us': [2.0, 4.0, 6.0],
                                                 'truncated': True}))


def test_edges_window_and_channel_selection():
    c = capture_of([0, 1, 0, 1, 2, 2], trigger_index=0)
    out = formats.edges(c, start=2, count=3, channels=[1])
    assert_that(len(out['channels']), equal_to(1))
    assert_that(out['channels'][0], has_entries({'channel': 1, 'pin': 21, 'initial': 0,
                                                 'edges_us': [4.0]}))


def test_summary_measures_frequency_and_duty():
    out = formats.summary(capture_of(square(10, 20), rate=1_000_000))
    ch0, ch1 = out['channels']
    assert_that(ch0, has_entries({'frequency_hz': 100000.0, 'high_fraction': 0.5,
                                  'shortest_pulse_us': 5.0, 'transitions': 39}))
    assert_that(ch1, has_entries({'transitions': 0, 'frequency_hz': None, 'initial': 0}))


def test_text_draws_timeline_with_trigger_marker():
    c = capture_of([0] * 4 + [1] * 4, trigger_index=4)
    out = formats.text(c, width=8)
    lines = out['timeline'].splitlines()
    assert_that(lines[0], equal_to('ch0 gpio20 ____----'))
    assert_that(lines[1], equal_to('ch1 gpio21 ________'))
    assert_that(lines[2], equal_to(' ' * 15 + '^ trigger'))


def test_text_marks_columns_with_edges():
    out = formats.text(capture_of([0, 1, 0, 0]), width=2)
    assert_that(out['timeline'].splitlines()[0], equal_to('ch0 gpio20 |_'))


def test_raw_is_base64_bytes():
    out = formats.raw(capture_of([1, 2, 3]))
    assert_that(base64.b64decode(out['data']), equal_to(bytes([1, 2, 3])))


def test_render_rejects_unknown_format():
    with pytest.raises(ValueError):
        formats.render(capture_of([0]), 'vcd')
