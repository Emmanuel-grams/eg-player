"""Stems: a song split into drums, bass, vocals and the rest, so that each can play louder, softer or not at all (the Stems
enhancements, enhance.py).

Demucs (Meta's htdemucs, through demucs.cpp: bin\\stems\\egstem.exe) does the splitting on this PC, as a separate process at
low priority, as whisper-cli does captions: FFmpeg decodes the song, egstem splits it and FFmpeg keeps the four parts as one
FLAC file of 8 channels in the cache, 6 dB down (a part can peak higher than the song). A 4-minute song takes about a minute
with half the processor, and about 1 GB of memory while it's split; the file is about 50 MB. The song then plays from that
file, mixed by FFmpeg's pan filter as the enhancements say (shell/egaudio.c, eg_stems).

What it may do is a rule each, with a value and an off switch (Settings → Music)."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from .. import media, paths

RATE = 44100
PARTS = ("drums", "bass", "other", "vocals")   # the file's pairs of channels, in order
VERSION = 1           # of how songs are split: a new one splits them again
MODEL = "ggml-model-htdemucs-4s-f16.bin"
KEPT_AT = 0.5         # the parts are kept this much down (6 dB): the mix makes up for it
HARD_LIMIT = 4 * 3600  # seconds; longer ones aren't split, whatever the rule


# ---------------------------------------------------------------------- the program
_fast_failed = False   # the AVX2 build stopped with "illegal instruction": this processor hasn't got all it needs


def _avx2() -> bool:
    try:
        return bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(40))   # PF_AVX2_INSTRUCTIONS_AVAILABLE
    except (AttributeError, OSError):
        return False


def folder() -> Path:
    return paths.bin_dir() / "stems"


def exe() -> Path | None:
    """The separator for this processor, or None when it isn't there"""
    fast, plain = folder() / "egstem-avx2.exe", folder() / "egstem.exe"
    if fast.exists() and _avx2() and not _fast_failed:
        return fast
    return plain if plain.exists() else None


def available() -> bool:
    return exe() is not None and (folder() / MODEL).exists()


def threads_default() -> int:
    return max(1, (os.cpu_count() or 2) // 2)


# ---------------------------------------------------------------------- the rules
@dataclass(frozen=True)
class Rule:
    key: str
    name: str
    text: str
    value: float
    low: float
    high: float
    unit: str
    step: float = 1.0
    on: bool = True
    switch: bool = True     # it can be turned off


RULES = (
    Rule("ahead", "Split the next song ahead of time", "While a song plays, the one after it is split, so its stems are there "
         "when it begins. Off: a song is split only once it plays.", 1, 1, 1, ""),
    Rule("longest", "Longest song split", "Longer ones play as they are. It takes about 1 GB of memory whatever the length.",
         20, 2, 240, "min"),
    Rule("space", "Space kept for stems", "The stems of songs not played for longest go first. A 4-minute song's take "
         "about 50 MB.", 5, 1, 100, "GB"),
    Rule("threads", "Processor threads used", "More is faster, while other programs get less of the processor.",
         threads_default(), 1, max(1, os.cpu_count() or 1), "threads", 1, True, False),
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
            on = x[0] is not False or not r.switch
            try:
                v = max(r.low, min(r.high, float(x[1])))
            except (TypeError, ValueError):
                pass
        got[r.key] = (on, v)
    return got


def rules_text(rules: dict[str, tuple[bool, float]]) -> str:
    return json.dumps({k: [bool(on), v] for k, (on, v) in rules.items()})


def longest(rules) -> float:
    """Seconds: the longest song that is split"""
    on, v = rules.get("longest", (True, BY_RULE["longest"].value))
    return min(HARD_LIMIT, v * 60) if on else HARD_LIMIT


def space(rules) -> int | None:
    """Bytes the stems may take, or None: as many as there are"""
    on, v = rules.get("space", (True, BY_RULE["space"].value))
    return int(v * 1024 ** 3) if on else None


# ---------------------------------------------------------------------- kept stems
def cache() -> Path:
    d = paths.cache_dir() / "stems"
    d.mkdir(parents=True, exist_ok=True)
    return d


def file_for(path: str, sub: int, begin: float, finish: float) -> Path | None:
    """Where a song's stems are kept (whether they're there or not), or None if the song isn't there. A changed file gets
    new ones."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = f"{VERSION}|{os.path.normcase(os.path.abspath(path))}|{sub}|{begin or 0:.3f}|{finish or 0:.3f}|{st.st_size}|{int(st.st_mtime)}"
    return cache() / (hashlib.sha1(key.encode("utf-8", "surrogatepass")).hexdigest()[:24] + ".flac")


def cached(path: str, sub: int, begin: float, finish: float) -> str | None:
    """A song's stems, if they're there (they're kept a while longer: used now)"""
    f = file_for(path, sub, begin, finish)
    if f is None or not f.exists():
        return None
    try:
        os.utime(f)
    except OSError:
        pass
    return str(f)


def have(path: str, sub: int, begin: float, finish: float) -> bool:
    """Whether a song's stems are there (without counting it as used)"""
    f = file_for(path, sub, begin, finish)
    return f is not None and f.exists()


def kept() -> tuple[int, int]:
    """(songs, bytes) of stems kept"""
    n = size = 0
    for f in cache().glob("*.flac"):
        try:
            size += f.stat().st_size
            n += 1
        except OSError:
            pass
    return n, size


def trim(most: int | None, keep: set[str] = frozenset()):
    """Stems of the songs not played for longest go until the rest fit in `most` bytes; `keep` (files) stay"""
    files = []
    for f in cache().iterdir():
        try:
            st = f.stat()
        except OSError:
            continue
        if f.suffix == ".part" and time.time() - st.st_mtime > 3600:     # left over from a split that never ended
            try:
                f.unlink()
            except OSError:
                pass
        elif f.suffix == ".flac":
            files.append((st.st_mtime, st.st_size, f))
    if most is None:
        return
    total = sum(s for _, s, _ in files)
    for _, s, f in sorted(files):
        if total <= most:
            break
        if str(f) in keep:
            continue
        try:
            f.unlink()
            total -= s
        except OSError:
            pass


def forget_all(keep: set[str] = frozenset()) -> int:
    """All stems kept go (but `keep`); returns how many"""
    n = 0
    for f in cache().glob("*.flac"):
        if str(f) in keep:
            continue
        try:
            f.unlink()
            n += 1
        except OSError:
            pass
    return n


def pan(gains) -> str:
    """FFmpeg's pan filter that mixes the 8 channels to stereo, each part as loud as `gains` (drums, bass, other, vocals;
    1 as it is)"""
    def side(c):
        terms = [f"{g / KEPT_AT:.6g}*c{2 * i + c}" for i, g in enumerate(gains) if g > 0]
        return "+".join(terms) or f"0*c{c}"
    return f"pan=stereo|c0={side(0)}|c1={side(1)}"


# ---------------------------------------------------------------------- splitting
class SplitError(Exception):
    pass


def split(path: str, begin: float, finish: float, out: Path, threads: int, alive=lambda: True,
          started=lambda procs: None, progress=lambda f: None) -> str:
    """A song's stems into `out` (written as .part and renamed when whole); returns its name. SplitError: it couldn't be."""
    global _fast_failed
    program = exe()
    model = folder() / MODEL
    if program is None or not model.exists():
        raise SplitError("Stems aren't part of this copy of Lyrelight.")
    part = out.with_suffix(".part")
    flags = media.CREATE_NO_WINDOW | media.BELOW_NORMAL
    dec = [paths.ffmpeg_exe(), "-nostdin", "-hide_banner", "-v", "error", "-protocol_whitelist", "file,pipe"]
    if begin:
        dec += ["-ss", f"{begin:.6f}"]
    dec += ["-i", "file:" + path]
    if finish:
        dec += ["-t", f"{finish - begin:.6f}"]
    dec += ["-map", "0:a:0", "-vn", "-sn", "-dn", "-ac", "2", "-ar", str(RATE), "-f", "f32le", "pipe:1"]
    sep = [str(program), str(model), "-", "-", "1", str(max(1, int(threads)))]
    enc = [paths.ffmpeg_exe(), "-nostdin", "-hide_banner", "-v", "error", "-y", "-f", "f32le", "-ar", str(RATE), "-ac", "8",
           "-i", "pipe:0", "-af", f"volume={KEPT_AT}", "-c:a", "flac", "-sample_fmt", "s16", "-f", "flac", "file:" + str(part)]
    from ..captions import _tie       # these end with Lyrelight, however it ends
    procs: list[subprocess.Popen] = []
    log: list[str] = []
    try:
        try:
            procs.append(subprocess.Popen(dec, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                          creationflags=flags))
            procs.append(subprocess.Popen(sep, cwd=str(folder()), stdin=procs[0].stdout, stdout=subprocess.PIPE,
                                          stderr=subprocess.PIPE, creationflags=flags))
            procs[0].stdout.close()
            procs.append(subprocess.Popen(enc, stdin=procs[1].stdout, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                          creationflags=flags))
            procs[1].stdout.close()
        except OSError as e:
            raise SplitError("Security software blocked the stem separator (egstem.exe)." if getattr(e, "winerror", 0) in
                             (5, 225, 226, 1260) else f"The stem separator couldn't start: {e}") from e
        for p in procs:
            try:
                _tie(p)
            except OSError:
                pass
        started(procs)
        for raw in procs[1].stderr:
            line = raw.decode("utf-8", "replace").strip()
            if line.startswith("progress "):
                try:
                    progress(float(line[9:]))
                except ValueError:
                    pass
            elif line:
                log.append(line)
                del log[:-10]
            if not alive():
                raise InterruptedError
        for p in procs:
            p.wait()
        if not alive():
            raise InterruptedError
        code = procs[1].returncode & 0xFFFFFFFF
        if code:
            if code == 0xC000001D and program.name == "egstem-avx2.exe":
                _fast_failed = True      # once more, with the build for every processor
                for p in procs:
                    p.wait()
                return split(path, begin, finish, out, threads, alive, started, progress)
            why = {0xC0000135: "a part of it is missing", 0xC000001D: "this PC's processor is too old for it",
                   0xC0000017: "there isn't enough memory", 0xE06D7363: "there isn't enough memory"}.get(code)
            said = next((ln[6:] for ln in reversed(log) if ln.startswith("error ")), "")
            if said == "the input is shorter than a second":
                raise SplitError("The song is too short to split.")
            raise SplitError(f"The stem separator stopped: {why or said or hex(code)}.")
        if procs[0].returncode:
            raise SplitError("The song couldn't be read.")
        if procs[2].returncode or not part.exists():
            raise SplitError("The stems couldn't be saved.")
        os.replace(part, out)
        return str(out)
    finally:
        for p in procs:
            if p.poll() is None:
                try:
                    p.kill()
                except OSError:
                    pass
        for p in procs:
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                pass
            for s in (p.stdout, p.stderr):
                if s is not None:
                    try:
                        s.close()
                    except OSError:
                        pass
        if part.exists():
            try:
                part.unlink()
            except OSError:
                pass


@dataclass
class Want:
    path: str
    sub: int
    begin: float
    finish: float
    duration: float




class Splitter(QObject):
    """Splits songs one at a time, as they're wanted: the one playing first, then the next. Each want() says which songs are
    wanted now; one being split that isn't any more is stopped."""
    ready = Signal(str, int, str)       # path, sub, the stems' file ("": it couldn't be)
    progress = Signal(str, int, float)  # path, sub, how far (0..1)

    def __init__(self, rules: dict, parent=None):
        super().__init__(parent)
        self.rules = rules
        self._todo: deque[Want] = deque()
        self._wanted: set[tuple[str, int]] = set()
        self._cond = threading.Condition()
        self._stop = False
        self._procs: list[subprocess.Popen] = []
        self._thread: threading.Thread | None = None
        self.current: Want | None = None
        self.done = 0.0                  # how far the one being split is
        self.failed: dict[tuple[str, int], str] = {}    # why a song couldn't be split (not tried again until asked)

    # ---- asking
    def want(self, songs: list[Want]):
        """The songs whose stems are wanted now, most wanted first (those kept already needn't be asked for)"""
        with self._cond:
            self._wanted = {(w.path, w.sub) for w in songs}
            c = self.current
            now = None if c is None else (c.path, c.sub)
            self._todo = deque(w for w in songs if (w.path, w.sub) not in self.failed and (w.path, w.sub) != now)
            if now is not None and now not in self._wanted:
                self._kill()
            self._cond.notify()
        if self._todo:
            self._start()

    def busy_with(self, path: str, sub: int) -> bool:
        c = self.current
        return c is not None and (c.path, c.sub) == (path, sub)

    def waiting(self, path: str, sub: int) -> bool:
        with self._cond:
            return any((w.path, w.sub) == (path, sub) for w in self._todo)

    def retry(self, path: str, sub: int):
        """A song that couldn't be split may be tried again"""
        self.failed.pop((path, sub), None)

    def shutdown(self):
        with self._cond:
            self._stop = True
            self._todo.clear()
            self._wanted = set()
            self._kill()
            self._cond.notify_all()

    # ---- the work
    def _kill(self):
        for p in self._procs:
            try:
                p.kill()
            except OSError:
                pass

    def _alive(self, w: Want):
        return lambda: not self._stop and self.current is w and (w.path, w.sub) in self._wanted

    def _started(self, w: Want):
        def started(procs):
            with self._cond:
                self._procs = list(procs)
                if not self._alive(w)():
                    self._kill()
        return started

    def _progress(self, w: Want):
        def tell(f):
            self.done = f
            try:
                self.progress.emit(w.path, w.sub, f)
            except RuntimeError:
                pass
        return tell

    def _start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._work, daemon=True)
            self._thread.start()

    def _work(self):
        while True:
            with self._cond:
                while not self._todo and not self._stop:
                    self._cond.wait()
                if self._stop:
                    return
                w = self._todo.popleft()
                self.current, self.done = w, 0.0
            out = file_for(w.path, w.sub, w.begin, w.finish)
            got, why = "", ""
            if out is None:
                why = "The song isn't there."
            elif out.exists():
                got = str(out)
            elif w.duration > longest(self.rules):
                why = "The song is longer than the longest one split (Settings → Music)."
            else:
                try:
                    trim(space(self.rules))
                    t = int(self.rules.get("threads", (True, threads_default()))[1])
                    got = split(w.path, w.begin, w.finish, out, t, self._alive(w), self._started(w), self._progress(w))
                except InterruptedError:
                    got = None
                except SplitError as e:
                    why = str(e)
                except OSError as e:
                    why = f"The stems couldn't be saved: {e.strerror or e}"
            with self._cond:
                self.current = None
                self._procs = []
                if self._stop:
                    return
                if why:
                    self.failed[(w.path, w.sub)] = why
            if got is None:          # stopped: not wanted any more
                continue
            if got:
                trim(space(self.rules), {got})
            try:
                self.ready.emit(w.path, w.sub, got)
            except RuntimeError:
                return
