"""Plays music: the queue, the engine, what comes next, loudness. Everything the three looks show comes from here; none of them
keeps anything of its own that the others would need."""
from __future__ import annotations

import array
import json
import math
import os
import random
import re
import subprocess
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal

from .. import equalizer, paths, power
from . import engine as eng
from . import enhance
from . import lyrics as lyr
from .db import Library, Row

OFF, ALL, ONE = "off", "all", "one"
LEVELS = ("off", "auto", "song", "album")
REFERENCE = -18.0      # LUFS, ReplayGain 2
BACK_AT = 3.0          # "previous" goes to the start of the song after this long
COUNTS = 0.5           # a song counts as played after half of it, or four minutes


_FILTER = re.compile(r"^Filter\s*\d*\s*:\s*ON\s+(PK|PEQ|MODAL|LS|LSC|LSQ|HS|HSC|HSQ|LP|LPQ|HP|HPQ)\s+Fc\s+([\d.,]+)\s*Hz(?:\s+Gain\s+([-+\d.,]+)\s*dB)?(?:\s+Q\s+([\d.,]+))?", re.I)


def parse_filters(text: str) -> tuple[float, list[tuple[int, float, float, float]]]:
    """Parametric filters as AutoEq, Equalizer APO and REW write them: (preamp in dB, [(kind, Hz, dB, Q)])."""
    pre, bands = 0.0, []
    num = lambda s, d: float(s.replace(",", ".")) if s else d
    for line in text[:200000].splitlines()[:400]:
        line = line.strip()
        try:
            m = re.match(r"^Preamp\s*:\s*([-+\d.,]+)", line, re.I)
            if m:
                pre = max(-30.0, min(6.0, num(m.group(1), 0.0)))
                continue
            m = _FILTER.match(line)
            if not m:
                continue
            kind = m.group(1).upper()
            k = eng.LOW_SHELF if kind.startswith("LS") else eng.HIGH_SHELF if kind.startswith("HS") else eng.LOW_PASS if kind.startswith("LP") else eng.HIGH_PASS if kind.startswith("HP") else eng.PEAK
            f, g, q = num(m.group(2), 0.0), num(m.group(3), 0.0), num(m.group(4), 0.7071)
        except ValueError:
            continue
        if 5 <= f <= 100000 and -40 <= g <= 30 and 0.02 <= q <= 100 and len(bands) < 30:
            bands.append((k, f, g, q))
    return pre, bands


class Queue:
    """What's played, in order. Shuffling changes the order of what's still to come; the order of before is kept."""

    def __init__(self):
        self.items: list[Row] = []
        self.at = -1
        self.shuffle = False
        self.repeat = OFF
        self._plain: list[Row] | None = None
        self.rnd = random.Random()

    def set(self, rows: list[Row], at: int = 0):
        self.items, self._plain = list(rows), None
        self.at = max(0, min(at, len(rows) - 1)) if rows else -1
        if self.shuffle and rows:
            self._plain = list(rows)
            first = self.items.pop(self.at) if at >= 0 else None
            self._mix(self.items)
            if first is not None:
                self.items.insert(0, first)
            self.at = 0

    def _mix(self, rows: list[Row]):
        """Shuffled, with songs of the same artist kept apart where that's possible."""
        self.rnd.shuffle(rows)
        for i in range(1, len(rows)):
            if rows[i].artist == rows[i - 1].artist:
                for k in range(i + 1, min(i + 12, len(rows))):
                    if rows[k].artist != rows[i - 1].artist:
                        rows[i], rows[k] = rows[k], rows[i]
                        break

    def set_shuffle(self, on: bool):
        if on == self.shuffle:
            return
        self.shuffle = on
        if on:
            self._plain = list(self.items)
            rest = self.items[self.at + 1:]
            if self.at == 0 or self.at < 0:
                self._mix(rest)
                self.items = self.items[:self.at + 1] + rest
            else:  # also what was skipped by starting in the middle
                now = self.items[self.at]
                rest = self.items[:self.at] + rest
                self._mix(rest)
                self.items, self.at = [now] + rest, 0
        elif self._plain is not None:
            now = self.now()
            have = {id(r) for r in self.items}
            plain = [r for r in self._plain if id(r) in have]
            seen = {id(r) for r in plain}
            plain += [r for r in self.items if id(r) not in seen]
            self.items, self._plain = plain, None
            self.at = next((i for i, r in enumerate(plain) if r is now), -1)

    def now(self) -> Row | None:
        return self.items[self.at] if 0 <= self.at < len(self.items) else None

    def following(self, by_itself: bool = True) -> int:
        """Which comes after this one, -1: none."""
        if not self.items:
            return -1
        if by_itself and self.repeat == ONE and self.at >= 0:
            return self.at
        if self.at + 1 < len(self.items):
            return self.at + 1
        return 0 if self.repeat != OFF else -1

    def insert(self, rows: list[Row], soon: bool):
        at = self.at + 1 if soon else len(self.items)
        self.items[at:at] = rows
        if self._plain is not None:
            now = self.now()
            k = next((i for i, r in enumerate(self._plain) if r is now), len(self._plain) - 1) + 1 if soon else len(self._plain)
            self._plain[k:k] = rows

    def remove(self, places: list[int]):
        now = self.now()
        gone = [self.items[i] for i in places if 0 <= i < len(self.items)]
        ids = {id(r) for r in gone}
        before = sum(1 for i in set(places) if 0 <= i < self.at)
        self.items = [r for r in self.items if id(r) not in ids]
        if self._plain is not None:
            self._plain = [r for r in self._plain if id(r) not in ids]
        if now is not None and id(now) in ids:
            self.at = min(self.at - before, len(self.items)) - 1
        else:
            self.at -= before

    def move(self, a: int, b: int):
        if 0 <= a < len(self.items) and 0 <= b < len(self.items) and a != b:
            now = self.now()
            self.items.insert(b, self.items.pop(a))
            self.at = next((i for i, r in enumerate(self.items) if r is now), self.at)


class MusicPlayer(QObject):
    songChanged = Signal()           # another song
    stateChanged = Signal()          # plays, paused, stopped
    queueChanged = Signal()
    positionChanged = Signal(float)
    lyricsChanged = Signal()
    waveChanged = Signal()
    settingsChanged = Signal(str)
    failed = Signal(str)             # something to tell
    ratingChanged = Signal()
    started = Signal()               # sound begins: anything else that plays should stop
    _lyrics_ready = Signal(int, object)

    def __init__(self, library: Library, qs, eq: equalizer.Equalizer | None = None, parent=None):
        super().__init__(parent)
        self.lib, self.qs, self.eq = library, qs, eq
        self.engine: eng.Engine | None = None
        self.broken = ""                # why there's no engine
        self.queue = Queue()
        self.source = ""                # what the queue was made of, in words
        self.playing = self.paused = False
        self.pos = self._shown = 0.0
        self.stop_after = False
        self.lyrics = lyr.Lyrics()
        self.state = eng.State()
        self._serial = 1
        self._map: dict[int, Row] = {}
        self._id = self._next_id = 0
        self._next_at = -1
        self._changes = self._errors = self._ended = 0
        self._counted = False
        self._heard = 0.0
        self._bad_in_row = 0
        self._token = 0
        self._resume_at = 0.0
        self._muted = False
        g = lambda k, d, t: qs.value("music/" + k, d, type=t)
        self.volume = max(0.0, min(1.0, g("volume", 1.0, float)))
        self.level = g("level", "off", str) if g("level", "off", str) in LEVELS else "off"
        self.preamp = max(-12.0, min(12.0, g("preamp", 0.0, float)))
        self.output = g("output", "", str)
        self.exclusive = bool(g("exclusive", False, bool))
        self.balance = max(-1.0, min(1.0, g("balance", 0.0, float)))
        self.mono = g("mono", 0, int) if g("mono", 0, int) in (0, 1, 2) else 0
        self.crossfeed = max(0.0, min(1.0, g("crossfeed", 0.0, float)))
        self.crossfade = max(0.0, min(12.0, g("crossfade", 0.0, float)))
        self.speed = 1.0
        self.pitch = 0
        self.fx = enhance.Enhancements(qs, lambda: self.engine, self)
        self.fx.changed.connect(self._on_fx)
        self._ir: dict[tuple, int] = {}      # impulse recordings the engine has: (id, file) -> rate
        self._ir_ready.connect(self._on_ir)
        self._heavy = 0
        self.filters: dict[str, dict] = {}   # parametric filters, for each output on its own
        try:
            for dev, d in json.loads(qs.value("music/filters", "") or "{}").items():
                pre, bands = parse_filters(str(d["text"]))
                if bands:
                    self.filters[str(dev)] = {"name": str(d["name"])[:80], "text": str(d["text"]), "pre": pre, "bands": bands}
        except (ValueError, TypeError, KeyError, AttributeError):
            pass
        self.queue.repeat = g("repeat", OFF, str) if g("repeat", OFF, str) in (OFF, ALL, ONE) else OFF
        self.queue.shuffle = bool(g("shuffle", False, bool))
        self._timer = QTimer(self, interval=33, timeout=self._poll)
        self._save = QTimer(self, singleShot=True, interval=1500, timeout=self.save)
        self._lyrics_ready.connect(self._on_lyrics)
        if eq is not None:
            eq.changed.connect(self._apply_eq)

    # ------------------------------------------------------------------ the engine
    def _need(self) -> bool:
        if self.engine is None and not self.broken:
            try:
                self.engine = eng.Engine()
            except OSError as e:
                self.broken = str(e)
                self.failed.emit("Music can't be played: " + self.broken)
                return False
            self.engine.output(eng.EXCLUSIVE if self.exclusive else eng.SHARED, self.output)
            self.engine.volume(self._vol())
            self._apply_shape()
            self._apply_eq()
            self._apply_filter()
            self._ir = {}
            self.fx.apply()
            self.load_impulses()
            s = self.engine.poll()
            self._changes, self._errors, self._ended = s.changes, s.errors, s.ended
        return self.engine is not None

    def shutdown(self):
        self.save()
        self._timer.stop()
        power.keep_awake("music")
        if self.engine is not None:
            self.engine.close()
            self.engine = None

    def _vol(self) -> float:
        return 0.0 if self._muted else self.volume if self.volume in (0.0, 1.0) else 10 ** (-50 * (1 - self.volume) ** 1.2 / 20)

    def gain(self, row: Row, at: int = -1) -> float:
        """How a song is turned down or up, linear."""
        if self.level == "off":
            return 1.0
        items = self.queue.items
        album = self.level == "album"
        if self.level == "auto" and row.album_id and 0 <= at < len(items):  # in an album that runs on, all the same
            album = any(0 <= k < len(items) and items[k].album_id == row.album_id and items[k] is not row for k in (at - 1, at + 1)) and not self.queue.shuffle
        g = row.album_gain if album and row.album_gain is not None else row.gain
        if g is None and row.lufs is not None:
            g = REFERENCE - row.lufs
        if g is None:
            return 1.0
        return 10 ** (max(-24.0, min(15.0, g + self.preamp)) / 20)

    def _apply_eq(self):
        if self.engine is None:
            return
        e, own = self.eq, self.filters.get(self.output)
        bands, pre = (list(own["bands"]), own["pre"]) if own else ([], 0.0)
        if e is not None and e.on and any(e.bands):
            bands += [(eng.OCTAVES, f, g, 1.0) for f, g in zip(equalizer.BANDS, e.bands) if g]
            pre -= max(0.0, max(equalizer.response(e.bands, equalizer._GRID))) if e.headroom else 0.0
        self.engine.eq(bands, pre)

    def set_filters(self, name: str, text: str) -> int:
        """Parametric filters for the output that's used; none: without. Says how many there are."""
        pre, bands = parse_filters(text)
        if bands:
            self.filters[self.output] = {"name": name[:80], "text": text[:20000], "pre": pre, "bands": bands}
        else:
            self.filters.pop(self.output, None)
        self.qs.setValue("music/filters", json.dumps({k: {"name": v["name"], "text": v["text"]} for k, v in self.filters.items()}, ensure_ascii=False))
        self._apply_eq()
        self.settingsChanged.emit("filters")
        return len(bands)

    # ------------------------------------------------------------------ enhancements
    def _on_fx(self):
        self.load_impulses()
        self.settingsChanged.emit("fx")

    def load_impulses(self):
        """The recordings a room is made from, at the rate that's played; read in the background."""
        if self.engine is None:
            return
        rate = self.state.out_rate or 48000
        for x in self.fx.active():
            if x.e.file and x.file and self._ir.get((x.id, x.file)) != rate:
                self._ir[(x.id, x.file)] = rate
                threading.Thread(target=self._read_ir, args=(x.id, x.file, rate), daemon=True).start()

    def _read_ir(self, id_, path, rate):  # thread
        data = array.array("d")
        try:
            r = subprocess.run([paths.ffmpeg_exe(), "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe", "-t", "4", "-i", "file:" + path, "-map", "0:a:0", "-af",
                                f"aresample={rate}:resampler=soxr", "-ac", "2", "-f", "f64le", "pipe:1"], stdin=subprocess.DEVNULL, capture_output=True, timeout=60, creationflags=0x08000000)
            data.frombytes(r.stdout[:len(r.stdout) // 16 * 16])
        except (OSError, subprocess.SubprocessError):
            pass
        if len(data):
            top = max(sum(v * v for v in data[0::2]), sum(v * v for v in data[1::2]))
            g = 1 / math.sqrt(top) if top > 1e-12 else 0.0
            data = array.array("d", (v * g for v in data))
        try:
            self._ir_ready.emit(id_, path, rate, data)
        except RuntimeError:
            pass

    def _on_ir(self, id_, path, rate, data):
        if self.engine is not None and self._ir.get((id_, path)) == rate:
            self.engine.fx_ir(id_, data, rate)
            if not len(data):
                self._ir.pop((id_, path), None)
                self.failed.emit(f"{os.path.basename(path)} can't be used as an impulse.")

    def _watch_fx(self, s):
        """Once in a while: whether it's too much for this PC, or something has gone wrong."""
        if not s.fx_n:
            self._heavy = 0
            return
        if s.out_rate and any(x.e.file and x.file and self._ir.get((x.id, x.file)) != s.out_rate for x in self.fx.active()):
            self.load_impulses()
        self._heavy = self._heavy + 1 if s.fx_load > .85 else 0
        if self._heavy > 25 and self.fx.items:
            self._heavy = 0
            x = next((x for x in reversed(self.fx.items) if x.on), None)
            if x is not None:
                self.fx.set_on(x.key, False)
                self.failed.emit(f"{x.e.name} is off: it was too much for this PC at {s.out_rate / 1000:g} kHz.")
        if s.fx_broken and self.engine is not None:
            self.engine.fx([], False)
            self.fx.apply()

    _ir_ready = Signal(int, str, int, object)

    def _apply_shape(self):
        if self.engine is not None:
            self.engine.shape(self.balance, self.mono, self.crossfeed, self.crossfade)

    def _apply_filter(self):
        if self.engine is not None:
            chain = ""
            if self.speed != 1.0 or self.pitch:
                chain = f"rubberband=tempo={self.speed:.4f}:pitch={2 ** (self.pitch / 12):.6f}"
            if chain or self._filtered:
                self._filtered = bool(chain)
                self.engine.filter(chain, self.speed)

    _filtered = False

    # ------------------------------------------------------------------ settings
    def set(self, key: str, value):
        setattr(self, key, value)
        self.qs.setValue("music/" + key, value)
        if self.engine is not None:
            if key in ("output", "exclusive"):
                self.engine.output(eng.EXCLUSIVE if self.exclusive else eng.SHARED, self.output)
                self._apply_eq()
            elif key in ("balance", "mono", "crossfeed", "crossfade"):
                self._apply_shape()
            elif key in ("level", "preamp"):
                now = self.now()
                if now is not None:
                    self.engine.gain(self._id, self.gain(now, self.queue.at))
                self._plan_next()
        self.settingsChanged.emit(key)

    def set_volume(self, v: float):
        self.volume = max(0.0, min(1.0, v))
        self._muted = False
        self.qs.setValue("music/volume", self.volume)
        if self.engine is not None:
            self.engine.volume(self._vol())
        self.settingsChanged.emit("volume")

    def set_muted(self, on: bool):
        self._muted = on
        if self.engine is not None:
            self.engine.volume(self._vol())
        self.settingsChanged.emit("volume")

    @property
    def muted(self) -> bool:
        return self._muted

    def set_tempo(self, speed: float, pitch: int = 0):
        self.speed, self.pitch = max(0.5, min(2.0, round(speed, 3))), max(-12, min(12, int(pitch)))
        self._apply_filter()
        self.settingsChanged.emit("speed")

    def set_shuffle(self, on: bool):
        self.queue.set_shuffle(on)
        self.qs.setValue("music/shuffle", on)
        self._plan_next()
        self.queueChanged.emit()
        self.settingsChanged.emit("shuffle")

    def set_repeat(self, kind: str):
        self.queue.repeat = kind
        self.qs.setValue("music/repeat", kind)
        self._plan_next()
        self.settingsChanged.emit("repeat")

    # ------------------------------------------------------------------ playing
    def now(self) -> Row | None:
        return self.queue.now()

    @property
    def duration(self) -> float:
        r = self.now()
        return r.duration or 0.0 if r is not None else 0.0

    def play(self, rows: list[Row], at: int = 0, source: str = ""):
        if not rows:
            return
        self.queue.set(rows, at)
        self.source = source
        self._bad_in_row = 0
        self.queueChanged.emit()
        self._begin(self.queue.at)

    def _begin(self, at: int, start: float = 0.0, paused: bool = False):
        row = self.queue.items[at] if 0 <= at < len(self.queue.items) else None
        if row is None or not self._need():
            return
        self._note_heard()
        self.queue.at = at
        self._id = self._new_id(row)
        self.engine.play(row.path, max(0.0, start), row.begin or 0.0, row.finish or 0.0, self.gain(row, at), self._id, paused)
        s = self.engine.poll()
        self._changes = s.changes
        self.playing, self.paused = True, paused
        self.pos = start
        self._resume_at = 0.0
        self._plan_next()
        self._timer.start()
        self._changed()
        if not paused:
            self.started.emit()

    def _new_id(self, row: Row) -> int:
        self._serial += 1
        self._map[self._serial] = row
        if len(self._map) > 40:
            for k in sorted(self._map)[:-20]:
                del self._map[k]
        return self._serial

    def _plan_next(self):
        """Tells the engine what follows without a gap."""
        if self.engine is None or not self.playing:
            return
        at = -1 if self.stop_after else self.queue.following()
        row = self.queue.items[at] if at >= 0 else None
        self._next_at = at
        if row is None:
            self._next_id = 0
            self.engine.next(None)
        else:
            self._next_id = self._new_id(row)
            self.engine.next(row.path, row.begin or 0.0, row.finish or 0.0, self.gain(row, at), self._next_id)

    def _changed(self):
        """Another song: everything about it."""
        self._counted = False
        self._heard = 0.0
        self._token += 1
        row, token = self.now(), self._token
        self.lyrics = lyr.Lyrics()
        self.songChanged.emit()
        self.stateChanged.emit()
        self.lyricsChanged.emit()
        self._awake()
        self._save.start()
        if row is not None:
            def work():
                try:
                    got = lyr.find(row.path, row.sub, row.title)
                except Exception:
                    got = lyr.Lyrics()
                try:
                    self._lyrics_ready.emit(token, got)
                except RuntimeError:
                    pass
            threading.Thread(target=work, daemon=True).start()

    def _on_lyrics(self, token, got):
        if token == self._token:
            self.lyrics = got
            self.lyricsChanged.emit()

    def toggle(self):
        if not self.playing:
            if self.now() is not None:
                self._begin(self.queue.at, self._resume_at)
            elif self.queue.items:
                self._begin(0)
            return
        self.set_paused(not self.paused)

    def set_paused(self, on: bool):
        if not self.playing:
            if not on:
                self.toggle()
            return
        if on != self.paused and self.engine is not None:
            self.paused = on
            self.engine.pause(on)
            self._timer.setInterval(120 if on else 33)
            if not on:
                self._timer.start()
            self.stateChanged.emit()
            self._awake()
            self._save.start()
            if not on:
                self.started.emit()

    def _awake(self):
        power.keep_awake("music", system=self.playing and not self.paused)

    def stop(self):
        self._note_heard()
        if self.engine is not None:
            self.engine.stop()
        self.playing = self.paused = False
        self._resume_at = self.pos = 0.0
        self._timer.stop()
        self._awake()
        self.stateChanged.emit()
        self.positionChanged.emit(0.0)

    def seek(self, t: float):
        d = self.duration
        t = max(0.0, min(t, d - 0.2 if d > 0.4 else t))
        if self.playing and self.engine is not None:
            self.engine.seek(t)
        else:
            self._resume_at = t
        self.pos = t
        self._seeked = time.monotonic()
        self.positionChanged.emit(t)

    _seeked = 0.0

    def jump(self, dt: float):
        self.seek(self.pos + dt)

    def next(self):
        at = self.queue.following(False)
        if at >= 0:
            self._begin(at, paused=self.paused and self.playing)
        elif self.playing:
            self.stop()

    def previous(self):
        if self.pos > BACK_AT or self.queue.at <= 0 and self.queue.repeat == OFF:
            self.seek(0.0)
        elif self.queue.items:
            self._begin(self.queue.at - 1 if self.queue.at > 0 else len(self.queue.items) - 1, paused=self.paused and self.playing)

    def play_at(self, at: int):
        if 0 <= at < len(self.queue.items):
            self._bad_in_row = 0
            self._begin(at)

    def set_stop_after(self, on: bool):
        self.stop_after = on
        self._plan_next()
        self.settingsChanged.emit("stop_after")

    # ------------------------------------------------------------------ the queue
    def add(self, rows: list[Row], soon: bool = False):
        if not rows:
            return
        rows = [Row([getattr(r, k) for k in Row.__slots__]) for r in rows]  # the same song may be in it twice
        empty = not self.queue.items
        self.queue.insert(rows, soon)
        if empty:
            self.queue.at = 0
        self._plan_next()
        self.queueChanged.emit()
        self._save.start()
        if empty:
            self.songChanged.emit()

    def remove(self, places: list[int]):
        now = self.now()
        self.queue.remove(places)
        if now is not None and self.queue.now() is not now:
            at = self.queue.at + 1
            if at < len(self.queue.items) and self.playing:
                self._begin(at, paused=self.paused)
            else:
                self.queue.at = min(max(0, self.queue.at), len(self.queue.items) - 1)
                self.stop()
                self.songChanged.emit()
        self._plan_next()
        self.queueChanged.emit()
        self._save.start()

    def move(self, a: int, b: int):
        self.queue.move(a, b)
        self._plan_next()
        self.queueChanged.emit()
        self._save.start()

    def clear(self):
        """Everything but what's playing."""
        now = self.now()
        self.queue.set([now] if now is not None and self.playing else [], 0)
        self._plan_next()
        self.queueChanged.emit()
        self._save.start()
        if not self.queue.items:
            self.songChanged.emit()

    # ------------------------------------------------------------------ ratings
    def rate(self, rows: list[Row], stars: int):
        self.lib.rate([r.id for r in rows], stars)
        self._same(rows, "rating", stars)

    def favourite(self, rows: list[Row], on: bool):
        self.lib.favourite([r.id for r in rows], on)
        self._same(rows, "fav", int(on))

    def _same(self, rows, key, value):
        ids = {r.id for r in rows}
        for r in list(rows) + self.queue.items:
            if r.id in ids:
                setattr(r, key, value)
        self.ratingChanged.emit()

    def _note_heard(self):
        """Counts the song that ends now, if enough of it was heard."""
        r = self.now()
        if r is None or self._counted or not self.playing:
            return
        d = r.duration or 0
        if self._heard >= 240 or d and self._heard >= d * COUNTS:
            self._counted = True
            try:
                self.lib.played(r, self._heard)
            except Exception:
                return
            r.plays = (r.plays or 0) + 1

    # ------------------------------------------------------------------ what the engine says
    def _poll(self):
        if self.engine is None:
            return
        s = self.state = self.engine.poll()
        moved = s.changes != self._changes
        if moved:
            self._changes = s.changes
            if s.id and s.id == self._next_id and 0 <= self._next_at < len(self.queue.items):
                self._note_heard()
                self.queue.at, self._id = self._next_at, self._next_id
                self.pos = s.pos
                self._bad_in_row = 0
                self._changed()
                self._plan_next()
                self.queueChanged.emit()
        if s.errors != self._errors:
            self._errors = s.errors
            self._on_error(s.error_id, s.error)
            if self.engine is None or not self.playing:
                return
        if s.ended != self._ended:
            self._ended = s.ended
            if self.playing and not s.playing:
                self._at_end()
                return
        if not self.playing:
            return
        self._watch_fx(s)
        if s.id == self._id and time.monotonic() - self._seeked > 0.35:
            d = s.pos - self.pos
            if 0 < d < 1 and not self.paused:
                self._heard += d
            self.pos = s.pos
            if not self._counted and self._heard > 5:
                self._note_heard()
        self.positionChanged.emit(self.pos)

    def _on_error(self, sid: int, why: str):
        row = self._map.get(sid)
        name = os.path.basename(row.path) if row is not None else ""
        if not name:  # the device
            self.failed.emit(why)
            return
        text = " ".join(why.split())
        if "No such file" in text or row is not None and not os.path.exists(row.path):
            text = "the file isn't there any more"
        elif "sound device" in text or "exclusive mode" in text:
            self.failed.emit(text)
            return
        else:
            text = "the file can't be played"
        self.failed.emit(f"{name}: {text}.")
        self._bad_in_row += 1
        if self._bad_in_row >= max(3, min(20, len(self.queue.items))):
            self.stop()
            return
        if sid == self._id:
            at = self.queue.following(False)
            if at >= 0 and at != self.queue.at:
                self._begin(at)
            else:
                self.stop()
        elif sid == self._next_id:  # the one after that
            bad = self._next_at
            later = bad + 1 if bad + 1 < len(self.queue.items) else (0 if self.queue.repeat != OFF else -1)
            if later >= 0 and later != bad:
                r = self.queue.items[later]
                self._next_at, self._next_id = later, self._new_id(r)
                self.engine.next(r.path, r.begin or 0.0, r.finish or 0.0, self.gain(r, later), self._next_id)

    def _at_end(self):
        self._note_heard()
        stopped = self.stop_after
        if stopped:
            self.stop_after = False
            self.settingsChanged.emit("stop_after")
            if self.queue.at + 1 < len(self.queue.items):
                self.queue.at += 1
        elif self.queue.repeat != OFF and self.queue.items:
            self._begin(self.queue.following())
            return
        self.playing = self.paused = False
        self._resume_at = self.pos = 0.0
        self._timer.stop()
        self._awake()
        if stopped:
            self.songChanged.emit()
        self.stateChanged.emit()
        self.positionChanged.emit(0.0)

    # ------------------------------------------------------------------ where it was
    def save(self):
        try:
            items = self.queue.items
            lo = max(0, self.queue.at - 200)
            part = items[lo:lo + 3000]
            data = {"songs": [[r.path, r.sub] for r in part], "at": self.queue.at - lo, "pos": round(self.pos if self.playing else self._resume_at, 2), "source": self.source}
            self.qs.setValue("music/queue", json.dumps(data, ensure_ascii=False))
        except Exception:
            pass

    def restore(self):
        """The queue of the last time, paused where it was. Nothing is opened until it's played."""
        try:
            d = json.loads(self.qs.value("music/queue", "") or "{}")
            songs = [(str(p), int(s)) for p, s in d.get("songs", [])][:3000]
        except (ValueError, TypeError, AttributeError):
            return
        rows, at = [], -1
        for i, (p, s) in enumerate(songs):
            r = self.lib.by_path(p, s)
            if i == d.get("at"):
                at = len(rows)
            if r is not None:
                rows.append(r)
        if rows:
            shuffled, self.queue.shuffle = self.queue.shuffle, False
            self.queue.set(rows, max(0, min(at, len(rows) - 1)))
            self.queue.shuffle = shuffled
            self.source = str(d.get("source", ""))[:200]
            try:
                pos = float(d.get("pos", 0))
            except (TypeError, ValueError):
                pos = 0.0
            if math.isfinite(pos) and 0 <= pos < (self.duration or 0):
                self._resume_at = self.pos = pos
            self.queueChanged.emit()
            self.songChanged.emit()
            self.positionChanged.emit(self.pos)

    # ------------------------------------------------------------------ the way of the sound
    def signal_path(self) -> list[tuple[str, str, str]]:
        """(step, in words, "same" | "changed" | "less" | "idle")"""
        r, s = self.now(), self.state
        if r is None:
            return []
        out = [("File", r.format + (f", {r.channels} channels" if (r.channels or 2) > 2 else ", mono" if r.channels == 1 else ""), "same" if r.lossless else "less")]
        if (r.channels or 2) > 2:
            out.append(("Channels", "mixed down to stereo", "changed"))
        if self.speed != 1 or self.pitch:
            out.append(("Speed", f"{self.speed:g}x" + (f", {self.pitch:+d} semitones" if self.pitch else ""), "changed"))
        g = self.gain(r, self.queue.at)
        if self.level != "off":
            out.append(("Level", f"{20 * math.log10(g):+.1f} dB" if g != 1 else "not measured yet" if r.gain is None and r.lufs is None else "0 dB", "changed" if g != 1 else "idle"))
        own = self.filters.get(self.output)
        if own:
            out.append(("Filters", f"{own['name']}, {len(own['bands'])} bands", "changed"))
        e = self.eq
        if e is not None and e.on and any(e.bands):
            out.append(("Equalizer", e.name() or "my setting", "changed"))
        on = self.fx.active()
        if on:
            names = ", ".join(x.e.name for x in on[:3]) + (f" and {len(on) - 3} more" if len(on) > 3 else "")
            out.append(("Enhancements", names, "changed"))
        if self.crossfeed:
            out.append(("Crossfeed", "for headphones", "changed"))
        if self.mono:
            out.append(("Channels", "mono" if self.mono == 1 else "left and right exchanged", "changed"))
        if self.balance:
            out.append(("Balance", f"{abs(self.balance) * 100:.0f} % to the {'right' if self.balance > 0 else 'left'}", "changed"))
        if self._vol() != 1:
            out.append(("Volume", "muted" if self._muted or not self.volume else f"{20 * math.log10(self._vol()):.1f} dB", "changed"))
        if any(k == "changed" for _, _, k in out):
            used = s.guard < 0.999
            out.append(("Peak guard", f"{20 * math.log10(max(1e-3, s.guard)):.1f} dB just now" if used else "ready, not needed", "changed" if used else "idle"))
        rate = r.rate or 0
        if s.out_rate and rate and s.out_rate != rate:
            out.append(("Converted", f"{rate / 1000:g} to {s.out_rate / 1000:g} kHz, with soxr", "changed"))
        if s.out_rate:
            how = "exclusive" if s.kind == eng.EXCLUSIVE else "through Windows' mixer" if s.kind == eng.SHARED else ""
            out.append(("Output", f"{s.device}, {how}, {s.out_bits}/{s.out_rate / 1000:g}".replace(", ,", ","), "same" if s.kind == eng.EXCLUSIVE and s.out_bits >= min(24, r.bits or 24) else "less"))
        else:
            out.append(("Output", "exclusive" if self.exclusive else "through Windows' mixer", "idle"))
        return out

    def signal_word(self) -> tuple[str, str]:
        """In a few words, and which of the four it is."""
        r = self.now()
        if r is None:
            return "", "idle"
        path = self.signal_path()
        if any(k == "changed" for a, _, k in path if a not in ("Output",)):
            return f"{r.format}, changed by you" if any(k == "changed" for a, _, k in path if a not in ("Converted", "Peak guard")) else f"{r.format}, converted", "changed"
        if not r.lossless:
            return r.format, "less"
        return (f"{r.format}, untouched", "same") if path[-1][2] == "same" else (f"{r.format}, Windows' mixer", "less")
