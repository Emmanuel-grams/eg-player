"""Remaster: each song is looked at once (shell/egfix.h measures; FFmpeg decodes, at low priority), and the Remaster enhancement
mends only what was found, with the processors the other enhancements are made of. Nothing found, nothing done: the song plays
untouched. It never makes a song louder on purpose (even volume sees to how loud songs are).

What counts as wrong is a rule each, with a value and an off switch (Settings → Enhancements)."""
from __future__ import annotations

import ctypes
import json
import math
import os
import subprocess
import threading
from collections import deque
from ctypes import c_double, c_float, c_int, c_void_p, POINTER
from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal

from .. import media, paths
from . import engine as eng
from . import enhance as fx

RATE = 44100
VERSION = 1           # of what's measured: a new one has every song looked at again
LIMIT = 4 * 3600      # seconds; a longer one isn't looked at
CHUNK = 65536         # frames fed at once


class FixOut(ctypes.Structure):
    _fields_ = [("seconds", c_double), ("loud_db", c_double), ("mid_db", c_double), ("peak", c_double), ("clicks", c_double),
                ("hum_hz", c_double), ("hum_share", c_double), ("hum_over", c_int), ("hiss_db", c_double), ("hiss_flat", c_double),
                ("hiss_spread", c_double), ("quiet_share", c_double), ("rumble_db", c_double), ("dc_l", c_double), ("dc_r", c_double),
                ("bands", c_double * 10), ("sibilance", c_double), ("corr", c_double), ("balance_db", c_double), ("dead", c_int),
                ("lra", c_double)]


_ready = False


def dll():
    """The engine with the scanner's functions declared, or None"""
    global _ready
    d = eng.library()
    if d is None:
        return None
    if not _ready:
        try:
            d.eg_fix_new.restype = c_void_p
            d.eg_fix_new.argtypes = [c_int]
            d.eg_fix_feed.argtypes = [c_void_p, POINTER(c_float), c_int]
            d.eg_fix_done.argtypes = [c_void_p, POINTER(FixOut)]
            d.eg_fix_free.argtypes = [c_void_p]
        except AttributeError:
            return None
        _ready = True
    return d


class Measure:
    """Feeds frames to the scanner: stereo float32, interleaved"""

    def __init__(self, rate: int = RATE):
        self.h = None
        self.d = dll()
        self.h = self.d.eg_fix_new(rate) if self.d is not None else None

    def feed(self, b: bytes | bytearray | memoryview):
        n = len(b) // 8
        if self.h and n:
            buf = (c_float * (2 * n)).from_buffer_copy(b[:n * 8]) if isinstance(b, bytes) else (c_float * (2 * n)).from_buffer(b)
            self.d.eg_fix_feed(self.h, buf, n)

    def done(self) -> dict | None:
        if not self.h:
            return None
        o = FixOut()
        ok = self.d.eg_fix_done(self.h, ctypes.byref(o))
        if not ok:
            return None
        got = {}
        for name, _ in FixOut._fields_:
            v = getattr(o, name)
            got[name] = [round(x, 2) for x in v] if name == "bands" else round(v, 5) if isinstance(v, float) else v
        return got

    def close(self):
        if self.h:
            self.d.eg_fix_free(self.h)
            self.h = None

    def __del__(self):
        self.close()


def scan(path: str, begin: float = 0.0, finish: float = 0.0, alive=lambda: True, started=lambda p: None) -> dict | None:
    """What's wrong with a song's sound: the scanner's numbers, or None (not readable, stopped)"""
    m = Measure()
    if m.h is None:
        return None
    cmd = [paths.ffmpeg_exe(), "-nostdin", "-hide_banner", "-v", "error", "-protocol_whitelist", "file,pipe"]
    if begin:
        cmd += ["-ss", f"{begin:.6f}"]
    cmd += ["-i", "file:" + path]
    if finish:
        cmd += ["-t", f"{finish - begin:.6f}"]
    cmd += ["-map", "0:a:0", "-vn", "-sn", "-dn", "-ac", "2", "-ar", str(RATE), "-f", "f32le", "pipe:1"]
    try:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             creationflags=media.CREATE_NO_WINDOW | media.BELOW_NORMAL)
    except OSError:
        m.close()
        return None
    started(p)
    done = False
    try:
        rest = b""
        total = 0
        while alive():
            b = p.stdout.read(CHUNK * 8)
            if not b:
                done = True
                break
            b = rest + b
            use = len(b) // 8 * 8
            m.feed(b[:use])
            rest = b[use:]
            total += use // 8
            if total > LIMIT * RATE:
                break
    finally:
        if not done:
            p.kill()
        p.stdout.close()
        p.wait()
    got = m.done() if done else None
    m.close()
    if got is not None:
        got["ver"] = VERSION
    return got


# ---------------------------------------------------------------------- the rules
@dataclass(frozen=True)
class Rule:
    key: str
    name: str
    text: str
    value: float          # the cut-off it has unless changed
    low: float
    high: float
    unit: str
    step: float = 1.0
    on: bool = True


RULES = (
    Rule("clicks", "Clicks and crackle", "Mended when there are more than this many a minute.", 60, 10, 300, "a minute"),
    Rule("hum", "Hum of the mains", "Taken out when it's there in more than this much of the song.", 60, 20, 95, "% of the song"),
    Rule("hiss", "Hiss", "Taken out when, where the song is quiet, it's louder than this.", -70, -90, -45, "dB"),
    Rule("rumble", "Rumble and offset", "The lowest rumble is taken out when it's louder than this against the bass.", -10, -30, 0, "dB"),
    Rule("mud", "Muddy sound", "Thinned where it gathers when the low middle is this much louder than the middle.", 16, 4, 24, "dB"),
    Rule("dull", "Dull highs", "Lifted when the highs are this much quieter than the middle (not where a small file cut them off).",
         -28, -40, -8, "dB"),
    Rule("harsh", "Harsh “s” sounds", "Softened when sharp bursts come more often than this.", 15, 2, 60, "a minute"),
    Rule("stereo", "Stereo faults", "A side out of phase or silent is mended; a side louder by more than this is evened.", 3, 1, 10, "dB"),
    Rule("uneven", "Very uneven loudness", "Gently evened when loud and quiet parts are this far apart.", 22, 12, 30, "dB"),
)
BY_RULE = {r.key: r for r in RULES}


def read_rules(text) -> dict[str, tuple[bool, float]]:
    """{rule: (on, value)} out of settings, with what isn't there or isn't possible as it comes"""
    got = {}
    try:
        d = json.loads(text) if isinstance(text, str) and text else {}
    except ValueError:
        d = {}
    for r in RULES:
        on, v = r.on, r.value
        x = d.get(r.key) if isinstance(d, dict) else None
        if isinstance(x, list) and len(x) == 2:
            on = x[0] is not False
            try:
                v = max(r.low, min(r.high, float(x[1])))
            except (TypeError, ValueError):
                pass
        got[r.key] = (on, v)
    return got


def rules_text(rules: dict[str, tuple[bool, float]]) -> str:
    return json.dumps({k: [bool(on), v] for k, (on, v) in rules.items()})


@dataclass
class Plan:
    parts: list            # (processor, settings) as enhance.py's functions give them
    notes: list[str]       # what's mended, in words

    @property
    def empty(self) -> bool:
        return not self.parts


def plan(found: dict | None, rules: dict[str, tuple[bool, float]] | None = None, strength: float = .6) -> Plan:
    """What Remaster does with a song: `found` from scan(); `strength` 0..1 scales how much (not whether)"""
    out = Plan([], [])
    if not found or strength <= 0 or found.get("seconds", 0) < 1:
        return out
    rules = rules or read_rules("")
    s = max(0.0, min(1.0, strength)) / .6      # the default strength is "as planned"
    on = lambda k: rules.get(k, (False, 0))[0]
    cut = lambda k: rules.get(k, (False, BY_RULE[k].value))[1]
    lo_cut = 0.0

    if on("stereo"):
        dead = found.get("dead", 0)
        if dead:
            out.parts += [fx.WIDE(0, 0, 0), fx.ALIGN(gl=6.02, gr=6.02)]
            out.notes.append(("Left" if dead == 1 else "Right") + " side silent: both play the other")
        elif found.get("corr", 1) < -.5:
            out.parts.append(fx.ALIGN(ir=1))
            out.notes.append("A side out of phase: turned round")
        if not dead and abs(found.get("balance_db", 0)) > cut("stereo"):
            b = found["balance_db"]
            out.parts.append(fx.ALIGN(gl=-b if b > 0 else 0, gr=b if b < 0 else 0))
            out.notes.append(f"{'Left' if b > 0 else 'Right'} side {abs(b):.1f} dB louder: evened")
    if on("rumble"):
        if found.get("rumble_db", -99) > cut("rumble"):
            lo_cut = 24          # under the deepest bass: only what is felt in the floor, not heard
            out.notes.append("Rumble taken out")
        elif max(abs(found.get("dc_l", 0)), abs(found.get("dc_r", 0))) > .01:     # -40 dB: below that it's harmless
            lo_cut = 6
            out.notes.append("Offset taken out")
        if lo_cut:
            out.parts.append(fx.EQ((fx.HP, lo_cut, 0, .54), (fx.HP, lo_cut, 0, 1.3)) if lo_cut > 10 else fx.EQ((fx.HP, lo_cut, 0, .7)))
    if on("hum") and found.get("hum_hz") and found.get("hum_share", 0) * 100 > cut("hum"):
        hz = int(found["hum_hz"])
        out.parts.append(fx.HUM(hz, min(8, max(2, found.get("hum_over", 1) + 3)), 18))
        out.notes.append(f"Hum at {hz} Hz taken out")
    if on("clicks") and found.get("clicks", 0) > cut("clicks"):
        c = found["clicks"]
        out.parts.append(fx.CLICK(min(.85, (.3 + c / 600) * min(1.3, s)), .6))
        out.notes.append(f"Clicks mended ({c:.0f} a minute)")
    if (on("hiss") and found.get("hiss_db", -200) > cut("hiss") and found.get("hiss_flat", 0) > .35
            and found.get("hiss_spread", 99) < 8):
        by = max(4.0, min(15.0, (found["hiss_db"] - cut("hiss")) + 6)) * s
        out.parts.append(fx.DENOISE(min(18.0, by), 3, 2500, .6))
        out.notes.append("Hiss taken out")
    bands = found.get("bands") or [0.0] * 10
    if on("mud"):
        low_mid = 10 * math.log10((10 ** (bands[3] / 10) + 10 ** (bands[4] / 10)) / 2)
        over = low_mid - cut("mud")
        if over > 0:
            r = min(9.0, 3 + over) * s
            out.parts.append(fx.DYN(260, -28, -r, .9, fx.PK, .8, 20, 200))
            out.parts.append(fx.DYN(420, -30, -r * .66, 1.1, fx.PK, .8, 20, 200))
            out.notes.append("Muddy low middle thinned")
    if on("dull"):
        under = cut("dull") - bands[8]
        drop, before = bands[8] - bands[7], bands[7] - bands[6]
        cliff = drop < -12 and drop < before - 8     # falls away suddenly (a low rate, a small file): nothing there to lift
        if under > 0 and not cliff:
            g = min(6.0, 2 + under * .5) * s
            out.parts.append(fx.EQ((fx.HS, 5000, g, .6)))
            out.notes.append(f"Dull highs lifted {g:.1f} dB")
    if on("harsh") and found.get("sibilance", 0) > cut("harsh"):
        r = min(8.0, 3 + (found["sibilance"] - cut("harsh")) / 6) * s
        out.parts.append(fx.DYN(6500, -36, -r, 1.0, fx.PK, .8))
        out.notes.append("Harsh “s” sounds softened")
    if on("uneven") and found.get("lra", 0) > cut("uneven"):
        over = found["lra"] - cut("uneven")
        ratio = 1 + min(1.0, .4 + over / 15) * s
        out.parts.append(fx.COMP(found.get("mid_db", -20) + 4, ratio, 10, 30, 400))
        out.notes.append("Loud and quiet parts brought a little closer")
    return out


def summary(found: dict | None, p: Plan | None) -> str:
    """For the enhancements' list"""
    if found is None:
        return "Listening to this song…"
    if p is None or p.empty:
        return "Nothing to mend: it plays untouched"
    return "; ".join(p.notes)


# ---------------------------------------------------------------------- looking at songs in the background
class Scanner(QObject):
    """Looks at songs one at a time, at low priority: those asked for (the one playing, the next) first; then, while allowed()
    says so (the PC idle), the library's own (given by more()), stopping as soon as it doesn't."""
    ready = Signal(str, int, float, object)    # path, sub, duration, what was found (None: couldn't)
    progress = Signal()                         # one of the library's was done

    def __init__(self, parent=None):
        super().__init__(parent)
        self._todo: deque = deque()
        self._pending: deque = deque()
        self._cond = threading.Condition()
        self._stop = False
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._current = None
        self.more = lambda: []
        self.allowed = lambda: False
        self.busy = False

    def want(self, path: str, sub: int, begin: float, finish: float, duration: float, soon: bool = True):
        with self._cond:
            self._todo = deque(x for x in self._todo if x[:2] != (path, sub))
            item = (path, sub, begin or 0.0, finish or 0.0, duration or 0.0)
            (self._todo.appendleft if soon else self._todo.append)(item)
            while len(self._todo) > 6:
                self._todo.pop()
            self._cond.notify()
        self._start()

    def poke(self):
        if self._stop or not self.allowed():
            return
        with self._cond:
            if not self._pending:
                self._pending.extend(x for x in self.more() if tuple(x[:2]) != self._current)
            if not self._pending:
                return
            self._cond.notify()
        self._start()

    def _start(self):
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
                while not self._todo and not (self._pending and self.allowed()) and not self._stop:
                    self._cond.wait(5)
                if self._stop:
                    return
                own = not self._todo
                path, sub, begin, finish, duration = (self._pending if own else self._todo).popleft()
                self._current = (path, sub)
            self.busy = own
            got = None
            if duration < LIMIT and os.path.exists(path):
                alive = (lambda: not self._stop and self.allowed() and not self._todo) if own else (lambda: not self._stop)
                try:
                    got = scan(path, begin, finish, alive, self._started)
                except (OSError, ValueError):
                    got = None
                if got is None and own and not alive():
                    with self._cond:
                        self._pending.appendleft((path, sub, begin, finish, duration))
                    self.busy = False
                    self._current = None
                    continue
            self.busy = False
            self._current = None
            if self._stop:
                return
            try:
                self.ready.emit(path, sub, duration, got)
                if own:
                    self.progress.emit()
            except RuntimeError:
                return
