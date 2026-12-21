import pytest
from hamcrest import assert_that, equal_to

from pi_logic.timing import pacing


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
