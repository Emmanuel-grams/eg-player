"""The sound engine for music (shell/egaudio.c), as Python sees it."""
from __future__ import annotations

import ctypes
import sys
from ctypes import POINTER, c_char_p, c_double, c_float, c_int, c_longlong, c_void_p, c_wchar, c_wchar_p
from dataclasses import dataclass

from .. import paths

SHARED, EXCLUSIVE, NULL, FILE, ASIO = range(5)
PEAK, LOW_SHELF, HIGH_SHELF, LOW_PASS, HIGH_PASS, OCTAVES = range(6)
RATES = (44100, 48000, 88200, 96000, 176400, 192000, 352800, 384000)
LOOK = 72  # frames everything comes later, see egaudio.c
FXP = 64   # settings an enhancement has, see egfx.h
WHERE, DELTA = 56, 57   # two of them every one has: where it works, and how much of only what it changes is heard


class State(ctypes.Structure):
    _fields_ = [("id", c_longlong), ("changes", c_longlong), ("pos", c_double), ("playing", c_int), ("paused", c_int), ("ended", c_int),
                ("errors", c_int), ("xruns", c_int), ("lost", c_int), ("rate", c_int), ("out_rate", c_int), ("out_bits", c_int),
                ("out_channels", c_int), ("kind", c_int), ("neutral", c_int), ("resampled", c_int), ("opens", c_int), ("guard", c_double),
                ("peak", c_float * 2), ("rms", c_float * 2), ("error_id", c_longlong), ("error", c_wchar * 400), ("device", c_wchar * 160),
                ("fx_load", c_double), ("fx_gain", c_double), ("fx_n", c_int), ("fx_lat", c_int), ("fx_broken", c_int),
                ("guard_events", c_longlong), ("guard_frames", c_longlong), ("overs", c_longlong), ("guard_most", c_double),
                ("guard_on", c_int), ("dither", c_int), ("resampler", c_int), ("follow", c_int), ("monitor", c_int),
                ("latency", c_int), ("buf_frames", c_int), ("asio_type", c_int), ("dropouts", c_int), ("noise", c_int)]


NO_DITHER, TPDF, SHAPED = range(3)                          # dither, below 32 bits
QUICK, GOOD, BEST, FINEST = range(4)                        # the converter: FFmpeg's own, soxr at 20, 28 and 33 bits
STEREO, MONO, SIDES, LEFT_ALONE, RIGHT_ALONE = range(5)     # the monitor section
ASIO_TYPES = {0: "16-bit (MSB)", 1: "24-bit (MSB)", 2: "32-bit (MSB)", 3: "32-bit float (MSB)", 4: "64-bit float (MSB)",
              8: "16 in 32 bits (MSB)", 9: "18 in 32 bits (MSB)", 10: "20 in 32 bits (MSB)", 11: "24 in 32 bits (MSB)",
              16: "16-bit", 17: "24-bit", 18: "32-bit", 19: "32-bit float", 20: "64-bit float",
              24: "16 in 32 bits", 25: "18 in 32 bits", 26: "20 in 32 bits", 27: "24 in 32 bits", 32: "DSD", 33: "DSD", 40: "DSD"}


class AsioInfo(ctypes.Structure):
    _fields_ = [(n, c_int) for n in ("ok", "inputs", "outputs", "least", "most", "preferred", "granularity", "type", "in_lat", "out_lat",
                                     "version", "rates")] + [("rate", c_double), ("name", c_wchar * 64), ("error", c_wchar * 200),
                                                             ("channels", (c_wchar * 32) * 64)]


class MeterOut(ctypes.Structure):
    """What a meter has measured: loudness in LUFS and LU, levels in dB; below -150 means nothing."""
    _fields_ = [(n, c_double) for n in ("m", "s", "i", "lra", "m_max", "s_max")] + \
               [(n, c_double * 2) for n in ("tp", "tp_max", "peak", "peak_max", "vu", "ppm", "rms")] + \
               [("corr", c_double), ("balance", c_double), ("seconds", c_double), ("clips", c_longlong * 2), ("overs", c_longlong * 2),
                ("running", c_int), ("oversampling", c_int)]


SOURCE, PROCESSED, OUTPUT = range(3)          # where a meter measures
RESET, PAUSE, GO_ON, PER_SONG, ACROSS, LEVELS_ANEW = range(6)
BOTH, LEFT, RIGHT, MID, SIDE, PAIR, PHASE = range(7)       # what the analyzer looks at
HANN, BLACKMAN_HARRIS, FLAT_TOP = range(3)
LVB = 200                                      # the histogram of levels: half-dB steps from -100 dBFS


class CmpState(ctypes.Structure):
    _fields_ = [(n, c_int) for n in ("active", "sel", "playing", "ended", "rate", "owns", "loop_on")] + [("pos", c_double)] + \
               [(n, c_longlong) for n in ("frame", "asked_at", "switched_at")] + [("len", c_longlong * 4), ("loop_a", c_longlong), ("loop_b", c_longlong)]


CMP_GAIN, CMP_OFFSET, CMP_OWN, CMP_LOOP, CMP_PLAY = range(5)
LOOK_AHEAD = LOOK


class CheckOut(ctypes.Structure):
    """Faults found in a file: see shell/egcheck.h"""
    _fields_ = [(n, c_double * 2) for n in ("dc", "rms", "peak")] + [("clip_runs", c_longlong * 2)] + \
               [(n, c_double) for n in ("lead", "trail", "longest_gap")] + [("dropouts", c_longlong), ("clicks", c_longlong)] + \
               [(n, c_double) for n in ("negative", "corr", "mono_loss")] + [("bits", c_int), ("frames", c_longlong)] + \
               [(n, c_double) for n in ("first_click", "first_dropout", "first_clip")]



class BeatOut(ctypes.Structure):
    """What a song is like: see shell/egbeat.h"""
    _fields_ = [(n, c_double) for n in ("bpm", "conf", "period", "phase", "clear")] + [("key", c_int), ("minor", c_int), ("key_conf", c_double),
               ("down", c_int), ("nbeats", c_int)] + [(n, c_double) for n in ("loud_db", "onset", "bright", "energy", "music_from", "music_to", "length")] +                [("vec", c_float * 40)]


BEAT_VEC = 40

@dataclass
class FxRead:
    """What one processor shows: the most it took away or added (dB, up to four bands) and the highest peaks in and out since it was
    last read, the level its detector sees (dB), how late it is (frames), whether it broke, how far it's faded in."""
    gr: tuple
    peak_in: float
    peak_out: float
    level: float
    late: int
    broken: bool
    on: float


def _fx_read(v) -> FxRead:
    return FxRead(tuple(v[:4]), v[4], v[5], v[6], int(v[7]), v[8] > 0, v[9])


def _flat(rack):
    n = len(rack)
    flat = [float(x) for _, _, p in rack for x in (list(p) + [0.0] * FXP)[:FXP]]
    return n, (c_int * max(1, n))(*[r[0] for r in rack]), (c_int * max(1, n))(*[r[1] for r in rack]), (c_double * max(1, len(flat)))(*flat)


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
                               ("next", [c_void_p, c_wchar_p, c_double, c_double, c_double, c_longlong]),
                               ("next_mix", [c_void_p, c_wchar_p, c_double, c_double, c_double, c_double, c_longlong, c_longlong, c_double,
                                             c_double, c_double, c_double, c_double, c_double]), ("automixes", [c_void_p]), ("karaoke", [c_void_p, c_double, c_double, c_double]), ("seek", [c_void_p, c_double]),
                               ("stop", [c_void_p]), ("pause", [c_void_p, c_int]), ("output", [c_void_p, c_int, c_wchar_p, c_wchar_p]),
                               ("volume", [c_void_p, c_double]), ("shape", [c_void_p, c_double, c_int, c_double, c_double]),
                               ("gain", [c_void_p, c_longlong, c_double]), ("eq", [c_void_p, c_int, POINTER(c_double), c_double]),
                               ("filter", [c_void_p, c_wchar_p, c_double]), ("poll", [c_void_p, POINTER(State)]),
                               ("spectrum", [c_void_p, POINTER(c_float), c_int, c_double, c_double]), ("wave", [c_void_p, POINTER(c_float), c_int]), ("scope", [c_void_p, POINTER(c_float), c_int]),
                               ("fx", [c_void_p, c_int, POINTER(c_int), POINTER(c_int), POINTER(c_double), c_int]), ("fx_ir", [c_void_p, c_int, POINTER(c_double), c_int, c_int]),
                               ("fx_test", [c_int, POINTER(c_double), POINTER(c_double), c_int, c_int, POINTER(c_int)]), ("fx_types", []),
                               ("devices", [c_wchar_p, c_int]), ("rates", [c_wchar_p, POINTER(c_int), c_int]),
                               ("meter", [c_void_p, c_int, POINTER(MeterOut)]), ("meter_ctl", [c_void_p, c_int, c_int]),
                               ("correlation", [c_void_p, c_int, POINTER(c_float), c_int, c_double, c_double]),
                               ("meter_new", [c_int]), ("meter_feed", [c_void_p, POINTER(c_double), c_int]), ("meter_get", [c_void_p, POINTER(MeterOut)]),
                               ("meter_free", [c_void_p]), ("meter_feedf", [c_void_p, POINTER(c_float), c_longlong]),
                               ("analyze", [c_void_p, c_int, c_int, c_int, c_int, c_int, POINTER(c_float), POINTER(c_float), c_int, c_double, c_double]),
                               ("analyze_buf", [POINTER(c_float), c_int, c_int, c_int, c_int, c_int, c_int, POINTER(c_float), POINTER(c_float), c_int, c_double, c_double]),
                               ("levels", [c_void_p, c_int, POINTER(ctypes.c_uint)]), ("meter_levels", [c_void_p, POINTER(ctypes.c_uint)]),
                               ("cmp_rate", [c_void_p, c_int]), ("cmp_begin", [c_void_p, c_int]), ("cmp_end", [c_void_p]),
                               ("cmp_load", [c_void_p, c_int, POINTER(c_float), c_longlong, c_double]), ("cmp_select", [c_void_p, c_int]),
                               ("cmp_seek", [c_void_p, c_longlong]), ("cmp_set", [c_void_p, c_int, c_int, c_double, c_longlong, c_longlong]),
                               ("cmp_state", [c_void_p, POINTER(CmpState)]), ("cmp_peaks", [c_void_p, c_int, c_longlong, c_longlong, c_int, POINTER(c_float)]),
                               ("cmp_frames", [c_void_p, c_int, c_longlong, c_int, POINTER(c_float)]),
                               ("align", [POINTER(c_float), c_longlong, POINTER(c_float), c_longlong, c_longlong, c_longlong]),
                               ("played", [c_void_p]), ("check_new", [c_int]), ("check_feed", [c_void_p, POINTER(c_float), c_longlong]),
                               ("check_get", [c_void_p, POINTER(CheckOut)]), ("check_free", [c_void_p]),
                               ("fx_read", [c_void_p, c_int, POINTER(c_double)]), ("rack_new", []),
                               ("rack_set", [c_void_p, c_int, POINTER(c_int), POINTER(c_int), POINTER(c_double), c_int, c_int]),
                               ("rack_run", [c_void_p, POINTER(c_double), c_int, c_int]), ("rack_read", [c_void_p, c_int, POINTER(c_double)]),
                               ("rack_free", [c_void_p]),
                               ("fx_curve", [c_int, POINTER(c_int), POINTER(c_int), POINTER(c_double), c_int, POINTER(c_double), c_int, c_double, c_double, POINTER(c_double)]),
                               ("eq_curve", [POINTER(c_double), c_int, POINTER(c_double), c_int, POINTER(c_double)]),
                               ("fx_response", [c_int, POINTER(c_int), POINTER(c_int), POINTER(c_double), c_int, POINTER(c_double), c_int, c_double, POINTER(c_double)]),
                               ("path", [c_void_p, c_int, c_int, c_int, c_int]), ("asio", [c_void_p, c_int, c_int, c_int]),
                               ("monitor", [c_void_p, c_int, c_int, c_int, c_int]), ("asio_drivers", [c_wchar_p, c_int]),
                               ("asio_info", [c_wchar_p, POINTER(AsioInfo)]), ("asio_panel", [c_wchar_p, c_wchar_p, c_int]),
                               ("asio_release", []), ("asio_test", [c_wchar_p]), ("asio_stats", [POINTER(c_double)]),
                               ("noise", [c_void_p, c_int]), ("beat_new", [c_int]), ("beat_feed", [c_void_p, c_char_p, c_int]),
                               ("beat_feedf", [c_void_p, POINTER(c_float), c_int]), ("beat_done", [c_void_p, POINTER(BeatOut), POINTER(c_float), c_int]),
                               ("beat_free", [c_void_p]), ("near", [POINTER(c_float), c_int, c_int, POINTER(c_float), POINTER(c_float), POINTER(c_float)])):
                getattr(d, "eg_" + name).argtypes = args
            d.eg_meter_new.restype = c_void_p
            d.eg_align.restype = c_longlong
            d.eg_played.restype = c_longlong
            d.eg_automixes.restype = c_longlong
            d.eg_check_new.restype = c_void_p
            d.eg_rack_new.restype = c_void_p
            d.eg_beat_new.restype = c_void_p
            try:
                d.eg_stems.argtypes = [c_void_p, c_wchar_p, c_double, c_wchar_p, c_wchar_p]
            except AttributeError:      # an engine from before stems: songs play as they are
                pass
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


def asio_drivers() -> list[tuple[str, str]]:
    """The ASIO drivers installed, as (name, description). Asking doesn't load them."""
    d = library()
    if d is None:
        return []
    buf = ctypes.create_unicode_buffer(32768)
    d.eg_asio_drivers(buf, 32768)
    return [tuple(line.split("\t", 1)) for line in buf.value.splitlines() if "\t" in line]


@dataclass
class Driver:
    """What an ASIO driver says of itself."""
    name: str
    outputs: list[str]
    least: int
    most: int
    preferred: int
    granularity: int
    rate: float
    rates: list[int]
    out_latency: int
    kind: int
    error: str = ""

    def sizes(self) -> list[int]:
        """The buffer sizes it takes."""
        a, b, g = self.least, self.most, self.granularity
        if a >= b or g == 0:
            return [self.preferred or a]
        if g == -1:
            return [1 << k for k in range(1, 20) if a <= 1 << k <= b]
        return list(range(a, b + 1, g))[:64]


def asio_info(name: str) -> Driver | None:
    """Loads the driver to ask it (if it isn't playing already) and lets it go again; None if it can't be used, see asio_error."""
    global asio_error
    d = library()
    if d is None:
        return None
    o = AsioInfo()
    ok = d.eg_asio_info(name, ctypes.byref(o))
    asio_error = "" if ok else o.error
    if not ok:
        return None
    outs = [o.channels[i].value or f"Output {i + 1}" for i in range(min(o.outputs, 64))]
    return Driver(o.name, outs, o.least, o.most, o.preferred, o.granularity, o.rate, [r for i, r in enumerate(RATES) if o.rates >> i & 1],
                  o.out_lat, o.type)


asio_error = ""


def asio_panel(name: str) -> str:
    """Opens the driver's own settings window; what went wrong, or ""."""
    d = library()
    if d is None:
        return "bin\\egaudio.dll can't be used"
    err = ctypes.create_unicode_buffer(300)
    return "" if d.eg_asio_panel(name, err, 300) else err.value or "The driver's settings couldn't be opened."


def asio_release():
    """A driver loaded only to be asked about, or for its panel, is let go."""
    d = library()
    if d is not None:
        d.eg_asio_release()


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

    def next(self, path: str | None, begin=0.0, end=0.0, gain=1.0, id=0, start=0.0, mix=None, after=0):
        """What follows. mix: AutoMix's plan (automix.Plan) for the change to it from the song `after` (its id); start: where in it
        to begin (that plan's)"""
        if mix is None and not start:
            self._d.eg_next(self._e, path, begin, end, gain, id)
        elif mix is None:
            self._d.eg_next_mix(self._e, path, start, begin, end, gain, id, 0, 0.0, 0.0, 1.0, 0.0, 1.0, 0.0)
        else:
            self._d.eg_next_mix(self._e, path, mix.start, begin, end, gain, id, after, mix.out_at, mix.ramp_from, mix.speed, mix.end_at,
                                mix.speed_end, mix.length)

    def karaoke(self, amount: float, lo: float = 100.0, hi: float = 8000.0):
        """The voice turned down: 0 not at all, 1 as far as it goes; the part of the middle that's taken away, in Hz"""
        self._d.eg_karaoke(self._e, amount, lo, hi)

    def automixes(self) -> int:
        """How many changes so far were AutoMix's"""
        return self._d.eg_automixes(self._e)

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

    def path(self, guard: bool = True, dither: int = TPDF, resampler: int = BEST, follow: bool = True):
        """The peak guard on or off; dither below 32 bits; the converter's quality; whether the device takes the song's rate."""
        self._d.eg_path(self._e, int(guard), dither, resampler, int(follow))

    def asio(self, left: int = 0, right: int = 1, frames: int = 0):
        """ASIO: the device's channels for left and right (the same: both, mixed), frames in a buffer (0: the driver's choice)."""
        self._d.eg_asio(self._e, left, right, frames)

    def noise(self, which: int = 0):
        """Pink noise at -20 dBFS RMS (AES17), at the volume chosen, to calibrate the level with: 0 off, 1 left, 2 right, 3 both."""
        self._d.eg_noise(self._e, which)

    def monitor(self, mode: int = STEREO, swap: bool = False, flip_left: bool = False, flip_right: bool = False):
        """The monitor section, for listening only: the meters still show the music as it is."""
        self._d.eg_monitor(self._e, mode, int(swap), int(flip_left), int(flip_right))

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
        n, ids, kinds, flat = _flat(rack)
        self._d.eg_fx(self._e, n, ids, kinds, flat, int(match))

    def fx_read(self, id: int) -> FxRead | None:
        """What the processor with this id shows now, or None if it isn't there."""
        v = (c_double * 10)()
        return _fx_read(v) if self._d.eg_fx_read(self._e, id, v) else None

    def fx_ir(self, id: int, samples, rate: int):
        """samples: an array of doubles, left and right by turns"""
        n = len(samples) // 2
        self._d.eg_fx_ir(self._e, id, (c_double * max(1, n * 2)).from_buffer(samples) if n else (c_double * 1)(), n, rate)

    def filter(self, chain: str, speed: float = 1.0):
        self._d.eg_filter(self._e, chain, speed)

    def stems(self, song: str, begin: float, file: str = "", pan: str = ""):
        """A song (by its path, and where it begins in its file) plays from its stems, mixed by `pan` (stems.pan); `file`
        empty: from itself again. Where it's playing or next, it's decoded anew from where it is."""
        f = getattr(self._d, "eg_stems", None)
        if f is not None and f.argtypes:
            f(self._e, song, float(begin or 0.0), file, pan if file else "")

    def poll(self) -> State:
        self._d.eg_poll(self._e, ctypes.byref(self._state))
        return self._state

    def spectrum(self, n: int, low: float = 32.0, high: float = 18000.0) -> list[float] | None:
        """Levels in dB, the bands evenly spread over the octaves; None when there's nothing."""
        ok = self._d.eg_spectrum(self._e, self._bands, n, low, high)
        return list(self._bands[:n]) if ok else None

    def wave(self, n: int = 1024) -> list[float] | None:
        return list(self._wave[:n]) if self._d.eg_wave(self._e, self._wave, n) else None

    def meter(self, point: int = OUTPUT) -> MeterOut:
        out = MeterOut()
        self._d.eg_meter(self._e, point, ctypes.byref(out))
        return out

    def meter_ctl(self, what: int, point: int = -1):
        self._d.eg_meter_ctl(self._e, point, what)

    def correlation(self, point: int = OUTPUT, bands: int = 10, low: float = 22.0, high: float = 22000.0) -> list[float] | None:
        """How alike left and right are in each band, -1 to 1 (octaves from 22 Hz by default)."""
        buf = (c_float * bands)()
        return list(buf) if self._d.eg_correlation(self._e, point, buf, bands, low, high) else None

    def analyze(self, point: int, chan: int, n: int, window: int, mean: bool, cols: int, low: float, high: float):
        """dB in each of `cols` columns from low to high, and a second curve (the right side, or for PHASE the level); None if
        there's nothing to look at."""
        a, b = (c_float * cols)(), (c_float * cols)()
        if not self._d.eg_analyze(self._e, point, chan, n, window, int(mean), a, b, cols, low, high):
            return None
        return list(a), list(b)

    def levels(self, point: int = OUTPUT) -> list[int]:
        """How many samples had each level: left, then right, each LVB half-dB steps from -100 dBFS, those below, those at full scale."""
        out = (ctypes.c_uint * (2 * (LVB + 2)))()
        self._d.eg_levels(self._e, point, out)
        return list(out)

    def played(self) -> int:
        """Frames of music made so far (for where an exported file's music begins and ends)."""
        return self._d.eg_played(self._e)

    # ---- comparing versions, in memory
    def cmp_rate(self, native: int) -> int:
        """The rate to decode versions at, so the device plays them as they are."""
        return self._d.eg_cmp_rate(self._e, native)

    def cmp_begin(self, rate: int):
        self._d.eg_cmp_begin(self._e, rate)

    def cmp_end(self):
        self._d.eg_cmp_end(self._e)

    def cmp_load(self, slot: int, frames, gain: float = 1.0) -> bool:
        """frames: an array of floats, left and right by turns, at the rate given to cmp_begin (copied)"""
        n = len(frames) // 2
        buf = (c_float * max(2, n * 2)).from_buffer(frames) if n else (c_float * 2)()
        return bool(self._d.eg_cmp_load(self._e, slot, buf, n, gain))

    def cmp_select(self, slot: int):
        self._d.eg_cmp_select(self._e, slot)

    def cmp_seek(self, frame: int):
        self._d.eg_cmp_seek(self._e, int(frame))

    def cmp_set(self, what: int, slot: int = 0, value: float = 0.0, a: int = 0, b: int = 0):
        self._d.eg_cmp_set(self._e, what, slot, value, int(a), int(b))

    def cmp_state(self) -> CmpState:
        st = CmpState()
        self._d.eg_cmp_state(self._e, ctypes.byref(st))
        return st

    def cmp_peaks(self, slot: int, a: int, b: int, cols: int) -> list[float]:
        """For each column: lowest and highest of left, then of right."""
        out = (c_float * (cols * 4))()
        return list(out) if self._d.eg_cmp_peaks(self._e, slot, int(a), int(b), cols, out) else []

    def cmp_frames(self, slot: int, a: int, n: int) -> list[float]:
        out = (c_float * (n * 2))()
        return list(out) if self._d.eg_cmp_frames(self._e, slot, int(a), n, out) else []

    def scope(self, n: int = 512) -> list[float] | None:
        """The last frames, left and right by turns."""
        return list(self._wave[:n * 2]) if n <= 2048 and self._d.eg_scope(self._e, self._wave, n) else None


def analyze_frames(frames, rate: int, chan: int, n: int, window: int, mean: bool, cols: int, low: float, high: float):
    """The same as Engine.analyze over frames from elsewhere (an array of floats, left and right by turns): the last n of them."""
    d = library()
    if d is None:
        return None
    count = len(frames) // 2
    buf = (c_float * max(2, count * 2)).from_buffer(frames) if count else (c_float * 2)()
    a, b = (c_float * cols)(), (c_float * cols)()
    if not d.eg_analyze_buf(buf, count, rate, chan, n, window, int(mean), a, b, cols, low, high):
        return None
    return list(a), list(b)


def align(a, b, rate: int, seconds: float = 10.0, most: float = 2.0) -> int:
    """How many frames later b's music is than a's (arrays of floats, left and right by turns)."""
    d = library()
    na, nb = len(a) // 2, len(b) // 2
    if d is None or na < 64 or nb < 64:
        return 0
    return int(d.eg_align((c_float * (na * 2)).from_buffer(a), na, (c_float * (nb * 2)).from_buffer(b), nb, int(seconds * rate), int(most * rate)))


class Checker:
    """Looks for faults in frames fed piece by piece (an array of floats, left and right by turns)."""

    def __init__(self, rate: int):
        self._d = library()
        self._c = self._d.eg_check_new(rate) if self._d else None
        if not self._c:
            raise OSError("bin\\egaudio.dll can't be used")

    def feed(self, frames):
        n = len(frames) // 2
        if n:
            self._d.eg_check_feed(self._c, (c_float * (2 * n)).from_buffer(frames), n)

    def read(self) -> CheckOut:
        out = CheckOut()
        self._d.eg_check_get(self._c, ctypes.byref(out))
        return out

    def close(self):
        if self._c:
            self._d.eg_check_free(self._c)
            self._c = None


class FileMeter:
    """A meter of its own, fed with frames (left and right by turns, as doubles): for files and for tests."""

    def __init__(self, rate: int):
        self._d = library()
        self._m = self._d.eg_meter_new(rate) if self._d else None
        if not self._m:
            raise OSError("bin\\egaudio.dll can't be used")

    def feed(self, frames):
        """doubles, or an array of floats ("f")"""
        n = len(frames) // 2
        if not n:
            return
        if getattr(frames, "typecode", "") == "f":
            self._d.eg_meter_feedf(self._m, (c_float * (2 * n)).from_buffer(frames), n)
        else:
            self._d.eg_meter_feed(self._m, (c_double * (2 * n)).from_buffer(frames) if not isinstance(frames, ctypes.Array) else frames, n)

    def read(self) -> MeterOut:
        out = MeterOut()
        self._d.eg_meter_get(self._m, ctypes.byref(out))
        return out

    def close(self):
        if self._m:
            self._d.eg_meter_free(self._m)
            self._m = None


def fx_curve(rack: list[tuple[int, int, list[float]]], levels: list[float], rate: int = 48000, freq: float = 1000.0, seconds: float = .5) -> list[float] | None:
    """What these processors make of a sine at each level (dBFS), each measured fresh: the peak that comes out, in dBFS."""
    d = library()
    if d is None or not levels:
        return None
    n, ids, kinds, flat = _flat(rack)
    out = (c_double * len(levels))()
    if not d.eg_fx_curve(n, ids, kinds, flat, rate, (c_double * len(levels))(*levels), len(levels), freq, seconds, out):
        return None
    return list(out)


def eq_curve(p: list[float], hz: list[float], rate: int = 48000) -> list[float] | None:
    """An equalizer's curve as its formulas give it (dB at each frequency); `p` as the equalizer for engineers takes it."""
    d = library()
    if d is None or not hz:
        return None
    q = (list(p) + [0.0] * FXP)[:FXP]
    out = (c_double * len(hz))()
    d.eg_eq_curve((c_double * FXP)(*q), rate, (c_double * len(hz))(*hz), len(hz), out)
    return list(out)


def fx_response(rack: list[tuple[int, int, list[float]]], hz: list[float], rate: int = 48000, seconds: float = 2.0) -> tuple[list[float], int] | None:
    """What comes out of these processors for a click, measured at each frequency (dB), and how late they are (frames)."""
    d = library()
    if d is None or not hz:
        return None
    n, ids, kinds, flat = _flat(rack)
    out = (c_double * len(hz))()
    lat = d.eg_fx_response(n, ids, kinds, flat, rate, (c_double * len(hz))(*hz), len(hz), seconds, out)
    return (list(out), lat) if lat >= 0 else None


class Rack:
    """A rack of processors of its own, without a device: to measure what they do, as the engine does it."""

    def __init__(self, rate: int = 48000):
        self._d = library()
        self.rate = rate
        self._r = self._d.eg_rack_new() if self._d else None

    def set(self, rack: list[tuple[int, int, list[float]]], instant: bool = True):
        if self._r:
            n, ids, kinds, flat = _flat(rack)
            self._d.eg_rack_set(self._r, n, ids, kinds, flat, self.rate, int(instant))

    def run(self, buf) -> int:
        """Works on `buf` (an array of doubles, left and right by turns) in place; says how late what comes out is, in frames."""
        n = len(buf) // 2
        if not self._r or not n:
            return 0
        return self._d.eg_rack_run(self._r, (c_double * (n * 2)).from_buffer(buf), n, self.rate)

    def read(self, id: int) -> FxRead | None:
        v = (c_double * 10)()
        return _fx_read(v) if self._r and self._d.eg_rack_read(self._r, id, v) else None

    def close(self):
        if self._r:
            self._d.eg_rack_free(self._r)
            self._r = None

    def __del__(self):
        self.close()


if sys.platform != "win32":  # pragma: no cover
    raise ImportError("Windows only")
