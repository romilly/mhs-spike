"""The Pico route must work after a plain pip install, without make."""
import subprocess
import sys
from pathlib import Path

from hamcrest import assert_that, equal_to

from pi_logic.clib import rle_decode, rle_decode_py, rle_encode

SRC = Path(__file__).resolve().parent.parent / 'src'

SCRIPT = '''
import pi_logic.clib as clib
assert not clib.available()
from pi_logic.pico_analyzer import PicoAnalyzer
from pi_logic.pico_link import PicoLink
from pi_logic.trigger import to_wire
from pi_logic import check, formats, runner
wire = to_wire([{"match": "xr"}, {"pulse": {"channel": 0, "max_us": 1}, "within_us": 5}], 8, 1e6)
assert wire[1]["within"] == 5, wire
for bad in ("q", "xxxxxxxxx"):
    try:
        to_wire(bad, 8, 1e6)
    except ValueError:
        pass
    else:
        raise AssertionError(bad)
assert clib.rle_decode(bytes([3, 0x82, 0x01, 0, 1]), 200) == b"\\x03" * 130 + b"\\x00"
try:
    clib.lib.la_pack_word
except clib.LibraryMissing as e:
    assert "make" in str(e)
else:
    raise AssertionError("library should be missing")
print("ok")
'''


def test_pico_route_imports_and_runs_without_the_c_library():
    env = {'PI_LOGIC_LIB': '/nonexistent/liblogic.so', 'PYTHONPATH': str(SRC)}
    out = subprocess.run([sys.executable, '-c', SCRIPT], env=env, capture_output=True,
                         text=True)
    assert_that((out.returncode, out.stdout.strip(), out.stderr), equal_to((0, 'ok', '')))


def test_python_rle_decoder_matches_c():
    samples = bytes([0] * 5000 + [1, 2, 2, 3] + [7] * 300)
    encoded = rle_encode(samples)
    assert_that(rle_decode_py(encoded, len(samples)), equal_to(samples))
    assert_that(rle_decode_py(encoded, len(samples)), equal_to(rle_decode(encoded, len(samples))))
