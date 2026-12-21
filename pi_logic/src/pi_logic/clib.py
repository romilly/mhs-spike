"""ctypes bindings for liblogic.so (built from ../../c by the Makefile)."""
import ctypes
import os
from pathlib import Path

_DEFAULT_PATH = Path(__file__).resolve().parent / 'liblogic.so'


class CTrigger(ctypes.Structure):
    _fields_ = [
        ('level_mask', ctypes.c_uint32),
        ('level_value', ctypes.c_uint32),
        ('rise_mask', ctypes.c_uint32),
        ('fall_mask', ctypes.c_uint32),
    ]


U32P = ctypes.POINTER(ctypes.c_uint32)
U8P = ctypes.POINTER(ctypes.c_uint8)


def _load():
    path = os.environ.get('PI_LOGIC_LIB', str(_DEFAULT_PATH))
    if not Path(path).exists():
        raise ImportError(f'{path} not found: run make in the pi_logic folder')
    lib = ctypes.CDLL(path)

    lib.la_pack_word.argtypes = [ctypes.c_uint32, U8P, ctypes.c_int]
    lib.la_pack_word.restype = ctypes.c_uint8
    lib.la_pack.argtypes = [U32P, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t,
                            U8P, ctypes.c_int, U8P]
    lib.la_pack.restype = None
    lib.la_trigger_matches.argtypes = [ctypes.POINTER(CTrigger), ctypes.c_uint32, ctypes.c_uint32]
    lib.la_trigger_matches.restype = ctypes.c_int
    lib.la_find_trigger.argtypes = [U32P, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t,
                                    U8P, ctypes.c_int, ctypes.POINTER(CTrigger),
                                    ctypes.c_uint32, U32P]
    lib.la_find_trigger.restype = ctypes.c_long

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


lib = _load()


def pins_array(pins):
    return (ctypes.c_uint8 * len(pins))(*pins)


def pack(ring, ring_len, start, count, pins):
    """Pack count raw words from ring into bytes, one channel per bit."""
    out = (ctypes.c_uint8 * count)()
    lib.la_pack(ring, ring_len, start, count, pins_array(pins), len(pins), out)
    return bytes(out)


def find_trigger(ring, ring_len, start, count, pins, trigger, prev):
    """Return (offset or None, last packed sample examined)."""
    last = ctypes.c_uint32()
    offset = lib.la_find_trigger(ring, ring_len, start, count, pins_array(pins), len(pins),
                                 ctypes.byref(trigger), prev, ctypes.byref(last))
    return (None if offset < 0 else offset), last.value
