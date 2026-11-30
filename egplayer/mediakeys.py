"""Windows' media controls: the volume menu, the lock screen, media keys and headset buttons.

The work is done in egmedia.dll (shell/egmedia.c). Windows calls it on threads of its own; it only notes what was
pressed, and the presses are read here, on the player's thread. No Python runs on Windows' threads.
"""
from __future__ import annotations

import ctypes
import math
import time

from PySide6.QtCore import QObject, QTimer, Signal

from . import paths

STOPPED, PLAYING, PAUSED = 2, 3, 4
_MUSIC, _VIDEO = 1, 2
_SEEK, _SHOW = 100, 101
_BUTTONS = {0: "play", 1: "pause", 2: "stop", 4: "forward", 5: "rewind", 6: "next", 7: "previous", _SEEK: "seek", _SHOW: "show"}
_STATE, _PLACE = ("play", "pause", "stop"), ("seek", "forward", "rewind")
_BUSY = 0.05  # seconds at a time; however many presses come, the player stays responsive
_MAX_PICTURE = 4 << 20


class _State(ctypes.Structure):
    _fields_ = [(n, ctypes.c_int) for n in ("enabled", "status", "play", "pause", "stop", "next", "previous", "forward",
                                            "rewind", "seek")] + [(n, ctypes.c_double) for n in ("position", "duration", "rate")]


def _load():
    d = ctypes.CDLL(str(paths.bin_dir() / "egmedia.dll"))
    d.egm_open.restype = d.egm_result.restype = ctypes.c_int32
    d.egm_state.argtypes = [ctypes.POINTER(_State)]
    d.egm_media.argtypes = [ctypes.c_int, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_char_p, ctypes.c_uint]
    d.egm_next.argtypes = [ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_double)]
    d.egm_state.restype = d.egm_media.restype = None
    return d


class MediaControls(QObject):
    pressed = Signal(str)         # "play", "pause", "stop", "next", "previous", "forward", "rewind", "show"
    seekRequested = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._dll = None
        self._look = QTimer(self, interval=100, timeout=self._read)  # while there's something to press
        self._failed = False
        self._last: tuple = ()
        self._media: tuple = ()
        self._todo: list[tuple[str, float]] = []

    @property
    def running(self) -> bool:
        return self._dll is not None

    def _start(self) -> bool:
        if self._dll is not None:
            return True
        if self._failed:
            return False
        self._failed = True  # until it works; not tried again
        try:
            dll = _load()
            if dll.egm_open() < 0:
                return False
        except (OSError, AttributeError):
            return False
        self._failed = False
        self._dll = dll
        self._last, self._media = (), ()
        return True

    def result(self) -> int:
        """0: working, 1: starting, negative: Windows said no."""
        return self._dll.egm_result() if self._dll is not None else -1

    def show(self, status: int, position: float, duration: float, rate: float, next_: bool, previous: bool, seek: bool = True):
        if not self._start():
            return
        pos, dur, rate = (x if math.isfinite(x) else 0.0 for x in (position, duration, rate))
        seek = bool(seek and dur > 0)
        new = (status, round(pos, 2), round(dur, 2), round(rate, 3), next_, previous, seek)
        if new != self._last:
            self._last = new
            self._look.start()
            self._dll.egm_state(ctypes.byref(_State(1, status, 1, 1, 1, next_, previous, seek, seek, seek, pos, dur, rate)))

    def hide(self):
        if self._dll is not None and self._last:
            self._last = ()
            self._look.stop()
            self._todo.clear()
            self._dll.egm_state(ctypes.byref(_State()))

    def describe(self, title: str, subtitle: str = "", music: bool = False, picture: bytes = b""):
        if not self._start():
            return
        if len(picture) > _MAX_PICTURE:
            picture = b""
        new = (title, subtitle, music, len(picture), hash(picture))
        if new != self._media:
            self._media = new
            title, subtitle = (s.replace("\0", " ") for s in (title, subtitle))
            self._dll.egm_media(_MUSIC if music else _VIDEO, title, subtitle, picture or None, len(picture))

    def _read(self):
        what, value = ctypes.c_int(), ctypes.c_double()
        for _ in range(64):
            if self._dll is None or not self._dll.egm_next(ctypes.byref(what), ctypes.byref(value)):
                break
            name = _BUTTONS.get(what.value)
            if name:
                self._add(name, value.value)
        until = time.monotonic() + _BUSY
        while self._todo and time.monotonic() < until:
            name, at = self._todo.pop(0)
            if name == "seek":
                self.seekRequested.emit(max(0.0, at))
            else:
                self.pressed.emit(name)

    def _add(self, name: str, at: float):
        """What's waiting and no longer matters goes: of several plays and pauses, or places to go to, the last one counts."""
        if name in _STATE:
            self._todo = [x for x in self._todo if x[0] not in _STATE]
        elif name == "seek":
            self._todo = [x for x in self._todo if x[0] not in _PLACE]
        elif name == "show":
            self._todo = [x for x in self._todo if x[0] != "show"]
        if len(self._todo) < 64:
            self._todo.append((name, at))

    def stop(self) -> bool:
        """Returns whether Windows let go in time."""
        dll, self._dll = self._dll, None
        self._look.stop()
        self._todo.clear()
        if dll is None:
            return True
        self._last, self._media = (), ()
        ended = bool(dll.egm_close())
        self._failed = not ended
        return ended
