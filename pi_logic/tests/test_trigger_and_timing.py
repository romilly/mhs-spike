import pytest
from hamcrest import assert_that, equal_to

from pi_logic.timing import pacing
from pi_logic.trigger import parse_trigger


def masks(t):
    return t.level_mask, t.level_value, t.rise_mask, t.fall_mask


def test_parses_levels_and_edges():
    assert_that(masks(parse_trigger('1 0 x r f', 8)),
                equal_to((0b00011, 0b00001, 0b01000, 0b10000)))


def test_empty_trigger_has_no_conditions():
    assert_that(masks(parse_trigger('', 8)), equal_to((0, 0, 0, 0)))


def test_rejects_bad_characters_and_too_many_channels():
    with pytest.raises(ValueError):
        parse_trigger('z', 8)
    with pytest.raises(ValueError):
        parse_trigger('xxx', 2)


def test_pacing_for_one_megahertz():
    assert_that(pacing(1_000_000), equal_to((50, 10, 1_000_000.0)))


def test_pacing_rounds_to_nearest_achievable_rate():
    divider, rng, actual = pacing(300_000)
    assert_that((divider, rng), equal_to((50, 33)))
    assert_that(round(actual), equal_to(303030))


def test_pacing_rejects_rates_out_of_range():
    with pytest.raises(ValueError):
        pacing(2_000_000)
    with pytest.raises(ValueError):
        pacing(0)
