"""The picture of a song's sound (for the seek bar) and how loud it is, worked out by FFmpeg once and kept."""
from __future__ import annotations

import array
import os
import re
import subprocess
import threading
from collections import deque

from PySide6.QtCore import QObject, Signal

from .. import media, paths

POINTS = 800
RATE = 11025
LIMIT = 4 * 3600  # seconds; a longer one gets no picture


def measure(path: str, begin: float, finish: float, duration: float, alive=lambda: True, started=lambda p: None) -> tuple[bytes, float | None, float | None] | None:
    """(how loud it is at 800 places, LUFS, true peak in dB)"""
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
    return bytes(out), lufs if lufs is not None and lufs > -69 else None, float(pk.group(1)) if pk else None


class Analyzer(QObject):
    ready = Signal(str, int, object, object, object)  # path, sub, data, lufs, peak

    def __init__(self, parent=None):
        super().__init__(parent)
        self._todo: deque = deque()
        self._cond = threading.Condition()
        self._stop = False
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None

    def want(self, row, soon: bool = True):
        with self._cond:
            self._todo = deque(x for x in self._todo if x[:2] != (row.path, row.sub))
            item = (row.path, row.sub, row.begin or 0.0, row.finish or 0.0, row.duration or 0.0)
            (self._todo.appendleft if soon else self._todo.append)(item)
            while len(self._todo) > 6:
                self._todo.pop()
            self._cond.notify()
        if self._thread is None:
            self._thread = threading.Thread(target=self._work, daemon=True)
            self._thread.start()

    def shutdown(self):
        with self._cond:
            self._stop = True
            self._cond.notify_all()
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
                while not self._todo and not self._stop:
                    self._cond.wait()
                if self._stop:
                    return
                path, sub, begin, finish, duration = self._todo.popleft()
            got = None
            if duration < LIMIT and os.path.exists(path):
                try:
                    got = measure(path, begin, finish, duration, lambda: not self._stop, self._started)
                except (OSError, ValueError):
                    got = None
            if self._stop:
                return
            try:
                self.ready.emit(path, sub, *(got or (None, None, None)))
            except RuntimeError:
                return
