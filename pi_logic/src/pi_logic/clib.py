"""ctypes bindings for liblogic.so (built from ../../c by the Makefile).

The library is loaded on first use, so the Pico route, which needs none of
it, works without running make. Only the Pi-only DMA sampler (--direct)
requires it; rle_decode falls back to Python when it is missing.
"""
import ctypes
import os
from pathlib import Path

_DEFAULT_PATH = Path(__file__).resolve().parent / 'liblogic.so'


MAX_STAGES = 4
LT_MATCH, LT_PULSE = 0, 1


class CStage(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in (
        'kind', 'level_mask', 'level_value', 'rise_mask', 'fall_mask', 'edge_mask',
        'channel', 'level', 'outside', 'min_width', 'max_width', 'count', 'within')]


class CTrigger(ctypes.Structure):
    _fields_ = [('n', ctypes.c_uint32), ('stage', CStage * MAX_STAGES)]


class CEngine(ctypes.Structure):
    _fields_ = [
        ('t', CTrigger),
        ('stage', ctypes.c_uint32),
        ('hits', ctypes.c_uint32),
        ('index', ctypes.c_uint64),
        ('stage_start', ctypes.c_uint64),
        ('pulse_start', ctypes.c_uint64),
        ('fired_at', ctypes.c_uint64),
        ('prev', ctypes.c_uint8),
        ('have_prev', ctypes.c_uint8),
        ('matched', ctypes.c_uint8),
        ('steady', ctypes.c_uint8),
        ('in_pulse', ctypes.c_uint8),
        ('fired', ctypes.c_uint8),
    ]


U32P = ctypes.POINTER(ctypes.c_uint32)
U8P = ctypes.POINTER(ctypes.c_uint8)


class LibraryMissing(ImportError):
    pass


def _load():
    path = os.environ.get('PI_LOGIC_LIB', str(_DEFAULT_PATH))
    if not Path(path).exists():
        raise LibraryMissing(f'{path} not found: run make in the pi_logic folder '
                             '(needed only for --direct, without a Pico)')
    lib = ctypes.CDLL(path)

    lib.la_pack_word.argtypes = [ctypes.c_uint32, U8P, ctypes.c_int]
    lib.la_pack_word.restype = ctypes.c_uint8
    lib.la_pack.argtypes = [U32P, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t,
                            U8P, ctypes.c_int, U8P]
    lib.la_pack.restype = None
    lib.lt_parse_match.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.POINTER(CStage)]
    lib.lt_parse_match.restype = ctypes.c_int
    lib.lt_engine_reset.argtypes = [ctypes.POINTER(CEngine), ctypes.POINTER(CTrigger),
                                    ctypes.c_uint64]
    lib.lt_engine_reset.restype = None
    lib.lt_engine_feed.argtypes = [ctypes.POINTER(CEngine), ctypes.c_char_p, ctypes.c_size_t]
    lib.lt_engine_feed.restype = ctypes.c_int
    lib.lt_rle_encode.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_size_t,
                                  ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
    lib.lt_rle_encode.restype = ctypes.c_size_t
    lib.lt_rle_decode.argtypes = [ctypes.c_char_p, ctypes.c_size_t, U8P, ctypes.c_size_t]
    lib.lt_rle_decode.restype = ctypes.c_size_t

    lib.la_dma_open.argtypes = [ctypes.c_int, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_size_t]
    lib.la_dma_open.restype = ctypes.c_void_p
    lib.la_dma_start.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32]
    lib.la_dma_start.restype = ctypes.c_int
    lib.la_dma_position.argtypes = [ctypes.c_void_p]
    lib.la_dma_position.restype = ctypes.c_size_t
    lib.la_dma_running.argtypes = [ctypes.c_void_p]
    lib.la_dma_running.restype = ctypes.c_int
    lib.la_dma_stop.argtypes = [ctypes.c_void_p]
    lib.la_dma_stop.restype = None
    lib.la_dma_ring.argtypes = [ctypes.c_void_p]
    lib.la_dma_ring.restype = U32P
    lib.la_dma_ring_len.argtypes = [ctypes.c_void_p]
    lib.la_dma_ring_len.restype = ctypes.c_size_t
    lib.la_dma_close.argtypes = [ctypes.c_void_p]
    lib.la_dma_close.restype = None
    return lib


class _LazyLib:
    _lib = None

    def __getattr__(self, name):
        if _LazyLib._lib is None:
            _LazyLib._lib = _load()
        return getattr(_LazyLib._lib, name)


lib = _LazyLib()


def available():
    try:
        lib.la_pack_word
        return True
    except LibraryMissing:
        return False


def pins_array(pins):
    return (ctypes.c_uint8 * len(pins))(*pins)


def pack(ring, ring_len, start, count, pins):
    """Pack count raw words from ring into bytes, one channel per bit."""
    out = (ctypes.c_uint8 * count)()
    lib.la_pack(ring, ring_len, start, count, pins_array(pins), len(pins), out)
    return bytes(out)


class Engine:
    """The C trigger engine (lt_trigger.c)."""

    def __init__(self, trigger, start_index=0):
        self._e = CEngine()
        lib.lt_engine_reset(ctypes.byref(self._e), ctypes.byref(trigger), start_index)

    def feed(self, samples):
        """Feed packed sample bytes; return the absolute firing index or None."""
        if lib.lt_engine_feed(ctypes.byref(self._e), bytes(samples), len(samples)):
            return self._e.fired_at
        return None

    @property
    def stage(self):
        return self._e.stage


_EMIT = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint8), ctypes.c_size_t)


def rle_encode(samples):
    chunks = []

    def emit(_ctx, data, n):
        chunks.append(ctypes.string_at(data, n))

    callback = _EMIT(emit)
    lib.lt_rle_encode(bytes(samples), len(samples), 0, len(samples),
                      ctypes.cast(callback, ctypes.c_void_p), None)
    return b''.join(chunks)


def rle_decode(data, cap):
    if not available():
        return rle_decode_py(data, cap)
    out = (ctypes.c_uint8 * cap)()
    n = lib.lt_rle_decode(bytes(data), len(data), out, cap)
    if n == ctypes.c_size_t(-1).value:
        raise ValueError('malformed RLE data')
    return bytes(out[:n])


def rle_decode_py(data, cap):
    """Pure-Python decoder, the same format as lt_rle_decode."""
    out = bytearray()
    i, n = 0, len(data)
    while i < n:
        value = data[i]
        i += 1
        length = shift = 0
        while True:
            if i >= n or shift > 35:
                raise ValueError('malformed RLE data')
            b = data[i]
            i += 1
            length |= (b & 0x7F) << shift
            shift += 7
            if not b & 0x80:
                break
        if length == 0 or len(out) + length > cap:
            raise ValueError('malformed RLE data')
        out += bytes((value,)) * length
    return bytes(out)
