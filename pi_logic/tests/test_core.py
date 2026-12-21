"""The C core, through ctypes."""
import ctypes

from hamcrest import assert_that, equal_to

from pi_logic import clib
from pi_logic.trigger import parse_trigger
from helpers import PINS, words


def ring_of(packed):
    arr = (ctypes.c_uint32 * len(packed))(*words(packed))
    return ctypes.cast(arr, ctypes.POINTER(ctypes.c_uint32)), arr


def test_pack_word_maps_pins_to_channel_bits():
    pins = clib.pins_array([3, 0, 31])
    assert_that(clib.lib.la_pack_word(0b1000, pins, 3), equal_to(0b001))
    assert_that(clib.lib.la_pack_word(0b0001, pins, 3), equal_to(0b010))
    assert_that(clib.lib.la_pack_word(1 << 31, pins, 3), equal_to(0b100))
    assert_that(clib.lib.la_pack_word(0xFFFFFFF6, pins, 3), equal_to(0b100))


def test_pack_wraps_around_the_ring():
    ring, _keep = ring_of([1, 2, 3, 4, 5])
    assert_that(clib.pack(ring, 5, 3, 4, PINS), equal_to(bytes([4, 5, 1, 2])))


def test_find_rising_edge():
    ring, _keep = ring_of([0, 0, 0, 4, 4, 0])
    offset, last = clib.find_trigger(ring, 6, 0, 6, PINS, parse_trigger('xxr', 8), 0)
    assert_that(offset, equal_to(3))
    assert_that(last, equal_to(4))


def test_find_falling_edge_with_level_qualifier():
    # ch0 falls at index 2 while ch1 is low; at index 5 while ch1 is high
    ring, _keep = ring_of([1, 1, 0, 3, 3, 2])
    offset, _ = clib.find_trigger(ring, 6, 0, 6, PINS, parse_trigger('f1', 8), 0)
    assert_that(offset, equal_to(5))


def test_no_match_reports_last_sample_for_resume():
    ring, _keep = ring_of([0, 1, 1, 1])
    offset, last = clib.find_trigger(ring, 4, 0, 4, PINS, parse_trigger('xr', 8), 0)
    assert_that(offset, equal_to(None))
    assert_that(last, equal_to(1))


def test_edge_against_prev_from_earlier_scan():
    ring, _keep = ring_of([1, 1])
    offset, _ = clib.find_trigger(ring, 2, 0, 2, PINS, parse_trigger('r', 8), 0)
    assert_that(offset, equal_to(0))
    offset, _ = clib.find_trigger(ring, 2, 0, 2, PINS, parse_trigger('r', 8), 1)
    assert_that(offset, equal_to(None))


def test_search_wraps_around_the_ring():
    ring, _keep = ring_of([2, 0, 0, 0])
    offset, _ = clib.find_trigger(ring, 4, 2, 3, PINS, parse_trigger('xr', 8), 0)
    assert_that(offset, equal_to(2))


def test_empty_trigger_fires_on_first_sample():
    ring, _keep = ring_of([0, 0])
    offset, _ = clib.find_trigger(ring, 2, 0, 2, PINS, parse_trigger('', 8), 0)
    assert_that(offset, equal_to(0))


def test_dma_sampler_fails_cleanly_without_hardware():
    import os
    import pytest
    from pi_logic.sampler import DmaSampler
    if os.path.exists('/dev/vcio') and os.geteuid() == 0:
        pytest.skip('on a Pi as root: this would really start the DMA')
    with pytest.raises(OSError):
        DmaSampler(1024)
    with pytest.raises(OSError, match='channel'):
        DmaSampler(1024, dma_channel=15)
