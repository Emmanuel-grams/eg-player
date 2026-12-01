"""The sound engine for music (shell/egaudio.c), as Python sees it."""
from __future__ import annotations

import ctypes
import sys
from ctypes import POINTER, c_double, c_float, c_int, c_longlong, c_void_p, c_wchar, c_wchar_p
from dataclasses import dataclass

from .. import paths

SHARED, EXCLUSIVE, NULL, FILE = range(4)
PEAK, LOW_SHELF, HIGH_SHELF, LOW_PASS, HIGH_PASS, OCTAVES = range(6)
RATES = (44100, 48000, 88200, 96000, 176400, 192000, 352800, 384000)
LOOK = 72  # frames everything comes later, see egaudio.c
FXP = 40   # settings an enhancement has, see egfx.h


class State(ctypes.Structure):
    _fields_ = [("id", c_longlong), ("changes", c_longlong), ("pos", c_double), ("playing", c_int), ("paused", c_int), ("ended", c_int),
                ("errors", c_int), ("xruns", c_int), ("lost", c_int), ("rate", c_int), ("out_rate", c_int), ("out_bits", c_int),
                ("out_channels", c_int), ("kind", c_int), ("neutral", c_int), ("resampled", c_int), ("opens", c_int), ("guard", c_double),
                ("peak", c_float * 2), ("rms", c_float * 2), ("error_id", c_longlong), ("error", c_wchar * 400), ("device", c_wchar * 160),
                ("fx_load", c_double), ("fx_gain", c_double), ("fx_n", c_int), ("fx_lat", c_int), ("fx_broken", c_int)]


@dataclass
class Device:
    id: str
    name: str
    usual: bool


_dll = None


def library():
    """The DLL, or None if it isn't there or can't be used."""
    global _dll
    if _dll is None:
        try:
            d = ctypes.CDLL(str(paths.bin_dir() / "egaudio.dll"))
            d.eg_create.restype = c_void_p
            for name, args in (("create", [c_wchar_p]), ("destroy", [c_void_p]),
                               ("play", [c_void_p, c_wchar_p, c_double, c_double, c_double, c_double, c_longlong, c_int]),
                               ("next", [c_void_p, c_wchar_p, c_double, c_double, c_double, c_longlong]), ("seek", [c_void_p, c_double]),
                               ("stop", [c_void_p]), ("pause", [c_void_p, c_int]), ("output", [c_void_p, c_int, c_wchar_p, c_wchar_p]),
                               ("volume", [c_void_p, c_double]), ("shape", [c_void_p, c_double, c_int, c_double, c_double]),
                               ("gain", [c_void_p, c_longlong, c_double]), ("eq", [c_void_p, c_int, POINTER(c_double), c_double]),
                               ("filter", [c_void_p, c_wchar_p, c_double]), ("poll", [c_void_p, POINTER(State)]),
                               ("spectrum", [c_void_p, POINTER(c_float), c_int, c_double, c_double]), ("wave", [c_void_p, POINTER(c_float), c_int]), ("scope", [c_void_p, POINTER(c_float), c_int]),
                               ("fx", [c_void_p, c_int, POINTER(c_int), POINTER(c_int), POINTER(c_double), c_int]), ("fx_ir", [c_void_p, c_int, POINTER(c_double), c_int, c_int]),
                               ("fx_test", [c_int, POINTER(c_double), POINTER(c_double), c_int, c_int, POINTER(c_int)]), ("fx_types", []),
                               ("devices", [c_wchar_p, c_int]), ("rates", [c_wchar_p, POINTER(c_int), c_int])):
                getattr(d, "eg_" + name).argtypes = args
            _dll = d
        except (OSError, AttributeError):
            _dll = False
    return _dll or None


def devices() -> list[Device]:
    d = library()
    if d is None:
        return []
    buf = ctypes.create_unicode_buffer(32768)
    d.eg_devices(buf, 32768)
    out = []
    for line in buf.value.splitlines():
        p = line.split("\t")
        if len(p) == 3:
            out.append(Device(p[0], p[1], p[2] == "1"))
    return out


def exclusive_rates(device: str = "") -> list[int]:
    """What a device takes in exclusive mode; asking doesn't open it."""
    d = library()
    if d is None:
        return []
    bits = d.eg_rates(device, (c_int * len(RATES))(*RATES), len(RATES))
    return [r for i, r in enumerate(RATES) if bits >> i & 1]


class Engine:
    def __init__(self, ffmpeg: str = ""):
        self._d = library()
        self._e = self._d.eg_create(ffmpeg or str(paths.bin_dir() / "ffmpeg.exe")) if self._d else None
        if not self._e:
            raise OSError("bin\\egaudio.dll can't be used")
        self._state = State()
        self._bands = (c_float * 256)()
        self._wave = (c_float * 4096)()

    def close(self):
        if self._e:
            self._d.eg_destroy(self._e)
            self._e = None

    def play(self, path: str, start=0.0, begin=0.0, end=0.0, gain=1.0, id=0, paused=False):
        self._d.eg_play(self._e, path, start, begin, end, gain, id, int(paused))

    def next(self, path: str | None, begin=0.0, end=0.0, gain=1.0, id=0):
        self._d.eg_next(self._e, path, begin, end, gain, id)

    def seek(self, t: float):
        self._d.eg_seek(self._e, t)

    def stop(self):
        self._d.eg_stop(self._e)

    def pause(self, on: bool):
        self._d.eg_pause(self._e, int(on))

    def output(self, kind: int, device: str = "", file: str = ""):
        self._d.eg_output(self._e, kind, device, file)

    def volume(self, v: float):
        self._d.eg_volume(self._e, v)

    def shape(self, balance=0.0, mono=0, crossfeed=0.0, crossfade=0.0):
        self._d.eg_shape(self._e, balance, mono, crossfeed, crossfade)

    def gain(self, id: int, gain: float):
        self._d.eg_gain(self._e, id, gain)

    def eq(self, bands: list[tuple[int, float, float, float]], pre: float = 0.0):
        """Bands as (kind, frequency, dB, Q)."""
        flat = [float(x) for b in bands for x in b]
        self._d.eg_eq(self._e, len(bands), (c_double * max(1, len(flat)))(*flat), pre)

    def fx(self, rack: list[tuple[int, int, list[float]]], match: bool = False):
        """The enhancements in their order, as (id, what it is, settings)."""
        n = len(rack)
        flat = [float(x) for _, _, p in rack for x in (list(p) + [0.0] * FXP)[:FXP]]
        self._d.eg_fx(self._e, n, (c_int * max(1, n))(*[r[0] for r in rack]), (c_int * max(1, n))(*[r[1] for r in rack]), (c_double * max(1, len(flat)))(*flat), int(match))

    def fx_ir(self, id: int, samples, rate: int):
        """samples: an array of doubles, left and right by turns"""
        n = len(samples) // 2
        self._d.eg_fx_ir(self._e, id, (c_double * max(1, n * 2)).from_buffer(samples) if n else (c_double * 1)(), n, rate)

    def filter(self, chain: str, speed: float = 1.0):
        self._d.eg_filter(self._e, chain, speed)

    def poll(self) -> State:
        self._d.eg_poll(self._e, ctypes.byref(self._state))
        return self._state

    def spectrum(self, n: int, low: float = 32.0, high: float = 18000.0) -> list[float] | None:
        """Levels in dB, the bands evenly spread over the octaves; None when there's nothing."""
        ok = self._d.eg_spectrum(self._e, self._bands, n, low, high)
        return list(self._bands[:n]) if ok else None

    def wave(self, n: int = 1024) -> list[float] | None:
        return list(self._wave[:n]) if self._d.eg_wave(self._e, self._wave, n) else None

    def scope(self, n: int = 512) -> list[float] | None:
        """The last frames, left and right by turns."""
        return list(self._wave[:n * 2]) if n <= 2048 and self._d.eg_scope(self._e, self._wave, n) else None


if sys.platform != "win32":  # pragma: no cover
    raise ImportError("Windows only")
