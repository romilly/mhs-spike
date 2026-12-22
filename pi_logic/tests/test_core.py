"""The C core, through ctypes."""
import ctypes

from hamcrest import assert_that, equal_to

from pi_logic import clib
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
