"""The picture of a song's sound (for the seek bar), how loud it is, and what it's like (tempo, beats, key, how lively, how it sounds:
shell/egbeat.h), all from one decode by FFmpeg, once, and kept."""
from __future__ import annotations

import array
import ctypes
import os
import re
import subprocess
import sys
import threading
from collections import deque
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Signal

from .. import media, paths
from . import engine as eng

POINTS = 800
RATE = 22050  # hi-hats and the crack of a snare are above 5 kHz: the beat analysis needs them
LIMIT = 4 * 3600  # seconds; a longer one gets no picture
VERSION = 2  # of what's worked out: a new one has everything worked out again
KEYS = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
CAMELOT_MAJ = (8, 3, 10, 5, 12, 7, 2, 9, 4, 11, 6, 1)  # C major is 8B, A minor 8A


@dataclass
class Traits:
    """What a song is like. Times are in seconds from where the song begins."""
    bpm: float = 0.0
    conf: float = 0.0  # how clear the beat is, 0..1
    clear: float = 0.0  # how sure it is that the beats aren't between the beats, 0..1
    period: float = 0.0
    phase: float = 0.0
    key: int = -1  # 0 is C; -1: none found
    minor: bool = False
    key_conf: float = 0.0
    down: int = 0  # which of the first four beats is a downbeat
    energy: float = 0.0  # calm 0 .. lively 1
    loud: float = -120.0
    onset: float = 0.0
    bright: float = 0.0
    music_from: float = 0.0
    music_to: float = 0.0
    length: float = 0.0
    beats: list[float] = field(default_factory=list)
    vec: list[float] = field(default_factory=list)
    cut: int = 0  # a long song keeps only its first and last beats: where the gap is in beats

    @property
    def key_name(self) -> str:
        return key_name(self.key, self.minor)


def key_name(key: int, minor: bool) -> str:
    return "" if key < 0 else KEYS[key] + ("m" if minor else "")


def camelot(key: int, minor: bool) -> str:
    if key < 0:
        return ""
    return f"{CAMELOT_MAJ[(key + 3) % 12] if minor else CAMELOT_MAJ[key]}{'A' if minor else 'B'}"


def parse_key(text: str) -> tuple[int, bool] | None:
    """A key as tags write it: "Am", "A minor", "F#", "Gbm", "8A" (Camelot), "1d" (Open Key)"""
    t = (text or "").strip()
    if not t:
        return None
    m = re.fullmatch(r"(\d{1,2})\s*([ABab])", t)
    if m and 1 <= int(m.group(1)) <= 12:
        n, minor = int(m.group(1)), m.group(2).upper() == "A"
        k = CAMELOT_MAJ.index(n)
        return ((k - 3) % 12 if minor else k), minor
    m = re.fullmatch(r"(\d{1,2})\s*([mdMD])", t)  # Open Key: 1d is C major, 1m A minor
    if m and 1 <= int(m.group(1)) <= 12:
        k = (int(m.group(1)) - 1) * 7 % 12
        return ((k - 3) % 12, True) if m.group(2).lower() == "m" else (k, False)
    m = re.fullmatch(r"([A-Ga-g])\s*([#♯]|b|♭)?\s*(m|min|minor|maj|major|-)?", t.replace("sharp", "#").replace("flat", "b"), re.I)
    if not m:
        return None
    k = "C D EF G A B".index(m.group(1).upper())
    if m.group(2):
        k += 1 if m.group(2) in ("#", "♯") else -1
    q = (m.group(3) or "").lower()
    return k % 12, q in ("m", "min", "minor", "-")


class Beats:
    """The beat analysis, fed as FFmpeg decodes."""

    def __init__(self, rate: int = RATE):
        self.d = eng.library()
        self.h = self.d.eg_beat_new(rate) if self.d is not None else None
        self.rate, self.fed = rate, 0

    def feed(self, b: bytes):
        if self.h:
            self.d.eg_beat_feed(self.h, b, len(b) // 2)
            self.fed += len(b) // 2

    def done(self) -> Traits | None:
        if not self.h:
            return None
        o = eng.BeatOut()
        cap = int(self.fed / self.rate * 4.5) + 64
        buf = (ctypes.c_float * cap)()
        n = self.d.eg_beat_done(self.h, ctypes.byref(o), buf, cap)
        self.close()
        t = Traits(bpm=o.bpm, conf=o.conf, clear=o.clear, period=o.period, phase=o.phase, key=o.key, minor=bool(o.minor), key_conf=o.key_conf,
                   down=o.down, energy=o.energy, loud=o.loud_db, onset=o.onset, bright=o.bright, music_from=o.music_from,
                   music_to=o.music_to, length=o.length, beats=list(buf[:min(n, cap)]), vec=list(o.vec))
        return t

    def close(self):
        if self.h:
            self.d.eg_beat_free(self.h)
            self.h = None

    def __del__(self):
        self.close()


def measure(path: str, begin: float, finish: float, duration: float, alive=lambda: True, started=lambda p: None,
            traits: bool = False) -> tuple | None:
    """(how loud it is at 800 places, LUFS, true peak in dB), and what it's like (Traits) when asked for"""
    cmd = [paths.ffmpeg_exe(), "-nostdin", "-hide_banner", "-v", "info", "-nostats", "-protocol_whitelist", "file,pipe"]
    if begin:
        cmd += ["-ss", f"{begin:.6f}"]
    cmd += ["-i", "file:" + path]
    if finish:
        cmd += ["-t", f"{finish - begin:.6f}"]
    cmd += ["-map", "0:a:0", "-vn", "-sn", "-dn", "-af", f"ebur128=peak=true:framelog=quiet,aresample={RATE}", "-ac", "1", "-f", "s16le", "pipe:1"]
    try:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=media.CREATE_NO_WINDOW | media.BELOW_NORMAL)
    except OSError:
        return None
    started(p)
    err: list[bytes] = []
    t = threading.Thread(target=lambda: err.append(p.stderr.read()), daemon=True)
    t.start()
    peaks: list[int] = []  # one per 20 ms, put together at the end
    n = RATE // 50
    rest = b""
    beats = Beats() if traits else None
    try:
        while alive():
            b = p.stdout.read(n * 2 * 64)
            if not b:
                break
            b = rest + b
            a = array.array("h")
            use = len(b) // (n * 2) * (n * 2)
            a.frombytes(b[:use])
            rest = b[use:]
            if beats is not None:
                beats.feed(b[:use])
            for i in range(0, len(a), n):
                part = a[i:i + n]
                peaks.append(max(max(part), -min(part)))
            if len(peaks) > LIMIT * 50:
                break
    finally:
        done = alive() and len(peaks) <= LIMIT * 50
        if not done:
            p.kill()
        p.stdout.close()
        p.wait()
        t.join(5)
    if not done or not peaks:
        if beats is not None:
            beats.close()
        return None
    out = bytearray(POINTS)
    k = len(peaks) / POINTS
    for i in range(POINTS):
        part = peaks[int(i * k):max(int(i * k) + 1, int((i + 1) * k))] or [0]
        out[i] = min(255, round((max(part) * .55 + sum(part) / len(part) * .45) / 32768 * 255))
    text = (err[0] if err else b"").decode("utf-8", "replace")
    tail = text[text.rfind("Summary:"):]
    i, pk = re.search(r"I:\s+(-?[\d.]+) LUFS", tail), re.search(r"Peak:\s+(-?[\d.]+) dBFS", tail)
    lufs = float(i.group(1)) if i else None
    got = bytes(out), lufs if lufs is not None and lufs > -69 else None, float(pk.group(1)) if pk else None
    return got + (beats.done(),) if beats is not None else got


IDLE_MINUTES = 5  # the PC idle this long, the library is worked out


def idle_seconds() -> float:
    """How long since the keyboard or the mouse was last used"""
    if sys.platform != "win32":
        return 0.0

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
    li = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
        return 0.0
    return ((ctypes.windll.kernel32.GetTickCount() - li.dwTime) & 0xFFFFFFFF) / 1000.0


def on_battery() -> bool:
    if sys.platform != "win32":
        return False

    class SYSTEM_POWER_STATUS(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte), ("BatteryLifePercent", ctypes.c_ubyte),
                    ("SystemStatusFlag", ctypes.c_ubyte), ("BatteryLifeTime", ctypes.c_uint), ("BatteryFullLifeTime", ctypes.c_uint)]
    st = SYSTEM_POWER_STATUS()
    return bool(ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(st))) and st.ACLineStatus == 0


class Analyzer(QObject):
    """Works songs out one at a time, at low priority: those asked for (the one playing, the next) first; then, when there's nothing
    asked for, the library's own (given by more()), but only while allowed() says so (the PC idle), stopping as soon as it doesn't."""
    ready = Signal(str, int, float, object, object, object, object)  # path, sub, duration, waveform, lufs, peak, Traits
    progress = Signal()  # one of the library's was done

    def __init__(self, parent=None):
        super().__init__(parent)
        self._todo: deque = deque()
        self._cond = threading.Condition()
        self._stop = False
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self.more = lambda: []  # the library's next ones: [(path, sub, begin, finish, duration)], called in the window's thread
        self.allowed = lambda: False  # whether the library's may be worked out now: read in the worker too
        self._pending: deque = deque()  # the library's, fetched by the window
        self.busy = False  # working on one of the library's
        self._current = None

    def want(self, row, soon: bool = True):
        with self._cond:
            self._todo = deque(x for x in self._todo if x[:2] != (row.path, row.sub))
            item = (row.path, row.sub, row.begin or 0.0, row.finish or 0.0, row.duration or 0.0)
            (self._todo.appendleft if soon else self._todo.append)(item)
            while len(self._todo) > 6:
                self._todo.pop()
            self._cond.notify()
        self._start()

    def poke(self):
        """The library's may be worked out now: fetch some (in the window's thread) and wake the worker"""
        if not self.allowed() or self._stop:
            return
        with self._cond:
            if not self._pending:
                self._pending.extend(x for x in self.more() if tuple(x[:2]) != self._current)
            if self._pending:
                self._cond.notify()
            else:
                return
        self._start()

    def _start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._work, daemon=True)
            self._thread.start()

    def shutdown(self):
        with self._cond:
            self._stop = True
            self._cond.notify_all()
        self._kill()

    def _kill(self):
        p = self._proc
        if p is not None:
            try:
                p.kill()
            except OSError:
                pass

    def _started(self, p):
        self._proc = p
        if self._stop:
            p.kill()

    def _work(self):
        while True:
            with self._cond:
                while not self._todo and not (self._pending and self.allowed()) and not self._stop:
                    self._cond.wait(5)
                if self._stop:
                    return
                own = not self._todo
                path, sub, begin, finish, duration = (self._pending if own else self._todo).popleft()
                self._current = (path, sub)
            got = None
            self.busy = own
            if duration < LIMIT and os.path.exists(path):
                # the library's own stop as soon as the PC is used, or one is asked for
                alive = (lambda: not self._stop and self.allowed() and not self._todo) if own else (lambda: not self._stop)
                try:
                    got = measure(path, begin, finish, duration, alive, self._started, traits=True)
                except (OSError, ValueError):
                    got = None
                if got is None and own and not alive():
                    with self._cond:
                        self._pending.appendleft((path, sub, begin, finish, duration))  # again, when it may
                    self.busy = False
                    self._current = None
                    continue
            self.busy = False
            self._current = None
            if self._stop:
                return
            try:
                self.ready.emit(path, sub, duration, *(got or (None, None, None, None)))
                if own:
                    self.progress.emit()
            except RuntimeError:
                return
