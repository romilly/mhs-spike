import asyncio

import pytest

pytest.importorskip('device_connect_edge')

from hamcrest import assert_that, equal_to, has_entries

from pi_logic.driver import LogicAnalyzerDriver
from helpers import Rig


@pytest.fixture
def rig():
    r = Rig()
    r.driver = LogicAnalyzerDriver(r.analyzer)
    r.emitted = []

    async def record(event_name, payload):
        r.emitted.append((event_name, payload))
    r.driver._emit_event_internal = record
    return r


def call(coro):
    return asyncio.run(coro)


def test_is_labelled_for_discovery():
    assert_that(LogicAnalyzerDriver.device_type, equal_to('logic_analyzer'))
    assert_that(LogicAnalyzerDriver.labels, equal_to({'category': ['instrument', 'sensor'],
                                                      'modality': 'logic'}))


def test_advertises_its_rpcs_and_events(rig):
    caps = rig.driver.capabilities
    assert_that(sorted(f.name for f in caps.functions), equal_to(
        ['arm', 'configure', 'get_capture', 'get_config', 'get_status', 'read_pins', 'run',
         'snapshot', 'stop', 'test_signal']))
    assert_that(sorted(e.name for e in caps.events),
                equal_to(['capture_complete', 'capture_failed']))


def test_configure_reports_errors_instead_of_raising(rig):
    out = call(rig.driver.configure(pins=[1, 1]))
    assert_that(out, has_entries({'ok': False}))
    out = call(rig.driver.configure(sample_rate_hz=10_000))
    assert_that(out, has_entries({'ok': True, 'sample_rate_hz': 10_000}))


def test_arm_capture_and_read_back(rig):
    async def scenario():
        rig.driver._loop = asyncio.get_running_loop()
        armed = await rig.driver.arm(trigger='r', pre_samples=2, post_samples=2)
        rig.feed([0, 0, 0, 1, 1, 0, 0])
        await asyncio.sleep(0.01)
        return armed, await rig.driver.get_capture(format='edges')

    armed, capture = call(scenario())
    assert_that(armed, has_entries({'ok': True, 'state': 'armed'}))
    assert_that(capture['channels'][0], has_entries({'initial': 0, 'edges_us': [0.0, 2.0]}))
    assert_that([name for name, _ in rig.emitted], equal_to(['capture_complete']))
    assert_that(rig.emitted[0][1], has_entries({
        'samples': 5, 'trigger_index': 2, 'sample_rate_hz': 1_000_000.0}))


def test_failed_capture_emits_event(rig):
    async def scenario():
        rig.driver._loop = asyncio.get_running_loop()
        await rig.driver.arm(trigger='r', timeout_s=1)
        rig.now = 2
        rig.analyzer.poll()
        await asyncio.sleep(0.01)

    call(scenario())
    assert_that([name for name, _ in rig.emitted], equal_to(['capture_failed']))
    assert_that(rig.emitted[0][1], has_entries({'reason': 'no trigger within 1 s'}))


def test_bad_trigger_is_reported(rig):
    assert_that(call(rig.driver.arm(trigger='q')), has_entries({'ok': False}))


def test_get_capture_before_any_capture(rig):
    assert_that(call(rig.driver.get_capture()), has_entries({'ok': False}))


def test_snapshot_returns_formatted_capture(rig):
    call(rig.driver.run())
    rig.feed([0, 1, 0, 1])
    out = call(rig.driver.snapshot(samples=4, format='summary'))
    assert_that(out['channels'][0], has_entries({'transitions': 3}))
