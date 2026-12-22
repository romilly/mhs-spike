import pytest
from hamcrest import assert_that, equal_to, has_entries

from pi_logic.analyzer import LogicAnalyzerError
from helpers import Rig


def test_reports_its_configuration():
    rig = Rig(buffer_samples=1024)
    assert_that(rig.analyzer.config(), has_entries({
        'pins': [20, 21, 22, 23, 24, 25, 26, 27],
        'channels': 8,
        'sample_rate_hz': 1_000_000,
        'buffer_samples': 1024,
        'max_capture_samples': 896,
    }))


def test_rejects_bad_configuration():
    rig = Rig()
    for kwargs in ({'pins': []}, {'pins': [1, 1]}, {'pins': [28]}, {'pins': list(range(9))},
                   {'sample_rate_hz': 5_000_000}, {'buffer_samples': 10}):
        with pytest.raises(LogicAnalyzerError):
            rig.analyzer.configure(**kwargs)


def test_cannot_configure_while_armed():
    rig = Rig()
    rig.analyzer.arm('r')
    with pytest.raises(LogicAnalyzerError):
        rig.analyzer.configure(sample_rate_hz=1000)


def test_arming_starts_the_sampler_with_pacing():
    rig = Rig(rate=100_000)
    rig.analyzer.arm('r', pre_samples=10, post_samples=20)
    assert_that(rig.sampler.running, equal_to(True))
    assert_that(rig.sampler.pacing, equal_to((50, 100)))
    assert_that(rig.analyzer.status()['state'], equal_to('armed'))


def test_captures_window_around_rising_edge():
    rig = Rig()
    rig.analyzer.arm('r', pre_samples=4, post_samples=3)
    rig.feed([0] * 10 + [1] * 2 + [0] * 10, poll_every=3)
    assert_that(rig.analyzer.status()['state'], equal_to('idle'))
    capture = rig.completed[0]
    assert_that(capture.samples, equal_to(bytes([0, 0, 0, 0, 1, 1, 0, 0])))
    assert_that(capture.trigger_index, equal_to(4))
    assert_that(rig.sampler.running, equal_to(False))


def test_waits_for_post_trigger_samples():
    rig = Rig()
    rig.analyzer.arm('r', pre_samples=2, post_samples=5)
    rig.feed([0, 0, 0, 1, 1])
    assert_that(rig.analyzer.status()['state'], equal_to('triggered'))
    assert_that(rig.completed, equal_to([]))
    rig.feed([1, 1, 1])
    assert_that(rig.completed, equal_to([]))
    rig.feed([1])
    assert_that(len(rig.completed), equal_to(1))
    assert_that(rig.completed[0].samples, equal_to(bytes([0, 0, 1, 1, 1, 1, 1, 1])))


def test_ignores_triggers_before_pre_trigger_samples_are_in():
    rig = Rig()
    rig.analyzer.arm('r', pre_samples=5, post_samples=1)
    rig.feed([0, 1, 0, 0, 0, 0, 0, 1, 1])
    assert_that(rig.completed[0].samples, equal_to(bytes([0, 0, 0, 0, 0, 1, 1])))


def test_edge_split_across_polls_is_found():
    rig = Rig()
    rig.analyzer.arm('xr', pre_samples=0, post_samples=0)
    rig.feed([0, 0, 0])
    rig.feed([2])
    assert_that(rig.completed[0].samples, equal_to(bytes([2])))


def test_pattern_trigger():
    rig = Rig()
    rig.analyzer.arm('101', pre_samples=1, post_samples=1)
    rig.feed([0, 1, 4, 5, 7, 0])
    assert_that(rig.completed[0].samples, equal_to(bytes([4, 5, 7])))


def test_capture_spans_ring_wrap():
    rig = Rig(buffer_samples=1024)
    rig.analyzer.arm('r', pre_samples=100, post_samples=100)
    rig.feed([0] * 1000, poll_every=200)
    rig.feed([1] + [0] * 150, poll_every=50)
    capture = rig.completed[0]
    assert_that(len(capture.samples), equal_to(201))
    assert_that(capture.samples[100], equal_to(1))
    assert_that(sum(capture.samples), equal_to(1))


def test_times_out_without_trigger():
    rig = Rig()
    rig.analyzer.arm('r', timeout_s=1.0)
    rig.feed([0] * 10)
    rig.now = 1.5
    rig.feed([0] * 10)
    assert_that(rig.failed, equal_to(['no trigger within 1.0 s']))
    assert_that(rig.analyzer.status(), has_entries({'state': 'idle',
                                                    'last_error': 'no trigger within 1.0 s'}))


def test_fails_on_overrun():
    rig = Rig(buffer_samples=1024)
    rig.analyzer.arm('r')
    rig.feed([0] * 1000)
    assert_that(rig.failed[0], equal_to(
        'overrun: samples arrived faster than they were scanned; '
        'lower the sample rate or enlarge the buffer'))


def test_rejects_window_larger_than_ring_allows():
    rig = Rig(buffer_samples=1024)
    with pytest.raises(LogicAnalyzerError):
        rig.analyzer.arm('r', pre_samples=500, post_samples=500)


def test_default_window_fills_max_capture():
    rig = Rig(buffer_samples=1024)
    rig.analyzer.arm('')
    rig.feed([3] * 1000, poll_every=100)
    capture = rig.completed[0]
    assert_that(len(capture.samples), equal_to(896))
    assert_that(capture.trigger_index, equal_to(89))


def test_snapshot_while_running():
    rig = Rig()
    rig.analyzer.run()
    rig.feed([1, 2, 3, 4, 5])
    capture = rig.analyzer.snapshot(3)
    assert_that(capture.samples, equal_to(bytes([3, 4, 5])))
    assert_that(capture.trigger_index, equal_to(None))


def test_snapshot_needs_running():
    with pytest.raises(LogicAnalyzerError):
        Rig().analyzer.snapshot(3)


def test_changing_buffer_size_replaces_the_sampler():
    rig = Rig(buffer_samples=1024)
    rig.analyzer.run()
    rig.analyzer.stop()
    rig.analyzer.configure(buffer_samples=2048)
    assert_that(rig.samplers[0].closed, equal_to(True))
    rig.analyzer.run()
    assert_that(rig.sampler.ring_len, equal_to(2048))


def test_only_selected_pins_are_captured():
    rig = Rig(pins=[3, 5])
    rig.analyzer.run()
    rig.sampler.feed([1 << 3, 1 << 5, (1 << 3) | (1 << 5), 1 << 4])
    assert_that(rig.analyzer.snapshot(4).samples, equal_to(bytes([1, 2, 3, 0])))


def test_background_poller_completes_capture():
    import threading
    done = threading.Event()
    rig = Rig()
    rig.analyzer.on_complete = lambda c: done.set()
    rig.analyzer.arm('r', pre_samples=1, post_samples=1)
    rig.analyzer.start_polling(0.001)
    try:
        with rig.analyzer._lock:
            rig.sampler.feed([0, 0, 1 << 20, 1 << 20])
        assert done.wait(2)
    finally:
        rig.analyzer.stop_polling()
