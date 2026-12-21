"""The C trigger engine and the trigger spec parser."""
import pytest
from hamcrest import assert_that, equal_to

from pi_logic.clib import Engine, rle_decode, rle_encode
from pi_logic.trigger import to_ctrigger, to_wire

RATE = 1_000_000  # 1 sample per us, so us and samples are the same


def fire(spec, samples, chunk=None, channels=8, start=0):
    engine = Engine(to_ctrigger(to_wire(spec, channels, RATE), channels), start)
    samples = bytes(samples)
    step = chunk or len(samples) or 1
    for i in range(0, len(samples), step):
        at = engine.feed(samples[i:i + step])
        if at is not None:
            return at
    return None


def pulses(*runs):
    """runs of (value, length) -> samples"""
    out = []
    for value, length in runs:
        out += [value] * length
    return out


# ---- single-stage match ----

def test_empty_trigger_fires_on_first_sample():
    assert_that(fire('', [0, 0]), equal_to(0))


def test_start_index_offsets_result():
    assert_that(fire('', [0], start=100), equal_to(100))


def test_rising_edge():
    assert_that(fire('xxr', [0, 0, 0, 4, 4, 0]), equal_to(3))


def test_no_edge_on_first_sample():
    assert_that(fire('r', [1, 1, 1]), equal_to(None))


def test_level_already_true_fires_at_once():
    assert_that(fire('1', [1, 1]), equal_to(0))


def test_falling_edge_qualified_by_level():
    assert_that(fire('f1', [1, 1, 0, 3, 3, 2]), equal_to(5))


def test_either_edge():
    assert_that(fire('xe', [0, 0, 2, 2]), equal_to(2))
    assert_that(fire('xe', [2, 2, 0, 0]), equal_to(2))


def test_edge_split_across_feeds():
    assert_that(fire('xr', [0, 0, 0, 2], chunk=1), equal_to(3))
    assert_that(fire('xr', [0, 0, 0, 2, 2, 2], chunk=3), equal_to(3))


def test_level_pattern_hits_when_it_becomes_true():
    # 0b101: fires at index 2 (value 5)
    assert_that(fire('101', [0, 1, 5, 5]), equal_to(2))


def test_count_waits_for_nth_occurrence():
    samples = pulses((0, 2), (1, 2), (0, 2), (1, 2), (0, 2), (1, 2))
    assert_that(fire([{'match': 'r', 'count': 3}], samples), equal_to(10))


def test_count_with_level_needs_condition_to_reenter():
    samples = pulses((1, 5), (0, 1), (1, 1))
    assert_that(fire([{'match': '1', 'count': 2}], samples), equal_to(6))


def test_long_steady_runs_are_skipped_correctly():
    samples = [0] * 10000 + [1] + [1] * 10000
    assert_that(fire('r', samples, chunk=777), equal_to(10000))


# ---- sequences ----

def test_sequence_of_two_edges():
    samples = pulses((0, 3), (1, 3), (3, 3))
    assert_that(fire([{'match': 'r'}, {'match': 'xr'}], samples), equal_to(6))


def test_second_stage_ignores_edge_on_same_sample_as_first():
    samples = pulses((0, 3), (3, 3), (1, 2), (3, 2))
    assert_that(fire([{'match': 'r'}, {'match': 'xr'}], samples), equal_to(8))


def test_within_restarts_sequence_when_too_late():
    # ch0 rises at 2, ch1 rises 10 samples later: too late for within 5.
    # ch0 rises again at 20, ch1 3 samples later: fires at 23.
    samples = pulses((0, 2), (1, 10), (3, 4), (0, 4), (1, 3), (3, 3))
    spec = [{'match': 'r'}, {'match': 'xr', 'within_us': 5}]
    assert_that(fire(spec, samples), equal_to(23))


def test_within_restart_still_sees_first_stage_on_that_sample():
    # first ch0 rise at 1 expires; ch0 rises again at 10 (sample that would
    # have been checked against stage 1); ch1 at 12
    samples = pulses((0, 1), (1, 8), (0, 1), (1, 2), (3, 2))
    spec = [{'match': 'r'}, {'match': 'xr', 'within_us': 3}]
    assert_that(fire(spec, samples), equal_to(12))


def test_three_stages():
    samples = pulses((0, 1), (1, 1), (0, 1), (2, 1), (0, 1), (4, 1))
    spec = [{'match': 'r'}, {'match': 'xr'}, {'match': 'xxr'}]
    assert_that(fire(spec, samples), equal_to(5))


# ---- pulse width ----

def test_pulse_in_range_fires_at_its_end():
    samples = pulses((0, 2), (1, 3), (0, 2), (1, 10), (0, 2))
    spec = [{'pulse': {'channel': 0, 'level': 1, 'min_us': 8, 'max_us': 12}}]
    assert_that(fire(spec, samples), equal_to(17))


def test_glitch_trigger_catches_short_pulse():
    samples = pulses((0, 2), (1, 10), (0, 5), (1, 1), (0, 3))
    spec = [{'pulse': {'channel': 0, 'level': 1, 'max_us': 2}}]
    assert_that(fire(spec, samples), equal_to(18))


def test_low_pulse():
    samples = pulses((1, 2), (0, 4), (1, 2))
    spec = [{'pulse': {'channel': 0, 'level': 0, 'min_us': 4, 'max_us': 4}}]
    assert_that(fire(spec, samples), equal_to(6))


def test_outside_catches_timing_violation():
    samples = pulses((1, 1), (0, 10), (1, 1), (0, 10), (1, 1), (0, 13), (1, 2))
    spec = [{'pulse': {'channel': 0, 'level': 0, 'min_us': 9, 'max_us': 11, 'outside': True}}]
    assert_that(fire(spec, samples), equal_to(36))


def test_pulse_in_progress_at_start_is_ignored():
    samples = pulses((1, 3), (0, 2), (1, 3), (0, 1))
    spec = [{'pulse': {'channel': 0, 'level': 1, 'min_us': 3, 'max_us': 3}}]
    assert_that(fire(spec, samples), equal_to(8))


def test_pulse_on_other_channel():
    samples = pulses((0, 2), (4, 5), (0, 1))
    spec = [{'pulse': {'channel': 2, 'min_us': 5}}]
    assert_that(fire(spec, samples), equal_to(7))


def test_edge_then_pulse_sequence():
    # ch1 falls (start), then a 4-sample high pulse on ch0 within 20
    samples = pulses((2, 2), (0, 2), (1, 2), (0, 2), (1, 4), (0, 2))
    spec = [{'match': 'xf'}, {'pulse': {'channel': 0, 'min_us': 4, 'max_us': 4},
                              'within_us': 20}]
    assert_that(fire(spec, samples), equal_to(12))


# ---- spec validation ----

@pytest.mark.parametrize('spec', [
    'z', 'xxxxxxxxx', [{'match': 'r', 'pulse': {}}], [{}], [{'match': 'r', 'bogus': 1}],
    [{'pulse': {'channel': 9, 'min_us': 1}}], [{'pulse': {'channel': 0}}],
    [{'pulse': {'channel': 0, 'min_us': 5, 'max_us': 2}}], [{'match': 'r', 'within_us': 2}],
    [{'match': 'r', 'count': 0}], [{'match': 'r'}] * 5, 42,
])
def test_rejects_bad_specs(spec):
    with pytest.raises(ValueError):
        to_wire(spec, 8, RATE)


def test_wire_form_is_in_samples():
    wire = to_wire([{'match': 'r'},
                    {'pulse': {'channel': 1, 'level': 0, 'min_us': 2, 'max_us': 3},
                     'within_us': 10, 'count': 2}], 8, 2_000_000)
    assert_that(wire, equal_to([
        {'match': 'r', 'count': 1, 'within': 0},
        {'pulse': {'channel': 1, 'level': 0, 'min': 4, 'max': 6, 'outside': False},
         'count': 2, 'within': 20},
    ]))


# ---- RLE ----

@pytest.mark.parametrize('samples', [
    b'', b'\x00', b'\x01' * 300, bytes(range(256)), b'\x00' * 20000 + b'\x05' + b'\x00' * 3,
])
def test_rle_round_trip(samples):
    encoded = rle_encode(samples)
    assert_that(rle_decode(encoded, len(samples)), equal_to(samples))


def test_rle_is_compact_for_long_runs():
    assert_that(rle_encode(b'\x07' * 20000), equal_to(bytes([7, 0xA0, 0x9C, 0x01])))


def test_rle_decode_rejects_truncated_or_oversized():
    with pytest.raises(ValueError):
        rle_decode(bytes([7, 0x80]), 100)
    with pytest.raises(ValueError):
        rle_decode(bytes([7, 10]), 5)
